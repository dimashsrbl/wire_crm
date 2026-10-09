from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import dwg_service as ds

router = APIRouter(prefix="/api/dwg", tags=["dwg"])


@router.get("/meta")
def dwg_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.meta(db, user)


@router.get("")
def list_dwgs(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.list_dwgs(db, user)


@router.post("")
def create_dwg(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.create_dwg(db, user, body or {})


@router.get("/{drawing_id}")
def get_dwg(drawing_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.get_dwg(db, user, drawing_id)


@router.patch("/{drawing_id}")
def update_dwg(drawing_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.update_dwg(db, user, drawing_id, body or {})


@router.post("/{drawing_id}/pdf")
async def upload_pdf(
    drawing_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ds.upload_pdf(db, user, drawing_id, file)


@router.get("/{drawing_id}/pdf/{pdf_id}")
def get_pdf_file(drawing_id: uuid.UUID, pdf_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ds.get_pdf_path(db, user, drawing_id, pdf_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/pdf"
    return FileResponse(
        path,
        media_type=mime,
        filename=filename,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.delete("/{drawing_id}/pdf/{pdf_id}")
def delete_pdf(drawing_id: uuid.UUID, pdf_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.delete_pdf(db, user, drawing_id, pdf_id)


@router.get("/{drawing_id}/pdf")
def get_pdf(drawing_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ds.get_pdf_path(db, user, drawing_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/pdf"
    # inline so browser can preview PDF
    return FileResponse(
        path,
        media_type=mime,
        filename=filename,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.post("/{drawing_id}/submit")
def submit_dwg(drawing_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.submit_dwg(db, user, drawing_id, body or {})


@router.post("/{drawing_id}/recall")
def recall_dwg(drawing_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.recall_from_tech(db, user, drawing_id)


@router.post("/{drawing_id}/decide")
def decide_dwg(drawing_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return ds.decide_dwg(
        db,
        user,
        drawing_id,
        decision=str(body.get("decision") or ""),
        comment=str(body.get("comment") or ""),
        face_token=body.get("face_token"),
        body=body,
    )
