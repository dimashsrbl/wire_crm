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


@router.get("/journal")
def wh_journal(
    request: Request,
    q: str = "",
    deleted: bool = False,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ws.list_issue_log(db, user, q, deleted=deleted)


@router.post("/journal")
def wh_journal_record(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.record_issue(db, user, body or {})


@router.patch("/journal/{issue_id}")
def wh_journal_update(issue_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.update_issue(db, user, issue_id, body or {})


@router.post("/journal/{issue_id}/return")
def wh_journal_return(issue_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ws.return_issue(db, user, issue_id)


@router.post("/journal/{issue_id}/delete")
def wh_journal_delete(
    issue_id: uuid.UUID,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ws.delete_issue(db, user, issue_id, body or {})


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
