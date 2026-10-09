from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import redline_service as rls

router = APIRouter(prefix="/api/redline", tags=["redline"])


@router.get("/meta")
def redline_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.meta(db, user)


@router.get("")
def list_redlines(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.list_redlines(db, user)


@router.post("")
def create_redline(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.create_redline(db, user, body or {})


@router.get("/{redline_id}")
def get_redline(redline_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.get_redline(db, user, redline_id)


@router.patch("/{redline_id}")
def update_redline(redline_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.update_redline(db, user, redline_id, body or {})


@router.delete("/{redline_id}")
def delete_redline(redline_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    rls.delete_redline(db, user, redline_id)
    return {"ok": True}


@router.post("/{redline_id}/pdf")
async def upload_pdf(
    redline_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return rls.upload_pdf(db, user, redline_id, file)


@router.get("/{redline_id}/pdf")
def get_pdf(redline_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = rls.get_pdf_path(db, user, redline_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/pdf"
    return FileResponse(
        path,
        media_type=mime,
        filename=filename,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.post("/{redline_id}/submit")
def submit_redline(redline_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return rls.submit_redline(db, user, redline_id, body or {})


@router.post("/{redline_id}/decide")
def decide_redline(redline_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return rls.decide_redline(
        db,
        user,
        redline_id,
        decision=str(body.get("decision") or ""),
        comment=str(body.get("comment") or ""),
    )
