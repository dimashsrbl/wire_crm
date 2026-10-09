from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import Notification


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
    n = Notification(
        user_id=user_id,
        type=ntype,
        title=title,
        body=body,
        entity_type=entity_type,
        entity_id=entity_id,
    )
    db.add(n)
    db.flush()
    _queue_email_copy(
        db,
        user_id=user_id,
        ntype=ntype,
        title=title,
        body=body,
        entity_type=entity_type,
        entity_id=entity_id,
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
    return {
        "id": str(n.id),
        "type": n.type,
        "title": n.title,
        "body": n.body,
        "entity_type": n.entity_type,
        "entity_id": n.entity_id,
        "is_read": n.is_read,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


def list_notifications(
    db: Session, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 100, offset: int = 0
) -> list[dict]:
    q = select(Notification).where(Notification.user_id == user_id).order_by(Notification.created_at.desc())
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
    db.flush()
    return True


def mark_all_read(db: Session, user_id: uuid.UUID) -> int:
    rows = db.scalars(select(Notification).where(Notification.user_id == user_id, Notification.is_read.is_(False))).all()
    for n in rows:
        n.is_read = True
    db.flush()
    return len(rows)
