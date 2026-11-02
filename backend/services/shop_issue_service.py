"""Выдача вещей цехом: свой список вещей, проекты и журнал для отчётов."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from backend.models.orm import Department, ShopGood, ShopIssue, ShopProject, User
from backend.timeutil import fmt_datetime_ru, to_app_tz

SHOP_PROJECTS = (
    "WT26-001_KP133_AR_4",
    "WT26-002_KP134_AR_30",
    "WT26-003_KP145_AL_1",
    "WT26-004_KP149_AL_1",
    "WT26-005_KP135_B8_50",
    "WT26-006(WT26-013)",
    "WT26-006_KP156_B6_1",
    "WT26-007_KP150_AL_8",
    "WT26-008_SOVA_50",
    "WT26-009_CTIS_AR_34",
    "WT26-010_CTIS_B8_50",
    "WT26-011_AL_MRAP_1",
    "WT26-012_AGRO_200",
    "WT26-013_KP160_B6_2",
    "WT26-014_CTIS_AL_10",
    "WT26-017_KP152_AR_2",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def name_key(value: Any, limit: int = 256) -> str:
    return " ".join(str(value or "").strip().casefold().split())[:limit]


def parse_qty(value: Any) -> Decimal:
    text = str(value or "").strip().replace(",", ".")
    if not text:
        raise HTTPException(status_code=400, detail="Укажите количество")
    token = []
    for ch in text:
        if ch.isdigit() or ch == "." or (ch == "-" and not token):
            token.append(ch)
        elif token:
            break
    try:
        qty = Decimal("".join(token))
    except InvalidOperation as exc:
        raise HTTPException(status_code=400, detail="Количество должно быть числом") from exc
    if qty <= 0:
        raise HTTPException(status_code=400, detail="Количество должно быть больше нуля")
    return qty.quantize(Decimal("0.001"))


def qty_str(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _user_id(user: dict[str, Any]) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(user.get("id") or ""))
    except (TypeError, ValueError):
        return None


def _production_department(db: Session) -> Department | None:
    return db.scalar(select(Department).where(Department.code == "production"))


def is_workshop_staff(db: Session, user: dict[str, Any]) -> bool:
    uid = _user_id(user)
    if not uid:
        return False
    person = db.get(User, uid)
    if not person or not person.is_active:
        return False
    prod = _production_department(db)
    if prod and person.department_id == prod.id:
        return True
    dept = db.get(Department, person.department_id) if person.department_id else None
    blob = " ".join(
        part for part in (person.job_title or "", dept.name if dept else "", dept.code if dept else "") if part
    ).casefold()
    return "цех" in blob


def can_issue(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    return is_workshop_staff(db, user)


def can_view(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return is_workshop_staff(db, user)


def _require_view(db: Session, user: dict[str, Any]) -> None:
    if not can_view(db, user):
        raise HTTPException(status_code=403, detail="Журнал цеха виден цеху, руководству и админу")


def _require_issue(db: Session, user: dict[str, Any]) -> None:
    if not can_issue(db, user):
        raise HTTPException(status_code=403, detail="Выдавать может цех и админ")


def _actor_id(user: dict[str, Any]) -> uuid.UUID | None:
    return _user_id(user)


def ensure_projects(db: Session) -> None:
    existing = {row.name_key: row for row in db.scalars(select(ShopProject)).all()}
    changed = False
    for index, name in enumerate(SHOP_PROJECTS, start=1):
        key = name_key(name)
        row = existing.get(key)
        if row:
            if row.sort_order != index:
                row.sort_order = index
                changed = True
            continue
        db.add(ShopProject(name=name, name_key=key, is_active=True, sort_order=index))
        changed = True
    if changed:
        db.commit()


def _good_dict(row: ShopGood) -> dict[str, Any]:
    return {"id": str(row.id), "name": row.name, "unit": row.unit or "", "is_active": bool(row.is_active)}


def _project_dict(row: ShopProject) -> dict[str, Any]:
    return {"id": str(row.id), "name": row.name, "is_active": bool(row.is_active)}


def _issuer_name(row: ShopIssue) -> str:
    person = row.issuer
    if not person:
        return ""
    return person.display_name or person.login or ""


def _issue_dict(row: ShopIssue) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "item_name": row.item_name,
        "qty": qty_str(row.qty),
        "unit": row.unit or "",
        "project_name": row.project_name,
        "project_id": str(row.project_id) if row.project_id else "",
        "good_id": str(row.good_id) if row.good_id else "",
        "worker_name": row.worker_name,
        "worker_face_id": row.worker_face_id or "",
        "issuer_name": _issuer_name(row),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_label": fmt_datetime_ru(row.created_at),
    }


def list_goods(db: Session, user: dict[str, Any], *, active_only: bool = True) -> dict[str, Any]:
    _require_view(db, user)
    stmt = select(ShopGood).order_by(ShopGood.name)
    if active_only:
        stmt = stmt.where(ShopGood.is_active.is_(True))
    rows = db.scalars(stmt).all()
    return {"can_manage": can_issue(db, user), "items": [_good_dict(row) for row in rows]}


def list_projects(db: Session, user: dict[str, Any], *, active_only: bool = True) -> dict[str, Any]:
    _require_view(db, user)
    ensure_projects(db)
    stmt = select(ShopProject).order_by(ShopProject.sort_order, ShopProject.name)
    if active_only:
        stmt = stmt.where(ShopProject.is_active.is_(True))
    rows = db.scalars(stmt).all()
    return {"can_manage": can_issue(db, user), "items": [_project_dict(row) for row in rows]}


def create_good(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_issue(db, user)
    title = " ".join(str(body.get("name") or "").split())[:512]
    key = name_key(title, 512)
    if not key:
        raise HTTPException(status_code=400, detail="Укажите название")
    unit = " ".join(str(body.get("unit") or "").split())[:64]
    found = db.scalar(select(ShopGood).where(ShopGood.name_key == key))
    if found:
        found.is_active = True
        if unit:
            found.unit = unit
        if not found.name:
            found.name = title
        db.commit()
        return _good_dict(found)
    row = ShopGood(name=title, name_key=key, unit=unit, is_active=True, created_by_id=_actor_id(user))
    try:
        db.add(row)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Такая вещь уже есть") from None
    db.refresh(row)
    return _good_dict(row)


def update_good(db: Session, user: dict[str, Any], good_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_issue(db, user)
    row = db.get(ShopGood, good_id)
    if not row:
        raise HTTPException(status_code=404, detail="Вещь не найдена")
    if "name" in body:
        title = " ".join(str(body.get("name") or "").split())[:512]
        key = name_key(title, 512)
        if not key:
            raise HTTPException(status_code=400, detail="Укажите название")
        clash = db.scalar(select(ShopGood.id).where(ShopGood.name_key == key, ShopGood.id != row.id))
        if clash:
            raise HTTPException(status_code=400, detail="Такая вещь уже есть")
        row.name = title
        row.name_key = key
    if "unit" in body:
        row.unit = " ".join(str(body.get("unit") or "").split())[:64]
    if "is_active" in body:
        row.is_active = bool(body.get("is_active"))
    db.commit()
    return _good_dict(row)


def hide_good(db: Session, user: dict[str, Any], good_id: uuid.UUID) -> dict[str, Any]:
    return update_good(db, user, good_id, {"is_active": False})


def create_project(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_issue(db, user)
    title = " ".join(str(body.get("name") or "").split())[:256]
    key = name_key(title)
    if not key:
        raise HTTPException(status_code=400, detail="Укажите проект")
    found = db.scalar(select(ShopProject).where(ShopProject.name_key == key))
    if found:
        found.is_active = True
        found.name = title
        db.commit()
        return _project_dict(found)
    max_sort = db.scalar(select(ShopProject.sort_order).order_by(ShopProject.sort_order.desc()).limit(1)) or 0
    row = ShopProject(name=title, name_key=key, is_active=True, sort_order=int(max_sort) + 1)
    db.add(row)
    db.commit()
    db.refresh(row)
    return _project_dict(row)


def update_project(db: Session, user: dict[str, Any], project_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_issue(db, user)
    row = db.get(ShopProject, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Проект не найден")
    if "name" in body:
        title = " ".join(str(body.get("name") or "").split())[:256]
        key = name_key(title)
        if not key:
            raise HTTPException(status_code=400, detail="Укажите проект")
        clash = db.scalar(select(ShopProject.id).where(ShopProject.name_key == key, ShopProject.id != row.id))
        if clash:
            raise HTTPException(status_code=400, detail="Такой проект уже есть")
        row.name = title
        row.name_key = key
    if "is_active" in body:
        row.is_active = bool(body.get("is_active"))
    db.commit()
    return _project_dict(row)


def hide_project(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    return update_project(db, user, project_id, {"is_active": False})


def list_workers(db: Session, user: dict[str, Any]) -> list[dict[str, str]]:
    _require_issue(db, user)
    from backend.services import face_gateway as fg

    try:
        data = fg._request("GET", "/api/face/persons")
    except HTTPException as exc:
        raise HTTPException(status_code=503, detail="Список Face ID сейчас недоступен") from exc
    persons = data if isinstance(data, list) else []
    if isinstance(data, dict):
        for key in ("persons", "items", "data", "results"):
            if isinstance(data.get(key), list):
                persons = data[key]
                break
    rows: list[dict[str, str]] = []
    for person in persons:
        if not isinstance(person, dict):
            continue
        if person.get("active") is False:
            continue
        name = " ".join(str(person.get("display_name") or "").split())
        if not name:
            continue
        rows.append({
            "id": str(person.get("id") or person.get("person_id") or ""),
            "name": name,
        })
    rows.sort(key=lambda item: item["name"].casefold())
    return rows


def _match_worker(workers: list[dict[str, str]], worker_id: str, worker_name: str) -> tuple[str, str]:
    wanted_id = worker_id.strip()
    wanted_name = " ".join(worker_name.split())
    for person in workers:
        if wanted_id and person["id"] == wanted_id:
            return person["id"], person["name"]
    if wanted_name:
        for person in workers:
            if person["name"].casefold() == wanted_name.casefold():
                return person["id"], person["name"]
    raise HTTPException(status_code=400, detail="Выберите работника из списка Face ID")


def summarize(rows: list[ShopIssue]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Decimal]] = {}
    units: dict[tuple[str, str], str] = {}
    order: list[str] = []
    for row in rows:
        project = row.project_name or "—"
        if project not in grouped:
            grouped[project] = {}
            order.append(project)
        item = row.item_name or "—"
        grouped[project][item] = grouped[project].get(item, Decimal("0")) + (row.qty or Decimal("0"))
        units[(project, item)] = row.unit or units.get((project, item), "")
    result = []
    for project in order:
        items = [
            {"name": name, "qty": qty_str(qty), "unit": units.get((project, name), "")}
            for name, qty in grouped[project].items()
        ]
        result.append({"project": project, "items": items})
    return result


def list_issues(
    db: Session,
    user: dict[str, Any],
    *,
    project_id: str = "",
    worker: str = "",
    item: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    _require_view(db, user)
    ensure_projects(db)
    rows = db.scalars(
        select(ShopIssue)
        .where(ShopIssue.deleted_at.is_(None))
        .options(joinedload(ShopIssue.issuer))
        .order_by(ShopIssue.created_at.desc())
    ).unique().all()
    start = _parse_date(date_from)
    end = _parse_date(date_to)
    needle_worker = worker.strip().casefold()
    needle_item = item.strip().casefold()
    filtered = []
    for row in rows:
        if project_id and str(row.project_id or "") != project_id and row.project_name != project_id:
            continue
        if needle_worker and needle_worker not in (row.worker_name or "").casefold():
            continue
        if needle_item and needle_item not in (row.item_name or "").casefold():
            continue
        local_day = to_app_tz(row.created_at).date() if row.created_at else None
        if start and local_day and local_day < start:
            continue
        if end and local_day and local_day > end:
            continue
        filtered.append(row)
    return {
        "can_issue": can_issue(db, user),
        "can_manage": can_issue(db, user),
        "items": [_issue_dict(row) for row in filtered],
        "summary": summarize(filtered),
    }


def _parse_date(value: str) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def create_issue(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_issue(db, user)
    uid = _actor_id(user)
    if not uid:
        raise HTTPException(status_code=403, detail="Нет доступа")
    good = db.get(ShopGood, _as_uuid(body.get("good_id")))
    if not good or not good.is_active:
        raise HTTPException(status_code=400, detail="Выберите вещь из списка цеха")
    project = db.get(ShopProject, _as_uuid(body.get("project_id")))
    if not project or not project.is_active:
        raise HTTPException(status_code=400, detail="Выберите проект")
    qty = parse_qty(body.get("qty"))
    from backend.services import face_gateway as fg

    found = fg.identify_live(
        image_base64=str(body.get("image_base64") or ""),
        camera_id="crm-shop",
    )
    if not found.get("match"):
        raise HTTPException(status_code=403, detail=fg.human_reason(found.get("reason")))
    worker_name = fg.recognized_short_name(found)[:256]
    if not worker_name:
        raise HTTPException(status_code=403, detail="Лицо узнано, но имя в Face ID пустое")
    worker_face_id = str(
        found.get("person_id") or found.get("external_id") or found.get("check_id") or ""
    )[:64]
    row = ShopIssue(
        good_id=good.id,
        item_name=good.name,
        qty=qty,
        unit=good.unit or "шт",
        project_id=project.id,
        project_name=project.name,
        worker_face_id=worker_face_id,
        worker_name=worker_name,
        issuer_id=uid,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    row.issuer = db.get(User, uid)
    return _issue_dict(row)


def delete_issue(db: Session, user: dict[str, Any], issue_id: uuid.UUID) -> dict[str, Any]:
    _require_issue(db, user)
    row = db.get(ShopIssue, issue_id)
    if not row or row.deleted_at:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    row.deleted_at = _now()
    row.deleted_by_id = _actor_id(user)
    db.commit()
    return {"ok": True}


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value or ""))
    except (TypeError, ValueError):
        return None
