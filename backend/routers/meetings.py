from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import MeetingIn
from backend.services import meeting_service as ms

router = APIRouter(prefix="/api/meetings", tags=["meetings"])


@router.get("")
def list_meetings(
    request: Request,
    scope: str = Query(default="upcoming"),
    all: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ms.list_meetings(db, user, scope=scope, show_all=all)


@router.post("")
def create_meeting(body: MeetingIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.create_meeting(db, user, body.model_dump())


@router.get("/{meeting_id}")
def get_meeting(meeting_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.get_meeting(db, user, meeting_id)


@router.patch("/{meeting_id}")
def update_meeting(meeting_id: uuid.UUID, body: MeetingIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.update_meeting(db, user, meeting_id, body.model_dump())


@router.post("/{meeting_id}/cancel")
def cancel_meeting(meeting_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.cancel_meeting(db, user, meeting_id)
