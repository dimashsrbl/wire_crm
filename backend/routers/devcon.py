from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import devcon_service as devcon

router = APIRouter(prefix="/api/devcon", tags=["devcon"])


@router.get("/meta")
def devcon_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.meta(db, user)


@router.get("")
def list_devcon(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.list_devcon(db, user)


@router.post("")
def create_devcon(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.create_devcon(db, user, body or {})


@router.get("/{doc_id}")
def get_devcon(doc_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.get_devcon(db, user, doc_id)


@router.patch("/{doc_id}")
def update_devcon(doc_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.update_devcon(db, user, doc_id, body or {})


@router.delete("/{doc_id}")
def delete_devcon(doc_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.delete_devcon(db, user, doc_id)


@router.post("/{doc_id}/submit")
def submit_devcon(doc_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.submit_devcon(db, user, doc_id)


@router.post("/{doc_id}/sign")
def sign_devcon(doc_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.sign_devcon(db, user, doc_id, body or {})


@router.post("/{doc_id}/return-draft")
def return_devcon_to_draft(doc_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return devcon.return_devcon_to_draft(db, user, doc_id, body or {})


@router.get("/{doc_id}/export.docx")
def export_devcon(doc_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = devcon.export_docx(db, user, doc_id)
    doc = devcon.get_devcon(db, user, doc_id)
    name = f"{doc['number']}.docx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )
