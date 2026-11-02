from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import ecp_service as ecp

router = APIRouter(prefix="/api/ecp", tags=["ecp"])


@router.get("/meta")
def ecp_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.meta(db, user)


@router.get("")
def list_ecp(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.list_ecp(db, user)


@router.post("")
def create_ecp(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.create_ecp(db, user, body or {})


@router.get("/{ecp_id}")
def get_ecp(ecp_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.get_ecp(db, user, ecp_id)


@router.patch("/{ecp_id}")
def update_ecp(ecp_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.update_ecp(db, user, ecp_id, body or {})


@router.delete("/{ecp_id}")
def delete_ecp(ecp_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.delete_ecp(db, user, ecp_id)


@router.post("/{ecp_id}/submit")
def submit_ecp(ecp_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.submit_ecp(db, user, ecp_id)


@router.post("/{ecp_id}/sign")
def sign_ecp(ecp_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ecp.sign_ecp(db, user, ecp_id, body or {})


@router.get("/{ecp_id}/export.docx")
def export_ecp(ecp_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ecp.export_docx(db, user, ecp_id)
    doc = ecp.get_ecp(db, user, ecp_id)
    name = f"{doc['number']}.docx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )
