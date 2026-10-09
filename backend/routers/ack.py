from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import ack_service as acs

router = APIRouter(prefix="/api/ack", tags=["ack"])


@router.get("/meta")
def ack_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.meta(db, user)


@router.get("")
def list_acks(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.list_acks(db, user)


@router.post("")
def create_ack(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.create_ack(db, user, body or {})


@router.get("/{ack_id}")
def get_ack(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.get_ack(db, user, ack_id)


@router.patch("/{ack_id}")
def update_ack(ack_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.update_ack(db, user, ack_id, body or {})


@router.delete("/{ack_id}")
def delete_ack(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    acs.delete_ack(db, user, ack_id)
    return {"ok": True}


@router.post("/{ack_id}/order")
async def upload_order(
    ack_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return acs.upload_order(db, user, ack_id, file)


@router.get("/{ack_id}/order/{file_id}")
def get_order_file(ack_id: uuid.UUID, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = acs.get_order_path(db, user, ack_id, file_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.delete("/{ack_id}/order/{file_id}")
def delete_order_file(ack_id: uuid.UUID, file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.delete_order_file(db, user, ack_id, file_id)


@router.get("/{ack_id}/order")
def get_order(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = acs.get_order_path(db, user, ack_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.delete("/{ack_id}/order")
def delete_order(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.delete_order(db, user, ack_id)


@router.post("/{ack_id}/signers")
def add_signer(ack_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.add_signer(db, user, ack_id, body or {})


@router.put("/{ack_id}/signers/order")
def reorder_signers(ack_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.reorder_signers(db, user, ack_id, (body or {}).get("signer_ids"))


@router.patch("/{ack_id}/signers/{signer_id}")
def update_signer(
    ack_id: uuid.UUID,
    signer_id: uuid.UUID,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return acs.update_signer(db, user, ack_id, signer_id, body or {})


@router.delete("/{ack_id}/signers/{signer_id}")
def delete_signer(ack_id: uuid.UUID, signer_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return acs.delete_signer(db, user, ack_id, signer_id)


@router.post("/{ack_id}/submit")
def submit_ack(
    ack_id: uuid.UUID,
    request: Request,
    body: dict | None = None,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return acs.submit_ack(db, user, ack_id, body or {})


@router.post("/{ack_id}/approve")
def approve_ack(ack_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    body = body or {}
    return acs.approve_ack(
        db,
        user,
        ack_id,
        signer_id=body.get("signer_id"),
        comment=str(body.get("comment") or ""),
    )


@router.get("/{ack_id}/export.docx")
def export_docx(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = acs.export_docx(db, user, ack_id)
    doc = acs.get_ack(db, user, ack_id)
    name = f"{doc['number']}.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.get("/{ack_id}/pack.docx")
def export_pack_docx(ack_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = acs.export_pack_docx(db, user, ack_id)
    doc = acs.get_ack(db, user, ack_id)
    name = f"{doc['number']}_prikaz.docx".replace("/", "-")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
