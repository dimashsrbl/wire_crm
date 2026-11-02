from __future__ import annotations

import json
import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import ncr_register_service as ncr_reg
from backend.services import ncr_service as ns

router = APIRouter(prefix="/api/ncr", tags=["ncr"])


@router.get("/meta")
def ncr_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.meta(db, user)


@router.get("/register")
def ncr_register_list(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = None,
    status: str | None = None,
    year_yy: str | None = None,
):
    user = require_user(request)
    return ncr_reg.list_register(db, user, q=q, status=status, year_yy=year_yy)


@router.patch("/register/{entry_id}")
def ncr_register_update(
    entry_id: uuid.UUID,
    request: Request,
    body: dict,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ncr_reg.update_register_row(db, user, entry_id, body or {})


@router.get("/register.xlsx")
def ncr_register_xlsx(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ncr_reg.export_register_xlsx(db, user)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Register-NCR.xlsx"'},
    )


@router.get("")
def list_ncrs(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.list_ncrs(db, user)


@router.post("")
async def create_ncr(
    request: Request,
    db: Session = Depends(get_db),
    payload: str = Form(...),
    illustrations: list[UploadFile] = File(default=[]),
    illustration: UploadFile | None = File(default=None),
):
    user = require_user(request)
    try:
        body = json.loads(payload or "{}")
    except json.JSONDecodeError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="Некорректный JSON payload") from exc
    files: list[UploadFile] = []
    for f in illustrations or []:
        if f is not None and getattr(f, "filename", None):
            files.append(f)
    if illustration is not None and getattr(illustration, "filename", None):
        files.append(illustration)
    return ns.create_ncr(db, user, body, files)


@router.get("/{ncr_id}")
def get_ncr(ncr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.get_ncr(db, user, ncr_id)


@router.post("/{ncr_id}/assign")
def assign_tech(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    raw = body.get("assignee_id")
    try:
        assignee_id = uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="Укажите исполнителя") from exc
    return ns.assign_tech(db, user, ncr_id, assignee_id)


@router.post("/{ncr_id}/tech")
def save_tech(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.save_tech(db, user, ncr_id, body or {})


@router.post("/{ncr_id}/tech/submit")
def submit_tech(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.submit_tech(db, user, ncr_id, body or {})


@router.post("/{ncr_id}/close")
def close_ncr(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.close_ncr(db, user, ncr_id, body or {})


@router.patch("/{ncr_id}/external")
def save_external_ncr(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.save_external_ncr(db, user, ncr_id, body or {})


@router.patch("/{ncr_id}/initiator")
def update_ncr_initiator(ncr_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.update_ncr_initiator(db, user, ncr_id, body or {})


@router.post("/{ncr_id}/initiator/resubmit")
def resubmit_ncr_initiator(ncr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.resubmit_ncr_after_edit(db, user, ncr_id)


@router.get("/{ncr_id}/illustration")
def get_illustration(ncr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ns.get_illustration_path(db, user, ncr_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.post("/{ncr_id}/attachments")
async def add_attachment(
    ncr_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
    caption: str = Form(default=""),
):
    user = require_user(request)
    return ns.add_attachment(db, user, ncr_id, file, caption=caption)


@router.delete("/{ncr_id}/attachments/{att_id}")
def delete_attachment(ncr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ns.delete_attachment(db, user, ncr_id, att_id)


@router.get("/{ncr_id}/attachments/{att_id}")
def get_attachment(ncr_id: uuid.UUID, att_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ns.get_attachment_path(db, user, ncr_id, att_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.get("/{ncr_id}/export.docx")
def export_docx(ncr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ns.export_docx(db, user, ncr_id)
    row = ns.get_ncr(db, user, ncr_id)
    name = f"{row['display_number']}.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
