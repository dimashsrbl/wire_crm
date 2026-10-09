from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services.notification_service import (
    list_notifications,
    mark_all_read,
    mark_read,
    notifications_summary,
)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("/summary")
def get_summary(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    if user.get("role") == "admin":
        from backend.services import pr_change_request_service as crs

        crs.ensure_pending_change_notifications(db)
    return notifications_summary(db, uuid.UUID(user["id"]))


@router.get("")
def get_notifications(
    request: Request,
    db: Session = Depends(get_db),
    unread_only: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    user = require_user(request)
    if user.get("role") == "admin":
        from backend.services import pr_change_request_service as crs

        crs.ensure_pending_change_notifications(db)
    return list_notifications(
        db, uuid.UUID(user["id"]), unread_only=unread_only, limit=limit, offset=offset
    )


@router.post("/read-all")
def read_all(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    count = mark_all_read(db, uuid.UUID(user["id"]))
    db.commit()
    return {"marked": count}


@router.post("/{notification_id}/read")
def read_one(notification_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    ok = mark_read(db, notification_id, uuid.UUID(user["id"]))
    if not ok:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Уведомление не найдено")
    db.commit()
    return {"ok": True}
