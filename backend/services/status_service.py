"""Статусы сотрудников на 24 часа (лента для всех)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from backend.models.orm import User, UserStatus
from backend.timeutil import app_tz
from backend.users import avatar_url_for, user_to_dict

STATUS_TTL = timedelta(hours=24)
MAX_TEXT = 280
ALLOWED_MOODS = {
    "",
    "👋",
    "☕",
    "🚗",
    "🏭",
    "🏠",
    "✈️",
    "🔧",
    "📦",
    "🎉",
    "⚠️",
    "💡",
    "📞",
}

QUICK_PRESETS = [
    {"mood": "👋", "text": "На месте, пишите"},
    {"mood": "☕", "text": "На обеде, скоро вернусь"},
    {"mood": "🚗", "text": "Уехал, буду около 13:00"},
    {"mood": "🏭", "text": "В цеху"},
    {"mood": "🏠", "text": "Работаю удалённо"},
    {"mood": "✈️", "text": "В командировке"},
    {"mood": "🔧", "text": "На линии / обслуживании"},
    {"mood": "💡", "text": "Есть новость — смотрите чат"},
]


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def _clean_text(raw: Any) -> str:
    text = " ".join(str(raw or "").strip().split())
    if not text:
        raise HTTPException(status_code=400, detail="Напишите текст статуса")
    if len(text) > MAX_TEXT:
        raise HTTPException(status_code=400, detail=f"Максимум {MAX_TEXT} символов")
    return text


def _clean_mood(raw: Any) -> str:
    mood = str(raw or "").strip()
    if mood not in ALLOWED_MOODS:
        # разрешаем любой одиночный emoji-подобный токен до 8 символов
        if 0 < len(mood) <= 8:
            return mood[:16]
        return ""
    return mood


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    data = user_to_dict(user, include_department=False)
    return {
        "id": data["id"],
        "login": data["login"],
        "display_name": data["display_name"],
        "short_name": data.get("short_name") or data["display_name"],
        "job_title": data.get("job_title"),
        "avatar_url": data.get("avatar_url") or avatar_url_for(user),
    }


def status_to_dict(row: UserStatus, *, viewer_id: uuid.UUID | None = None) -> dict[str, Any]:
    now = _now()
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=app_tz())
    left = max(0, int((expires - now).total_seconds()))
    return {
        "id": str(row.id),
        "text": row.text,
        "mood": row.mood or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": expires.isoformat(),
        "expires_in_seconds": left,
        "is_mine": bool(viewer_id and row.user_id == viewer_id),
        "user": _user_brief(row.user),
    }


def meta() -> dict[str, Any]:
    return {
        "ttl_hours": int(STATUS_TTL.total_seconds() // 3600),
        "max_text": MAX_TEXT,
        "moods": [m for m in ALLOWED_MOODS if m],
        "presets": QUICK_PRESETS,
    }


def list_active(db: Session, viewer: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    viewer_id = uuid.UUID(viewer["id"])
    rows = db.scalars(
        select(UserStatus)
        .where(UserStatus.expires_at > now)
        .options(joinedload(UserStatus.user))
        .order_by(UserStatus.created_at.desc())
        .limit(200)
    ).unique().all()
    # один актуальный на пользователя (на случай дублей)
    seen: set[uuid.UUID] = set()
    items: list[dict[str, Any]] = []
    mine: dict[str, Any] | None = None
    for row in rows:
        if not row.user or not row.user.is_active:
            continue
        if row.user_id in seen:
            continue
        seen.add(row.user_id)
        d = status_to_dict(row, viewer_id=viewer_id)
        if row.user_id == viewer_id:
            mine = d
        items.append(d)
    return {"items": items, "mine": mine, **meta()}


def publish(db: Session, viewer: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    uid = uuid.UUID(viewer["id"])
    text = _clean_text(body.get("text"))
    mood = _clean_mood(body.get("mood"))
    now = _now()
    # снять предыдущие активные
    db.execute(delete(UserStatus).where(UserStatus.user_id == uid, UserStatus.expires_at > now))
    row = UserStatus(
        user_id=uid,
        text=text,
        mood=mood,
        created_at=now,
        expires_at=now + STATUS_TTL,
    )
    db.add(row)
    db.commit()
    row = db.scalars(
        select(UserStatus).where(UserStatus.id == row.id).options(joinedload(UserStatus.user))
    ).unique().first()
    assert row
    return status_to_dict(row, viewer_id=uid)


def clear_mine(db: Session, viewer: dict[str, Any]) -> dict[str, Any]:
    uid = uuid.UUID(viewer["id"])
    now = _now()
    db.execute(delete(UserStatus).where(UserStatus.user_id == uid, UserStatus.expires_at > now))
    db.commit()
    return {"ok": True}


def purge_expired(db: Session) -> int:
    res = db.execute(delete(UserStatus).where(UserStatus.expires_at <= _now()))
    db.commit()
    return int(res.rowcount or 0)
