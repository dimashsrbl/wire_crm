"""Заявки в техподдержку."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import TsPhoto, TsRequest, User
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

TS_PHOTO_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
TS_PHOTO_MAX = 20
TS_PHOTO_MAX_BYTES = 15 * 1024 * 1024
TS_DIR = ROOT_DIR / "data" / "ts"

STATUS_LABELS = {
    "open": "Новая",
    "accepted": "Принята",
    "in_progress": "В работе",
    "closed": "Завершена",
}

CATEGORY_LABELS = {
    "cartridge": "Картридж / расходники",
    "network": "Сеть / НХ",
    "equipment": "Оборудование",
    "software": "Программы",
    "other": "Прочее",
}

VALID_CATEGORIES = set(CATEGORY_LABELS)
VALID_STATUSES = set(STATUS_LABELS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    s = str(value or "").strip()
    if max_len is not None:
        s = s[:max_len]
    return s


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _parse_due(value: Any) -> datetime:
    raw = _clean(value)
    if not raw:
        raise HTTPException(status_code=400, detail="Укажите ориентировочный срок выполнения")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=400, detail="Некорректная дата срока")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "job_title": user.job_title or "",
    }


def _admin_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))).all())


def is_admin(user: dict[str, Any]) -> bool:
    return user.get("role") == "admin"


def can_view_all_ts(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"}


def can_manage_ts(user: dict[str, Any]) -> bool:
    return is_admin(user)


def can_add_photos(user: dict[str, Any], row: TsRequest) -> bool:
    if row.status == "closed":
        return False
    if is_admin(user):
        return True
    return str(row.creator_id) == user["id"]


def can_chat_ts(user: dict[str, Any], row: TsRequest) -> bool:
    if row.status == "closed":
        return False
    if is_admin(user):
        return True
    return str(row.creator_id) == user["id"]


def can_access_ts(_db: Session, user: dict[str, Any]) -> bool:
    return bool(user.get("id"))


def _can_view_row(user: dict[str, Any], row: TsRequest) -> bool:
    if can_view_all_ts(user):
        return True
    return str(row.creator_id) == user["id"]


def _next_number(db: Session) -> str:
    year = _now().year
    prefix = f"TS-{year}-"
    last = db.scalar(
        select(TsRequest.number)
        .where(TsRequest.number.like(f"{prefix}%"))
        .order_by(TsRequest.number.desc())
        .limit(1)
    )
    n = 1
    if last:
        try:
            n = int(last.rsplit("-", 1)[-1]) + 1
        except ValueError:
            n = 1
    return f"{prefix}{n:04d}"


def _ts_dict(user: dict[str, Any], row: TsRequest) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number,
        "title": row.title or "",
        "description": row.description or "",
        "category": row.category or "other",
        "category_label": CATEGORY_LABELS.get(row.category or "other", row.category or "other"),
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "admin": _user_brief(row.admin),
        "resolution_comment": row.resolution_comment or "",
        "submitted_at": _fmt_dt(row.submitted_at),
        "accepted_at": _fmt_dt(row.accepted_at),
        "started_at": _fmt_dt(row.started_at),
        "due_at": _fmt_dt(row.due_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_manage": can_manage_ts(user),
        "can_accept": can_manage_ts(user) and row.status == "open",
        "can_start": can_manage_ts(user) and row.status == "accepted",
        "can_close": can_manage_ts(user) and row.status == "in_progress",
        "can_chat": can_chat_ts(user, row),
        "can_add_photos": can_add_photos(user, row),
        "photos": [_photo_dict(row, photo) for photo in sorted(row.photos or [], key=lambda p: (p.sort_order, str(p.id)))],
        "is_mine": str(row.creator_id) == user["id"],
    }


def _photo_dict(row: TsRequest, photo: TsPhoto) -> dict[str, Any]:
    return {
        "id": str(photo.id),
        "name": photo.original_name or "photo",
        "url": f"/api/ts/{row.id}/photos/{photo.id}",
    }


def _load_options():
    return (
        joinedload(TsRequest.creator),
        joinedload(TsRequest.admin),
        selectinload(TsRequest.photos),
    )


def _get_row(db: Session, ts_id: uuid.UUID) -> TsRequest:
    row = db.scalar(
        select(TsRequest).where(TsRequest.id == ts_id).options(*_load_options())
    )
    if not row:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return row


def meta(_db: Session, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "statuses": [{"code": k, "label": v} for k, v in STATUS_LABELS.items()],
        "categories": [{"code": k, "label": v} for k, v in CATEGORY_LABELS.items()],
        "can_manage": can_manage_ts(user),
        "can_view_all": can_view_all_ts(user),
    }


def list_ts(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    q = select(TsRequest).options(*_load_options())
    if not can_view_all_ts(user):
        q = q.where(TsRequest.creator_id == uuid.UUID(user["id"]))
    rows = db.scalars(q.order_by(TsRequest.updated_at.desc())).all()
    return [_ts_dict(user, row) for row in rows]


def get_ts(db: Session, user: dict[str, Any], ts_id: uuid.UUID) -> dict[str, Any]:
    row = _get_row(db, ts_id)
    if not _can_view_row(user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _ts_dict(user, row)


def _notify_admins_new(db: Session, user: dict[str, Any], row: TsRequest) -> None:
    who = user.get("display_name") or user.get("short_name") or "Пользователь"
    admins = _admin_users(db)
    recipients = [a for a in admins if str(a.id) != user["id"]]
    if not recipients:
        recipients = admins
    for admin in recipients:
        notify(
            db,
            user_id=admin.id,
            ntype="ts_request",
            title=f"Техподдержка: {row.number}",
            body=f"{who}: {row.title or 'новая заявка'}",
            entity_type="ts",
            entity_id=str(row.id),
        )


def create_ts(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    title = _clean(body.get("title"), 512)
    description = _clean(body.get("description"))
    category = _clean(body.get("category"), 64) or "other"
    if not title:
        raise HTTPException(status_code=400, detail="Укажите тему заявки")
    if not description:
        raise HTTPException(status_code=400, detail="Опишите проблему или запрос")
    if category not in VALID_CATEGORIES:
        category = "other"
    now = _now()
    row = TsRequest(
        id=uuid.uuid4(),
        number=_next_number(db),
        title=title,
        description=description,
        category=category,
        status="open",
        creator_id=uuid.UUID(user["id"]),
        submitted_at=now,
    )
    db.add(row)
    db.flush()
    db.refresh(row, attribute_names=["creator"])
    _notify_admins_new(db, user, row)
    db.commit()
    return get_ts(db, user, row.id)


def accept_ts(db: Session, user: dict[str, Any], ts_id: uuid.UUID) -> dict[str, Any]:
    if not can_manage_ts(user):
        raise HTTPException(status_code=403, detail="Только администратор может принять заявку")
    row = _get_row(db, ts_id)
    if row.status != "open":
        raise HTTPException(status_code=400, detail="Принять можно только новую заявку")
    now = _now()
    row.status = "accepted"
    row.admin_id = uuid.UUID(user["id"])
    row.accepted_at = now
    row.updated_at = now
    notify(
        db,
        user_id=row.creator_id,
        ntype="ts_request",
        title=f"Заявка {row.number} принята",
        body=f"Администратор увидел вашу заявку: {row.title}",
        entity_type="ts",
        entity_id=str(row.id),
    )
    db.commit()
    return get_ts(db, user, ts_id)


def start_ts(db: Session, user: dict[str, Any], ts_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    if not can_manage_ts(user):
        raise HTTPException(status_code=403, detail="Только администратор может взять заявку в работу")
    row = _get_row(db, ts_id)
    if row.status != "accepted":
        raise HTTPException(status_code=400, detail="В работу можно перевести только принятую заявку")
    due_at = _parse_due(body.get("due_at"))
    now = _now()
    row.status = "in_progress"
    row.admin_id = uuid.UUID(user["id"])
    row.started_at = now
    row.due_at = due_at
    row.updated_at = now
    due_label = due_at.astimezone(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    notify(
        db,
        user_id=row.creator_id,
        ntype="ts_request",
        title=f"Заявка {row.number} в работе",
        body=f"Ориентировочный срок: {due_label}. {row.title}",
        entity_type="ts",
        entity_id=str(row.id),
    )
    db.commit()
    return get_ts(db, user, ts_id)


def close_ts(db: Session, user: dict[str, Any], ts_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    if not can_manage_ts(user):
        raise HTTPException(status_code=403, detail="Только администратор может завершить заявку")
    row = _get_row(db, ts_id)
    if row.status != "in_progress":
        raise HTTPException(status_code=400, detail="Завершить можно только заявку в работе")
    comment = _clean(body.get("resolution_comment") or body.get("comment"))
    now = _now()
    row.status = "closed"
    row.resolution_comment = comment or None
    row.closed_at = now
    row.updated_at = now
    notify(
        db,
        user_id=row.creator_id,
        ntype="ts_request",
        title=f"Заявка {row.number} завершена",
        body=comment or f"Ваша заявка «{row.title}» выполнена.",
        entity_type="ts",
        entity_id=str(row.id),
    )
    db.commit()
    return get_ts(db, user, ts_id)


def add_photos(
    db: Session,
    user: dict[str, Any],
    ts_id: uuid.UUID,
    files: list[UploadFile],
) -> dict[str, Any]:
    row = _get_row(db, ts_id)
    if not _can_view_row(user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not can_add_photos(user, row):
        raise HTTPException(status_code=403, detail="К закрытой заявке фото добавить нельзя")
    incoming = [file for file in files or [] if file is not None and getattr(file, "filename", None)]
    if not incoming:
        raise HTTPException(status_code=400, detail="Выберите фото")
    if len(row.photos or []) + len(incoming) > TS_PHOTO_MAX:
        raise HTTPException(status_code=400, detail=f"Не больше {TS_PHOTO_MAX} фото на заявку")
    dest = TS_DIR / str(row.id)
    next_sort = max((photo.sort_order for photo in (row.photos or [])), default=-1) + 1
    for file in incoming:
        path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=TS_PHOTO_MAX_BYTES)
        if path.suffix.lower() not in TS_PHOTO_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail="Фото: JPEG, PNG, WebP, GIF или BMP")
        db.add(
            TsPhoto(
                ts_id=row.id,
                sort_order=next_sort,
                path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
                original_name=(original_name or path.name)[:256],
            )
        )
        next_sort += 1
    row.updated_at = _now()
    db.commit()
    return get_ts(db, user, ts_id)


def photo_path(db: Session, user: dict[str, Any], ts_id: uuid.UUID, photo_id: uuid.UUID) -> tuple[Path, str]:
    row = _get_row(db, ts_id)
    if not _can_view_row(user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    photo = next((item for item in (row.photos or []) if item.id == photo_id), None)
    if not photo:
        raise HTTPException(status_code=404, detail="Фото не найдено")
    path = ROOT_DIR / photo.path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, photo.original_name or path.name


def delete_photo(db: Session, user: dict[str, Any], ts_id: uuid.UUID, photo_id: uuid.UUID) -> dict[str, Any]:
    row = _get_row(db, ts_id)
    if not _can_view_row(user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not can_add_photos(user, row):
        raise HTTPException(status_code=403, detail="Фото закрытой заявки удалить нельзя")
    photo = next((item for item in (row.photos or []) if item.id == photo_id), None)
    if not photo:
        raise HTTPException(status_code=404, detail="Фото не найдено")
    remove_file(ROOT_DIR / photo.path)
    db.delete(photo)
    row.updated_at = _now()
    db.commit()
    return get_ts(db, user, ts_id)
