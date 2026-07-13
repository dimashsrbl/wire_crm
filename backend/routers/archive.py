from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.models.orm import Request as RequestModel
from backend.services import archive_service as arch
from backend.services import request_service as rs

router = APIRouter(prefix="/api/archive", tags=["archive"])


def _get_request(db: Session, ref: str) -> RequestModel:
    req = db.scalar(select(RequestModel).where(RequestModel.number == ref))
    if not req:
        try:
            req = db.get(RequestModel, uuid.UUID(ref))
        except ValueError:
            req = None
    if not req:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return req


@router.get("/requests")
def archive_requests(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
):
    user = require_user(request)
    return arch.list_archive_requests(
        db, user, q=q, status=status, department_id=department_id, limit=limit, offset=offset
    )


@router.get("/feed")
def activity_feed(request: Request, db: Session = Depends(get_db), limit: int = 80):
    user = require_user(request)
    return arch.get_activity_feed(db, user, limit=limit)


@router.get("/requests/{ref}/timeline")
def request_timeline(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    timeline = arch.get_request_timeline(db, user, req)
    detail = rs.request_to_dict(db, req, user=user)
    return {"request": detail, "timeline": timeline}
