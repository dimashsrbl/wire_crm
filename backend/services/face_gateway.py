"""Прокси к FaceID-микросервису + короткоживущие токены для CRM-подписей."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any

import httpx
from fastapi import HTTPException

from backend.config import get_settings


def person_id_for_user(user_id: str | uuid.UUID) -> str:
    return f"crm-user-{user_id}"


def _headers() -> dict[str, str]:
    settings = get_settings()
    h = {"Accept": "application/json"}
    secret = (settings.wiretech_face_secret or "").strip()
    if secret:
        h["X-WireTech-Secret"] = secret
    return h


def _base_url() -> str:
    return (get_settings().wiretech_face_url or "").rstrip("/")


def is_enabled() -> bool:
    s = get_settings()
    return bool(s.wiretech_face_enabled and (s.wiretech_face_url or "").strip())


def health() -> dict[str, Any]:
    if not is_enabled():
        return {"ok": False, "enabled": False, "detail": "FaceID выключен в настройках CRM"}
    try:
        with httpx.Client(timeout=get_settings().wiretech_face_timeout_seconds) as client:
            r = client.get(f"{_base_url()}/api/face/health", headers=_headers())
            r.raise_for_status()
            data = r.json() if r.content else {}
            return {"ok": True, "enabled": True, "service": data}
    except Exception as exc:
        return {"ok": False, "enabled": True, "detail": str(exc)}


def _request(method: str, path: str, *, json_body: dict | None = None) -> dict[str, Any]:
    if not is_enabled():
        raise HTTPException(status_code=503, detail="FaceID выключен")
    url = f"{_base_url()}{path}"
    try:
        with httpx.Client(timeout=get_settings().wiretech_face_timeout_seconds) as client:
            r = client.request(method, url, headers=_headers(), json=json_body)
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"FaceID недоступен: {exc}") from exc
    try:
        data = r.json() if r.content else {}
    except Exception:
        data = {"detail": r.text[:500]}
    if r.status_code >= 400:
        detail = data.get("detail") or data.get("reason") or data.get("message") or r.text[:300]
        raise HTTPException(status_code=502, detail=f"FaceID: {detail}")
    return data if isinstance(data, dict) else {"data": data}


def enroll(
    *,
    user_id: str,
    display_name: str,
    images_base64: list[str],
) -> dict[str, Any]:
    if not images_base64:
        raise HTTPException(status_code=400, detail="Нужно хотя бы одно фото")
    cleaned = [_strip_data_url(x) for x in images_base64 if (x or "").strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="Нужно хотя бы одно фото")
    return _request(
        "POST",
        "/api/face/enroll",
        json_body={
            "person_id": person_id_for_user(user_id),
            "display_name": display_name or user_id,
            "external_id": str(user_id),
            "images_base64": cleaned,
        },
    )


def person_status(user_id: str) -> dict[str, Any]:
    """Статус регистрации: samples_total / enrolled."""
    if not is_enabled():
        return {"enabled": False, "enrolled": False, "samples_total": 0}
    pid = person_id_for_user(user_id)
    try:
        data = _request("GET", "/api/face/persons")
    except HTTPException as exc:
        if exc.status_code in {502, 503}:
            return {"enabled": False, "enrolled": False, "samples_total": 0, "detail": str(exc.detail)}
        raise
    persons: list = []
    if isinstance(data, list):
        persons = data
    elif isinstance(data, dict):
        for key in ("persons", "items", "data", "results"):
            if isinstance(data.get(key), list):
                persons = data[key]
                break
    match = None
    for p in persons:
        if not isinstance(p, dict):
            continue
        if str(p.get("person_id") or "") == pid or str(p.get("external_id") or "") == str(user_id):
            match = p
            break
    if not match:
        return {
            "enabled": True,
            "enrolled": False,
            "person_id": pid,
            "samples_total": 0,
            "active": False,
        }
    samples = int(match.get("samples_total") or match.get("samples") or match.get("count") or 0)
    active = match.get("active")
    if active is None:
        active = True
    return {
        "enabled": True,
        "enrolled": samples > 0 and bool(active),
        "person_id": pid,
        "samples_total": samples,
        "active": bool(active),
        "display_name": match.get("display_name") or "",
    }


def identify_live(
    *,
    image_base64: str,
    client: str = "wiretech-crm",
    camera_id: str = "crm-warehouse",
) -> dict[str, Any]:
    """Кто на кадре среди зарегистрированных. Для журнала склада/цеха получатель заранее неизвестен."""
    raw = _strip_data_url(image_base64)
    if not raw:
        raise HTTPException(status_code=400, detail="Пустой кадр")
    result = _request(
        "POST",
        "/api/face/identify",
        json_body={
            "image_base64": raw,
            "top_k": 3,
            "camera_id": camera_id or "crm-warehouse",
            "client": client,
        },
    )
    best = result.get("best") if isinstance(result.get("best"), dict) else {}
    person_id = str(
        result.get("person_id") or result.get("matched_person_id") or best.get("person_id") or ""
    )
    external_id = str(result.get("external_id") or best.get("external_id") or "")
    display_name = str(result.get("display_name") or best.get("display_name") or "").strip()
    match = result.get("match")
    if match is None and result.get("decision") is not None:
        match = bool(result.get("decision"))
    if match and not display_name and person_id:
        display_name = _display_name_for_person(person_id)
    return {
        "match": bool(match),
        "person_id": person_id,
        "external_id": external_id,
        "display_name": display_name,
        "score": result.get("score") if result.get("score") is not None else best.get("score"),
        "reason": result.get("reason"),
        "liveness": result.get("liveness"),
        "check_id": result.get("check_id") or "",
    }


def _display_name_for_person(person_id: str) -> str:
    try:
        data = _request("GET", "/api/face/persons")
    except HTTPException:
        return ""
    persons = data if isinstance(data, list) else []
    if isinstance(data, dict):
        for key in ("persons", "items", "data"):
            if isinstance(data.get(key), list):
                persons = data[key]
                break
    for person in persons:
        if not isinstance(person, dict):
            continue
        keys = {str(person.get("person_id") or ""), str(person.get("id") or "")}
        if person_id in keys:
            return str(person.get("display_name") or "").strip()
    return ""


def recognized_short_name(result: dict[str, Any]) -> str:
    from backend.user_names import format_short_name

    display = str(result.get("display_name") or "").strip()
    short = format_short_name(display_name=display)
    if short:
        return short
    return str(result.get("person_id") or "").strip()


def user_id_from_identify(result: dict[str, Any]) -> str:
    if not result.get("match"):
        return ""
    external = str(result.get("external_id") or "").strip()
    person = str(result.get("person_id") or "")
    raw = external
    prefix = "crm-user-"
    if not raw and person.startswith(prefix):
        raw = person[len(prefix) :]
    try:
        return str(uuid.UUID(raw))
    except (TypeError, ValueError):
        return ""


def verify_live(*, user_id: str, image_base64: str, client: str = "wiretech-crm") -> dict[str, Any]:
    raw = _strip_data_url(image_base64)
    if not raw:
        raise HTTPException(status_code=400, detail="Пустой кадр")
    result = _request(
        "POST",
        "/api/face/verify",
        json_body={
            "person_id": person_id_for_user(user_id),
            "image_base64": raw,
            "camera_id": "crm-dwg",
            "client": client,
        },
    )
    match = bool(result.get("match"))
    out = {
        "match": match,
        "score": result.get("score"),
        "threshold": result.get("threshold"),
        "reason": result.get("reason"),
        "liveness": result.get("liveness"),
        "check_id": result.get("check_id"),
        "person_id": result.get("person_id") or person_id_for_user(user_id),
    }
    if match:
        out["face_token"] = issue_face_token(
            user_id=user_id,
            purpose="dwg_approve",
            check_id=str(result.get("check_id") or ""),
        )
    return out


def _strip_data_url(value: str) -> str:
    s = (value or "").strip()
    if "," in s and s.lower().startswith("data:"):
        s = s.split(",", 1)[1]
    return s.strip()


def _token_secret() -> bytes:
    s = get_settings()
    base = (s.wiretech_face_secret or s.wiretech_integration_secret or s.wiretech_password_salt).encode("utf-8")
    return hashlib.sha256(b"face-token|" + base).digest()


def issue_face_token(*, user_id: str, purpose: str, check_id: str = "") -> str:
    ttl = max(30, int(get_settings().wiretech_face_token_ttl_seconds or 120))
    payload = {
        "uid": str(user_id),
        "purpose": purpose,
        "exp": int(time.time()) + ttl,
        "check_id": check_id or "",
        "nonce": uuid.uuid4().hex[:12],
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig = hmac.new(_token_secret(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw).decode("ascii") + "." + base64.urlsafe_b64encode(sig).decode("ascii")


def require_face_token(*, token: str | None, user_id: str, purpose: str) -> dict[str, Any]:
    if not (token or "").strip():
        raise HTTPException(status_code=403, detail="Сначала пройдите проверку лица")
    try:
        body_b64, sig_b64 = token.strip().split(".", 1)
        raw = base64.urlsafe_b64decode(body_b64.encode("ascii"))
        sig = base64.urlsafe_b64decode(sig_b64.encode("ascii"))
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Некорректный face_token") from exc
    expect = hmac.new(_token_secret(), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expect):
        raise HTTPException(status_code=403, detail="Некорректный face_token")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Некорректный face_token") from exc
    if str(payload.get("uid") or "") != str(user_id):
        raise HTTPException(status_code=403, detail="Face-токен принадлежит другому пользователю")
    if str(payload.get("purpose") or "") != purpose:
        raise HTTPException(status_code=403, detail="Face-токен не для этого действия")
    if int(payload.get("exp") or 0) < int(time.time()):
        raise HTTPException(status_code=403, detail="Проверка лица устарела — повторите")
    return payload


REASON_HINTS = {
    "below_threshold": "Не удалось подтвердить личность",
    "no_match": "Вы не зарегистрированы в FaceID",
    "empty_database": "База FaceID пуста",
    "person_not_enrolled": "Для вас ещё не загружены фото — обратитесь к администратору",
    "no_face": "Лицо не видно — посмотрите в камеру",
    "face_too_small": "Подойдите ближе к камере",
    "liveness_failed:replay_attack": "Требуется живое присутствие",
    "liveness_failed:print_attack": "Требуется живое присутствие",
}


def human_reason(reason: str | None) -> str:
    if not reason:
        return "Не удалось подтвердить личность"
    if reason in REASON_HINTS:
        return REASON_HINTS[reason]
    if str(reason).startswith("liveness_failed"):
        return "Требуется живое присутствие"
    return str(reason)
