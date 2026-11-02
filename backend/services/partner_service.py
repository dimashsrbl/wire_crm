from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import user_is_head
from backend.config import ROOT_DIR
from backend.models.orm import Partner, PartnerContact, PartnerContract, PrKpOffer, PrPayment, PrPaymentLine, User
from backend.upload_security import DOCUMENT_UPLOAD_SUFFIXES, remove_file, save_validated_upload

PARTNER_CONTRACT_DIR = ROOT_DIR / "data" / "partner_contracts"
PARTNER_CONTRACT_MAX_BYTES = 25 * 1024 * 1024
PARTNER_CONTRACT_SUFFIXES = set(DOCUMENT_UPLOAD_SUFFIXES) | {".txt"}


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "job_title": user.job_title or "",
    }


def _can_manage_partners(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if user_is_head(db, user):
        return True
    dept = user.get("department") if isinstance(user.get("department"), dict) else {}
    return str(dept.get("code") or "").lower() == "procurement"


def _get_partner(db: Session, partner_id: uuid.UUID) -> Partner:
    row = db.scalar(
        select(Partner)
        .where(Partner.id == partner_id)
        .options(
            selectinload(Partner.contacts),
            selectinload(Partner.contracts),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Партнер не найден")
    return row


def _contact_dict(row: PartnerContact) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "full_name": row.full_name,
        "job_title": row.job_title or "",
        "phone": row.phone or "",
        "email": row.email or "",
        "note": row.note or "",
        "is_primary": bool(row.is_primary),
        "sort_order": int(row.sort_order or 0),
    }


def _contract_dict(row: PartnerContract) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number or "",
        "title": row.title or "",
        "signed_at": row.signed_at.isoformat() if row.signed_at else None,
        "valid_until": row.valid_until.isoformat() if row.valid_until else None,
        "status": row.status,
        "notes": row.notes or "",
        "file_name": row.file_name or "",
        "file_url": f"/api/partners/files/contracts/{row.id}" if row.file_path and row.file_name else None,
    }


def _partner_dict(db: Session, row: Partner, *, include_history: bool = False) -> dict[str, Any]:
    data = {
        "id": str(row.id),
        "name": row.name,
        "description": row.description or "",
        "phone": row.phone or "",
        "email": row.email or "",
        "website": row.website or "",
        "address": row.address or "",
        "bin_code": row.bin_code or "",
        "bank_name": row.bank_name or "",
        "iik": row.iik or "",
        "bik": row.bik or "",
        "notes": row.notes or "",
        "is_active": bool(row.is_active),
        "contacts": [_contact_dict(c) for c in (row.contacts or [])],
        "contracts": [_contract_dict(c) for c in (row.contracts or [])],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_history:
        data["history"] = partner_history(db, row.id)
    return data


def list_partners(db: Session, user: dict[str, Any], *, q: str | None = None, active_only: bool = False) -> list[dict[str, Any]]:
    if not user:
        raise HTTPException(status_code=401, detail="Требуется вход")
    stmt = (
        select(Partner)
        .options(selectinload(Partner.contacts), selectinload(Partner.contracts))
        .order_by(Partner.name)
    )
    if active_only:
        stmt = stmt.where(Partner.is_active.is_(True))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Partner.name.ilike(like),
                Partner.email.ilike(like),
                Partner.bin_code.ilike(like),
                Partner.phone.ilike(like),
            )
        )
    rows = db.scalars(stmt).unique().all()
    return [_partner_dict(db, row, include_history=False) for row in rows]


def get_partner_detail(db: Session, user: dict[str, Any], partner_id: uuid.UUID) -> dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Требуется вход")
    return _partner_dict(db, _get_partner(db, partner_id), include_history=True)


def create_partner(db: Session, user: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для создания партнера")
    row = Partner(
        name=(payload.get("name") or "").strip(),
        description=(payload.get("description") or "").strip() or None,
        phone=(payload.get("phone") or "").strip() or None,
        email=(payload.get("email") or "").strip() or None,
        website=(payload.get("website") or "").strip() or None,
        address=(payload.get("address") or "").strip() or None,
        bin_code=(payload.get("bin_code") or "").strip() or None,
        bank_name=(payload.get("bank_name") or "").strip() or None,
        iik=(payload.get("iik") or "").strip() or None,
        bik=(payload.get("bik") or "").strip() or None,
        notes=(payload.get("notes") or "").strip() or None,
        is_active=bool(payload.get("is_active", True)),
    )
    if not row.name:
        raise HTTPException(status_code=400, detail="Название партнера обязательно")
    db.add(row)
    db.flush()
    return _partner_dict(db, _get_partner(db, row.id), include_history=True)


def update_partner(db: Session, user: dict[str, Any], partner_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для изменения партнера")
    row = _get_partner(db, partner_id)
    for key in ("name", "description", "phone", "email", "website", "address", "bin_code", "bank_name", "iik", "bik", "notes"):
        if key in payload:
            value = payload.get(key)
            setattr(row, key, value.strip() if isinstance(value, str) and value.strip() else None)
    if "name" in payload:
        row.name = (payload.get("name") or "").strip()
        if not row.name:
            raise HTTPException(status_code=400, detail="Название партнера обязательно")
    if "is_active" in payload:
        row.is_active = bool(payload.get("is_active"))
    db.flush()
    return _partner_dict(db, _get_partner(db, row.id), include_history=True)


def create_partner_contact(db: Session, user: dict[str, Any], partner_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    partner = _get_partner(db, partner_id)
    row = PartnerContact(
        partner_id=partner.id,
        full_name=(payload.get("full_name") or "").strip(),
        job_title=(payload.get("job_title") or "").strip() or None,
        phone=(payload.get("phone") or "").strip() or None,
        email=(payload.get("email") or "").strip() or None,
        note=(payload.get("note") or "").strip() or None,
        is_primary=bool(payload.get("is_primary")),
        sort_order=int(payload.get("sort_order") or 0),
    )
    if not row.full_name:
        raise HTTPException(status_code=400, detail="ФИО контактного лица обязательно")
    if row.is_primary:
        for old in partner.contacts or []:
            old.is_primary = False
    db.add(row)
    db.flush()
    return _contact_dict(row)


def update_partner_contact(
    db: Session, user: dict[str, Any], partner_id: uuid.UUID, contact_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    partner = _get_partner(db, partner_id)
    row = next((c for c in (partner.contacts or []) if c.id == contact_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Контакт не найден")
    for key in ("full_name", "job_title", "phone", "email", "note"):
        if key in payload:
            value = payload.get(key)
            setattr(row, key, value.strip() if isinstance(value, str) and value.strip() else None)
    if not row.full_name:
        raise HTTPException(status_code=400, detail="ФИО контактного лица обязательно")
    if "sort_order" in payload and payload.get("sort_order") is not None:
        row.sort_order = int(payload.get("sort_order") or 0)
    if "is_primary" in payload:
        row.is_primary = bool(payload.get("is_primary"))
        if row.is_primary:
            for old in partner.contacts or []:
                if old.id != row.id:
                    old.is_primary = False
    db.flush()
    return _contact_dict(row)


def delete_partner_contact(db: Session, user: dict[str, Any], partner_id: uuid.UUID, contact_id: uuid.UUID) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    partner = _get_partner(db, partner_id)
    row = next((c for c in (partner.contacts or []) if c.id == contact_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Контакт не найден")
    db.delete(row)
    return {"ok": True}


def _save_contract_file(contract_id: uuid.UUID, upload: UploadFile) -> tuple[str, str]:
    dest = PARTNER_CONTRACT_DIR / str(contract_id)
    path, original_name, _mime, _size = save_validated_upload(upload, dest, max_bytes=PARTNER_CONTRACT_MAX_BYTES)
    if path.suffix.lower() not in PARTNER_CONTRACT_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Для договора допустимы PDF, Word, Excel, TXT или изображение")
    rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    return rel, (original_name or path.name)[:256]


def create_partner_contract(
    db: Session, user: dict[str, Any], partner_id: uuid.UUID, payload: dict[str, Any], file: UploadFile | None
) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    _get_partner(db, partner_id)
    row = PartnerContract(
        partner_id=partner_id,
        number=(payload.get("number") or "").strip(),
        title=(payload.get("title") or "").strip() or None,
        signed_at=payload.get("signed_at"),
        valid_until=payload.get("valid_until"),
        status=(payload.get("status") or "draft").strip()[:32],
        notes=(payload.get("notes") or "").strip() or None,
    )
    db.add(row)
    db.flush()
    if file and getattr(file, "filename", None):
        row.file_path, row.file_name = _save_contract_file(row.id, file)
    db.flush()
    if row.file_path and row.file_name:
        from backend.integration.document_ingest import schedule_ingest

        schedule_ingest(row.id, ROOT_DIR / row.file_path, row.file_name, row.number)
    return _contract_dict(row)


def update_partner_contract(
    db: Session,
    user: dict[str, Any],
    partner_id: uuid.UUID,
    contract_id: uuid.UUID,
    payload: dict[str, Any],
    file: UploadFile | None,
) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    partner = _get_partner(db, partner_id)
    row = next((c for c in (partner.contracts or []) if c.id == contract_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Договор не найден")
    for key in ("number", "title", "signed_at", "valid_until", "status", "notes"):
        if key in payload:
            value = payload.get(key)
            if key in {"signed_at", "valid_until"}:
                setattr(row, key, value)
            else:
                setattr(row, key, value.strip() if isinstance(value, str) and value.strip() else None)
    if file and getattr(file, "filename", None):
        row.file_path, row.file_name = _save_contract_file(row.id, file)
    db.flush()
    if file and getattr(file, "filename", None) and row.file_path and row.file_name:
        from backend.integration.document_ingest import schedule_ingest

        schedule_ingest(row.id, ROOT_DIR / row.file_path, row.file_name, row.number)
    return _contract_dict(row)


def delete_partner_contract(db: Session, user: dict[str, Any], partner_id: uuid.UUID, contract_id: uuid.UUID) -> dict[str, Any]:
    if not _can_manage_partners(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    partner = _get_partner(db, partner_id)
    row = next((c for c in (partner.contracts or []) if c.id == contract_id), None)
    if not row:
        raise HTTPException(status_code=404, detail="Договор не найден")
    removed_id = row.id
    db.delete(row)
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(removed_id)
    return {"ok": True}


def get_contract_file(db: Session, user: dict[str, Any], contract_id: uuid.UUID) -> tuple[Path, str]:
    if not user:
        raise HTTPException(status_code=401, detail="Требуется вход")
    row = db.get(PartnerContract, contract_id)
    if not row or not row.file_path or not row.file_name:
        raise HTTPException(status_code=404, detail="Файл договора не найден")
    path = ROOT_DIR / row.file_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл договора не найден")
    return path, row.file_name


def partner_history(db: Session, partner_id: uuid.UUID) -> dict[str, Any]:
    offers = db.scalars(
        select(PrKpOffer)
        .where(PrKpOffer.partner_id == partner_id)
        .options(
            joinedload(PrKpOffer.requisition),
            joinedload(PrKpOffer.created_by),
            selectinload(PrKpOffer.lines),
        )
        .order_by(PrKpOffer.created_at.desc())
    ).unique().all()
    payments = db.scalars(
        select(PrPayment)
        .where(PrPayment.partner_id == partner_id)
        .options(
            joinedload(PrPayment.requisition),
            joinedload(PrPayment.created_by),
            joinedload(PrPayment.accountant),
            selectinload(PrPayment.lines).joinedload(PrPaymentLine.line),
        )
        .order_by(PrPayment.created_at.desc())
    ).unique().all()
    return {
        "summary": {
            "offers_count": len(offers),
            "payments_count": len(payments),
            "positions_count": sum(len(o.lines or []) for o in offers) + sum(len(p.lines or []) for p in payments),
        },
        "offers": [
            {
                "id": str(o.id),
                "pr_id": str(o.requisition_id),
                "pr_number": f"P-{o.requisition.number}" if o.requisition else None,
                "status": o.status,
                "kp_url": o.kp_url or "",
                "comment": o.comment or "",
                "created_at": o.created_at.isoformat() if o.created_at else None,
                "created_by": _user_brief(o.created_by),
                "lines": [
                    {"id": str(l.line_id), "delivery_days_after_payment": l.delivery_days_after_payment}
                    for l in (o.lines or [])
                ],
            }
            for o in offers
        ],
        "payments": [
            {
                "id": str(p.id),
                "pr_id": str(p.requisition_id),
                "pr_number": f"P-{p.requisition.number}" if p.requisition else None,
                "status": p.status,
                "comment": p.comment or "",
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "created_by": _user_brief(p.created_by),
                "accountant": _user_brief(p.accountant),
                "lines": [
                    {
                        "id": str(pl.line.id),
                        "item_name": pl.line.item_name,
                        "quantity": pl.line.quantity,
                        "unit": pl.line.unit,
                    }
                    for pl in (p.lines or [])
                    if pl.line
                ],
            }
            for p in payments
        ],
    }


def partner_options(db: Session, user: dict[str, Any], *, q: str | None = None) -> list[dict[str, Any]]:
    rows = list_partners(db, user, q=q, active_only=True)
    return [{"id": r["id"], "name": r["name"], "bin_code": r["bin_code"], "email": r["email"]} for r in rows]
