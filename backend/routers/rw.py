from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import rw_register_service as rreg
from backend.services import rw_service as rs

router = APIRouter(prefix="/api/rw", tags=["rw"])


@router.get("/meta")
def rw_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.meta(db, user)


@router.get("/register")
def rw_register(request: Request, db: Session = Depends(get_db), q: str = "", status: str = ""):
    user = require_user(request)
    return rreg.list_register(db, user, q=q or None, status=status or None)


@router.get("/register.xlsx")
def rw_register_xlsx(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = rreg.export_register_xlsx(db, user)
    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Register-Rework-{stamp}.xlsx"'},
    )


@router.patch("/register/{entry_id}")
def rw_register_patch(entry_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rreg.update_register_row(db, user, entry_id, body or {})


@router.get("")
def list_rws(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.list_rws(db, user)


@router.post("")
def create_rw(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.create_rw(db, user, body or {})


@router.get("/{rw_id}")
def get_rw(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.get_rw(db, user, rw_id)


@router.patch("/{rw_id}")
def update_rw(rw_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.update_rw(db, user, rw_id, body or {})


@router.post("/{rw_id}/lines")
def add_line(rw_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.add_line(db, user, rw_id, body or {})


@router.patch("/{rw_id}/lines/{line_id}")
def update_line(
    rw_id: uuid.UUID,
    line_id: uuid.UUID,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return rs.update_line(db, user, rw_id, line_id, body or {})


@router.delete("/{rw_id}/lines/{line_id}")
def delete_line(rw_id: uuid.UUID, line_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.delete_line(db, user, rw_id, line_id)


@router.post("/{rw_id}/attachments")
async def add_attachment(
    rw_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return rs.add_attachment(db, user, rw_id, file, caption=caption)


@router.delete("/{rw_id}/attachments/{att_id}")
def delete_attachment(
    rw_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return rs.delete_attachment(db, user, rw_id, att_id)


@router.get("/{rw_id}/attachments/{att_id}")
def get_attachment(
    rw_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    path, filename = rs.get_attachment_path(db, user, rw_id, att_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.post("/{rw_id}/submit")
def submit_rw(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.submit_rw(db, user, rw_id)


@router.post("/{rw_id}/decide")
def decide_rw(rw_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return rs.decide_rw(
        db,
        user,
        rw_id,
        decision=str(body.get("decision") or ""),
        comment=str(body.get("comment") or ""),
        qc_engineer_id=body.get("qc_engineer_id"),
    )


@router.patch("/{rw_id}/master-lines")
def update_master_lines(rw_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.update_master_lines(db, user, rw_id, body or {})


@router.post("/{rw_id}/master/submit")
def submit_master(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.submit_master(db, user, rw_id)


@router.patch("/{rw_id}/qc-lines")
def update_qc_lines(rw_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.update_qc_lines(db, user, rw_id, body or {})


@router.post("/{rw_id}/qc/submit")
def submit_qc(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return rs.submit_qc(db, user, rw_id)


@router.post("/{rw_id}/td-scan")
async def upload_td_scan(
    rw_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return rs.upload_td_scan(db, user, rw_id, file)


@router.get("/{rw_id}/td-scan")
def get_td_scan(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = rs.get_td_scan_path(db, user, rw_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.get("/{rw_id}/export.docx")
def export_docx(rw_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = rs.export_docx(db, user, rw_id)
    doc = rs.get_rw(db, user, rw_id)
    name = f"{doc['number']}.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )
