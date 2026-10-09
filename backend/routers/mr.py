from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import mr_service as ms

router = APIRouter(prefix="/api/mr", tags=["mr"])


@router.get("/meta")
def mr_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.meta(db, user)


@router.get("")
def list_mrs(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.list_mrs(db, user)


@router.post("")
def create_mr(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.create_mr(db, user, body or {})


@router.get("/{mr_id}")
def get_mr(mr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.get_mr(db, user, mr_id)


@router.patch("/{mr_id}")
def update_mr(mr_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.update_mr(db, user, mr_id, body or {})


@router.post("/{mr_id}/lines")
def add_line(mr_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.add_line(db, user, mr_id, body or {})


@router.patch("/{mr_id}/lines/{line_id}")
def update_line(
    mr_id: uuid.UUID,
    line_id: uuid.UUID,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ms.update_line(db, user, mr_id, line_id, body or {})


@router.delete("/{mr_id}/lines/{line_id}")
def delete_line(mr_id: uuid.UUID, line_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.delete_line(db, user, mr_id, line_id)


@router.post("/{mr_id}/submit")
def submit_mr(mr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.submit_mr(db, user, mr_id)


@router.post("/{mr_id}/finish-edit")
def finish_mr_edit(mr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.finish_mr_edit(db, user, mr_id)


@router.post("/{mr_id}/decide")
def decide_mr(mr_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ms.decide_mr(
        db,
        user,
        mr_id,
        decision=str((body or {}).get("decision") or ""),
        comment=str((body or {}).get("comment") or ""),
    )


@router.post("/{mr_id}/om-scan")
async def upload_om_scan(
    mr_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ms.upload_om_scan(db, user, mr_id, file)


@router.get("/{mr_id}/om-scan")
def get_om_scan(mr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ms.get_om_scan_path(db, user, mr_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.get("/{mr_id}/export.docx")
def export_docx(mr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ms.export_docx(db, user, mr_id)
    doc = ms.get_mr(db, user, mr_id)
    name = f"{doc['number']}.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )
