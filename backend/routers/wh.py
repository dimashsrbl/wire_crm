from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import wh_service as ws

router = APIRouter(prefix="/api/wh", tags=["wh"])


@router.get("/meta")
def wh_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.meta(db, user)


@router.get("")
def list_whs(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.list_whs(db, user)


@router.post("")
def create_wh(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.create_from_rework(db, user, body or {})


@router.get("/{wh_id}")
def get_wh(wh_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.get_wh(db, user, wh_id)


@router.post("/{wh_id}/issue")
def issue_wh(wh_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.issue_wh(db, user, wh_id, body or {})
