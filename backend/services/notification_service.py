from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import Notification
from backend.timeutil import app_tz

MAX_EVENTS = 30


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def _parse_events(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            out.append(
                {
                    "at": item.get("at"),
                    "type": str(item.get("type") or ""),
                    "title": str(item.get("title") or ""),
                    "body": str(item.get("body") or ""),
                }
            )
    return out


def _dump_events(events: list[dict[str, Any]]) -> str:
    return json.dumps(events[-MAX_EVENTS:], ensure_ascii=False)


def _event_payload(*, ntype: str, title: str, body: str, at: datetime | None = None) -> dict[str, Any]:
    when = at or _now()
    return {
        "at": when.isoformat(),
        "type": ntype,
        "title": title,
        "body": body or "",
    }


def notify(
    db: Session,
    *,
    user_id: uuid.UUID,
    ntype: str,
    title: str,
    body: str = "",
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> Notification:
    et = (entity_type or "").strip() or None
    eid = (str(entity_id).strip() if entity_id is not None else "") or None
    now = _now()
    event = _event_payload(ntype=ntype, title=title, body=body, at=now)

    existing: Notification | None = None
    if et and eid:
        existing = db.scalars(
            select(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.entity_type == et,
                Notification.entity_id == eid,
                Notification.is_read.is_(False),
            )
            .order_by(Notification.updated_at.desc(), Notification.created_at.desc())
            .limit(1)
        ).first()

    if existing:
        events = _parse_events(existing.events)
        events.append(event)
        events = events[-MAX_EVENTS:]
        existing.type = ntype
        existing.title = title
        existing.body = body or ""
        existing.events = _dump_events(events)
        existing.event_count = len(events)
        existing.is_read = False
        existing.updated_at = now
        db.flush()
        n = existing
    else:
        n = Notification(
            user_id=user_id,
            type=ntype,
            title=title,
            body=body or "",
            entity_type=et,
            entity_id=eid,
            events=_dump_events([event]),
            event_count=1,
            created_at=now,
            updated_at=now,
        )
        db.add(n)
        db.flush()

    _queue_email_copy(
        db,
        user_id=user_id,
        ntype=ntype,
        title=title,
        body=body,
        entity_type=et,
        entity_id=eid,
    )
    return n


def _queue_email_copy(
    db: Session,
    *,
    user_id: uuid.UUID,
    ntype: str,
    title: str,
    body: str,
    entity_type: str | None,
    entity_id: str | None,
) -> None:
    try:
        from backend.models.orm import User
        from backend.services.mail_service import queue_notification_email

        user = db.get(User, user_id)
        if not user or not user.is_active:
            return
        if getattr(user, "email_notifications", True) is False:
            return
        email = (getattr(user, "email", None) or "").strip()
        if not email:
            return
        queue_notification_email(
            db,
            to_addr=email,
            title=title,
            body=body or "",
            ntype=ntype,
            entity_type=entity_type,
            entity_id=entity_id,
        )
    except Exception:
        # Почта не должна ломать бизнес-операцию
        import logging

        logging.getLogger("wiretech.mail").exception("queue email failed for user=%s", user_id)


def notify_many(db: Session, user_ids: list[uuid.UUID], **kwargs: Any) -> None:
    for uid in set(user_ids):
        notify(db, user_id=uid, **kwargs)


def notification_to_dict(n: Notification) -> dict[str, Any]:
    events = _parse_events(getattr(n, "events", None))
    if not events:
        events = [
            {
                "at": n.created_at.isoformat() if n.created_at else None,
                "type": n.type,
                "title": n.title,
                "body": n.body or "",
            }
        ]
    # newest first for UI
    events_desc = list(reversed(events))
    updated = getattr(n, "updated_at", None) or n.created_at
    return {
        "id": str(n.id),
        "type": n.type,
        "title": n.title,
        "body": n.body,
        "entity_type": n.entity_type,
        "entity_id": n.entity_id,
        "is_read": n.is_read,
        "event_count": int(getattr(n, "event_count", None) or len(events) or 1),
        "events": events_desc,
        "created_at": n.created_at.isoformat() if n.created_at else None,
        "updated_at": updated.isoformat() if updated else None,
    }


def list_notifications(
    db: Session, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 100, offset: int = 0
) -> list[dict]:
    q = (
        select(Notification)
        .where(Notification.user_id == user_id)
        .order_by(Notification.updated_at.desc(), Notification.created_at.desc())
    )
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    rows = db.scalars(q.offset(offset).limit(min(limit, 200))).all()
    return [notification_to_dict(n) for n in rows]


def notifications_summary(db: Session, user_id: uuid.UUID) -> dict[str, int]:
    from sqlalchemy import func

    total = db.scalar(
        select(func.count()).select_from(Notification).where(Notification.user_id == user_id)
    ) or 0
    unread = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.is_read.is_(False))
    ) or 0
    return {"total": total, "unread": unread}


def mark_read(db: Session, notification_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    n = db.get(Notification, notification_id)
    if not n or n.user_id != user_id:
        return False
    n.is_read = True
    n.updated_at = _now()
    db.flush()
    return True


def mark_all_read(db: Session, user_id: uuid.UUID) -> int:
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))
    ).all()
    now = _now()
    for n in rows:
        n.is_read = True
        n.updated_at = now
    db.flush()
    return len(rows)
