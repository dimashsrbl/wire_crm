"""Запрос на разработку КТД (DR / Design Request / ЗР КТД)."""

from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm
from lxml import etree
from docx.table import Table, _Cell
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_head_of_department, is_workshop_head, is_workshop_head_user_id
from backend.config import ROOT_DIR
from backend.models.orm import (
    Department,
    DrApproval,
    DrAttachment,
    DrLine,
    DrRequest,
    JobPosition,
    NcrReport,
    PrCostCode,
    User,
)
from backend.services import ncr_service as ncr_svc
from backend.services import pr_service as prs
from backend.services import pr_register_service as pr_reg
from backend.services import tech_projects_service as tech_proj
from backend.services.entity_history_service import list_form_revisions, log_form_revision
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

DR_DIR = ROOT_DIR / "data" / "dr"
DR_MAX_BYTES = 25 * 1024 * 1024
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
PDF_SUFFIXES = {".pdf"}
TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "DR-form RevA.docx"

STATUS_LABELS = {
    "draft": "Черновик",
    "await_pm": "Согласование ПМ",
    "await_tech_dir": "Печать / подпись техдира",
    "await_lead_designer": "Назначение ответственного (старший конструктор)",
    "await_responsible": "Заполнение и PDF (ответственный)",
    "await_lead_review": "Согласование ведущего конструктора",
    "await_initiator": "Подтверждение технологом",
    "await_configurator": "У конфигуратора",
    "closed": "Закрыто",
}

APPROVAL_ROLES = (
    ("pm", "Проектный менеджер"),
    ("tech_dir", "Технический директор"),
    ("lead_assign", "Старший конструктор"),
    ("responsible", "Ответственный конструктор"),
    ("lead_review", "Ведущий конструктор"),
    ("initiator_confirm", "Технолог (инициатор)"),
    ("configurator", "Конфигуратор"),
)
ROLE_LABELS = {k: v for k, v in APPROVAL_ROLES}
ROLE_LABELS["lead_designer"] = "Старший конструктор"
ROLE_LABELS["initiator_close"] = "Инициатор (закрытие)"

# Электронное согласование — без техдира (у него бумажная подпись + скан инициатора).
STATUS_DECIDE_ROLE = {
    "await_pm": "pm",
    "await_lead_designer": "lead_assign",
    "await_lead_review": "lead_review",
    "await_configurator": "configurator",
}

NEXT_STATUS = {
    "pm": "await_tech_dir",
    "tech_dir": "await_lead_designer",
    "lead_assign": "await_responsible",
    "lead_designer": "await_responsible",
}

ASSIGN_ROLES = {"lead_assign", "lead_designer"}

TD_SCAN_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    s = str(value or "").strip()
    if max_len is not None:
        s = s[:max_len]
    return s


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "job_title": user.job_title or "",
    }


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def _dept_by_code(db: Session, code: str) -> Department | None:
    return db.scalar(select(Department).where(Department.code == code))


def _design_dept_id(db: Session) -> uuid.UUID | None:
    dept = _dept_by_code(db, "design")
    return dept.id if dept else None


def _is_designer_user(user: User, design_dept_id: uuid.UUID | None) -> bool:
    jt = (user.job_title or "").lower()
    pos = (user.position.title if user.position else "").lower()
    if "конструктор" in jt or "design" in jt or "конструктор" in pos or "design" in pos:
        return True
    return bool(design_dept_id and user.department_id == design_dept_id)


def _position_holder(db: Session, code: str) -> User | None:
    pos = db.scalar(
        select(JobPosition)
        .where(JobPosition.code == code)
        .options(joinedload(JobPosition.default_user))
    )
    if not pos:
        return None
    if pos.default_user_id:
        u = db.get(User, pos.default_user_id)
        if u and u.is_active:
            return u
    if pos.default_user and pos.default_user.is_active:
        return pos.default_user
    hints = {
        "project_manager": ("проектн", "project manager", "проджект"),
        "technical_director": ("техническ директор", "technical director", "техдир"),
    }.get(code, ())
    rows = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()
    for u in rows:
        jt = (u.job_title or "").lower()
        if any(h in jt for h in hints):
            return u
    return None


def _resolve_pm(db: Session) -> User:
    pm = _position_holder(db, "project_manager")
    if not pm:
        raise HTTPException(status_code=400, detail="Не удалось определить проектного менеджера")
    return pm


def _resolve_tech_dir(db: Session) -> User:
    td = _position_holder(db, "technical_director")
    if not td:
        raise HTTPException(status_code=400, detail="Не удалось определить технического директора")
    return td


def _resolve_lead_designer(db: Session) -> User:
    """Старший / главный конструктор (начальник отдела) — назначает ответственного."""
    design = _dept_by_code(db, "design")
    if design:
        head = get_head_for_department(db, design.id)
        if head and head.is_active:
            return head
        rows = db.scalars(
            select(User)
            .where(User.is_active.is_(True))
            .options(joinedload(User.position))
            .order_by(User.display_name)
        ).unique().all()
        for u in rows:
            if is_head_of_department(db, u.id, design.id) and _is_designer_user(u, design.id):
                return u
        first = db.scalar(
            select(User)
            .where(User.department_id == design.id, User.is_active.is_(True))
            .order_by(User.display_name)
            .limit(1)
        )
        if first:
            return first
    raise HTTPException(status_code=400, detail="Не удалось определить старшего конструктора (отдел design)")


def _title_blob(user: User) -> str:
    parts = [user.job_title or "", user.position.title if user.position else ""]
    return " ".join(parts).lower()


def _is_lead_title(user: User) -> bool:
    blob = _title_blob(user)
    return "ведущ" in blob and "конструктор" in blob


def _resolve_lead_reviewer(db: Session) -> User:
    """Ведущий конструктор — проверяет PDF после ответственного."""
    design = _dept_by_code(db, "design")
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.position), joinedload(User.department))
        .order_by(User.display_name)
    ).unique().all()
    leads = [u for u in rows if _is_lead_title(u)]
    if leads:
        if design:
            in_dept = [u for u in leads if u.department_id == design.id]
            if in_dept:
                return in_dept[0]
        return leads[0]
    if design:
        head = get_head_for_department(db, design.id)
        if head and head.is_active:
            return head
    raise HTTPException(status_code=400, detail="Не удалось определить ведущего конструктора")


def _is_configurator_user(user: User, cfg_dept_id: uuid.UUID | None) -> bool:
    blob = _title_blob(user)
    dept_code = (user.department.code if user.department else "") or ""
    if cfg_dept_id and user.department_id == cfg_dept_id:
        return True
    return "конфигуратор" in blob or dept_code == "configurator"


def _resolve_configurator(db: Session) -> User:
    cfg = _dept_by_code(db, "configurator")
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.position), joinedload(User.department))
        .order_by(User.display_name)
    ).unique().all()
    ones = [u for u in rows if _is_configurator_user(u, cfg.id if cfg else None)]
    if ones:
        return ones[0]
    raise HTTPException(status_code=400, detail="Не удалось определить конфигуратора (отдел Конфигуратор)")


def _export_approver_name(
    db: Session,
    *,
    approval: DrApproval | None,
    row_user: User | None = None,
    resolver=None,
) -> str:
    """ФИО в Word — из согласования, назначения на DR или должности по умолчанию."""
    if approval and approval.user:
        return _short(approval.user)
    if row_user:
        return _short(row_user)
    if resolver:
        try:
            return _short(resolver(db))
        except HTTPException:
            return ""
    return ""


def list_design_candidates(db: Session) -> list[dict[str, Any]]:
    design_id = _design_dept_id(db)
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    return [_user_brief(u) for u in rows if _is_designer_user(u, design_id)]


def _is_design_dept_user(db: Session, user_id: uuid.UUID) -> bool:
    u = db.get(User, user_id)
    if not u or not u.is_active:
        return False
    design_id = _design_dept_id(db)
    return _is_designer_user(u, design_id)


def can_create_dr(db: Session, user: dict[str, Any]) -> bool:
    """Создавать ЗР КТД могут технологи и ОТК (начальник цеха — только просмотр)."""
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    return ncr_svc.is_tech_user_id(db, uid) or ncr_svc.is_otk_user_id(db, uid)


def can_show_dr_nav(db: Session, user: dict[str, Any]) -> bool:
    """Пункт меню: технологи, ОТК, начальник цеха, admin, руководство."""
    if user.get("role") in {"admin", "management"}:
        return True
    if is_workshop_head(db, user):
        return True
    return can_create_dr(db, user)


def can_access_dr(db: Session, user: dict[str, Any]) -> bool:
    if can_show_dr_nav(db, user):
        return True
    if is_workshop_head(db, user):
        return True
    uid = uuid.UUID(user["id"])
    if _is_design_dept_user(db, uid):
        return True
    if db.scalar(select(DrApproval.id).where(DrApproval.user_id == uid).limit(1)):
        return True
    if db.scalar(
        select(DrRequest.id).where(
            (DrRequest.lead_designer_id == uid) | (DrRequest.responsible_designer_id == uid)
        ).limit(1)
    ):
        return True
    # Согласующие по должности — видят раздел до первого DR
    for resolver in (_resolve_pm, _resolve_tech_dir, _resolve_lead_designer):
        try:
            holder = resolver(db)
        except HTTPException:
            holder = None
        if holder and holder.id == uid:
            return True
    return False


def _load_dr(db: Session, dr_id: uuid.UUID) -> DrRequest:
    row = db.scalars(
        select(DrRequest)
        .where(DrRequest.id == dr_id)
        .options(
            joinedload(DrRequest.creator),
            joinedload(DrRequest.lead_designer),
            joinedload(DrRequest.responsible_designer),
            joinedload(DrRequest.configurator),
            selectinload(DrRequest.lines),
            selectinload(DrRequest.attachments),
            selectinload(DrRequest.approvals).joinedload(DrApproval.user),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="ЗР КТД не найден")
    return row


def _can_view(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_workshop_head_user_id(db, uid):
        return True
    if row.creator_id == uid:
        return True
    if row.lead_designer_id == uid or row.responsible_designer_id == uid or row.configurator_id == uid:
        return True
    if any(a.user_id == uid for a in row.approvals):
        return True
    if ncr_svc.is_tech_user_id(db, uid) or ncr_svc.is_otk_user_id(db, uid):
        return True
    if _is_design_dept_user(db, uid):
        return True
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr and (ncr.creator_id == uid or ncr.closer_id == uid or ncr.tech_assignee_id == uid):
            return True
    return False


def dr_has_approved_steps(row: DrRequest) -> bool:
    return any(a.status == "approved" for a in (row.approvals or []))


def _is_edit_unlocked(row: DrRequest) -> bool:
    return row.initiator_edit_unlocked_at is not None or row.responsible_edit_unlocked_at is not None


def dr_responsible_can_request_pdf_edit(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    """Ответственный конструктор просит добавить PDF до согласования ведущим."""
    if row.status != "await_lead_review":
        return False
    if row.responsible_edit_unlocked_at is not None:
        return False
    uid = uuid.UUID(user["id"])
    return row.responsible_designer_id == uid


def dr_lead_reviewer_for_row(db: Session, row: DrRequest) -> User:
    pending = next(
        (a for a in row.approvals if a.role == "lead_review" and a.status == "pending"),
        None,
    )
    if pending and pending.user_id:
        reviewer = db.get(User, pending.user_id)
        if reviewer and reviewer.is_active:
            return reviewer
    return _resolve_lead_reviewer(db)


def dr_unlock_responsible_pdf_edit(db: Session, row: DrRequest, *, revision_comment: str | None = None) -> None:
    row.responsible_edit_unlocked_at = _now()
    row.status = "await_responsible"
    if revision_comment:
        row.revision_comment = revision_comment
    row.updated_at = _now()


def _can_finish_responsible_edit(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if row.status != "await_responsible" or row.responsible_edit_unlocked_at is None:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.responsible_designer_id


def _can_edit_initiator_unlocked(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if row.status == "closed" or not _is_edit_unlocked(row):
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _can_edit_draft(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if _can_edit_initiator_unlocked(db, user, row):
        return True
    if row.status != "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _can_submit_draft(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if row.status != "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def dr_reset_for_reapproval(db: Session, row: DrRequest, *, revision_comment: str | None = None) -> None:
    """Полный откат ЗР КТД в черновик — согласование с начала после повторной отправки."""
    _clear_approvals(db, row)
    row.status = "draft"
    row.initiator_edit_unlocked_at = None
    row.responsible_edit_unlocked_at = None
    row.td_scan_path = None
    row.td_scan_name = None
    row.responsible_designer_id = None
    row.lead_designer_id = None
    row.configurator_id = None
    row.submitted_at = None
    if revision_comment:
        row.revision_comment = revision_comment
    row.updated_at = _now()


def _can_edit_app_b(db: Session, user: dict[str, Any], row: DrRequest) -> bool:
    if row.status != "await_responsible":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    return row.responsible_designer_id == uid


def _attachment_kind(att: DrAttachment) -> str:
    return (att.kind or "appendix_a").strip() or "appendix_a"


def _appendix_attachments(row: DrRequest) -> list[DrAttachment]:
    return [a for a in row.attachments if _attachment_kind(a) == "appendix_a"]


def _appendix_files(row: DrRequest) -> list[DrAttachment]:
    """Файлы приложения A для Word: по факту загруженных и лежащих на диске.

    Сознательно не смотрим на `has_appendix_a`: если галочка и файлы разошлись, документ
    всё равно должен уйти с приложением, а не потерять его молча.
    """
    files = [a for a in _appendix_attachments(row) if (ROOT_DIR / a.path).is_file()]
    return sorted(files, key=lambda a: a.sort_order)


def _deliverable_attachments(row: DrRequest) -> list[DrAttachment]:
    return [a for a in row.attachments if _attachment_kind(a) == "deliverable_pdf"]


def _pending_for_user(row: DrRequest, uid: uuid.UUID) -> DrApproval | None:
    role = STATUS_DECIDE_ROLE.get(row.status)
    roles = [role] if role else []
    if role == "lead_assign":
        roles.append("lead_designer")
    if not roles:
        return None
    return next(
        (a for a in row.approvals if a.role in roles and a.user_id == uid and a.status == "pending"),
        None,
    )


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


from backend.timeutil import fmt_date_ru as _fmt_date_ru


def _approval_by_role(row: DrRequest) -> dict[str, DrApproval]:
    return {a.role: a for a in row.approvals}


def _dr_dict(db: Session, user: dict[str, Any], row: DrRequest) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    my_approval = _pending_for_user(row, uid)
    if not my_approval:
        my_approval = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)

    ncr_brief = None
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr:
            ncr_brief = {"id": str(ncr.id), "display_number": ncr.display_number, "status": ncr.status}

    inbox_pending, inbox_pending_step = _dr_inbox_pending(user, row)
    edit_unlocked = _is_edit_unlocked(row)
    from backend.services import edit_request_service as ers

    pending_edit_req = ers.pending_for_entity(db, "dr", str(row.id))
    can_decide = (
        bool(my_approval)
        and row.status in STATUS_DECIDE_ROLE
        and not edit_unlocked
        and pending_edit_req is None
    )
    can_td_scan = (
        row.status == "await_tech_dir"
        and not edit_unlocked
        and (row.creator_id == uid or user.get("role") in {"admin", "management"})
    )
    can_assign = (
        not edit_unlocked
        and pending_edit_req is None
        and row.status == "await_lead_designer"
        and bool(my_approval and my_approval.role in ASSIGN_ROLES)
    ) or (
        not edit_unlocked
        and row.status == "await_lead_designer"
        and user.get("role") in {"admin", "management"}
    )

    appendix_atts = _appendix_attachments(row)
    deliverables = _deliverable_attachments(row)

    cc = None
    if row.cost_code:
        cc_row = db.get(PrCostCode, row.cost_code)
        cc = pr_reg.cost_code_dict(cc_row) if cc_row else {"code": row.cost_code, "title": "", "label": row.cost_code}

    return {
        "id": str(row.id),
        "number": row.number,
        "project_name": row.project_name or "",
        "cost_code": row.cost_code or "",
        "cost_code_title": (cc or {}).get("title") or "",
        "cost_code_label": (cc or {}).get("label") or row.project_name or row.cost_code or "",
        "rev": row.rev or "",
        "has_appendix_a": bool(row.has_appendix_a),
        "spec_text": row.spec_text or "",
        "ncr_ref_text": row.ncr_ref_text or "",
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "lead_designer": _user_brief(row.lead_designer),
        "responsible_designer": _user_brief(row.responsible_designer),
        "configurator": _user_brief(row.configurator),
        "initiator_short_name": row.initiator_short_name or "",
        "revision_comment": row.revision_comment or "",
        "ncr_id": str(row.ncr_id) if row.ncr_id else None,
        "ncr": ncr_brief,
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "lines": [
            {
                "id": str(ln.id),
                "sort_order": ln.sort_order,
                "drawing_no": ln.drawing_no or "",
                "division": ln.division or "",
                "revision": ln.revision or "",
                "checked_note": ln.checked_note or "",
            }
            for ln in sorted(row.lines, key=lambda x: x.sort_order)
        ],
        "attachments": [
            {
                "id": str(att.id),
                "sort_order": att.sort_order,
                "original_name": att.original_name or "",
                "caption": att.caption or "",
                "kind": _attachment_kind(att),
                "url": f"/api/dr/{row.id}/attachments/{att.id}",
            }
            for att in sorted(appendix_atts, key=lambda x: x.sort_order)
        ],
        "deliverables": [
            {
                "id": str(att.id),
                "sort_order": att.sort_order,
                "original_name": att.original_name or "",
                "caption": att.caption or "",
                "kind": _attachment_kind(att),
                "url": f"/api/dr/{row.id}/deliverables/{att.id}",
            }
            for att in sorted(deliverables, key=lambda x: x.sort_order)
        ],
        "approvals": [
            {
                "id": str(a.id),
                "role": a.role,
                "role_label": ROLE_LABELS.get(a.role, a.role),
                "user": _user_brief(a.user),
                "status": a.status,
                "comment": a.comment or "",
                "decided_at": _fmt_dt(a.decided_at),
                "can_admin_reset": user.get("role") == "admin"
                and a.status == "approved"
                and row.status != "draft",
            }
            for a in sorted(
                row.approvals,
                key=lambda x: list(ROLE_LABELS).index(x.role) if x.role in ROLE_LABELS else 99,
            )
        ],
        "revisions": list_form_revisions(
            db,
            "dr",
            row.id,
            role_labels=ROLE_LABELS,
            hide_comments={a.comment for a in row.approvals if a.status == "revision" and a.comment},
        ),
        "can_edit": _can_edit_draft(db, user, row),
        "can_submit": _can_submit_draft(db, user, row),
        "can_finish_edit": _can_edit_initiator_unlocked(db, user, row) and row.status != "draft",
        "can_finish_responsible_edit": _can_finish_responsible_edit(db, user, row),
        "initiator_edit_unlocked_at": (
            row.initiator_edit_unlocked_at.isoformat() if row.initiator_edit_unlocked_at else None
        ),
        "responsible_edit_unlocked_at": (
            row.responsible_edit_unlocked_at.isoformat() if row.responsible_edit_unlocked_at else None
        ),
        "edit_restart_required": dr_has_approved_steps(row),
        "can_decide": can_decide,
        "can_td_scan_upload": can_td_scan,
        "has_td_scan": bool(row.td_scan_path),
        "td_scan_name": row.td_scan_name or "",
        "can_assign_responsible": can_assign,
        "can_edit_app_b": _can_edit_app_b(db, user, row),
        "can_submit_app_b": _can_edit_app_b(db, user, row) and row.responsible_edit_unlocked_at is None,
        "can_upload_deliverables": _can_edit_app_b(db, user, row),
        "can_confirm_initiator": (
            not edit_unlocked
            and row.status == "await_initiator"
            and (row.creator_id == uid or user.get("role") in {"admin", "management"})
        ),
        "can_return_app_b": (
            not edit_unlocked
            and row.status == "await_initiator"
            and (row.creator_id == uid or user.get("role") in {"admin", "management"})
        ),
        "my_pending": inbox_pending,
        "my_pending_step": inbox_pending_step,
        "can_close": False,
        "can_export": True,
        "my_approval_role": my_approval.role if my_approval else None,
        "can_delete": user.get("role") == "admin",
        "edit_request": _dr_edit_request_flags(db, user, row),
    }


def _dr_edit_request_flags(db: Session, user: dict[str, Any], row: DrRequest) -> dict[str, Any]:
    from backend.services import edit_request_service as ers

    return ers.edit_flags(db, user, "dr", str(row.id))


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "can_access_nav": can_access_dr(db, user),
        "can_create": can_create_dr(db, user),
        "status_labels": STATUS_LABELS,
        "role_labels": ROLE_LABELS,
        "design_candidates": list_design_candidates(db),
        "cost_codes": pr_reg.list_cost_codes(db, user, active_only=True),
        "tech_projects": tech_proj.list_projects_for_meta(db, user),
    }


def list_drs(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_dr(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к ЗР КТД")
    rows = db.scalars(
        select(DrRequest)
        .options(
            joinedload(DrRequest.creator),
            joinedload(DrRequest.lead_designer),
            joinedload(DrRequest.responsible_designer),
            selectinload(DrRequest.lines),
            selectinload(DrRequest.attachments),
            selectinload(DrRequest.approvals).joinedload(DrApproval.user),
        )
        .order_by(DrRequest.updated_at.desc())
    ).unique().all()
    return [_dr_dict(db, user, row) for row in rows if _can_view(db, user, row)]


def _dr_inbox_pending(user: dict[str, Any], row: DrRequest) -> tuple[bool, str | None]:
    """Карточка «ждёт вас» — только у назначенного исполнителя шага."""
    uid = uuid.UUID(user["id"])
    if row.status == "draft" and row.creator_id == uid:
        return True, "Черновик / доработка"
    if row.status == "await_tech_dir" and row.creator_id == uid:
        return True, "Печать / скан техдира"
    if row.status == "await_responsible" and row.responsible_designer_id == uid:
        return True, "Заполнить приложение B"
    if row.status == "await_initiator" and row.creator_id == uid:
        return True, "Подтверждение технологом"
    mine = _pending_for_user(row, uid)
    if not mine:
        mine = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)
    if mine and row.status in STATUS_DECIDE_ROLE:
        return True, ROLE_LABELS.get(mine.role, mine.role)
    if mine and row.status in {"await_lead_review", "await_configurator"}:
        return True, ROLE_LABELS.get(mine.role, mine.role)
    return False, None


def list_drs_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Лёгкий список ЗР КТД для дашборда: без 403, с my_pending по этапу."""
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(DrRequest)
        .options(
            joinedload(DrRequest.creator),
            joinedload(DrRequest.lead_designer),
            joinedload(DrRequest.responsible_designer),
            selectinload(DrRequest.approvals).joinedload(DrApproval.user),
        )
        .order_by(DrRequest.updated_at.desc())
        .limit(400)
    ).unique().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        pending, step = _dr_inbox_pending(user, row)
        items.append(
            {
                "kind": "dr",
                "id": str(row.id),
                "number": row.number,
                "title": f"ЗР КТД {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "ЗР КТД",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "my_pending": pending,
                "my_pending_step": step,
                "initiator_name": row.initiator_short_name or _short(row.creator),
                "project_name": row.project_name or "",
                "cost_code": row.cost_code or "",
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_dr(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _dr_dict(db, user, row)


def _apply_cost_code(db: Session, row: DrRequest, code: Any) -> None:
    resolved = prs.require_active_cost_code(db, code)
    cc = db.get(PrCostCode, resolved)
    row.cost_code = resolved
    if cc and (cc.title or "").strip():
        row.project_name = f"{cc.code} — {cc.title}".strip()[:256]
    else:
        row.project_name = resolved[:256]


def _apply_project(db: Session, row: DrRequest, body: dict[str, Any]) -> None:
    if tech_proj.apply_from_body(db, row, body) is not None:
        return
    if body.get("cost_code"):
        _apply_cost_code(db, row, body.get("cost_code"))


def normalize_dr_number(raw: str | None) -> str:
    s = (raw or "").strip().upper().replace(" ", "")
    if not s:
        return ""
    if s.startswith("DR-WT-"):
        s = s[6:]
    elif s.startswith("DR-"):
        s = s[3:]
    elif s.startswith("DR"):
        s = s[2:].lstrip("-")
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    if len(digits) > 5:
        digits = digits[-5:]
    return digits.zfill(5)


def format_dr_number(raw: str | None) -> str:
    digits = normalize_dr_number(raw)
    return f"DR-{digits}" if digits else (raw or "").strip()


def _validate_number(db: Session, number: str, exclude_id: uuid.UUID | None = None) -> str:
    formatted = format_dr_number(number)
    if not formatted or not re.fullmatch(r"DR-\d{5}", formatted):
        raise HTTPException(status_code=400, detail="Укажите номер ЗР КТД (например DR-00001)")
    digits = normalize_dr_number(formatted)
    q = select(DrRequest)
    if exclude_id:
        q = q.where(DrRequest.id != exclude_id)
    for existing in db.scalars(q).all():
        if normalize_dr_number(existing.number) == digits:
            raise HTTPException(status_code=400, detail="ЗР КТД с таким номером уже есть")
    return formatted


def _sync_ncr_ecp(db: Session, ncr_id: uuid.UUID, number: str) -> None:
    ncr = db.get(NcrReport, ncr_id)
    if ncr:
        ncr.disp_ecp = "yes"
        ncr.disp_ecp_doc = number


def create_dr(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_dr(db, user):
        raise HTTPException(status_code=403, detail="Создавать ЗР КТД могут технологи и сотрудники ОТК")
    uid = uuid.UUID(user["id"])
    creator = db.get(User, uid)
    number = _validate_number(db, body.get("number") or "")

    ncr_id = None
    raw_ncr = body.get("ncr_id")
    if raw_ncr:
        try:
            ncr_id = uuid.UUID(str(raw_ncr))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный NCR") from exc
        ncr = db.get(NcrReport, ncr_id)
        if not ncr:
            raise HTTPException(status_code=404, detail="NCR не найден")
        existing = db.scalar(select(DrRequest).where(DrRequest.ncr_id == ncr_id))
        if existing:
            raise HTTPException(status_code=400, detail=f"К этому NCR уже привязан ЗР КТД {existing.number}")

    ncr_ref_text = _clean(body.get("ncr_ref_text"), 128)
    if not ncr_ref_text and ncr_id:
        ncr = db.get(NcrReport, ncr_id)
        if ncr:
            ncr_ref_text = ncr.display_number or ""

    row = DrRequest(
        number=number,
        project_name="",
        rev=_clean(body.get("rev"), 64),
        has_appendix_a=bool(body.get("has_appendix_a")),
        spec_text=_clean(body.get("spec_text")),
        ncr_ref_text=ncr_ref_text,
        status="draft",
        creator_id=uid,
        ncr_id=ncr_id,
        initiator_short_name=_short(creator),
    )
    if (
        body.get("tech_project_id")
        or body.get("cost_code")
        or body.get("project_name")
        or body.get("project_names")
        or body.get("tech_project_ids")
        or body.get("project_name_extra")
    ):
        _apply_project(db, row, body)
    else:
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    db.add(row)
    db.flush()

    if body.get("seed_line", True):
        db.add(DrLine(dr_id=row.id, sort_order=1))

    if ncr_id and body.get("sync_ncr_doc"):
        _sync_ncr_ecp(db, ncr_id, number)

    db.commit()
    return get_dr(db, user, row.id)


def update_dr(db: Session, user: dict[str, Any], dr_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    if "number" in body:
        row.number = _validate_number(db, body.get("number") or "", exclude_id=row.id)
    if (
        "tech_project_id" in body
        or "project_name" in body
        or "project_names" in body
        or "tech_project_ids" in body
        or "project_name_extra" in body
        or "cost_code" in body
    ):
        _apply_project(db, row, body)
    if "rev" in body:
        row.rev = _clean(body.get("rev"), 64)
    if "has_appendix_a" in body:
        # Снять галочку при загруженных файлах нельзя — иначе приложение исчезнет из Word,
        # оставшись в карточке. Чтобы убрать приложение, файлы нужно удалить.
        row.has_appendix_a = bool(body.get("has_appendix_a")) or bool(_appendix_attachments(row))
    if "spec_text" in body:
        row.spec_text = _clean(body.get("spec_text"))
    if "ncr_ref_text" in body:
        row.ncr_ref_text = _clean(body.get("ncr_ref_text"), 128)
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def add_line(db: Session, user: dict[str, Any], dr_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="Строки приложения B редактирует ответственный конструктор")
    body = body or {}
    max_sort = max((ln.sort_order for ln in row.lines), default=0)
    db.add(
        DrLine(
            dr_id=row.id,
            sort_order=max_sort + 1,
            drawing_no=_clean(body.get("drawing_no"), 256),
            division=_clean(body.get("division"), 128),
            revision=_clean(body.get("revision"), 64),
            checked_note=_clean(body.get("checked_note"), 256),
        )
    )
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def update_line(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, line_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="Строки приложения B редактирует ответственный конструктор")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    if "drawing_no" in body:
        line.drawing_no = _clean(body.get("drawing_no"), 256)
    if "division" in body:
        line.division = _clean(body.get("division"), 128)
    if "revision" in body:
        line.revision = _clean(body.get("revision"), 64)
    if "checked_note" in body:
        line.checked_note = _clean(body.get("checked_note"), 256)
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def delete_line(db: Session, user: dict[str, Any], dr_id: uuid.UUID, line_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="Строки приложения B редактирует ответственный конструктор")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    db.delete(line)
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def add_attachment(
    db: Session,
    user: dict[str, Any],
    dr_id: uuid.UUID,
    file: UploadFile,
    *,
    caption: str = "",
) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Вложения можно добавлять только в черновике")
    dest = DR_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=DR_MAX_BYTES)
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Приложение A: PNG, JPG, WEBP или GIF")
    max_sort = max((a.sort_order for a in row.attachments), default=0)
    db.add(
        DrAttachment(
            dr_id=row.id,
            sort_order=max_sort + 1,
            path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
            original_name=(original_name or path.name)[:256],
            caption=_clean(caption, 512),
            kind="appendix_a",
        )
    )
    # Загруженный файл — это и есть приложение A: флаг не должен отставать от файлов,
    # иначе выгрузка в Word молча пропустит картинки.
    row.has_appendix_a = True
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def delete_attachment(db: Session, user: dict[str, Any], dr_id: uuid.UUID, att_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Вложения можно удалять только в черновике")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if _attachment_kind(att) != "appendix_a":
        raise HTTPException(status_code=400, detail="Удалять здесь можно только изображения приложения A")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.flush()
    row.has_appendix_a = any(a.id != att_id for a in _appendix_attachments(row))
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def get_attachment_path(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, att_id: uuid.UUID
) -> tuple[Path, str]:
    row = _load_dr(db, dr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if _attachment_kind(att) != "appendix_a":
        raise HTTPException(status_code=400, detail="Файл не относится к приложению A")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.original_name or path.name


def add_deliverable(
    db: Session,
    user: dict[str, Any],
    dr_id: uuid.UUID,
    file: UploadFile,
    *,
    caption: str = "",
) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="PDF загружает ответственный конструктор на этапе заполнения")
    dest = DR_DIR / str(row.id) / "pdf"
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=DR_MAX_BYTES)
    if path.suffix.lower() not in PDF_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Допускаются только PDF-файлы")
    max_sort = max((a.sort_order for a in row.attachments), default=0)
    db.add(
        DrAttachment(
            dr_id=row.id,
            sort_order=max_sort + 1,
            path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
            original_name=(original_name or path.name)[:256],
            caption=_clean(caption, 512),
            kind="deliverable_pdf",
        )
    )
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def delete_deliverable(db: Session, user: dict[str, Any], dr_id: uuid.UUID, att_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="PDF удаляет ответственный конструктор на этапе заполнения")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att or _attachment_kind(att) != "deliverable_pdf":
        raise HTTPException(status_code=404, detail="PDF не найден")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    row.updated_at = _now()
    db.commit()
    return get_dr(db, user, dr_id)


def get_deliverable_path(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, att_id: uuid.UUID
) -> tuple[Path, str]:
    row = _load_dr(db, dr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att or _attachment_kind(att) != "deliverable_pdf":
        raise HTTPException(status_code=404, detail="PDF не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.original_name or path.name


def _clear_approvals(db: Session, row: DrRequest) -> None:
    for a in list(row.approvals):
        db.delete(a)
    db.flush()


def _create_pending(db: Session, row: DrRequest, role: str, approver: User) -> DrApproval:
    approval = DrApproval(dr_id=row.id, role=role, user_id=approver.id, status="pending")
    db.add(approval)
    return approval


def _ensure_pending(
    db: Session,
    row: DrRequest,
    role: str,
    approver: User,
    *,
    comment: str | None = None,
) -> DrApproval:
    """Повторно открыть существующий этап согласования (после доработки)."""
    existing = next((a for a in row.approvals if a.role == role), None)
    if existing:
        existing.user_id = approver.id
        existing.status = "pending"
        existing.comment = comment
        existing.decided_at = None
        return existing
    return _create_pending(db, row, role, approver)


def finish_dr_edit(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> dict[str, Any]:
    """После правок без перезапуска маршрута — продолжить согласование с текущего шага."""
    row = _load_dr(db, dr_id)
    if _can_finish_responsible_edit(db, user, row):
        return finish_responsible_dr_edit(db, user, dr_id)
    if not _can_edit_initiator_unlocked(db, user, row):
        raise HTTPException(status_code=403, detail="Завершить редактирование может только технолог после одобрения админа")
    if row.status == "draft":
        raise HTTPException(status_code=400, detail="Черновик отправляется на согласование кнопкой «На согласование»")
    pending = next((a for a in row.approvals if a.status == "pending"), None)
    row.initiator_edit_unlocked_at = None
    row.revision_comment = None
    row.updated_at = _now()
    if pending and pending.user_id:
        notify(
            db,
            user_id=pending.user_id,
            ntype="dr",
            title=f"{row.number}: согласование ЗР КТД",
            body="Технолог внёс правки. Требуется ваше решение.",
            entity_type="dr",
            entity_id=str(row.id),
        )
    db.commit()
    return get_dr(db, user, dr_id)


def finish_responsible_dr_edit(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> dict[str, Any]:
    """Ответственный конструктор завершил правку PDF — снова на согласование ведущему."""
    row = _load_dr(db, dr_id)
    if not _can_finish_responsible_edit(db, user, row):
        raise HTTPException(status_code=403, detail="Завершить редактирование может только ответственный конструктор")
    if not _deliverable_attachments(row):
        raise HTTPException(status_code=400, detail="Загрузите хотя бы один PDF-файл чертежа")
    reviewer = dr_lead_reviewer_for_row(db, row)
    row.responsible_edit_unlocked_at = None
    row.status = "await_lead_review"
    row.revision_comment = None
    row.updated_at = _now()
    notify(
        db,
        user_id=reviewer.id,
        ntype="dr",
        title=f"{row.number}: согласование ведущего конструктора",
        body="Ответственный конструктор дополнил PDF. Требуется ваше согласование.",
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    return get_dr(db, user, dr_id)


def submit_dr(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_submit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только черновик")
    if not row.number:
        raise HTTPException(status_code=400, detail="Укажите номер ЗР КТД")
    if not (row.project_name or "").strip():
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    if row.has_appendix_a and not _appendix_attachments(row):
        raise HTTPException(status_code=400, detail="Добавьте изображения приложения A")

    _clear_approvals(db, row)
    pm = _resolve_pm(db)
    _create_pending(db, row, "pm", pm)
    notify(
        db,
        user_id=pm.id,
        ntype="dr",
        title=f"{row.number}: согласование ЗР КТД",
        body="Требуется согласование проектного менеджера.",
        entity_type="dr",
        entity_id=str(row.id),
    )

    row.status = "await_pm"
    row.submitted_at = _now()
    row.revision_comment = None
    row.initiator_edit_unlocked_at = None
    row.updated_at = _now()
    if row.ncr_id:
        _sync_ncr_ecp(db, row.ncr_id, row.number)
    db.commit()
    return get_dr(db, user, dr_id)


def decide_dr(
    db: Session,
    user: dict[str, Any],
    dr_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
    responsible_id: Any = None,
) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if _is_edit_unlocked(row):
        raise HTTPException(status_code=409, detail="Согласование приостановлено: документ на редактировании")
    from backend.services import edit_request_service as ers

    if ers.pending_for_entity(db, "dr", str(row.id)):
        raise HTTPException(status_code=409, detail="Согласование приостановлено: ожидается решение по запросу на редактирование")
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        raise HTTPException(status_code=400, detail="ЗР КТД не на этапе согласования")
    uid = uuid.UUID(user["id"])
    decision = (decision or "").strip().lower()
    if decision not in {"approved", "revision"}:
        raise HTTPException(status_code=400, detail="decision: approved | revision")

    mine = _pending_for_user(row, uid)
    if not mine and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Нет задачи на согласование")
    if not mine:
        pending_roles = ASSIGN_ROLES if role == "lead_assign" else {role}
        mine = next((a for a in row.approvals if a.role in pending_roles and a.status == "pending"), None)
        if not mine:
            raise HTTPException(status_code=400, detail="Нет ожидающего согласования")

    mine.status = decision
    mine.comment = _clean(comment) or None
    mine.decided_at = _now()
    row.updated_at = _now()

    if decision == "revision":
        log_form_revision(
            db,
            actor=user,
            entity_type="dr",
            entity_id=str(row.id),
            role=mine.role,
            role_label=ROLE_LABELS.get(mine.role, mine.role),
            comment=mine.comment or "",
        )
        if role == "lead_review":
            row.status = "await_responsible"
            row.revision_comment = mine.comment or "На доработку: ведущий конструктор"
            resp = db.get(User, row.responsible_designer_id) if row.responsible_designer_id else None
            resp_approval = next((a for a in row.approvals if a.role == "responsible"), None)
            if resp_approval:
                resp_approval.status = "pending"
                resp_approval.comment = mine.comment
                resp_approval.decided_at = None
            elif resp:
                _ensure_pending(db, row, "responsible", resp, comment=mine.comment)
            if row.responsible_designer_id:
                notify(
                    db,
                    user_id=row.responsible_designer_id,
                    ntype="dr",
                    title=f"{row.number}: доработка",
                    body=row.revision_comment,
                    entity_type="dr",
                    entity_id=str(row.id),
                )
            db.commit()
            return get_dr(db, user, dr_id)
        if role == "configurator":
            row.status = "await_responsible"
            row.revision_comment = mine.comment or "На доработку: конфигуратор"
            resp = db.get(User, row.responsible_designer_id) if row.responsible_designer_id else None
            resp_approval = next((a for a in row.approvals if a.role == "responsible"), None)
            if resp_approval:
                resp_approval.status = "pending"
                resp_approval.comment = mine.comment
                resp_approval.decided_at = None
            elif resp:
                _ensure_pending(db, row, "responsible", resp, comment=mine.comment)
            if row.responsible_designer_id:
                notify(
                    db,
                    user_id=row.responsible_designer_id,
                    ntype="dr",
                    title=f"{row.number}: доработка",
                    body=row.revision_comment,
                    entity_type="dr",
                    entity_id=str(row.id),
                )
            db.commit()
            return get_dr(db, user, dr_id)
        row.status = "draft"
        row.revision_comment = mine.comment or f"На доработку: {ROLE_LABELS.get(mine.role, mine.role)}"
        notify(
            db,
            user_id=row.creator_id,
            ntype="dr",
            title=f"{row.number}: возвращено на доработку",
            body=row.revision_comment,
            entity_type="dr",
            entity_id=str(row.id),
        )
        db.commit()
        return get_dr(db, user, dr_id)

    if role in ASSIGN_ROLES:
        if not responsible_id:
            raise HTTPException(status_code=400, detail="Укажите ответственного конструктора (responsible_id)")
        try:
            resp_id = uuid.UUID(str(responsible_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный ответственный конструктор") from exc
        resp = db.get(User, resp_id)
        if not resp or not resp.is_active:
            raise HTTPException(status_code=400, detail="Ответственный конструктор не найден")
        design_id = _design_dept_id(db)
        if not _is_designer_user(resp, design_id) and user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=400, detail="Ответственный должен быть конструктором")
        row.lead_designer_id = mine.user_id
        row.responsible_designer_id = resp_id
        row.status = "await_responsible"
        _create_pending(db, row, "responsible", resp)
        notify(
            db,
            user_id=resp_id,
            ntype="dr",
            title=f"{row.number}: заполните приложение B",
            body="Заполните строки, загрузите PDF и отправьте на согласование ведущему конструктору.",
            entity_type="dr",
            entity_id=str(row.id),
        )
        db.commit()
        return get_dr(db, user, dr_id)

    if role == "lead_review":
        row.status = "await_initiator"
        _ensure_pending(db, row, "initiator_confirm", row.creator)
        notify(
            db,
            user_id=row.creator_id,
            ntype="dr",
            title=f"{row.number}: подтверждение технолога",
            body="Ведущий конструктор согласовал. Проверьте комплект и подтвердите передачу конфигуратору.",
            entity_type="dr",
            entity_id=str(row.id),
        )
        db.commit()
        return get_dr(db, user, dr_id)

    if role == "configurator":
        row.status = "closed"
        row.closed_at = _now()
        if row.responsible_designer_id:
            notify(
                db,
                user_id=row.responsible_designer_id,
                ntype="dr",
                title=f"{row.number}: ЗР КТД закрыт",
                body="Конфигуратор принял комплект. ЗР КТД закрыт.",
                entity_type="dr",
                entity_id=str(row.id),
            )
        if row.creator_id:
            notify(
                db,
                user_id=row.creator_id,
                ntype="dr",
                title=f"{row.number}: ЗР КТД закрыт",
                body="Конфигуратор принял комплект. ЗР КТД закрыт.",
                entity_type="dr",
                entity_id=str(row.id),
            )
        db.commit()
        return get_dr(db, user, dr_id)

    next_status = NEXT_STATUS.get(role)
    if not next_status:
        raise HTTPException(status_code=400, detail="Неизвестный этап согласования")

    row.status = next_status
    if role == "pm":
        approver = _resolve_tech_dir(db)
        _create_pending(db, row, "tech_dir", approver)
        notify(
            db,
            user_id=row.creator_id,
            ntype="dr",
            title=f"{row.number}: печать и подпись техдира",
            body="Скачайте Word, отнесите на подпись техдиру и загрузите скан в WireFlow.",
            entity_type="dr",
            entity_id=str(row.id),
        )
        notify(
            db,
            user_id=approver.id,
            ntype="dr",
            title=f"{row.number}: ожидает подпись на бумаге",
            body="Инициатор принесёт документ на подпись технического директора.",
            entity_type="dr",
            entity_id=str(row.id),
        )

    db.commit()
    return get_dr(db, user, dr_id)


def upload_td_scan(db: Session, user: dict[str, Any], dr_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    """Инициатор загружает скан с подписью техдира → дальше главный конструктор."""
    row = _load_dr(db, dr_id)
    uid = uuid.UUID(user["id"])
    if row.status != "await_tech_dir":
        raise HTTPException(status_code=400, detail="Скан принимают на этапе подписи техдира")
    if not (row.creator_id == uid or user.get("role") in {"admin", "management"}):
        raise HTTPException(status_code=403, detail="Скан загружает инициатор документа")

    dest = DR_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=DR_MAX_BYTES)
    if path.suffix.lower() not in TD_SCAN_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Скан: PDF, PNG, JPG, WEBP или GIF")
    if row.td_scan_path:
        remove_file(ROOT_DIR / row.td_scan_path)
    row.td_scan_path = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    row.td_scan_name = (original_name or path.name)[:256]

    td = next((a for a in row.approvals if a.role == "tech_dir" and a.status == "pending"), None)
    if td:
        td.status = "approved"
        td.comment = "Подпись на бумаге, скан загружен инициатором"
        td.decided_at = _now()

    approver = _resolve_lead_designer(db)
    row.lead_designer_id = approver.id
    row.status = "await_lead_designer"
    row.updated_at = _now()
    _create_pending(db, row, "lead_assign", approver)
    notify(
        db,
        user_id=approver.id,
        ntype="dr",
        title=f"{row.number}: назначение ответственного",
        body="Скан подписи техдира загружен. Назначьте ответственного конструктора.",
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(row.id, path, row.td_scan_name or path.name, row.number)
    return get_dr(db, user, dr_id)


def get_td_scan_path(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> tuple[Path, str]:
    row = _load_dr(db, dr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not row.td_scan_path:
        raise HTTPException(status_code=404, detail="Скан не загружен")
    path = ROOT_DIR / row.td_scan_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл скана не найден")
    return path, row.td_scan_name or path.name


def submit_app_b(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    if not _can_edit_app_b(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить приложение B может ответственный конструктор")
    filled = [ln for ln in row.lines if (ln.drawing_no or "").strip()]
    if not filled:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну строку с номером чертежа")
    if not _deliverable_attachments(row):
        raise HTTPException(status_code=400, detail="Загрузите хотя бы один PDF-файл чертежа")

    resp_approval = next((a for a in row.approvals if a.role == "responsible"), None)
    if resp_approval:
        resp_approval.status = "approved"
        resp_approval.decided_at = _now()

    reviewer = _resolve_lead_reviewer(db)
    _ensure_pending(db, row, "lead_review", reviewer)
    row.status = "await_lead_review"
    row.updated_at = _now()
    notify(
        db,
        user_id=reviewer.id,
        ntype="dr",
        title=f"{row.number}: согласование ведущего конструктора",
        body="Ответственный конструктор заполнил приложение B и загрузил PDF. Требуется ваше согласование.",
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    return get_dr(db, user, dr_id)


def initiator_confirm(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, comment: str = ""
) -> dict[str, Any]:
    """Технолог подтверждает комплект и передаёт конфигуратору."""
    row = _load_dr(db, dr_id)
    uid = uuid.UUID(user["id"])
    if row.status != "await_initiator":
        raise HTTPException(status_code=400, detail="Подтвердить можно только на этапе технолога")
    if row.creator_id != uid and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Подтверждает технолог (инициатор)")

    confirm_approval = next(
        (a for a in row.approvals if a.role in {"initiator_confirm", "initiator_close"}),
        None,
    )
    if confirm_approval:
        confirm_approval.status = "approved"
        confirm_approval.comment = _clean(comment) or None
        confirm_approval.decided_at = _now()
    else:
        db.add(
            DrApproval(
                dr_id=row.id,
                role="initiator_confirm",
                user_id=uid,
                status="approved",
                comment=_clean(comment) or None,
                decided_at=_now(),
            )
        )

    cfg = _resolve_configurator(db)
    row.configurator_id = cfg.id
    row.status = "await_configurator"
    row.updated_at = _now()
    _ensure_pending(db, row, "configurator", cfg)
    notify(
        db,
        user_id=cfg.id,
        ntype="dr",
        title=f"{row.number}: комплект у конфигуратора",
        body="Технолог подтвердил комплект. Требуется приём конфигуратором.",
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    return get_dr(db, user, dr_id)


def initiator_close(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, comment: str = ""
) -> dict[str, Any]:
    """Совместимость: /close перенаправляет на подтверждение технологом."""
    return initiator_confirm(db, user, dr_id, comment=comment)


def initiator_return_app_b(
    db: Session, user: dict[str, Any], dr_id: uuid.UUID, comment: str = ""
) -> dict[str, Any]:
    row = _load_dr(db, dr_id)
    uid = uuid.UUID(user["id"])
    if row.status != "await_initiator":
        raise HTTPException(status_code=400, detail="Вернуть можно только на этапе инициатора")
    if row.creator_id != uid and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Возвращает инициатор")
    if not row.responsible_designer_id:
        raise HTTPException(status_code=400, detail="Не назначен ответственный конструктор")

    msg = _clean(comment) or "Приложение B требует доработки"
    row.revision_comment = msg
    row.status = "await_responsible"
    row.updated_at = _now()

    close_approval = next(
        (a for a in row.approvals if a.role in {"initiator_confirm", "initiator_close"}),
        None,
    )
    if close_approval:
        close_approval.status = "revision"
        close_approval.comment = msg
        close_approval.decided_at = _now()

    lead_review = next((a for a in row.approvals if a.role == "lead_review"), None)
    if lead_review and lead_review.status == "approved":
        lead_review.status = "pending"
        lead_review.comment = msg
        lead_review.decided_at = None

    resp_approval = next((a for a in row.approvals if a.role == "responsible"), None)
    if resp_approval:
        resp_approval.status = "pending"
        resp_approval.comment = msg
        resp_approval.decided_at = None
    else:
        resp = db.get(User, row.responsible_designer_id)
        if resp:
            _ensure_pending(db, row, "responsible", resp, comment=msg)

    notify(
        db,
        user_id=row.responsible_designer_id,
        ntype="dr",
        title=f"{row.number}: доработка приложения B",
        body=msg,
        entity_type="dr",
        entity_id=str(row.id),
    )
    db.commit()
    return get_dr(db, user, dr_id)


def linked_dr_for_ncr(db: Session, ncr_id: uuid.UUID) -> DrRequest | None:
    return db.scalars(
        select(DrRequest)
        .where(DrRequest.ncr_id == ncr_id)
        .options(
            joinedload(DrRequest.creator),
            joinedload(DrRequest.lead_designer),
            joinedload(DrRequest.responsible_designer),
            selectinload(DrRequest.lines),
            selectinload(DrRequest.attachments),
            selectinload(DrRequest.approvals).joinedload(DrApproval.user),
        )
        .order_by(DrRequest.created_at.desc())
    ).unique().first()


def linked_dr_brief(db: Session, ncr_id: uuid.UUID) -> dict[str, Any] | None:
    row = linked_dr_for_ncr(db, ncr_id)
    if not row:
        return None
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "is_closed": row.status == "closed",
    }


def _unique_row_cells(row) -> list[_Cell]:
    seen: set[int] = set()
    out: list[_Cell] = []
    for cell in row.cells:
        eid = id(cell._tc)
        if eid in seen:
            continue
        seen.add(eid)
        out.append(cell)
    return out


def _replace_joined_text(el, replacements: dict[str, str]) -> None:
    """Плейсхолдер в Word часто разрезан по run'ам (DR-WT- + 0000*)."""
    nodes = list(el.iter(qn("w:t")))
    if not nodes:
        return
    joined = "".join(n.text or "" for n in nodes)
    new = joined
    for old, val in replacements.items():
        if old and old in new:
            new = new.replace(old, val)
    if new != joined:
        nodes[0].text = new
        for n in nodes[1:]:
            n.text = ""


def _set_cell_text(cell: _Cell, text: str) -> None:
    text = text or ""
    paragraphs = cell.paragraphs
    if not paragraphs:
        cell.text = text
        return
    p0 = paragraphs[0]
    if p0.runs:
        p0.runs[0].text = text
        for r in p0.runs[1:]:
            r.text = ""
    else:
        p0.add_run(text)
    for p in paragraphs[1:]:
        for r in p.runs:
            r.text = ""


def _set_cell_vertical_center(cell: _Cell) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    v_align = tc_pr.find(qn("w:vAlign"))
    if v_align is None:
        v_align = OxmlElement("w:vAlign")
        tc_pr.append(v_align)
    v_align.set(qn("w:val"), "center")


def _set_cell_text_centered(cell: _Cell, text: str) -> None:
    _set_cell_text(cell, text)
    for p in cell.paragraphs:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_cell_vertical_center(cell)


def _cell_text(cell: _Cell) -> str:
    return (cell.text or "").strip()


def _set_sdt_checkbox_in_cell(cell: _Cell, checked: bool) -> None:
    mark = "☑" if checked else "☐"
    for sdt in cell._tc.iter(qn("w:sdt")):
        for t in sdt.iter(qn("w:t")):
            t.text = mark


def _dr_number_replacements(number: str) -> dict[str, str]:
    return {
        "DR-WT- 0000*": number,
        "DR-WT-0000*": number,
        "DR-WT-0000": number,
        "DR-WT- 0000": number,
        "DR-0000*": number,
        "DR-00000": number,
    }


def _fill_header(doc: Document, row: DrRequest) -> None:
    number = format_dr_number(row.number)
    project = (row.project_name or "").strip()
    rev = (row.rev or "").strip()
    replacements = _dr_number_replacements(number)
    for section in doc.sections:
        header = section.header
        for p in header.paragraphs:
            _replace_joined_text(p._p, replacements)
        for table in header.tables:
            for trow in table.rows:
                for cell in _unique_row_cells(trow):
                    _replace_joined_text(cell._tc, replacements)
            if len(table.rows) < 2:
                continue
            logical = _unique_row_cells(table.rows[1])
            if project and len(logical) >= 3:
                _set_cell_text_centered(logical[2], project)
            if rev and len(logical) >= 4:
                _set_cell_text_centered(logical[3], rev)
            if number and len(logical) >= 5:
                _set_cell_text_centered(logical[4], number)
            elif number and logical:
                last = logical[-1]
                joined = (last.text or "").strip()
                if "DR" in joined or "0000" in joined or not joined:
                    _set_cell_text_centered(last, number)


def _add_picture_fit(cell: _Cell, image_path: Path, max_width_cm: float = 14.0, max_height_cm: float = 6.5) -> None:
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    try:
        from PIL import Image

        with Image.open(image_path) as im:
            w_px, h_px = im.size
        width_cm = w_px / 96 * 2.54
        height_cm = h_px / 96 * 2.54
        scale = min(max_width_cm / max(width_cm, 0.01), max_height_cm / max(height_cm, 0.01), 1.0)
        run.add_picture(str(image_path), width=Cm(width_cm * scale))
    except Exception:
        run.add_picture(str(image_path), width=Cm(max_width_cm))


def _ensure_line_rows(table: Table, data_start: int, count: int, stop_before: int) -> None:
    available = max(0, stop_before - data_start)
    need = count - available
    if need <= 0:
        return
    template_row = table.rows[data_start]
    insert_before = table.rows[stop_before]._tr if stop_before < len(table.rows) else None
    for _ in range(need):
        new_tr = copy.deepcopy(template_row._tr)
        for tc in new_tr.iter(qn("w:t")):
            tc.text = ""
        if insert_before is not None:
            insert_before.addprevious(new_tr)
        else:
            table._tbl.append(new_tr)


def _remove_row_level_sdts(row) -> None:
    """В шаблоне DR в строке инициатора SDT висит прямо на <w:tr> — сдвигает колонки."""
    tr = row._tr
    for child in list(tr):
        if child.tag == qn("w:sdt"):
            tr.remove(child)


def _clear_tc_text(tc) -> None:
    for t in tc.iter(qn("w:t")):
        t.text = ""


def _repair_approval_data_row(data_row, header_row) -> None:
    """В шаблоне строка инициатора (row 3) без первой ячейки ФИО — ломает сетку колонок."""
    _remove_row_level_sdts(data_row)
    tr = data_row._tr
    need = len(header_row._tr.tc_lst)
    if len(tr.tc_lst) >= need:
        return
    ref_tcs = header_row._tr.tc_lst
    while len(tr.tc_lst) < need:
        new_tc = copy.deepcopy(ref_tcs[0])
        _clear_tc_text(new_tc)
        tr.insert(0, new_tc)


def _approval_row_cells(table: Table, row_idx: int) -> list[_Cell]:
    row = table.rows[row_idx]
    return [_Cell(tc, table) for tc in row._tr.tc_lst]


def _enable_update_fields_on_open(doc: Document) -> None:
    settings_el = doc.settings.element
    upd = settings_el.find(qn("w:updateFields"))
    if upd is None:
        upd = OxmlElement("w:updateFields")
        settings_el.append(upd)
    upd.set(qn("w:val"), "true")


def _build_numpages_field_runs(page_field_runs: list) -> list:
    out = []
    for run in page_field_runs:
        new_run = copy.deepcopy(run)
        instr = new_run.find(qn("w:instrText"))
        if instr is not None:
            instr.text = " NUMPAGES "
        for t in new_run.iter(qn("w:t")):
            if (t.text or "").strip().isdigit():
                t.text = "1"
        out.append(new_run)
    return out


def _inject_numpages_in_footer_root(root) -> None:
    for p in root.iter(qn("w:p")):
        runs = [c for c in p if c.tag == qn("w:r")]
        joined = "".join("".join(t.text or "" for t in r.iter(qn("w:t"))) for r in runs)
        if "Page" not in joined or " of " not in joined:
            continue
        page_field_runs: list = []
        in_field = False
        for r in runs:
            fld = r.find(qn("w:fldChar"))
            instr = r.find(qn("w:instrText"))
            if fld is not None and fld.get(qn("w:fldCharType")) == "begin":
                in_field = True
                page_field_runs = [r]
                continue
            if in_field:
                page_field_runs.append(r)
                if fld is not None and fld.get(qn("w:fldCharType")) == "end":
                    break
        of_run = None
        total_run = None
        for i, r in enumerate(runs):
            txt = "".join(t.text or "" for t in r.iter(qn("w:t")))
            if txt.strip() == "of" or txt.strip() == " of " or " of " in txt:
                of_run = r
                if i + 1 < len(runs):
                    nxt = runs[i + 1]
                    nxt_txt = "".join(t.text or "" for t in nxt.iter(qn("w:t")))
                    if nxt_txt.strip().isdigit() and nxt.find(qn("w:instrText")) is None:
                        total_run = nxt
                break
        if of_run is None or total_run is None or not page_field_runs:
            continue
        p.remove(total_run)
        insert_idx = list(p).index(of_run) + 1
        for nr in _build_numpages_field_runs(page_field_runs):
            p.insert(insert_idx, nr)
            insert_idx += 1


def _fill_footer(doc: Document, row: DrRequest) -> None:
    form_digits = normalize_dr_number(row.number)
    rev = (row.rev or "A").strip()
    for section in doc.sections:
        footer = section.footer
        for table in footer.tables:
            for trow in table.rows:
                for cell in _unique_row_cells(trow):
                    _replace_joined_text(cell._tc, {"Revision: A": f"Revision: {rev}"})
                    joined = "".join(t.text or "" for t in cell._tc.iter(qn("w:t")))
                    if "Form" not in joined and "№:" not in joined:
                        continue
                    nodes = list(cell._tc.iter(qn("w:t")))
                    whole = "".join(n.text or "" for n in nodes)
                    new_whole = re.sub(r"№:\s*\d+", f"№: {form_digits}", whole)
                    if new_whole != whole and nodes:
                        nodes[0].text = new_whole
                        for n in nodes[1:]:
                            n.text = ""


def _fill_approval_row(
    table: Table,
    hints: tuple[str, ...],
    name: str,
    dt: str,
    comment: str,
    *,
    signature_name: str | None = None,
) -> None:
    sign = signature_name if signature_name is not None else name
    for i, trow in enumerate(table.rows):
        joined = " ".join(_cell_text(c) for c in trow.cells).lower()
        if not any(h in joined for h in hints):
            continue
        if "name" in joined or "имя" in joined or "дата" in joined:
            continue
        data_idx = i + 2
        if data_idx >= len(table.rows):
            break
        header_row = table.rows[data_idx - 1]
        data_row = table.rows[data_idx]
        _repair_approval_data_row(data_row, header_row)
        cells = _approval_row_cells(table, data_idx)
        if len(cells) >= 1:
            _set_cell_text_centered(cells[0], name)
        if len(cells) >= 2:
            _set_cell_text_centered(cells[1], dt)
        if len(cells) >= 3:
            if sign and dt:
                from backend.signature_font import set_docx_cell_signature

                set_docx_cell_signature(cells[2], sign)
                for p in cells[2].paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _set_cell_vertical_center(cells[2])
            else:
                _set_cell_text_centered(cells[2], "")
        if len(cells) >= 4:
            _set_cell_text_centered(cells[3], comment)
        break


def _patch_exported_docx_xml(
    raw: bytes,
    replacements: dict[str, str],
    *,
    form_digits: str = "",
    rev: str = "",
) -> bytes:
    """Дозаполнение плейсхолдеров в XML (run'ы в шапке/футере часто разрезаны)."""
    src = BytesIO(raw)
    out = BytesIO()
    with ZipFile(src, "r") as zin, ZipFile(out, "w", ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith(".xml"):
                try:
                    root = etree.fromstring(data)
                    for tc in root.iter(qn("w:tc")):
                        _replace_joined_text(tc, replacements)
                        if form_digits and "footer" in item.filename:
                            joined = "".join(t.text or "" for t in tc.iter(qn("w:t")))
                            if "Form" in joined or "№:" in joined:
                                nodes = list(tc.iter(qn("w:t")))
                                whole = "".join(n.text or "" for n in nodes)
                                new_whole = re.sub(r"№:\s*\d+", f"№: {form_digits}", whole)
                                if new_whole != whole and nodes:
                                    nodes[0].text = new_whole
                                    for n in nodes[1:]:
                                        n.text = ""
                        if rev and "footer" in item.filename:
                            _replace_joined_text(tc, {"Revision: A": f"Revision: {rev}"})
                    for p_el in root.iter(qn("w:p")):
                        _replace_joined_text(p_el, replacements)
                    if "footer" in item.filename:
                        _inject_numpages_in_footer_root(root)
                    data = etree.tostring(root, encoding="utf-8", xml_declaration=True)
                except Exception:
                    try:
                        text = data.decode("utf-8")
                        for old, new in replacements.items():
                            text = text.replace(old, new)
                        data = text.encode("utf-8")
                    except Exception:
                        pass
            zout.writestr(item, data)
    return out.getvalue()


def export_docx(db: Session, user: dict[str, Any], dr_id: uuid.UUID) -> bytes:
    row = _load_dr(db, dr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail=f"Шаблон не найден: {TEMPLATE_PATH.name}")

    display_number = format_dr_number(row.number)
    doc = Document(str(TEMPLATE_PATH))
    _fill_header(doc, row)
    _fill_footer(doc, row)
    _enable_update_fields_on_open(doc)

    by_role = _approval_by_role(row)
    lines = sorted(row.lines, key=lambda x: x.sort_order)
    appendix_files = _appendix_files(row)
    has_appendix = bool(appendix_files)

    try:
        if len(doc.tables) > 0:
            t0 = doc.tables[0]
            if len(t0.rows) > 1:
                appendix_cells = _unique_row_cells(t0.rows[1])
                if len(appendix_cells) >= 3:
                    _set_sdt_checkbox_in_cell(appendix_cells[1], has_appendix)
                    _set_sdt_checkbox_in_cell(appendix_cells[2], not has_appendix)
            if len(t0.rows) > 3:
                _set_cell_text(t0.rows[3].cells[0], row.spec_text or "")

        if len(doc.tables) > 1:
            t1 = doc.tables[1]
            init_name = row.initiator_short_name or _short(row.creator)
            init_dt = _fmt_date_ru(row.submitted_at) if row.submitted_at else ""
            init_sign = init_name if row.submitted_at else ""
            _fill_approval_row(
                t1,
                ("инициатор", "initiator"),
                init_name,
                init_dt,
                "",
                signature_name=init_sign,
            )

            pm = by_role.get("pm")
            pm_name = _export_approver_name(db, approval=pm, resolver=_resolve_pm)
            _fill_approval_row(
                t1,
                ("проектный менеджер", "project manager"),
                pm_name,
                _fmt_date_ru(pm.decided_at) if pm and pm.status == "approved" else "",
                (pm.comment or "") if pm else "",
            )
            td = by_role.get("tech_dir")
            td_name = _export_approver_name(db, approval=td, resolver=_resolve_tech_dir)
            _fill_approval_row(
                t1,
                ("техническ", "technical director", "технический директор"),
                td_name,
                _fmt_date_ru(td.decided_at) if td and td.status == "approved" else "",
                (td.comment or "") if td else "",
            )
            ld = by_role.get("lead_assign") or by_role.get("lead_designer")
            ld_name = _export_approver_name(
                db,
                approval=ld,
                row_user=row.lead_designer,
                resolver=_resolve_lead_designer,
            )
            _fill_approval_row(
                t1,
                (
                    "старший инженер-конструктор",
                    "senior design",
                    "главный конструктор",
                    "lead design",
                ),
                ld_name,
                _fmt_date_ru(ld.decided_at) if ld and ld.status == "approved" else "",
                (ld.comment or "") if ld else "",
            )
            resp = by_role.get("responsible")
            resp_user = row.responsible_designer
            resp_name = _export_approver_name(db, approval=resp, row_user=resp_user)
            _fill_approval_row(
                t1,
                ("ответствен", "appointed responsible", "responsible designer"),
                resp_name,
                _fmt_date_ru(resp.decided_at) if resp and resp.status == "approved" else "",
                (resp.comment or "") if resp else "",
            )

        if len(doc.tables) > 2 and has_appendix:
            t2 = doc.tables[2]
            for att in appendix_files:
                img_path = ROOT_DIR / att.path
                new_row = t2.add_row()
                cell = new_row.cells[0]
                if att.caption:
                    _set_cell_text(cell, att.caption)
                    try:
                        pic_cell = t2.add_row().cells[0]
                        _add_picture_fit(pic_cell, img_path)
                    except Exception:
                        _add_picture_fit(cell, img_path)
                else:
                    _add_picture_fit(cell, img_path)

        if len(doc.tables) > 3:
            t3 = doc.tables[3]
            data_start = 3
            stop_before = len(t3.rows)
            _ensure_line_rows(t3, data_start, max(len(lines), 1), stop_before)
            for li, ln in enumerate(lines):
                ri = data_start + li
                if ri >= len(t3.rows):
                    break
                cells = t3.rows[ri].cells
                drawing_val = ln.drawing_no or ""
                if ln.division:
                    drawing_val = f"{drawing_val} / {ln.division}" if drawing_val else ln.division
                vals = [str(li + 1), drawing_val, ln.revision or "", ln.checked_note or ""]
                for ci, v in enumerate(vals):
                    if ci < len(cells):
                        _set_cell_text(cells[ci], v)
    except Exception as exc:
        import logging

        logging.getLogger("wiretech.web").warning("DR Word export partial fill failed: %s", exc)

    buf = BytesIO()
    doc.save(buf)
    raw = buf.getvalue()
    try:
        raw = _patch_exported_docx_xml(
            raw,
            _dr_number_replacements(display_number),
            form_digits=normalize_dr_number(row.number),
            rev=(row.rev or "A").strip(),
        )
    except Exception:
        pass
    return raw
