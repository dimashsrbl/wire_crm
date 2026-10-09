from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import (
    PartnerContactCreate,
    PartnerContactUpdate,
    PartnerCreate,
    PartnerContractCreate,
    PartnerContractUpdate,
    PartnerUpdate,
)
from backend.services import partner_service as ps

router = APIRouter(prefix="/api/partners", tags=["partners"])


@router.get("")
def list_partners(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = None,
    active: bool = Query(default=False),
):
    user = require_user(request)
    return ps.list_partners(db, user, q=q, active_only=active)


@router.get("/options")
def partner_options(request: Request, db: Session = Depends(get_db), q: str | None = None):
    user = require_user(request)
    return ps.partner_options(db, user, q=q)


@router.post("")
def create_partner(body: PartnerCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    row = ps.create_partner(db, user, body.model_dump())
    log_audit(db, request=request, actor=user, action="partner.created", entity_type="partner", entity_id=row["id"], after=row)
    db.commit()
    return row


@router.get("/{partner_id}")
def get_partner(partner_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_partner_detail(db, user, partner_id)


@router.put("/{partner_id}")
def update_partner(partner_id: uuid.UUID, body: PartnerUpdate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    row = ps.update_partner(db, user, partner_id, body.model_dump(exclude_unset=True))
    log_audit(db, request=request, actor=user, action="partner.updated", entity_type="partner", entity_id=row["id"], after=row)
    db.commit()
    return row


@router.post("/{partner_id}/contacts")
def create_contact(partner_id: uuid.UUID, body: PartnerContactCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    row = ps.create_partner_contact(db, user, partner_id, body.model_dump())
    log_audit(db, request=request, actor=user, action="partner.contact_created", entity_type="partner", entity_id=str(partner_id), after=row)
    db.commit()
    return row


@router.put("/{partner_id}/contacts/{contact_id}")
def update_contact(
    partner_id: uuid.UUID,
    contact_id: uuid.UUID,
    body: PartnerContactUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    row = ps.update_partner_contact(db, user, partner_id, contact_id, body.model_dump(exclude_unset=True))
    log_audit(db, request=request, actor=user, action="partner.contact_updated", entity_type="partner", entity_id=str(partner_id), after=row)
    db.commit()
    return row


@router.delete("/{partner_id}/contacts/{contact_id}")
def delete_contact(partner_id: uuid.UUID, contact_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    row = ps.delete_partner_contact(db, user, partner_id, contact_id)
    log_audit(db, request=request, actor=user, action="partner.contact_deleted", entity_type="partner", entity_id=str(partner_id))
    db.commit()
    return row


@router.post("/{partner_id}/contracts")
async def create_contract(
    partner_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    number: str = Form(default=""),
    title: str = Form(default=""),
    signed_at: str = Form(default=""),
    valid_until: str = Form(default=""),
    status: str = Form(default="draft"),
    notes: str = Form(default=""),
    file: UploadFile | None = File(default=None),
):
    user = require_user(request)
    body = PartnerContractCreate(
        number=number,
        title=title or None,
        signed_at=signed_at or None,
        valid_until=valid_until or None,
        status=status,
        notes=notes or None,
    )
    row = ps.create_partner_contract(db, user, partner_id, body.model_dump(), file)
    log_audit(db, request=request, actor=user, action="partner.contract_created", entity_type="partner", entity_id=str(partner_id), after=row)
    db.commit()
    return row


@router.put("/{partner_id}/contracts/{contract_id}")
async def update_contract(
    partner_id: uuid.UUID,
    contract_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    number: str = Form(default=""),
    title: str = Form(default=""),
    signed_at: str = Form(default=""),
    valid_until: str = Form(default=""),
    status: str = Form(default=""),
    notes: str = Form(default=""),
    file: UploadFile | None = File(default=None),
):
    user = require_user(request)
    body = PartnerContractUpdate(
        number=number or None,
        title=title or None,
        signed_at=signed_at or None,
        valid_until=valid_until or None,
        status=status or None,
        notes=notes or None,
    )
    row = ps.update_partner_contract(db, user, partner_id, contract_id, body.model_dump(exclude_unset=True), file)
    log_audit(db, request=request, actor=user, action="partner.contract_updated", entity_type="partner", entity_id=str(partner_id), after=row)
    db.commit()
    return row


@router.delete("/{partner_id}/contracts/{contract_id}")
def delete_contract(partner_id: uuid.UUID, contract_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    row = ps.delete_partner_contract(db, user, partner_id, contract_id)
    log_audit(db, request=request, actor=user, action="partner.contract_deleted", entity_type="partner", entity_id=str(partner_id))
    db.commit()
    return row


@router.get("/files/contracts/{contract_id}")
def get_contract_file(contract_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ps.get_contract_file(db, user, contract_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)
