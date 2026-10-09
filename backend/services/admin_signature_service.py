from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.audit import log_audit
from backend.config import ROOT_DIR
from backend.models.orm import (
    DrApproval,
    DrRequest,
    DrawingApproval,
    DrawingRequest,
    MrApproval,
    MrRequest,
    ReworkApproval,
    ReworkRequest,
)
from backend.services import approval_service as aps
from backend.services import dr_service as drs
from backend.services import dwg_service as dwgs
from backend.services import mr_service as mrs
from backend.services import rw_service as rws
from backend.services.notification_service import notify
from backend.upload_security import remove_file

DR_ROLE_ORDER = ["pm", "tech_dir", "lead_assign", "responsible", "lead_review", "initiator_confirm", "configurator"]
DR_ROLE_STATUS = {
    "pm": "await_pm",
    "tech_dir": "await_tech_dir",
    "lead_assign": "await_lead_designer",
    "lead_designer": "await_lead_designer",
    "responsible": "await_responsible",
    "lead_review": "await_lead_review",
    "initiator_confirm": "await_initiator",
    "initiator_close": "await_initiator",
    "configurator": "await_configurator",
}

RW_ROLE_ORDER = ["otk_head", "pm", "tech_dir", "workshop", "master", "qc"]
RW_ROLE_STATUS = {
    "otk_head": "await_otk_head",
    "pm": "await_pm",
    "tech_dir": "await_tech_dir",
    "workshop": "await_workshop",
    "master": "await_master",
    "qc": "await_qc",
}

DWG_ROLE_ORDER = ["lead", "tech", "configurator"]
DWG_ROLE_STATUS = {
    "lead": "await_lead",
    "tech": "await_tech",
    "configurator": "await_configurator",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_admin(user: dict[str, Any]) -> None:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только администратор может снимать подписи")


def _admin_reset_comment(comment: str) -> str | None:
    note = (comment or "").strip()
    if not note:
        return "Подпись снята администратором"
    return f"Подпись снята администратором: {note}"[:2000]


def _clear_td_scan(row: DrRequest | ReworkRequest) -> None:
    if row.td_scan_path:
        remove_file(ROOT_DIR / row.td_scan_path)
        row.td_scan_path = None
        row.td_scan_name = None


def _reset_sequential_approval(
    db: Session,
    row: DrRequest | ReworkRequest | DrawingRequest,
    approvals: list[DrApproval | ReworkApproval | DrawingApproval],
    target_role: str,
    role_order: list[str],
    role_status: dict[str, str],
    *,
    comment: str = "",
    clear_td_through_role: str | None = None,
) -> DrApproval | ReworkApproval | DrawingApproval:
    if row.status == "draft":
        raise HTTPException(status_code=400, detail="Документ в черновике — снять подпись нельзя")
    if target_role not in role_order:
        raise HTTPException(status_code=400, detail="Неизвестная роль согласования")
    idx = role_order.index(target_role)
    target = next((a for a in approvals if a.role == target_role), None)
    if not target or target.status != "approved":
        raise HTTPException(status_code=400, detail="Можно снять только согласованную подпись")

    later_roles = set(role_order[idx + 1 :])
    for approval in list(approvals):
        if approval.role in later_roles:
            db.delete(approval)

    target.status = "pending"
    target.comment = _admin_reset_comment(comment)
    target.decided_at = None

    if clear_td_through_role is not None and idx <= role_order.index(clear_td_through_role):
        _clear_td_scan(row)

    row.status = role_status[target_role]
    row.closed_at = None
    row.updated_at = _now()
    return target


def can_admin_reset_approval(user: dict[str, Any], approval_status: str, *, doc_status: str) -> bool:
    if user.get("role") != "admin":
        return False
    if approval_status != "approved":
        return False
    return doc_status != "draft"


def admin_reset_mr(
    db: Session,
    user: dict[str, Any],
    approval_id: uuid.UUID,
    *,
    comment: str = "",
) -> dict[str, Any]:
    _require_admin(user)
    approval = db.scalars(
        select(MrApproval)
        .where(MrApproval.id == approval_id)
        .options(joinedload(MrApproval.mr), joinedload(MrApproval.user))
    ).first()
    if not approval:
        raise HTTPException(status_code=404, detail="Согласование не найдено")
    row = approval.mr
    if row.status == "closed":
        raise HTTPException(status_code=400, detail="Нельзя снять подпись с закрытого ПЗ")
    if approval.status != "approved":
        raise HTTPException(status_code=400, detail="Можно снять только согласованную подпись")

    approval.status = "pending"
    approval.comment = _admin_reset_comment(comment)
    approval.decided_at = None
    if row.status == "om_print":
        row.status = "approval"
        row.om_print_at = None
    row.updated_at = _now()

    notify(
        db,
        user_id=approval.user_id,
        ntype="mr",
        title=f"{row.number}: повторное согласование",
        body=f"{mrs.ROLE_LABELS.get(approval.role, approval.role)} — подпись снята администратором.",
        entity_type="mr",
        entity_id=str(row.id),
    )
    db.commit()
    return mrs.get_mr(db, user, row.id)


def admin_reset_dr(
    db: Session,
    user: dict[str, Any],
    approval_id: uuid.UUID,
    *,
    comment: str = "",
) -> dict[str, Any]:
    _require_admin(user)
    approval = db.scalars(
        select(DrApproval)
        .where(DrApproval.id == approval_id)
        .options(joinedload(DrApproval.dr), joinedload(DrApproval.user))
    ).first()
    if not approval:
        raise HTTPException(status_code=404, detail="Согласование не найдено")
    row = approval.dr
    target = _reset_sequential_approval(
        db,
        row,
        list(row.approvals),
        approval.role,
        DR_ROLE_ORDER,
        DR_ROLE_STATUS,
        comment=comment,
        clear_td_through_role="tech_dir",
    )
    if approval.role in {"lead_assign", "lead_designer"}:
        row.responsible_designer_id = None
    if approval.role == "initiator_confirm":
        row.configurator_id = None
    notify(
        db,
        user_id=target.user_id,
        ntype="dr",
        title=f"{row.number}: повторное согласование",
        body=f"{drs.ROLE_LABELS.get(target.role, target.role)} — подпись снята администратором.",
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    return drs.get_dr(db, user, row.id)


def admin_reset_rw(
    db: Session,
    user: dict[str, Any],
    approval_id: uuid.UUID,
    *,
    comment: str = "",
) -> dict[str, Any]:
    _require_admin(user)
    approval = db.scalars(
        select(ReworkApproval)
        .where(ReworkApproval.id == approval_id)
        .options(joinedload(ReworkApproval.rework), joinedload(ReworkApproval.user))
    ).first()
    if not approval:
        raise HTTPException(status_code=404, detail="Согласование не найдено")
    row = approval.rework
    target = _reset_sequential_approval(
        db,
        row,
        list(row.approvals),
        approval.role,
        RW_ROLE_ORDER,
        RW_ROLE_STATUS,
        comment=comment,
        clear_td_through_role="tech_dir",
    )
    notify(
        db,
        user_id=target.user_id,
        ntype="rw",
        title=f"{row.number}: повторное согласование",
        body=f"{rws.ROLE_LABELS.get(target.role, target.role)} — подпись снята администратором.",
        entity_type="rw",
        entity_id=str(row.id),
    )
    from backend.services import rw_register_service as rreg

    rreg.sync_register_from_rw(db, row)
    db.commit()
    return rws.get_rw(db, user, row.id)


def admin_reset_dwg(
    db: Session,
    user: dict[str, Any],
    approval_id: uuid.UUID,
    *,
    comment: str = "",
) -> dict[str, Any]:
    _require_admin(user)
    approval = db.scalars(
        select(DrawingApproval)
        .where(DrawingApproval.id == approval_id)
        .options(joinedload(DrawingApproval.drawing), joinedload(DrawingApproval.user))
    ).first()
    if not approval:
        raise HTTPException(status_code=404, detail="Согласование не найдено")
    row = approval.drawing
    target = _reset_sequential_approval(
        db,
        row,
        list(row.approvals),
        approval.role,
        DWG_ROLE_ORDER,
        DWG_ROLE_STATUS,
        comment=comment,
    )
    notify(
        db,
        user_id=target.user_id,
        ntype="dwg",
        title=f"{row.number}: повторное согласование",
        body=f"{dwgs.ROLE_LABELS.get(target.role, target.role)} — подпись снята администратором.",
        entity_type="dwg",
        entity_id=str(row.id),
    )
    db.commit()
    return dwgs.get_dwg(db, user, row.id)


def reset_signature(
    db: Session,
    user: dict[str, Any],
    request: Request | None,
    *,
    form_type: str,
    task_id: uuid.UUID | None = None,
    approval_id: uuid.UUID | None = None,
    comment: str = "",
) -> dict[str, Any]:
    _require_admin(user)
    form_type = (form_type or "").strip().lower()
    before: dict[str, Any] = {"form_type": form_type}
    if task_id:
        before["task_id"] = str(task_id)
    if approval_id:
        before["approval_id"] = str(approval_id)

    if form_type == "pr":
        if not task_id:
            raise HTTPException(status_code=400, detail="Укажите task_id для PR")
        result = aps.admin_reset_task(db, user, task_id, comment=comment)
        entity_id = str(task_id)
    elif form_type == "mr":
        if not approval_id:
            raise HTTPException(status_code=400, detail="Укажите approval_id для ПЗ")
        result = admin_reset_mr(db, user, approval_id, comment=comment)
        entity_id = str(approval_id)
    elif form_type == "dr":
        if not approval_id:
            raise HTTPException(status_code=400, detail="Укажите approval_id для ЗР КТД")
        result = admin_reset_dr(db, user, approval_id, comment=comment)
        entity_id = str(approval_id)
    elif form_type == "rw":
        if not approval_id:
            raise HTTPException(status_code=400, detail="Укажите approval_id для Rework")
        result = admin_reset_rw(db, user, approval_id, comment=comment)
        entity_id = str(approval_id)
    elif form_type == "dwg":
        if not approval_id:
            raise HTTPException(status_code=400, detail="Укажите approval_id для чертежа")
        result = admin_reset_dwg(db, user, approval_id, comment=comment)
        entity_id = str(approval_id)
    else:
        raise HTTPException(status_code=400, detail="form_type: pr, mr, dr, rw, dwg")

    log_audit(
        db,
        request=request,
        actor=user,
        action="admin_signature_reset",
        entity_type=form_type,
        entity_id=entity_id,
        before=before,
        after={"comment": (comment or "").strip() or None},
        meta={"form_type": form_type},
    )
    db.commit()
    return result
