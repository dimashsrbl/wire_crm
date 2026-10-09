from __future__ import annotations

import mimetypes
import uuid

import json

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import pr_payment_service as pps

router = APIRouter(prefix="/api/pr", tags=["pr-payments"])
accounting_router = APIRouter(prefix="/api/accounting", tags=["accounting"])


@router.get("/{pr_id}/payments")
def list_payments(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pps.payments_view(db, user, pr_id)


@router.post("/{pr_id}/payment-comments")
def save_payment_comments(
    pr_id: uuid.UUID,
    request: Request,
    body: dict,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pps.save_procurement_comments(db, user, pr_id, body.get("items") or [])


@router.post("/{pr_id}/payments")
async def create_payment(
    pr_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    line_ids: str = Form(...),
    line_quantities: str = Form(default="{}"),
    partner_id: str = Form(""),
    comment: str = Form(default=""),
    payment_files: list[UploadFile] = File(...),
    contract_files: list[UploadFile] = File(default=[]),
):
    user = require_user(request)
    ids: list[uuid.UUID] = []
    for chunk in (line_ids or "").split(","):
        chunk = chunk.strip()
        if chunk:
            try:
                ids.append(uuid.UUID(chunk))
            except ValueError:
                continue
    partner_uuid = uuid.UUID(partner_id) if (partner_id or "").strip() else None
    try:
        qty_map = json.loads(line_quantities or "{}")
        if not isinstance(qty_map, dict):
            qty_map = {}
    except json.JSONDecodeError:
        qty_map = {}
    return pps.create_payment(
        db,
        user,
        pr_id,
        line_ids=ids,
        line_quantities={str(k): str(v) for k, v in qty_map.items()},
        partner_id=partner_uuid,
        comment=comment,
        payment_files=payment_files,
        contract_files=contract_files,
    )


@router.post("/{pr_id}/logistics")
def update_logistics(
    pr_id: uuid.UUID,
    request: Request,
    body: dict,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pps.update_logistics(db, user, pr_id, body.get("items") or [])


@router.post("/{pr_id}/close")
def close_pr(
    pr_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pps.close_pr(db, user, pr_id)


@router.post("/{pr_id}/logistics-assignee")
def assign_logistics(
    pr_id: uuid.UUID,
    request: Request,
    body: dict,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pps.assign_logistics(db, user, pr_id, body.get("items") or [])


@router.post("/payments/{payment_id}/receipt")
async def attach_receipt(
    payment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    receipt_files: list[UploadFile] = File(...),
):
    user = require_user(request)
    return pps.attach_receipt(db, user, payment_id, receipt_files)


@router.get("/payments/{payment_id}/files/{kind}/{attachment_id}")
def get_payment_file(
    payment_id: uuid.UUID,
    kind: str,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    path, filename = pps.get_payment_file(db, user, payment_id, kind, attachment_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@accounting_router.get("/payments")
def accounting_payments(
    request: Request,
    db: Session = Depends(get_db),
    status: str | None = Query(default=None, pattern="^(sent|paid)$"),
):
    user = require_user(request)
    return pps.accounting_inbox(db, user, status=status)
