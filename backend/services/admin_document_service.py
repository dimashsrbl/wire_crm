"""Полное удаление документов администратором (как PR)."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.audit import log_audit
from backend.config import ROOT_DIR
from backend.models.orm import NcrReport, Notification
from backend.upload_security import remove_file

FORM_TYPES = frozenset({"mr", "dr", "rw", "dwg", "ncr", "wh"})


def admin_can_delete(user: dict[str, Any]) -> bool:
    return user.get("role") == "admin"


def _require_admin(user: dict[str, Any]) -> None:
    if not admin_can_delete(user):
        raise HTTPException(status_code=403, detail="Удалять документы может только администратор")


def _remove_rel(rel: str | None) -> None:
    if rel:
        remove_file(ROOT_DIR / rel)


def _rmtree_dir(base: Path, doc_id: uuid.UUID) -> None:
    folder = base / str(doc_id)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def _purge_notifications(
    db: Session,
    *,
    entity_type: str,
    entity_id: uuid.UUID,
    extra_keys: list[str] | None = None,
) -> None:
    keys = {str(entity_id)}
    if extra_keys:
        keys.update(extra_keys)
    for n in db.scalars(
        select(Notification).where(
            Notification.entity_type == entity_type,
            Notification.entity_id.in_(list(keys)),
        )
    ).all():
        db.delete(n)


def _clear_ncr_doc_refs(db: Session, ncr_id: uuid.UUID | None, doc_number: str) -> None:
    if not ncr_id or not doc_number:
        return
    ncr = db.get(NcrReport, ncr_id)
    if not ncr:
        return
    for attr in (
        "disp_mfg_doc",
        "disp_rework_doc",
        "disp_ecp_doc",
        "disp_concession_doc",
        "disp_scrap_doc",
    ):
        if (getattr(ncr, attr) or "").strip() == doc_number.strip():
            setattr(ncr, attr, None)


def delete_mr(
    db: Session,
    user: dict[str, Any],
    mr_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.mr_service import MR_DIR, _load_mr

    _require_admin(user)
    row = _load_mr(db, mr_id)
    number = row.number
    _remove_rel(row.om_scan_path)
    _rmtree_dir(MR_DIR, row.id)
    _clear_ncr_doc_refs(db, row.ncr_id, number)
    _purge_notifications(db, entity_type="mr", entity_id=row.id, extra_keys=[number])
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="mr.deleted",
            entity_type="mr",
            entity_id=number,
            before={"number": number, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_dr(
    db: Session,
    user: dict[str, Any],
    dr_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.dr_service import DR_DIR, _load_dr

    _require_admin(user)
    row = _load_dr(db, dr_id)
    number = row.number
    _remove_rel(row.td_scan_path)
    for att in list(row.attachments or []):
        _remove_rel(att.path)
    _rmtree_dir(DR_DIR, row.id)
    _clear_ncr_doc_refs(db, row.ncr_id, number)
    _purge_notifications(db, entity_type="dr", entity_id=row.id, extra_keys=[number])
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="dr.deleted",
            entity_type="dr",
            entity_id=number,
            before={"number": number, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_rw(
    db: Session,
    user: dict[str, Any],
    rw_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.rw_service import RW_DIR, _load_rw

    _require_admin(user)
    row = _load_rw(db, rw_id)
    number = row.number
    display = f"R-{number}" if number.isdigit() else number
    _remove_rel(row.td_scan_path)
    for att in list(row.attachments or []):
        _remove_rel(att.path)
    _rmtree_dir(RW_DIR, row.id)
    _clear_ncr_doc_refs(db, row.ncr_id, number)
    _clear_ncr_doc_refs(db, row.ncr_id, display)
    _purge_notifications(
        db,
        entity_type="rw",
        entity_id=row.id,
        extra_keys=[number, display],
    )
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="rw.deleted",
            entity_type="rw",
            entity_id=display,
            before={"number": number, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_dwg(
    db: Session,
    user: dict[str, Any],
    drawing_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.dwg_service import DWG_DIR, _load

    _require_admin(user)
    row = _load(db, drawing_id)
    number = row.number
    for pdf in list(getattr(row, "pdfs", None) or []):
        _remove_rel(pdf.path)
    _remove_rel(row.pdf_path)
    _rmtree_dir(DWG_DIR, row.id)
    _purge_notifications(db, entity_type="dwg", entity_id=row.id, extra_keys=[number])
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="dwg.deleted",
            entity_type="dwg",
            entity_id=number,
            before={"number": number, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_ncr(
    db: Session,
    user: dict[str, Any],
    ncr_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.ncr_service import NCR_DIR

    _require_admin(user)
    row = db.scalars(
        select(NcrReport)
        .where(NcrReport.id == ncr_id)
        .options(selectinload(NcrReport.attachments))
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="NCR не найден")
    display = row.display_number
    _remove_rel(row.illustration_path)
    for att in list(row.attachments or []):
        _remove_rel(att.path)
    _rmtree_dir(NCR_DIR, row.id)
    _purge_notifications(
        db,
        entity_type="ncr",
        entity_id=row.id,
        extra_keys=[display, row.number_suffix or ""],
    )
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="ncr.deleted",
            entity_type="ncr",
            entity_id=display,
            before={"display_number": display, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_wh(
    db: Session,
    user: dict[str, Any],
    wh_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    from backend.services.wh_service import _load

    _require_admin(user)
    row = _load(db, wh_id)
    number = row.number
    _purge_notifications(db, entity_type="wh", entity_id=row.id, extra_keys=[number])
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="wh.deleted",
            entity_type="wh",
            entity_id=number,
            before={"number": number, "status": row.status},
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def delete_document(
    db: Session,
    user: dict[str, Any],
    form_type: str,
    document_id: uuid.UUID,
    http_request: Request | None = None,
) -> dict[str, Any]:
    form_type = (form_type or "").strip().lower()
    if form_type not in FORM_TYPES:
        raise HTTPException(status_code=400, detail=f"form_type: {', '.join(sorted(FORM_TYPES))}")
    handlers = {
        "mr": delete_mr,
        "dr": delete_dr,
        "rw": delete_rw,
        "dwg": delete_dwg,
        "ncr": delete_ncr,
        "wh": delete_wh,
    }
    return handlers[form_type](db, user, document_id, http_request)
