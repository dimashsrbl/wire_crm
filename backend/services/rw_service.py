"""Переделка / Rework (RW)."""

from __future__ import annotations

import copy
import re
import uuid
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm
from docx.table import Table, _Cell
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_workshop_head, is_workshop_head_user_id
from backend.config import ROOT_DIR
from backend.models.orm import (
    Department,
    JobPosition,
    NcrReport,
    PrCostCode,
    ReworkApproval,
    ReworkAttachment,
    ReworkLine,
    ReworkRequest,
    User,
)
from backend.services import ncr_service as ncr_svc
from backend.services import pr_register_service as pr_reg
from backend.services import pr_service as prs
from backend.services import tech_projects_service as tech_proj
from backend.services.entity_history_service import list_form_revisions, log_form_revision
from backend.services.notification_service import notify
from backend.timeutil import fmt_date_ru as _fmt_date_ru, fmt_datetime_ru as _fmt_datetime_ru
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

RW_DIR = ROOT_DIR / "data" / "rw"
RW_MAX_BYTES = 25 * 1024 * 1024
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "Rework-form-RevA.docx"

STATUS_LABELS = {
    "draft": "Черновик",
    "await_otk_head": "Согласование главы ОТК",
    "await_pm": "Согласование ПМ",
    "await_tech_dir": "Печать / подпись техдира",
    "await_workshop": "Согласование начальника цеха",
    "await_master": "Выполнение мастером",
    "await_qc": "Подпись ОТК",
    "closed": "Закрыто",
}

APPROVAL_ROLES = (
    ("otk_head", "Глава ОТК"),
    ("pm", "Проектный менеджер"),
    ("tech_dir", "Технический директор"),
    ("workshop", "Начальник цеха"),
    ("master", "Мастер"),
    ("qc", "Инженер ОТК"),
)
ROLE_LABELS = {k: v for k, v in APPROVAL_ROLES}

# Короткие роли для карточек канбана: «техдир / Иванов И.»
HOLDER_ROLE_SHORT = {
    "draft": "технолог",
    "await_otk_head": "глава ОТК",
    "await_pm": "ПМ",
    "await_tech_dir": "техдир",
    "await_workshop": "нач. цеха",
    "await_master": "мастер",
    "await_qc": "ОТК",
}

STATUS_DECIDE_ROLE = {
    "await_otk_head": "otk_head",
    "await_pm": "pm",
    "await_workshop": "workshop",
}

NEXT_STATUS = {
    "otk_head": "await_pm",
    "pm": "await_tech_dir",
    "tech_dir": "await_workshop",
    "workshop": "await_master",
}

RW_ROLE_CHAIN: tuple[tuple[str, str], ...] = (
    ("otk_head", "await_otk_head"),
    ("pm", "await_pm"),
    ("tech_dir", "await_tech_dir"),
    ("workshop", "await_workshop"),
    ("master", "await_master"),
    ("qc", "await_qc"),
)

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


def _holder_user_for_status(row: ReworkRequest) -> User | None:
    status = row.status
    if status == "draft":
        return row.creator
    if status == "await_otk_head":
        return row.otk_head
    if status == "await_pm":
        return row.pm
    if status == "await_tech_dir":
        return row.tech_dir
    if status == "await_workshop":
        return row.workshop
    if status == "await_master":
        return row.master
    if status == "await_qc":
        return row.qc_engineer
    return None


def _pending_role_for_status(status: str) -> str | None:
    if status in STATUS_DECIDE_ROLE:
        return STATUS_DECIDE_ROLE[status]
    if status == "await_tech_dir":
        return "tech_dir"
    if status == "await_master":
        return "master"
    if status == "await_qc":
        return "qc"
    return None


def _current_holder(row: ReworkRequest) -> dict[str, str]:
    """Кто сейчас держит документ: {role, name, label}."""
    role = HOLDER_ROLE_SHORT.get(row.status, "")
    name = _short(_holder_user_for_status(row))
    if not name:
        role_key = _pending_role_for_status(row.status)
        if role_key:
            appr = next(
                (a for a in row.approvals if a.role == role_key and a.status == "pending"),
                None,
            )
            if appr:
                name = _short(appr.user)
    if role and name:
        label = f"{role} / {name}"
    else:
        label = role or name or ""
    return {"role": role, "name": name, "label": label}


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    s = _clean(value)
    try:
        return date.fromisoformat(s[:10])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректная дата (ожидается YYYY-MM-DD)") from exc


def _dept_by_code(db: Session, code: str) -> Department | None:
    return db.scalar(select(Department).where(Department.code == code))


def _title_blob(user: User) -> str:
    parts = [
        user.job_title or "",
        user.position.title if user.position else "",
    ]
    return " ".join(parts).lower()


def _active_users(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .where(User.is_active.is_(True))
            .options(joinedload(User.position), joinedload(User.department))
            .order_by(User.display_name)
        )
        .unique()
        .all()
    )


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
    for u in _active_users(db):
        jt = (u.job_title or "").lower()
        if any(h in jt for h in hints):
            return u
    return None


def _resolve_otk_head(db: Session) -> User:
    otk = _dept_by_code(db, "otk")
    if otk:
        head = get_head_for_department(db, otk.id)
        if head and head.is_active:
            return head
    raise HTTPException(status_code=400, detail="Не удалось определить главу ОТК")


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


def _resolve_workshop(db: Session) -> User:
    prod = _dept_by_code(db, "production")
    if prod:
        head = get_head_for_department(db, prod.id)
        if head and head.is_active:
            return head
    for u in _active_users(db):
        blob = _title_blob(u)
        if "начальник цеха" in blob or "электросбор" in blob:
            return u
    raise HTTPException(status_code=400, detail="Не удалось определить начальника цеха")


def _resolve_master(db: Session) -> User:
    prod = _dept_by_code(db, "production")
    for u in _active_users(db):
        if prod and u.department_id != prod.id:
            continue
        blob = _title_blob(u)
        if "мастер" in blob:
            return u
    # fallback: any active with мастер in title
    for u in _active_users(db):
        if "мастер" in _title_blob(u):
            return u
    raise HTTPException(status_code=400, detail="Не удалось определить мастера производства")


def _is_same_dept_codes(db: Session, user_id: uuid.UUID, codes: set[str]) -> bool:
    u = db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.department))
    ).unique().first()
    if not u or not u.is_active or not u.department:
        return False
    return (u.department.code or "").lower() in codes


def can_create_rw(db: Session, user: dict[str, Any]) -> bool:
    """Создавать Rework могут технологи (начальник цеха — только просмотр)."""
    if user.get("role") in {"admin", "management"}:
        return True
    return ncr_svc.is_tech_user_id(db, uuid.UUID(user["id"]))


def can_show_rw_nav(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if is_workshop_head(db, user):
        return True
    return can_create_rw(db, user)


def can_access_rw(db: Session, user: dict[str, Any]) -> bool:
    if can_show_rw_nav(db, user):
        return True
    if is_workshop_head(db, user):
        return True
    uid = uuid.UUID(user["id"])
    if _is_same_dept_codes(db, uid, {"otk", "tech", "production"}):
        return True
    if db.scalar(select(ReworkApproval.id).where(ReworkApproval.user_id == uid).limit(1)):
        return True
    if db.scalar(
        select(ReworkRequest.id)
        .where(
            (ReworkRequest.otk_head_id == uid)
            | (ReworkRequest.qc_engineer_id == uid)
            | (ReworkRequest.pm_id == uid)
            | (ReworkRequest.tech_dir_id == uid)
            | (ReworkRequest.workshop_id == uid)
            | (ReworkRequest.master_id == uid)
            | (ReworkRequest.creator_id == uid)
        )
        .limit(1)
    ):
        return True
    for resolver in (_resolve_otk_head, _resolve_pm, _resolve_tech_dir, _resolve_workshop, _resolve_master):
        try:
            holder = resolver(db)
        except HTTPException:
            holder = None
        if holder and holder.id == uid:
            return True
    return False


def _load_rw(db: Session, rw_id: uuid.UUID) -> ReworkRequest:
    row = (
        db.scalars(
            select(ReworkRequest)
            .where(ReworkRequest.id == rw_id)
            .options(
                joinedload(ReworkRequest.creator),
                joinedload(ReworkRequest.otk_head),
                joinedload(ReworkRequest.qc_engineer),
                joinedload(ReworkRequest.pm),
                joinedload(ReworkRequest.tech_dir),
                joinedload(ReworkRequest.workshop),
                joinedload(ReworkRequest.master),
                selectinload(ReworkRequest.lines),
                selectinload(ReworkRequest.attachments),
                selectinload(ReworkRequest.approvals).joinedload(ReworkApproval.user),
            )
        )
        .unique()
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Переделка не найдена")
    return row


def _can_view(db: Session, user: dict[str, Any], row: ReworkRequest) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_workshop_head_user_id(db, uid):
        return True
    if row.creator_id == uid:
        return True
    participant_ids = {
        row.otk_head_id,
        row.qc_engineer_id,
        row.pm_id,
        row.tech_dir_id,
        row.workshop_id,
        row.master_id,
    }
    if uid in participant_ids:
        return True
    if any(a.user_id == uid for a in row.approvals):
        return True
    if ncr_svc.is_tech_user_id(db, uid):
        return True
    if ncr_svc.is_otk_user_id(db, uid):
        return True
    if _is_same_dept_codes(db, uid, {"otk", "tech", "production"}):
        return True
    return False


def _can_edit_draft(db: Session, user: dict[str, Any], row: ReworkRequest) -> bool:
    if row.status != "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _pending_for_user(row: ReworkRequest, uid: uuid.UUID) -> ReworkApproval | None:
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        return None
    return next(
        (a for a in row.approvals if a.role == role and a.user_id == uid and a.status == "pending"),
        None,
    )


def _approval_by_role(row: ReworkRequest) -> dict[str, ReworkApproval]:
    return {a.role: a for a in row.approvals}


def _is_master_actor(db: Session, user: dict[str, Any], row: ReworkRequest) -> bool:
    if row.status != "await_master":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.master_id == uid:
        return True
    return any(a.role == "master" and a.user_id == uid and a.status == "pending" for a in row.approvals)


def _is_qc_actor(db: Session, user: dict[str, Any], row: ReworkRequest) -> bool:
    if row.status != "await_qc":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.qc_engineer_id == uid:
        return True
    return any(a.role == "qc" and a.user_id == uid and a.status == "pending" for a in row.approvals)


def _all_lines_completed(row: ReworkRequest) -> bool:
    lines = list(row.lines)
    if not lines:
        return False
    return all((ln.completed_prod or "").strip() for ln in lines)


def _all_lines_signed_qc(row: ReworkRequest) -> bool:
    lines = list(row.lines)
    if not lines:
        return False
    return all((ln.signed_qc or "").strip() for ln in lines)


def _rw_dict(db: Session, user: dict[str, Any], row: ReworkRequest) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    my_approval = _pending_for_user(row, uid)
    if not my_approval:
        my_approval = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)

    inbox_pending, inbox_pending_step = _rw_inbox_pending(user, row)
    can_decide = bool(my_approval) and row.status in STATUS_DECIDE_ROLE
    if not can_decide and user.get("role") in {"admin", "management"} and row.status in STATUS_DECIDE_ROLE:
        can_decide = True
    can_td_scan = row.status == "await_tech_dir" and (
        row.creator_id == uid or user.get("role") in {"admin", "management"}
    )

    can_assign_qc = (
        row.status == "await_otk_head"
        and (
            bool(my_approval and my_approval.role == "otk_head")
            or user.get("role") in {"admin", "management"}
        )
    )

    ncr_brief = None
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr:
            ncr_brief = {
                "id": str(ncr.id),
                "display_number": ncr.display_number,
                "status": ncr.status,
            }

    cc = None
    if row.cost_code:
        cc_row = db.get(PrCostCode, row.cost_code)
        if cc_row:
            cc = pr_reg.cost_code_dict(cc_row)

    return {
        "id": str(row.id),
        "number": row.number,
        "form_date": row.form_date.isoformat() if row.form_date else None,
        "reference_document": row.reference_document or "",
        "product_number": row.product_number or "",
        "project_name": row.project_name or "",
        "cost_code": row.cost_code or "",
        "cost_code_title": (cc or {}).get("title") or "",
        "cost_code_label": (cc or {}).get("label") or row.project_name or row.cost_code or "",
        "reason": row.reason or "",
        "what_to_change": row.what_to_change or "",
        "has_appendix_a": bool(row.has_appendix_a),
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "current_holder": _current_holder(row),
        "ncr_id": str(row.ncr_id) if row.ncr_id else None,
        "ncr": ncr_brief,
        "creator": _user_brief(row.creator),
        "otk_head": _user_brief(row.otk_head),
        "qc_engineer": _user_brief(row.qc_engineer),
        "pm": _user_brief(row.pm),
        "tech_dir": _user_brief(row.tech_dir),
        "workshop": _user_brief(row.workshop),
        "master": _user_brief(row.master),
        "initiator_short_name": row.initiator_short_name or "",
        "revision_comment": row.revision_comment or "",
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "lines": [
            {
                "id": str(ln.id),
                "sort_order": ln.sort_order,
                "action": ln.action or "",
                "assembly_drawing": ln.assembly_drawing or "",
                "assembly_rev": ln.assembly_rev or "",
                "component_no": ln.component_no or "",
                "component_rev": ln.component_rev or "",
                "qty": ln.qty or "",
                "completed_prod": ln.completed_prod or "",
                "signed_qc": ln.signed_qc or "",
            }
            for ln in sorted(row.lines, key=lambda x: x.sort_order)
        ],
        "attachments": [
            {
                "id": str(att.id),
                "sort_order": att.sort_order,
                "original_name": att.original_name or "",
                "caption": att.caption or "",
                "url": f"/api/rw/{row.id}/attachments/{att.id}",
            }
            for att in sorted(row.attachments, key=lambda x: x.sort_order)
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
            "rw",
            row.id,
            role_labels=ROLE_LABELS,
            hide_comments={a.comment for a in row.approvals if a.status == "revision" and a.comment},
        ),
        "can_edit": _can_edit_draft(db, user, row),
        "can_submit": _can_edit_draft(db, user, row),
        "resume_status": _rw_resume_status(row),
        "can_decide": can_decide,
        "can_td_scan_upload": can_td_scan,
        "has_td_scan": bool(row.td_scan_path),
        "td_scan_name": row.td_scan_name or "",
        "can_assign_qc": can_assign_qc,
        "can_edit_master": _is_master_actor(db, user, row),
        "can_submit_master": _is_master_actor(db, user, row) and _all_lines_completed(row),
        "can_request_warehouse": _is_master_actor(db, user, row),
        "linked_wh_requests": _linked_wh_briefs(db, user, row.id),
        "can_edit_qc": _is_qc_actor(db, user, row),
        "can_submit_qc": _is_qc_actor(db, user, row) and _all_lines_signed_qc(row),
        "can_upload_attachments": _can_edit_draft(db, user, row),
        "can_export": True,
        "my_approval_role": my_approval.role if my_approval else None,
        "can_decide_role": STATUS_DECIDE_ROLE.get(row.status),
        "can_delete": user.get("role") == "admin",
        "my_pending": inbox_pending,
        "my_pending_step": inbox_pending_step,
    }


def _linked_wh_briefs(db: Session, user: dict[str, Any], rework_id: uuid.UUID) -> list[dict[str, Any]]:
    try:
        from backend.services import wh_service as whs

        return whs.list_for_rework(db, user, rework_id)
    except Exception:
        return []


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "can_access_nav": can_access_rw(db, user),
        "can_create": can_create_rw(db, user),
        "status_labels": STATUS_LABELS,
        "role_labels": ROLE_LABELS,
        "otk_candidates": ncr_svc.list_otk_candidates(db),
        "cost_codes": pr_reg.list_cost_codes(db, user, active_only=True),
        "tech_projects": tech_proj.list_projects_for_meta(db, user),
    }


def _apply_cost_code(db: Session, row: ReworkRequest, code: Any) -> None:
    """Legacy: раньше наименование брали из PR Cost Code. Оставляем для старых записей."""
    resolved = prs.require_active_cost_code(db, code)
    cc = db.get(PrCostCode, resolved)
    row.cost_code = resolved
    if cc:
        row.project_name = f"{cc.code} — {cc.title}".strip(" —")[:256] if cc.title else resolved[:256]
    else:
        row.project_name = resolved[:256]


def _apply_project(db: Session, row: ReworkRequest, body: dict[str, Any]) -> None:
    if tech_proj.apply_from_body(db, row, body) is not None:
        return
    if body.get("cost_code"):
        _apply_cost_code(db, row, body.get("cost_code"))


def list_rws(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_rw(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к переделкам")
    rows = (
        db.scalars(
            select(ReworkRequest)
            .options(
                joinedload(ReworkRequest.creator),
                joinedload(ReworkRequest.otk_head),
                joinedload(ReworkRequest.qc_engineer),
                joinedload(ReworkRequest.pm),
                joinedload(ReworkRequest.tech_dir),
                joinedload(ReworkRequest.workshop),
                joinedload(ReworkRequest.master),
                selectinload(ReworkRequest.lines),
                selectinload(ReworkRequest.attachments),
                selectinload(ReworkRequest.approvals).joinedload(ReworkApproval.user),
            )
            .order_by(ReworkRequest.updated_at.desc())
        )
        .unique()
        .all()
    )
    return [_rw_dict(db, user, row) for row in rows if _can_view(db, user, row)]


def _rw_inbox_pending(user: dict[str, Any], row: ReworkRequest) -> tuple[bool, str | None]:
    """Карточка «ждёт вас» — только у назначенного исполнителя шага."""
    uid = uuid.UUID(user["id"])
    if row.status == "draft" and row.creator_id == uid:
        return True, "Черновик / доработка"
    if row.status == "await_tech_dir" and row.creator_id == uid:
        return True, "Печать / скан техдира"
    if row.status in STATUS_DECIDE_ROLE:
        mine = _pending_for_user(row, uid)
        if not mine:
            mine = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)
        if mine:
            return True, ROLE_LABELS.get(mine.role, mine.role)
    if row.status == "await_master" and row.master_id == uid:
        return True, "Выполнение мастером"
    if row.status == "await_qc" and row.qc_engineer_id == uid:
        return True, "Подпись ОТК"
    return False, None


def list_rws_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Лёгкий список RW для дашборда: без 403, с my_pending по этапу."""
    uid = uuid.UUID(user["id"])
    rows = (
        db.scalars(
            select(ReworkRequest)
            .options(
                joinedload(ReworkRequest.creator),
                joinedload(ReworkRequest.otk_head),
                joinedload(ReworkRequest.qc_engineer),
                joinedload(ReworkRequest.pm),
                joinedload(ReworkRequest.tech_dir),
                joinedload(ReworkRequest.workshop),
                joinedload(ReworkRequest.master),
                selectinload(ReworkRequest.approvals).joinedload(ReworkApproval.user),
            )
            .order_by(ReworkRequest.updated_at.desc())
            .limit(400)
        )
        .unique()
        .all()
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        pending, step = _rw_inbox_pending(user, row)
        holder = _current_holder(row)
        items.append(
            {
                "kind": "rw",
                "id": str(row.id),
                "number": row.number,
                "title": f"Переделка {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "Переделка",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "current_holder": holder,
                "holder_label": holder.get("label") or "",
                "my_pending": pending,
                "my_pending_step": step,
                "initiator_name": row.initiator_short_name or _short(row.creator),
                "product_number": row.product_number or "",
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_rw(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _rw_dict(db, user, row)


def _next_number(db: Session) -> str:
    """Номер регистра Rework: R-00036, R-00037…"""
    from backend.services import rw_register_service as rreg

    rreg.ensure_imported(db)
    digits = rreg.next_register_number(db)
    return rreg.format_rw_number(digits)


def _apply_line_fields(line: ReworkLine, body: dict[str, Any], *, draft_fields: bool = True) -> None:
    if draft_fields:
        if "action" in body:
            line.action = _clean(body.get("action"), 1024)
        if "assembly_drawing" in body:
            line.assembly_drawing = _clean(body.get("assembly_drawing"), 256)
        if "assembly_rev" in body:
            line.assembly_rev = _clean(body.get("assembly_rev"), 64)
        if "component_no" in body:
            line.component_no = _clean(body.get("component_no"), 256)
        if "component_rev" in body:
            line.component_rev = _clean(body.get("component_rev"), 64)
        if "qty" in body:
            line.qty = _clean(body.get("qty"), 64)
    if "completed_prod" in body:
        line.completed_prod = _clean(body.get("completed_prod"), 256)
    if "signed_qc" in body:
        line.signed_qc = _clean(body.get("signed_qc"), 256)


def _sync_ncr_rework(db: Session, ncr_id: uuid.UUID, number: str | None = None, *, set_doc: bool = True) -> None:
    ncr = db.get(NcrReport, ncr_id)
    if not ncr:
        return
    ncr.disp_rework = "yes"
    if set_doc and number:
        ncr.disp_rework_doc = number
    elif not set_doc:
        ncr.disp_rework_doc = None


def create_rw(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_rw(db, user):
        raise HTTPException(status_code=403, detail="Создавать переделки могут технологи")
    uid = uuid.UUID(user["id"])
    creator = db.get(User, uid)

    ncr_id = None
    raw_ncr = body.get("ncr_id")
    ncr = None
    if raw_ncr:
        try:
            ncr_id = uuid.UUID(str(raw_ncr))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный NCR") from exc
        ncr = db.get(NcrReport, ncr_id)
        if not ncr:
            raise HTTPException(status_code=404, detail="NCR не найден")
        existing = db.scalar(select(ReworkRequest).where(ReworkRequest.ncr_id == ncr_id))
        if existing:
            raise HTTPException(status_code=400, detail=f"К этому NCR уже привязан Rework {existing.number}")

    reference = _clean(body.get("reference_document"), 512)
    product = _clean(body.get("product_number"), 256)
    if ncr:
        if not reference:
            reference = ncr.display_number or ""
        if not product:
            product = ncr.part_number or ncr.product_name or ""

    row = ReworkRequest(
        number=_next_number(db),
        form_date=_parse_date(body.get("form_date")) or date.today(),
        reference_document=reference,
        product_number=product,
        reason=_clean(body.get("reason")),
        what_to_change=_clean(body.get("what_to_change")),
        has_appendix_a=bool(body.get("has_appendix_a")),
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
    elif not ncr_id:
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    db.add(row)
    db.flush()

    if body.get("seed_line", True):
        db.add(ReworkLine(rework_id=row.id, sort_order=1))

    if ncr_id and body.get("sync_ncr_doc"):
        _sync_ncr_rework(db, ncr_id, set_doc=False)

    from backend.services import rw_register_service as rreg

    rreg.sync_register_from_rw(db, row)
    db.commit()
    return get_rw(db, user, row.id)


def update_rw(db: Session, user: dict[str, Any], rw_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    if "form_date" in body:
        row.form_date = _parse_date(body.get("form_date"))
    if "reference_document" in body:
        row.reference_document = _clean(body.get("reference_document"), 512)
    if "product_number" in body:
        row.product_number = _clean(body.get("product_number"), 256)
    if (
        "tech_project_id" in body
        or "project_name" in body
        or "project_names" in body
        or "tech_project_ids" in body
        or "project_name_extra" in body
        or "cost_code" in body
    ):
        _apply_project(db, row, body)
    if "reason" in body:
        row.reason = _clean(body.get("reason"))
    if "what_to_change" in body:
        row.what_to_change = _clean(body.get("what_to_change"))
    if "has_appendix_a" in body:
        # Снять галочку при загруженных файлах нельзя — иначе приложение исчезнет из Word,
        # оставшись в карточке. Чтобы убрать приложение, файлы нужно удалить.
        row.has_appendix_a = bool(body.get("has_appendix_a")) or bool(row.attachments)
    row.updated_at = _now()
    from backend.services import rw_register_service as rreg

    rreg.sync_register_from_rw(db, row)
    db.commit()
    return get_rw(db, user, rw_id)


def add_line(
    db: Session, user: dict[str, Any], rw_id: uuid.UUID, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Строки можно добавлять только в черновике")
    body = body or {}
    max_sort = max((ln.sort_order for ln in row.lines), default=0)
    # Новая строка всегда пустая по полям черновика — не копируем предыдущую.
    line = ReworkLine(rework_id=row.id, sort_order=max_sort + 1)
    if body:
        _apply_line_fields(line, body, draft_fields=True)
    db.add(line)
    row.updated_at = _now()
    db.commit()
    db.refresh(line)
    doc = get_rw(db, user, rw_id)
    doc["new_line_id"] = str(line.id)
    return doc


def update_line(
    db: Session,
    user: dict[str, Any],
    rw_id: uuid.UUID,
    line_id: uuid.UUID,
    body: dict[str, Any],
) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Строки можно редактировать только в черновике")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    _apply_line_fields(line, body, draft_fields=True)
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def delete_line(db: Session, user: dict[str, Any], rw_id: uuid.UUID, line_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Строки можно удалять только в черновике")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    db.delete(line)
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def add_attachment(
    db: Session,
    user: dict[str, Any],
    rw_id: uuid.UUID,
    file: UploadFile,
    *,
    caption: str = "",
) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Вложения можно добавлять только в черновике")
    dest = RW_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=RW_MAX_BYTES)
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Приложение A: PNG, JPG, WEBP или GIF")
    max_sort = max((a.sort_order for a in row.attachments), default=0)
    db.add(
        ReworkAttachment(
            rework_id=row.id,
            sort_order=max_sort + 1,
            path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
            original_name=(original_name or path.name)[:256],
            caption=_clean(caption, 512),
        )
    )
    # Загруженный файл — это и есть приложение A: флаг не должен отставать от файлов,
    # иначе выгрузка в Word молча пропустит картинки.
    row.has_appendix_a = True
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def delete_attachment(db: Session, user: dict[str, Any], rw_id: uuid.UUID, att_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Вложения можно удалять только в черновике")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.flush()
    row.has_appendix_a = any(a.id != att_id for a in row.attachments)
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def get_attachment_path(
    db: Session, user: dict[str, Any], rw_id: uuid.UUID, att_id: uuid.UUID
) -> tuple[Path, str]:
    row = _load_rw(db, rw_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.original_name or path.name


def _clear_approvals(db: Session, row: ReworkRequest) -> None:
    for a in list(row.approvals):
        db.delete(a)
    db.flush()


def _rw_resume_status(row: ReworkRequest, *, prepare: bool = False) -> str | None:
    """После доработки технологом — продолжить с текущего этапа, не с начала.

    prepare=False: только посмотреть этап (для API/UI) — без мутаций.
    prepare=True: при submit сбросить revision→pending на текущем шаге.
    """
    if row.status != "draft" or not row.approvals:
        return None
    by_role = _approval_by_role(row)
    for role, status in RW_ROLE_CHAIN:
        approval = by_role.get(role)
        if approval is None:
            return None
        if approval.status == "pending":
            return status
        if approval.status == "revision":
            if prepare:
                approval.status = "pending"
                approval.comment = None
                approval.decided_at = None
            return status
        if approval.status != "approved":
            return None
    return None


def _rw_notify_resume(db: Session, row: ReworkRequest, status: str) -> None:
    if status == "await_otk_head":
        user_id = row.otk_head_id
        body = "Технолог внёс правки. Требуется согласование главы ОТК."
    elif status == "await_pm":
        user_id = row.pm_id
        body = "Технолог внёс правки. Требуется согласование проектного менеджера."
    elif status == "await_tech_dir":
        user_id = row.creator_id
        body = "Внесите правки, скачайте Word и загрузите скан подписи техдира."
    elif status == "await_workshop":
        user_id = row.workshop_id
        body = "Технолог внёс правки. Требуется согласование начальника цеха."
    elif status == "await_master":
        user_id = row.master_id
        body = "Технолог внёс правки. Заполните «Выполнено произв-во» по всем строкам."
    elif status == "await_qc":
        user_id = row.qc_engineer_id
        body = "Технолог внёс правки. Подпишите контроль качества по всем строкам."
    else:
        return
    if not user_id:
        return
    notify(
        db,
        user_id=user_id,
        ntype="rw",
        title=f"{row.number}: согласование переделки",
        body=body,
        entity_type="rw",
        entity_id=str(row.id),
    )


def _create_pending(db: Session, row: ReworkRequest, role: str, approver: User) -> ReworkApproval:
    approval = ReworkApproval(rework_id=row.id, role=role, user_id=approver.id, status="pending")
    db.add(approval)
    return approval


def submit_rw(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только черновик")
    if not (row.product_number or "").strip():
        raise HTTPException(status_code=400, detail="Укажите номер продукции")
    if not (row.project_name or "").strip():
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    if not (row.reason or "").strip():
        raise HTTPException(status_code=400, detail="Укажите причину переделки")
    if not (row.what_to_change or "").strip():
        raise HTTPException(status_code=400, detail="Укажите, что необходимо изменить")
    if not row.lines:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну строку мероприятий")
    empty_lines = [ln for ln in row.lines if not (ln.action or "").strip()]
    if empty_lines:
        raise HTTPException(
            status_code=400,
            detail="Заполните действие во всех строках мероприятий (или удалите пустые)",
        )
    if row.has_appendix_a and not row.attachments:
        raise HTTPException(status_code=400, detail="Добавьте изображения приложения A")

    resume = _rw_resume_status(row, prepare=True)
    if resume:
        row.status = resume
        row.revision_comment = None
        row.updated_at = _now()
        _rw_notify_resume(db, row, resume)
        from backend.services import rw_register_service as rreg

        rreg.sync_register_from_rw(db, row)
        db.commit()
        return get_rw(db, user, rw_id)

    _clear_approvals(db, row)
    otk_head = _resolve_otk_head(db)
    row.otk_head_id = otk_head.id
    _create_pending(db, row, "otk_head", otk_head)
    notify(
        db,
        user_id=otk_head.id,
        ntype="rw",
        title=f"{row.number}: согласование переделки",
        body="Требуется согласование главы ОТК и назначение инженера ОТК.",
        entity_type="rw",
        entity_id=str(row.id),
    )

    row.status = "await_otk_head"
    row.submitted_at = _now()
    row.revision_comment = None
    row.updated_at = _now()
    from backend.services import rw_register_service as rreg

    rreg.sync_register_from_rw(db, row)
    db.commit()
    return get_rw(db, user, rw_id)


def decide_rw(
    db: Session,
    user: dict[str, Any],
    rw_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
    qc_engineer_id: Any = None,
) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        raise HTTPException(status_code=400, detail="Переделка не на этапе согласования")
    uid = uuid.UUID(user["id"])
    decision = (decision or "").strip().lower()
    if decision not in {"approved", "revision"}:
        raise HTTPException(status_code=400, detail="decision: approved | revision")

    mine = _pending_for_user(row, uid)
    if not mine and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Нет задачи на согласование")
    if not mine:
        mine = next((a for a in row.approvals if a.role == role and a.status == "pending"), None)
        if not mine:
            raise HTTPException(status_code=400, detail="Нет ожидающего согласования")

    mine.status = decision
    mine.comment = _clean(comment) or None
    mine.decided_at = _now()
    row.updated_at = _now()

    # Админ/руководство могут нажать «На доработку» за шаг PM/ОТК — в истории
    # нельзя писать «Проектный менеджер: Хамзин», если это гендир.
    acting_as_assignee = mine.user_id == uid
    if acting_as_assignee:
        rev_role, rev_label = mine.role, ROLE_LABELS.get(mine.role, mine.role)
    elif user.get("role") == "admin":
        rev_role, rev_label = "admin", "Администратор"
    elif user.get("role") == "management":
        rev_role, rev_label = "management", "Руководство"
    else:
        rev_role, rev_label = mine.role, ROLE_LABELS.get(mine.role, mine.role)

    if decision == "revision":
        row.status = "draft"
        row.revision_comment = mine.comment or f"На доработку: {rev_label}"
        # В «Возвраты на доработку» пишем только реального согласующего шага.
        # Админ/гендир «за PM» не должны светиться как возврат PM/руководства.
        if acting_as_assignee:
            log_form_revision(
                db,
                actor=user,
                entity_type="rw",
                entity_id=str(row.id),
                role=rev_role,
                role_label=rev_label,
                comment=mine.comment or "",
            )
        notify(
            db,
            user_id=row.creator_id,
            ntype="rw",
            title=f"{row.number}: возвращено на доработку",
            body=row.revision_comment,
            entity_type="rw",
            entity_id=str(row.id),
        )
        db.commit()
        return get_rw(db, user, rw_id)

    if role == "otk_head":
        if not qc_engineer_id:
            raise HTTPException(status_code=400, detail="Укажите инженера ОТК (qc_engineer_id)")
        try:
            qc_id = uuid.UUID(str(qc_engineer_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный инженер ОТК") from exc
        qc = db.get(User, qc_id)
        if not qc or not qc.is_active:
            raise HTTPException(status_code=400, detail="Инженер ОТК не найден")
        if not ncr_svc.is_valid_otk_assignee_id(db, qc_id):
            raise HTTPException(status_code=400, detail="Инженер ОТК должен быть сотрудником ОТК (не служебная учётка)")
        row.otk_head_id = mine.user_id
        row.qc_engineer_id = qc_id
        row.status = "await_pm"
        pm = _resolve_pm(db)
        row.pm_id = pm.id
        _create_pending(db, row, "pm", pm)
        notify(
            db,
            user_id=pm.id,
            ntype="rw",
            title=f"{row.number}: согласование переделки",
            body="Требуется согласование проектного менеджера.",
            entity_type="rw",
            entity_id=str(row.id),
        )
        db.commit()
        return get_rw(db, user, rw_id)

    next_status = NEXT_STATUS.get(role)
    if not next_status:
        raise HTTPException(status_code=400, detail="Неизвестный этап согласования")
    row.status = next_status

    if role == "pm":
        row.pm_id = mine.user_id
        approver = _resolve_tech_dir(db)
        row.tech_dir_id = approver.id
        _create_pending(db, row, "tech_dir", approver)
        notify(
            db,
            user_id=row.creator_id,
            ntype="rw",
            title=f"{row.number}: печать и подпись техдира",
            body="Скачайте Word, отнесите на подпись техдиру и загрузите скан в WireFlow.",
            entity_type="rw",
            entity_id=str(row.id),
        )
        notify(
            db,
            user_id=approver.id,
            ntype="rw",
            title=f"{row.number}: ожидает подпись на бумаге",
            body="Инициатор принесёт документ на подпись технического директора.",
            entity_type="rw",
            entity_id=str(row.id),
        )
    elif role == "workshop":
        row.workshop_id = mine.user_id
        master = _resolve_master(db)
        row.master_id = master.id
        _create_pending(db, row, "master", master)
        notify(
            db,
            user_id=master.id,
            ntype="rw",
            title=f"{row.number}: выполнениените мероприятия",
            body="Заполните колонку «Выполнено произв-во» по всем строкам.",
            entity_type="rw",
            entity_id=str(row.id),
        )

    db.commit()
    return get_rw(db, user, rw_id)



def upload_td_scan(db: Session, user: dict[str, Any], rw_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    """Инициатор загружает скан с подписью техдира → дальше начальник цеха."""
    row = _load_rw(db, rw_id)
    uid = uuid.UUID(user["id"])
    if row.status != "await_tech_dir":
        raise HTTPException(status_code=400, detail="Скан принимают на этапе подписи техдира")
    if not (row.creator_id == uid or user.get("role") in {"admin", "management"}):
        raise HTTPException(status_code=403, detail="Скан загружает инициатор документа")

    dest = RW_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=RW_MAX_BYTES)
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

    approver = _resolve_workshop(db)
    row.workshop_id = approver.id
    row.status = "await_workshop"
    row.updated_at = _now()
    _create_pending(db, row, "workshop", approver)
    notify(
        db,
        user_id=approver.id,
        ntype="rw",
        title=f"{row.number}: согласование переделки",
        body="Скан подписи техдира загружен. Требуется согласование начальника цеха.",
        entity_type="rw",
        entity_id=str(row.id),
    )
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(row.id, path, row.td_scan_name or path.name, row.number)
    return get_rw(db, user, rw_id)


def get_td_scan_path(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> tuple[Path, str]:
    row = _load_rw(db, rw_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not row.td_scan_path:
        raise HTTPException(status_code=404, detail="Скан не загружен")
    path = ROOT_DIR / row.td_scan_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл скана не найден")
    return path, row.td_scan_name or path.name


def mark_all_completed(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _is_master_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Заполняет мастер производства")
    for ln in row.lines:
        if not (ln.completed_prod or "").strip():
            ln.completed_prod = "Выполнено"
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def mark_all_qc(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _is_qc_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Подписывает инженер ОТК")
    uid = uuid.UUID(user["id"])
    signer = db.get(User, uid) or row.qc_engineer
    short = _short(signer)
    if not short:
        raise HTTPException(status_code=400, detail="Не удалось определить ФИО инженера ОТК")
    for ln in row.lines:
        if not (ln.signed_qc or "").strip():
            ln.signed_qc = short
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def update_master_lines(
    db: Session, user: dict[str, Any], rw_id: uuid.UUID, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    body = body or {}
    if body.get("mark_all"):
        return mark_all_completed(db, user, rw_id)
    row = _load_rw(db, rw_id)
    if not _is_master_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Заполняет мастер производства")
    by_id = {ln.id: ln for ln in row.lines}
    for item in body.get("lines") or []:
        try:
            lid = uuid.UUID(str(item.get("id")))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный id строки") from exc
        line = by_id.get(lid)
        if not line:
            raise HTTPException(status_code=404, detail="Строка не найдена")
        if "completed_prod" in item:
            line.completed_prod = _clean(item.get("completed_prod"), 256)
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def submit_master(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _is_master_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить может мастер производства")
    if not _all_lines_completed(row):
        raise HTTPException(status_code=400, detail="Заполните «Выполнено произв-во» по всем строкам")

    master_approval = next((a for a in row.approvals if a.role == "master"), None)
    if master_approval:
        master_approval.status = "approved"
        master_approval.decided_at = _now()

    if not row.qc_engineer_id or not ncr_svc.is_valid_otk_assignee_id(db, row.qc_engineer_id):
        default_qc = ncr_svc.resolve_default_otk_qc(db)
        row.qc_engineer_id = default_qc.id
    qc = db.get(User, row.qc_engineer_id)
    if not qc:
        raise HTTPException(status_code=400, detail="Инженер ОТК не найден")
    if not qc.is_active:
        raise HTTPException(
            status_code=400,
            detail="Назначенный инженер ОТК деактивирован. Обратитесь к администратору для переназначения.",
        )

    _create_pending(db, row, "qc", qc)
    row.status = "await_qc"
    row.updated_at = _now()
    notify(
        db,
        user_id=qc.id,
        ntype="rw",
        title=f"{row.number}: подпишите контроль качества",
        body="Заполните колонку «Подписано контролем качества» по всем строкам.",
        entity_type="rw",
        entity_id=str(row.id),
    )
    db.commit()
    return get_rw(db, user, rw_id)


def update_qc_lines(
    db: Session, user: dict[str, Any], rw_id: uuid.UUID, body: dict[str, Any] | None = None
) -> dict[str, Any]:
    body = body or {}
    if body.get("mark_all"):
        return mark_all_qc(db, user, rw_id)
    row = _load_rw(db, rw_id)
    if not _is_qc_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Подписывает инженер ОТК")
    by_id = {ln.id: ln for ln in row.lines}
    for item in body.get("lines") or []:
        try:
            lid = uuid.UUID(str(item.get("id")))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный id строки") from exc
        line = by_id.get(lid)
        if not line:
            raise HTTPException(status_code=404, detail="Строка не найдена")
        if "signed_qc" in item:
            line.signed_qc = _clean(item.get("signed_qc"), 256)
    row.updated_at = _now()
    db.commit()
    return get_rw(db, user, rw_id)


def submit_qc(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> dict[str, Any]:
    row = _load_rw(db, rw_id)
    if not _is_qc_actor(db, user, row):
        raise HTTPException(status_code=403, detail="Закрыть может инженер ОТК")
    if not _all_lines_signed_qc(row):
        raise HTTPException(status_code=400, detail="Заполните подпись ОТК по всем строкам")

    qc_approval = next((a for a in row.approvals if a.role == "qc"), None)
    if qc_approval:
        qc_approval.status = "approved"
        qc_approval.decided_at = _now()

    row.status = "closed"
    row.closed_at = _now()
    row.updated_at = _now()
    notify(
        db,
        user_id=row.creator_id,
        ntype="rw",
        title=f"{row.number}: переделка закрыта",
        body="Инженер ОТК подписал выполнение. Документ закрыт.",
        entity_type="rw",
        entity_id=str(row.id),
    )
    if row.ncr_id:
        _sync_ncr_rework(db, row.ncr_id, row.number)
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr and ncr.tech_assignee_id:
            notify(
                db,
                user_id=ncr.tech_assignee_id,
                ntype="ncr",
                title=f"{ncr.display_number}: Rework закрыт",
                body=f"Можно сдать раздел 5 NCR — связанный Rework {row.number} закрыт.",
                entity_type="ncr",
                entity_id=str(ncr.id),
            )
    from backend.services import rw_register_service as rreg

    rreg.sync_register_from_rw(db, row)
    db.commit()
    return get_rw(db, user, rw_id)


def linked_rw_for_ncr(db: Session, ncr_id: uuid.UUID) -> ReworkRequest | None:
    return db.scalars(
        select(ReworkRequest)
        .where(ReworkRequest.ncr_id == ncr_id)
        .order_by(ReworkRequest.created_at.desc())
    ).first()


def linked_rw_brief(db: Session, ncr_id: uuid.UUID) -> dict[str, Any] | None:
    row = linked_rw_for_ncr(db, ncr_id)
    if not row:
        return None
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "is_closed": row.status == "closed",
    }


# --- Word export ---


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
    """Плейсхолдер в Word часто разрезан по run'ам (R-WT- + 000 + 0*)."""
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


def _sdt_list_items(sdt) -> list[str]:
    items = []
    for li in sdt.iter(qn("w:listItem")):
        val = (li.get(qn("w:value")) or li.get(qn("w:displayText")) or "").strip()
        if val and "выберите" not in val.lower():
            items.append(val)
    return items


def _set_sdt_display_text(sdt, value: str) -> bool:
    value = (value or "").strip()
    if not value:
        return False
    pr = sdt.find(qn("w:sdtPr"))
    if pr is not None:
        for plc in list(pr.findall(qn("w:showingPlcHdr"))):
            pr.remove(plc)
    content = sdt.find(qn("w:sdtContent"))
    targets = list((content if content is not None else sdt).iter(qn("w:t")))
    if not targets:
        return False
    targets[0].text = value
    for t in targets[1:]:
        t.text = ""
    return True


def _norm_name_key(s: str) -> str:
    s = (s or "").lower().strip()
    for a, b in (("қ", "к"), ("ү", "у"), ("ұ", "у"), ("ә", "а"), ("ө", "о"), ("і", "и"), ("ң", "н"), ("һ", "х")):
        s = s.replace(a, b)
    return re.split(r"[\s.]+", s)[0]


def _pick_sdt_item(items: list[str], value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value in items:
        return value
    low = value.lower()
    for it in items:
        if low == it.lower() or low in it.lower() or it.lower() in low:
            return it
    key = _norm_name_key(value)
    if len(key) >= 3:
        for it in items:
            if _norm_name_key(it) == key:
                return it
    return value


def _fill_rw_sdts(doc: Document, *, initiator: str, reference: str) -> None:
    """Выпадашки шаблона: инициатор и документ-основание (NCR/ECP) — отдельные SDT в строке."""
    for sdt in doc.element.body.iter(qn("w:sdt")):
        items = _sdt_list_items(sdt)
        if not items:
            continue
        joined = " | ".join(items).lower()
        pr = sdt.find(qn("w:sdtPr"))
        tag = ""
        if pr is not None:
            tag_el = pr.find(qn("w:tag"))
            if tag_el is not None:
                tag = (tag_el.get(qn("w:val")) or "").strip().lower()
        if tag == "initiator" or any(k in joined for k in ("дүйсен", "дуйсен", "бектемір", "бектемир")):
            if initiator:
                _set_sdt_display_text(sdt, _pick_sdt_item(items, initiator) or initiator)
        elif any(k in joined for k in ("ncr", "ecp")):
            if reference:
                _set_sdt_display_text(sdt, reference)


def _fill_header_number(doc: Document, number: str) -> None:
    replacements = {
        "R-WT-0000*": number,
        "R-WT-0000": number,
        "RW-WT-0000*": number,
        "RW-0000": number,
    }
    for section in doc.sections:
        header = section.header
        for p in header.paragraphs:
            _replace_joined_text(p._p, replacements)
        for table in header.tables:
            for trow in table.rows:
                for cell in _unique_row_cells(trow):
                    _replace_joined_text(cell._tc, replacements)


def _fill_header_project(doc: Document, *, number: str, project: str) -> None:
    """Шапка: наименование проекта + номер переделки (ячейка целиком — плейсхолдер режется по run'ам)."""
    project = (project or "").strip()
    number = (number or "").strip()
    for section in doc.sections:
        header = section.header
        for table in header.tables:
            if len(table.rows) < 2:
                continue
            logical = _unique_row_cells(table.rows[1])
            # logo | title | project | rev | number
            if project and len(logical) >= 3:
                _set_cell_text(logical[2], project)
            if number and len(logical) >= 5:
                _set_cell_text(logical[4], number)
            elif number and logical:
                last = logical[-1]
                joined = "".join(last.text or "")
                if "R-WT" in joined or "RW-" in joined or "0000" in joined or not (last.text or "").strip():
                    _set_cell_text(last, number)
    _fill_header_number(doc, number)


def _docx_tc_cells(table: Table, row_idx: int) -> list[_Cell]:
    row = table.rows[row_idx]
    return [_Cell(tc, table) for tc in row._tr.tc_lst]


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


def _row_height_at_least(tr) -> None:
    """Высота строки шаблона без hRule вместе с вертикальным центрированием
    прячет текст, который не влезает в одну строку: длинный первый пункт
    выглядит пустым, короткий следующий остаётся на месте.
    """
    tr_pr = tr.find(qn("w:trPr"))
    if tr_pr is None:
        return
    for height in tr_pr.findall(qn("w:trHeight")):
        height.set(qn("w:hRule"), "atLeast")


def _ensure_line_rows(table: Table, data_start: int, count: int) -> None:
    for i in range(data_start, len(table.rows)):
        _row_height_at_least(table.rows[i]._tr)
    available = max(0, len(table.rows) - data_start)
    need = count - available
    if need <= 0:
        return
    template_row = table.rows[data_start]
    for _ in range(need):
        new_tr = copy.deepcopy(template_row._tr)
        for tc in new_tr.iter(qn("w:t")):
            tc.text = ""
        _row_height_at_least(new_tr)
        table._tbl.append(new_tr)


def _fill_measure_rows(table: Table, lines: list) -> None:
    from backend.signature_font import set_docx_cell_signature

    _ensure_line_rows(table, data_start=1, count=max(len(lines), 1))
    for i, ln in enumerate(lines):
        row = table.rows[1 + i]
        _row_height_at_least(row._tr)
        cells = row.cells
        vals = [
            str(i + 1),
            ln.action or "",
            ln.assembly_drawing or "",
            ln.assembly_rev or "",
            ln.component_no or "",
            ln.component_rev or "",
            ln.qty or "",
            ln.completed_prod or "",
        ]
        for ci, val in enumerate(vals):
            if ci < len(cells):
                _set_cell_text(cells[ci], val)
        if len(cells) > 8 and (ln.signed_qc or "").strip():
            set_docx_cell_signature(cells[8], ln.signed_qc)


def _approved_name_date(row: ReworkRequest, role: str, fallback: User | None = None) -> tuple[str, str]:
    by_role = _approval_by_role(row)
    a = by_role.get(role)
    if a and a.status == "approved":
        return _short(a.user) if a.user else _short(fallback), _fmt_datetime_ru(a.decided_at)
    return "", ""


def _appendix_files(row: ReworkRequest) -> list[ReworkAttachment]:
    """Файлы приложения A для Word: по факту загруженных и лежащих на диске.

    Сознательно не смотрим на `has_appendix_a`: если галочка и файлы разошлись, документ
    всё равно должен уйти с приложением, а не потерять его молча.
    """
    files = [a for a in row.attachments if (ROOT_DIR / a.path).is_file()]
    return sorted(files, key=lambda a: a.sort_order)


def _otk_approval_name_date(row: ReworkRequest) -> tuple[str, str]:
    """Строка «Инженер ОТК» в блоке согласования: кто подписал от ОТК.

    После закрытия ОТК — инженер со своей подписью, до этого — глава ОТК со своим
    согласованием. Если от ОТК ещё никто не согласовал, остаётся ФИО назначенного
    инженера без подписи.
    """
    name, dt = _approved_name_date(row, "qc", row.qc_engineer)
    if not dt:
        name, dt = _approved_name_date(row, "otk_head", row.otk_head)
    if not name and row.qc_engineer:
        name = _short(row.qc_engineer)
    return name, dt


def export_docx(db: Session, user: dict[str, Any], rw_id: uuid.UUID) -> bytes:
    row = _load_rw(db, rw_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail=f"Шаблон не найден: {TEMPLATE_PATH.name}")

    doc = Document(str(TEMPLATE_PATH))
    initiator = (row.initiator_short_name or _short(row.creator) or "").strip()
    reference = (row.reference_document or "").strip()
    appendix_files = _appendix_files(row)
    has_appendix = bool(appendix_files)
    _fill_header_project(doc, number=row.number, project=row.project_name or row.cost_code or "")
    _fill_rw_sdts(doc, initiator=initiator, reference=reference)

    # Table 0 — form fields. Документ-основание — comboBox SDT справа, подпись слева не трогаем.
    if len(doc.tables) > 0:
        t0 = doc.tables[0]
        if len(t0.rows) > 2:
            tcs = _docx_tc_cells(t0, 2)
            if tcs:
                _set_cell_text(tcs[0], _fmt_date_ru(row.form_date or row.submitted_at or row.created_at))
            # tc | SDT инициатор | tc «Подпись» — в подпись Mark по центру, не plain text.
            if len(tcs) > 1 and initiator:
                from backend.signature_font import set_docx_cell_signature

                set_docx_cell_signature(tcs[1], initiator)
                for p in tcs[1].paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if len(t0.rows) > 4 and len(t0.rows[4].cells) > 2:
            _set_cell_text(t0.rows[4].cells[2], row.product_number or "")
        if len(t0.rows) > 5 and len(t0.rows[5].cells) > 2:
            _set_cell_text(t0.rows[5].cells[2], row.reason or "")
        if len(t0.rows) > 6 and len(t0.rows[6].cells) > 2:
            _set_cell_text(t0.rows[6].cells[2], row.what_to_change or "")
        if len(t0.rows) > 7 and len(t0.rows[7].cells) > 3:
            yes_cell, no_cell = t0.rows[7].cells[2], t0.rows[7].cells[3]
            if has_appendix:
                _set_cell_text(yes_cell, "☑ Да / Yes")
                _set_cell_text(no_cell, "☐ Нет / No")
            else:
                _set_cell_text(yes_cell, "☐ Да / Yes")
                _set_cell_text(no_cell, "☑ Нет / No")

    # Table 1 — lines; Signed QC — роспись WireTech Mark (как остальные подписи)
    lines = sorted(row.lines, key=lambda x: x.sort_order)
    if len(doc.tables) > 1:
        _fill_measure_rows(doc.tables[1], lines)

    # Table 2 — approvals: ФИО обычным текстом, Mark только в колонке «Подпись»
    if len(doc.tables) > 2:
        t2 = doc.tables[2]
        qc_name, qc_dt = _otk_approval_name_date(row)

        pm_name, pm_dt = _approved_name_date(row, "pm", row.pm)
        td_name, td_dt = _approved_name_date(row, "tech_dir", row.tech_dir)
        ws_name, ws_dt = _approved_name_date(row, "workshop", row.workshop)

        fill_rows = [
            (2, qc_name, qc_dt),
            (3, pm_name, pm_dt),
            (4, td_name, td_dt),
            (5, ws_name, ws_dt),
        ]
        for ri, name, dt in fill_rows:
            if ri >= len(t2.rows):
                continue
            cells = _docx_tc_cells(t2, ri)
            # 0 role | 1 ФИО | 2 Подпись [| 3 Дата]
            # Пустое ФИО затирает заглушки шаблона (Аманкельдыев и т.п.), пока нет согласования.
            if len(cells) > 1:
                _set_cell_text(cells[1], name)
            if len(cells) > 2 and name and dt:
                from backend.signature_font import set_docx_cell_signature

                set_docx_cell_signature(cells[2], name)
            if len(cells) > 3 and dt:
                _set_cell_text(cells[3], dt)
            # date1…date4 в шаблоне перепутаны относительно строк — пишем в SDT этой же <w:tr>.
            for child in t2.rows[ri]._tr:
                if child.tag != qn("w:sdt"):
                    continue
                if dt:
                    _set_sdt_display_text(child, dt)
                break

    # Table 3 / appendix — embed images
    if len(doc.tables) > 3 and has_appendix:
        t3 = doc.tables[3]
        cell = t3.rows[0].cells[0]
        first = True
        for att in appendix_files:
            img_path = ROOT_DIR / att.path
            if first:
                _add_picture_fit(cell, img_path)
                first = False
            else:
                p = cell.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = p.add_run()
                try:
                    from PIL import Image

                    with Image.open(img_path) as im:
                        w_px, h_px = im.size
                    width_cm = w_px / 96 * 2.54
                    height_cm = h_px / 96 * 2.54
                    scale = min(14.0 / max(width_cm, 0.01), 6.5 / max(height_cm, 0.01), 1.0)
                    run.add_picture(str(img_path), width=Cm(width_cm * scale))
                except Exception:
                    run.add_picture(str(img_path), width=Cm(14.0))
            if att.caption:
                cap = cell.add_paragraph(att.caption)
                cap.alignment = WD_ALIGN_PARAGRAPH.CENTER

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
