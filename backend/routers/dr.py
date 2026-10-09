from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import dr_service as ds

router = APIRouter(prefix="/api/dr", tags=["dr"])


@router.get("/meta")
def dr_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.meta(db, user)


@router.get("")
def list_drs(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.list_drs(db, user)


@router.post("")
def create_dr(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.create_dr(db, user, body or {})


@router.get("/{dr_id}")
def get_dr(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.get_dr(db, user, dr_id)


@router.patch("/{dr_id}")
def update_dr(dr_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.update_dr(db, user, dr_id, body or {})


@router.post("/{dr_id}/lines")
def add_line(dr_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.add_line(db, user, dr_id, body or {})


@router.patch("/{dr_id}/lines/{line_id}")
def update_line(
    dr_id: uuid.UUID,
    line_id: uuid.UUID,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ds.update_line(db, user, dr_id, line_id, body or {})


@router.delete("/{dr_id}/lines/{line_id}")
def delete_line(dr_id: uuid.UUID, line_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.delete_line(db, user, dr_id, line_id)


@router.post("/{dr_id}/attachments")
async def add_attachment(
    dr_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ds.add_attachment(db, user, dr_id, file, caption=caption)


@router.delete("/{dr_id}/attachments/{att_id}")
def delete_attachment(
    dr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return ds.delete_attachment(db, user, dr_id, att_id)


@router.get("/{dr_id}/attachments/{att_id}")
def get_attachment(
    dr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    path, filename = ds.get_attachment_path(db, user, dr_id, att_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.post("/{dr_id}/deliverables")
async def add_deliverable(
    dr_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ds.add_deliverable(db, user, dr_id, file, caption=caption)


@router.delete("/{dr_id}/deliverables/{att_id}")
def delete_deliverable(
    dr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return ds.delete_deliverable(db, user, dr_id, att_id)


@router.get("/{dr_id}/deliverables/{att_id}")
def get_deliverable(
    dr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    path, filename = ds.get_deliverable_path(db, user, dr_id, att_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/pdf"
    return FileResponse(path, media_type=mime, filename=filename)


@router.post("/{dr_id}/submit")
def submit_dr(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.submit_dr(db, user, dr_id)


@router.post("/{dr_id}/finish-edit")
def finish_dr_edit(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.finish_dr_edit(db, user, dr_id)


@router.post("/{dr_id}/decide")
def decide_dr(dr_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return ds.decide_dr(
        db,
        user,
        dr_id,
        decision=str(body.get("decision") or ""),
        comment=str(body.get("comment") or ""),
        responsible_id=body.get("responsible_id"),
    )


@router.post("/{dr_id}/submit-app-b")
def submit_app_b(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.submit_app_b(db, user, dr_id)


@router.post("/{dr_id}/close")
def initiator_close(dr_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.initiator_close(db, user, dr_id, comment=str((body or {}).get("comment") or ""))


@router.post("/{dr_id}/confirm")
def initiator_confirm(dr_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.initiator_confirm(db, user, dr_id, comment=str((body or {}).get("comment") or ""))


@router.post("/{dr_id}/return-app-b")
def return_app_b(dr_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.initiator_return_app_b(db, user, dr_id, comment=str((body or {}).get("comment") or ""))


@router.post("/{dr_id}/td-scan")
async def upload_td_scan(
    dr_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ds.upload_td_scan(db, user, dr_id, file)


@router.get("/{dr_id}/td-scan")
def get_td_scan(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ds.get_td_scan_path(db, user, dr_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.get("/{dr_id}/export.docx")
def export_docx(dr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ds.export_docx(db, user, dr_id)
    doc = ds.get_dr(db, user, dr_id)
    name = f"{doc['number']}.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )
