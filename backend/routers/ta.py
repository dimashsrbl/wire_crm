from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import transfer_act_service as ta

router = APIRouter(prefix="/api/ta", tags=["transfer-act"])


@router.get("/meta")
def ta_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.meta(db, user)


@router.get("")
def list_ta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.list_acts(db, user)


@router.post("")
def create_ta(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.create_act(db, user, body or {})


@router.get("/{act_id}")
def get_ta(act_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.get_act(db, user, act_id)


@router.patch("/{act_id}")
def update_ta(act_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.update_act(db, user, act_id, body or {})


@router.delete("/{act_id}")
def delete_ta(act_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.delete_act(db, user, act_id)


@router.post("/{act_id}/submit")
def submit_ta(act_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.submit_act(db, user, act_id)


@router.post("/{act_id}/claim")
def claim_ta(act_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.claim(db, user, act_id, (body or {}).get("role") or "")


@router.post("/{act_id}/approve")
def approve_ta(act_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return ta.approve(db, user, act_id, body.get("role") or "", body.get("comment") or "")


@router.post("/{act_id}/revise")
def revise_ta(act_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ta.revise(db, user, act_id, (body or {}).get("comment") or "")


@router.get("/{act_id}/export.xlsx")
def export_xlsx(act_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, name = ta.file_path(db, user, act_id, "xlsx")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=name,
    )


@router.get("/{act_id}/export.docx")
def export_docx(act_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, name = ta.file_path(db, user, act_id, "docx")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=name,
    )
