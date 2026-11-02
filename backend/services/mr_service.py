"""Производственное задание (ПЗ / Manufacturing Request)."""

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
from docx.oxml.ns import qn
from docx.table import Table, _Cell
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_workshop_head, is_workshop_head_user_id
from backend.config import ROOT_DIR
from backend.models.orm import (
    Department,
    JobPosition,
    MrApproval,
    MrLine,
    MrRequest,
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
from backend.services.pr_payment_service import is_office_manager_user
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

MR_DIR = ROOT_DIR / "data" / "mr"
MR_MAX_BYTES = 25 * 1024 * 1024
MR_SCAN_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"}
TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "MR-Form.docx"

STATUS_LABELS = {
    "draft": "Черновик",
    "approval": "На согласовании",
    "om_print": "Печать / подпись техдира",
    "closed": "Закрыто",
}

APPROVAL_ROLES = (
    ("project_manager", "Проектный менеджер"),
    ("qa_head", "Инженер ОТК"),
    ("workshop_head", "Начальник цеха"),
)

ROLE_LABELS = {k: v for k, v in APPROVAL_ROLES}

CATEGORY_OPTIONS = (
    "Для цеха / Workshop need",
    "Технологический запас / Overconsumption",
)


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
        "office_manager": ("офис-менеджер", "office manager"),
        "technical_director": ("техническ директор", "technical director", "техдир"),
    }.get(code, ())
    rows = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()
    for u in rows:
        jt = (u.job_title or "").lower()
        if any(h in jt for h in hints):
            return u
    return None


def _resolve_approvers(db: Session) -> dict[str, User]:
    prod = _dept_by_code(db, "production")
    otk = _dept_by_code(db, "otk")
    workshop = get_head_for_department(db, prod.id) if prod else None
    qa = get_head_for_department(db, otk.id) if otk else None
    pm = _position_holder(db, "project_manager")
    missing = []
    if not workshop:
        missing.append("начальник цеха (отдел Цех)")
    if not pm:
        missing.append("проектный менеджер (должность project_manager)")
    if not qa:
        missing.append("глава ОТК")
    if missing:
        raise HTTPException(
            status_code=400,
            detail="Не удалось определить согласующих: " + ", ".join(missing),
        )
    assert workshop and pm and qa
    return {"workshop_head": workshop, "project_manager": pm, "qa_head": qa}


def _is_active_user(db: Session, user: dict[str, Any]) -> bool:
    u = db.get(User, uuid.UUID(user["id"]))
    return bool(u and u.is_active)


def _validate_mr_assignee(db: Session, assignee_id: uuid.UUID) -> User:
    assignee = db.get(User, assignee_id)
    if not assignee or not assignee.is_active:
        raise HTTPException(status_code=400, detail="Ответственный не найден или неактивен")
    return assignee


def can_show_mr_nav(db: Session, user: dict[str, Any]) -> bool:
    """Пункт меню / создание: любой активный сотрудник."""
    return _is_active_user(db, user)


def _is_production_user(db: Session, uid: uuid.UUID) -> bool:
    prod = _dept_by_code(db, "production")
    if not prod:
        return False
    u = db.get(User, uid)
    return bool(u and u.is_active and u.department_id == prod.id)


def can_access_mr_nav(db: Session, user: dict[str, Any]) -> bool:
    """Доступ к списку/API модуля: любой активный сотрудник + согласующие/цех (на случай неактивной учётки)."""
    if _is_active_user(db, user):
        return True
    if is_workshop_head(db, user):
        return True
    uid = uuid.UUID(user["id"])
    if _is_production_user(db, uid):
        return True
    try:
        approvers = _resolve_approvers(db)
    except HTTPException:
        approvers = {}
    if any(u.id == uid for u in approvers.values()):
        return True
    if db.scalar(select(MrApproval.id).where(MrApproval.user_id == uid).limit(1)):
        return True
    return False


def can_create_mr(db: Session, user: dict[str, Any]) -> bool:
    return can_show_mr_nav(db, user)


def _load_mr(db: Session, mr_id: uuid.UUID) -> MrRequest:
    row = db.scalars(
        select(MrRequest)
        .where(MrRequest.id == mr_id)
        .options(
            joinedload(MrRequest.creator),
            joinedload(MrRequest.assignee),
            selectinload(MrRequest.lines),
            selectinload(MrRequest.approvals).joinedload(MrApproval.user),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="ПЗ не найдено")
    return row


def _can_view(db: Session, user: dict[str, Any], row: MrRequest) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_workshop_head_user_id(db, uid):
        return True
    if row.creator_id == uid or row.assignee_id == uid:
        return True
    if any(a.user_id == uid for a in row.approvals):
        return True
    if ncr_svc.is_tech_user_id(db, uid):
        return True
    # ОТК открывает ПЗ из NCR / ссылок disposition
    if ncr_svc.is_otk_user_id(db, uid):
        return True
    # Цех видит ПЗ после отправки — чтобы запрашивать материалы со склада
    if row.status != "draft" and _is_production_user(db, uid):
        return True
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr and (ncr.creator_id == uid or ncr.closer_id == uid or ncr.tech_assignee_id == uid):
            return True
    return False


def _can_request_warehouse(db: Session, user: dict[str, Any], row: MrRequest) -> bool:
    """Нач. цеха / участники цеха — после отправки на согласование (не draft)."""
    if row.status == "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if any(a.role == "workshop_head" and a.user_id == uid for a in row.approvals):
        return True
    return _is_production_user(db, uid)


def _linked_wh_briefs(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> list[dict[str, Any]]:
    try:
        from backend.services import wh_service as whs

        return whs.list_for_mr(db, user, mr_id)
    except Exception:
        return []


def mr_has_approved_steps(row: MrRequest) -> bool:
    return any(a.status == "approved" for a in (row.approvals or []))


def _is_edit_unlocked(row: MrRequest) -> bool:
    return row.initiator_edit_unlocked_at is not None


def _can_edit_initiator_unlocked(db: Session, user: dict[str, Any], row: MrRequest) -> bool:
    if row.status == "closed" or not _is_edit_unlocked(row):
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    return row.assignee_id == uid or row.creator_id == uid


def _can_edit_draft(db: Session, user: dict[str, Any], row: MrRequest) -> bool:
    if _can_edit_initiator_unlocked(db, user, row):
        return True
    if row.status != "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    return row.assignee_id == uid or row.creator_id == uid


def _can_submit_draft(db: Session, user: dict[str, Any], row: MrRequest) -> bool:
    if row.status != "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    return row.assignee_id == uid or row.creator_id == uid


def mr_reset_for_reapproval(db: Session, row: MrRequest, *, revision_comment: str | None = None) -> None:
    for a in list(row.approvals):
        db.delete(a)
    db.flush()
    row.status = "draft"
    row.initiator_edit_unlocked_at = None
    row.om_scan_path = None
    row.om_scan_name = None
    row.om_print_at = None
    row.submitted_at = None
    if revision_comment:
        row.reject_comment = revision_comment
    row.updated_at = _now()


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


from backend.timeutil import fmt_date_ru as _fmt_date_ru


def _mr_dict(db: Session, user: dict[str, Any], row: MrRequest) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    my_approval = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)
    ncr_brief = None
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr:
            ncr_brief = {"id": str(ncr.id), "display_number": ncr.display_number, "status": ncr.status}
    edit_unlocked = _is_edit_unlocked(row)
    can_om = (
        row.status == "om_print"
        and not edit_unlocked
        and (row.creator_id == uid or user.get("role") in {"admin", "management"})
    )
    cc = _cost_code_brief(db, row.cost_code)
    return {
        "id": str(row.id),
        "number": row.number,
        "project_name": row.project_name or "",
        "cost_code": row.cost_code or "",
        "cost_code_title": (cc or {}).get("title") or "",
        "cost_code_label": (cc or {}).get("label") or row.project_name or row.cost_code or "",
        "rev": row.rev or "",
        "category": row.category or "",
        "basis": row.basis or "",
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "assignee": _user_brief(row.assignee),
        "initiator_short_name": row.initiator_short_name or "",
        "ncr_id": str(row.ncr_id) if row.ncr_id else None,
        "ncr": ncr_brief,
        "reject_comment": row.reject_comment or "",
        "om_scan_name": row.om_scan_name or "",
        "has_om_scan": bool(row.om_scan_path),
        "submitted_at": _fmt_dt(row.submitted_at),
        "om_print_at": _fmt_dt(row.om_print_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "lines": [
            {
                "id": str(ln.id),
                "sort_order": ln.sort_order,
                "name": ln.name or "",
                "drawing_no": ln.drawing_no or "",
                "edition": ln.edition or "",
                "qty": ln.qty or "",
            }
            for ln in sorted(row.lines, key=lambda x: x.sort_order)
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
                and row.status not in {"draft", "closed"},
            }
            for a in sorted(
                row.approvals,
                key=lambda x: list(ROLE_LABELS).index(x.role) if x.role in ROLE_LABELS else 99,
            )
        ],
        "revisions": list_form_revisions(
            db,
            "mr",
            row.id,
            role_labels=ROLE_LABELS,
            hide_comments={a.comment for a in row.approvals if a.status == "rejected" and a.comment},
        ),
        "can_edit": _can_edit_draft(db, user, row),
        "can_submit": _can_submit_draft(db, user, row),
        "can_finish_edit": _can_edit_initiator_unlocked(db, user, row) and row.status != "draft",
        "initiator_edit_unlocked_at": (
            row.initiator_edit_unlocked_at.isoformat() if row.initiator_edit_unlocked_at else None
        ),
        "can_decide": bool(my_approval) and row.status == "approval" and not edit_unlocked,
        "my_approval_role": my_approval.role if my_approval else None,
        "can_om_upload": can_om,
        "can_request_warehouse": _can_request_warehouse(db, user, row),
        "linked_wh_requests": _linked_wh_briefs(db, user, row.id),
        "can_export": True,
        "can_delete": user.get("role") == "admin",
        "edit_request": _mr_edit_request_flags(db, user, row),
    }


def _mr_edit_request_flags(db: Session, user: dict[str, Any], row: MrRequest) -> dict[str, Any]:
    from backend.services import edit_request_service as ers

    return ers.edit_flags(db, user, "mr", str(row.id))


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "can_access_nav": can_access_mr_nav(db, user),
        "can_create": can_create_mr(db, user),
        "is_office_manager": is_office_manager_user(db, uuid.UUID(user["id"])),
        "status_labels": STATUS_LABELS,
        "role_labels": ROLE_LABELS,
        "category_options": list(CATEGORY_OPTIONS),
        "cost_codes": pr_reg.list_cost_codes(db, user, active_only=True),
        "tech_projects": tech_proj.list_projects_for_meta(db, user),
        "tech_candidates": ncr_svc.list_tech_candidates(db),
    }


def list_mrs(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_mr_nav(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к ПЗ")
    rows = db.scalars(
        select(MrRequest)
        .options(
            joinedload(MrRequest.creator),
            joinedload(MrRequest.assignee),
            selectinload(MrRequest.lines),
            selectinload(MrRequest.approvals).joinedload(MrApproval.user),
        )
        .order_by(MrRequest.updated_at.desc())
    ).unique().all()
    return [_mr_dict(db, user, row) for row in rows if _can_view(db, user, row)]


def _mr_inbox_pending(user: dict[str, Any], row: MrRequest) -> tuple[bool, str | None]:
    """Карточка «ждёт вас» — только у реального ответственного, не у всего руководства."""
    uid = uuid.UUID(user["id"])
    if row.status == "approval":
        mine = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)
        if mine:
            return True, ROLE_LABELS.get(mine.role, mine.role)
    if row.status == "om_print" and row.creator_id == uid:
        return True, "Печать / скан техдира"
    if row.status == "draft" and (row.assignee_id == uid or row.creator_id == uid):
        return True, "Черновик / доработка"
    return False, None


def list_mrs_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Лёгкий список ПЗ для дашборда: без 403, с my_pending для согласующих и инициатора (скан)."""
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(MrRequest)
        .options(
            joinedload(MrRequest.creator),
            joinedload(MrRequest.assignee),
            selectinload(MrRequest.approvals).joinedload(MrApproval.user),
        )
        .order_by(MrRequest.updated_at.desc())
        .limit(400)
    ).unique().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        pending, step = _mr_inbox_pending(user, row)
        items.append(
            {
                "kind": "mr",
                "id": str(row.id),
                "number": row.number,
                "title": f"ПЗ {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "ПЗ",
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


def get_mr(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _mr_dict(db, user, row)


def _normalize_category(value: Any) -> str:
    raw = _clean(value, 128)
    if not raw:
        return ""
    for opt in CATEGORY_OPTIONS:
        if raw == opt or raw.lower() == opt.lower():
            return opt
        if raw.lower() in opt.lower() or opt.lower() in raw.lower():
            return opt
    raise HTTPException(
        status_code=400,
        detail=f"Категория задания: выберите одно из — {'; '.join(CATEGORY_OPTIONS)}",
    )


def _apply_cost_code(db: Session, row: MrRequest, code: Any) -> None:
    resolved = prs.require_active_cost_code(db, code)
    cc = db.get(PrCostCode, resolved)
    row.cost_code = resolved
    if cc and (cc.title or "").strip():
        row.project_name = f"{cc.code} — {cc.title}".strip()[:256]
    else:
        row.project_name = resolved[:256]


def _apply_project(db: Session, row: MrRequest, body: dict[str, Any]) -> None:
    if tech_proj.apply_from_body(db, row, body) is not None:
        return
    if body.get("cost_code"):
        _apply_cost_code(db, row, body.get("cost_code"))


def _cost_code_brief(db: Session, code: str | None) -> dict[str, Any] | None:
    if not code:
        return None
    cc = db.get(PrCostCode, code)
    if not cc:
        return {"code": code, "title": "", "label": code}
    return pr_reg.cost_code_dict(cc)


def _next_number(db: Session) -> str:
    """MR-WT-0001, MR-WT-0002, …"""
    prefix = "MR-WT-"
    rows = db.scalars(select(MrRequest.number).where(MrRequest.number.like(f"{prefix}%"))).all()
    max_n = 0
    for num in rows:
        m = re.search(rf"^{re.escape(prefix)}(\d+)$", num or "", flags=re.I)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"{prefix}{max_n + 1:04d}"


def _validate_number(db: Session, number: str, exclude_id: uuid.UUID | None = None) -> str:
    number = _clean(number, 64)
    if not number:
        raise HTTPException(status_code=400, detail="Укажите номер ПЗ (например MR-WT-0001)")
    q = select(MrRequest).where(MrRequest.number == number)
    if exclude_id:
        q = q.where(MrRequest.id != exclude_id)
    if db.scalar(q):
        raise HTTPException(status_code=400, detail="ПЗ с таким номером уже есть")
    return number


def create_mr(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_mr(db, user):
        raise HTTPException(status_code=403, detail="Нет прав на создание ПЗ")
    uid = uuid.UUID(user["id"])
    creator = db.get(User, uid)
    raw_number = _clean(body.get("number"), 64)
    number = _validate_number(db, raw_number) if raw_number else _next_number(db)
    assignee_raw = body.get("assignee_id") or uid
    try:
        assignee_id = uuid.UUID(str(assignee_raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный ответственный") from exc
    _validate_mr_assignee(db, assignee_id)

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
        existing = db.scalar(select(MrRequest).where(MrRequest.ncr_id == ncr_id))
        if existing:
            raise HTTPException(status_code=400, detail=f"К этому NCR уже привязано ПЗ {existing.number}")

    row = MrRequest(
        number=number,
        project_name="",
        rev=_clean(body.get("rev"), 64),
        category=_normalize_category(body.get("category")),
        basis=_clean(body.get("basis")),
        status="draft",
        creator_id=uid,
        assignee_id=assignee_id,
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

    lines_in = body.get("lines")
    if isinstance(lines_in, list) and lines_in:
        for i, ln in enumerate(lines_in):
            db.add(
                MrLine(
                    mr_id=row.id,
                    sort_order=i + 1,
                    name=_clean(ln.get("name"), 512),
                    drawing_no=_clean(ln.get("drawing_no"), 256),
                    edition=_clean(ln.get("edition"), 64),
                    qty=_clean(ln.get("qty"), 64),
                )
            )
    else:
        db.add(MrLine(mr_id=row.id, sort_order=1))

    if ncr_id and body.get("sync_ncr_doc"):
        ncr = db.get(NcrReport, ncr_id)
        if ncr:
            ncr.disp_mfg = "yes"
            # № документа в NCR — после закрытия заполненного ПЗ
            ncr.disp_mfg_doc = None

    if assignee_id != uid:
        notify(
            db,
            user_id=assignee_id,
            ntype="mr",
            title=f"{number}: вам назначено ПЗ",
            body="Заполните производственное задание и отправьте на согласование.",
            entity_type="mr",
            entity_id=str(row.id),
        )
    db.commit()
    return get_mr(db, user, row.id)


def update_mr(db: Session, user: dict[str, Any], mr_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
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
    if "category" in body:
        row.category = _normalize_category(body.get("category"))
    if "basis" in body:
        row.basis = _clean(body.get("basis"))
    if "assignee_id" in body and body.get("assignee_id"):
        try:
            assignee_id = uuid.UUID(str(body.get("assignee_id")))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный ответственный") from exc
        _validate_mr_assignee(db, assignee_id)
        row.assignee_id = assignee_id
    row.updated_at = _now()
    db.commit()
    return get_mr(db, user, mr_id)


def add_line(db: Session, user: dict[str, Any], mr_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    body = body or {}
    max_sort = max((ln.sort_order for ln in row.lines), default=0)
    db.add(
        MrLine(
            mr_id=row.id,
            sort_order=max_sort + 1,
            name=_clean(body.get("name"), 512),
            drawing_no=_clean(body.get("drawing_no"), 256),
            edition=_clean(body.get("edition"), 64),
            qty=_clean(body.get("qty"), 64),
        )
    )
    row.updated_at = _now()
    db.commit()
    return get_mr(db, user, mr_id)


def update_line(
    db: Session, user: dict[str, Any], mr_id: uuid.UUID, line_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    if "name" in body:
        line.name = _clean(body.get("name"), 512)
    if "drawing_no" in body:
        line.drawing_no = _clean(body.get("drawing_no"), 256)
    if "edition" in body:
        line.edition = _clean(body.get("edition"), 64)
    if "qty" in body:
        line.qty = _clean(body.get("qty"), 64)
    row.updated_at = _now()
    db.commit()
    return get_mr(db, user, mr_id)


def delete_line(db: Session, user: dict[str, Any], mr_id: uuid.UUID, line_id: uuid.UUID) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    line = next((ln for ln in row.lines if ln.id == line_id), None)
    if not line:
        raise HTTPException(status_code=404, detail="Строка не найдена")
    if len(row.lines) <= 1:
        raise HTTPException(status_code=400, detail="Нужна хотя бы одна строка")
    db.delete(line)
    row.updated_at = _now()
    db.commit()
    return get_mr(db, user, mr_id)


def finish_mr_edit(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_edit_initiator_unlocked(db, user, row):
        raise HTTPException(status_code=403, detail="Завершить редактирование может инициатор или ответственный")
    if row.status == "draft":
        raise HTTPException(status_code=400, detail="Черновик отправляется на согласование кнопкой «На согласование»")
    pending = next((a for a in row.approvals if a.status == "pending"), None)
    row.initiator_edit_unlocked_at = None
    row.reject_comment = None
    row.updated_at = _now()
    if pending and pending.user_id:
        notify(
            db,
            user_id=pending.user_id,
            ntype="mr",
            title=f"{row.number}: согласование ПЗ",
            body="Внесены правки. Требуется ваше решение.",
            entity_type="mr",
            entity_id=str(row.id),
        )
    elif row.status == "om_print" and row.creator_id:
        notify(
            db,
            user_id=row.creator_id,
            ntype="mr",
            title=f"{row.number}: печать ПЗ",
            body="Правки внесены. Можно загрузить скан подписи техдира.",
            entity_type="mr",
            entity_id=str(row.id),
        )
    db.commit()
    return get_mr(db, user, mr_id)


def submit_mr(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if not _can_submit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только черновик")
    if not row.number:
        raise HTTPException(status_code=400, detail="Укажите номер ПЗ")
    if not (row.project_name or "").strip():
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    if not (row.category or "").strip():
        raise HTTPException(status_code=400, detail="Выберите категорию задания")
    if row.category not in CATEGORY_OPTIONS:
        raise HTTPException(status_code=400, detail="Некорректная категория задания")
    filled = [ln for ln in row.lines if (ln.name or "").strip() or (ln.drawing_no or "").strip()]
    if not filled:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну позицию")

    for a in list(row.approvals):
        db.delete(a)
    db.flush()

    approvers = _resolve_approvers(db)
    for role, _label in APPROVAL_ROLES:
        db.add(MrApproval(mr_id=row.id, role=role, user_id=approvers[role].id, status="pending"))
        notify(
            db,
            user_id=approvers[role].id,
            ntype="mr",
            title=f"{row.number}: согласование ПЗ",
            body=f"Требуется ваше согласование ({ROLE_LABELS[role]}).",
            entity_type="mr",
            entity_id=str(row.id),
        )

    row.status = "approval"
    row.submitted_at = _now()
    row.reject_comment = None
    row.initiator_edit_unlocked_at = None
    row.updated_at = _now()
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr:
            ncr.disp_mfg = "yes"
            # номер подставим в NCR при полном закрытии ПЗ
    db.commit()
    return get_mr(db, user, mr_id)


def decide_mr(
    db: Session,
    user: dict[str, Any],
    mr_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    if _is_edit_unlocked(row):
        raise HTTPException(status_code=409, detail="Согласование приостановлено: идёт редактирование")
    if row.status != "approval":
        raise HTTPException(status_code=400, detail="ПЗ не на согласовании")
    uid = uuid.UUID(user["id"])
    decision = (decision or "").strip().lower()
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="decision: approved | rejected")
    mine = next((a for a in row.approvals if a.user_id == uid and a.status == "pending"), None)
    if not mine and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Нет задачи на согласование")
    if not mine:
        mine = next((a for a in row.approvals if a.status == "pending"), None)
        if not mine:
            raise HTTPException(status_code=400, detail="Нет ожидающих согласований")

    mine.status = decision
    mine.comment = _clean(comment) or None
    mine.decided_at = _now()
    row.updated_at = _now()

    if decision == "rejected":
        row.status = "draft"
        row.reject_comment = mine.comment or f"Отклонено: {ROLE_LABELS.get(mine.role, mine.role)}"
        log_form_revision(
            db,
            actor=user,
            entity_type="mr",
            entity_id=str(row.id),
            role=mine.role,
            role_label=ROLE_LABELS.get(mine.role, mine.role),
            comment=mine.comment or row.reject_comment or "",
        )
        notify(
            db,
            user_id=row.assignee_id,
            ntype="mr",
            title=f"{row.number}: возвращено на доработку",
            body=row.reject_comment,
            entity_type="mr",
            entity_id=str(row.id),
        )
        db.commit()
        return get_mr(db, user, mr_id)

    pending = [a for a in row.approvals if a.status == "pending"]
    if not pending:
        row.status = "om_print"
        row.om_print_at = _now()
        notify(
            db,
            user_id=row.creator_id,
            ntype="mr",
            title=f"{row.number}: печать и подпись техдира",
            body="Скачайте Word, отнесите на подпись техдиру и загрузите скан в WireFlow.",
            entity_type="mr",
            entity_id=str(row.id),
        )
        if row.assignee_id and row.assignee_id != row.creator_id:
            notify(
                db,
                user_id=row.assignee_id,
                ntype="mr",
                title=f"{row.number}: согласовано — ожидает скан",
                body="Инициатор печатает документ и загружает скан подписи технического директора.",
                entity_type="mr",
                entity_id=str(row.id),
            )
    db.commit()
    return get_mr(db, user, mr_id)


def upload_om_scan(db: Session, user: dict[str, Any], mr_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    row = _load_mr(db, mr_id)
    uid = uuid.UUID(user["id"])
    if row.status != "om_print":
        raise HTTPException(status_code=400, detail="Скан принимают на этапе печати")
    if not (row.creator_id == uid or user.get("role") in {"admin", "management"}):
        raise HTTPException(status_code=403, detail="Скан загружает инициатор документа")

    dest = MR_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=MR_MAX_BYTES)
    if path.suffix.lower() not in MR_SCAN_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Скан: PDF, PNG, JPG, WEBP или GIF")
    if row.om_scan_path:
        remove_file(ROOT_DIR / row.om_scan_path)
    row.om_scan_path = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    row.om_scan_name = (original_name or path.name)[:256]
    row.status = "closed"
    row.closed_at = _now()
    row.updated_at = _now()
    notify(
        db,
        user_id=row.assignee_id,
        ntype="mr",
        title=f"{row.number}: ПЗ закрыто",
        body="Скан с подписью техдира загружен.",
        entity_type="mr",
        entity_id=str(row.id),
    )
    if row.ncr_id:
        ncr = db.get(NcrReport, row.ncr_id)
        if ncr:
            ncr.disp_mfg = "yes"
            ncr.disp_mfg_doc = row.number
        if ncr and ncr.tech_assignee_id:
            notify(
                db,
                user_id=ncr.tech_assignee_id,
                ntype="ncr",
                title=f"{ncr.display_number}: ПЗ закрыто",
                body=f"Можно сдать раздел 5 NCR — связанное ПЗ {row.number} закрыто.",
                entity_type="ncr",
                entity_id=str(ncr.id),
            )
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(row.id, path, row.om_scan_name or path.name, row.number)
    return get_mr(db, user, mr_id)


def get_om_scan_path(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> tuple[Path, str]:
    row = _load_mr(db, mr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not row.om_scan_path:
        raise HTTPException(status_code=404, detail="Скан не загружен")
    path = ROOT_DIR / row.om_scan_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл скана не найден")
    return path, row.om_scan_name or path.name


def linked_mr_for_ncr(db: Session, ncr_id: uuid.UUID) -> MrRequest | None:
    return db.scalars(
        select(MrRequest)
        .where(MrRequest.ncr_id == ncr_id)
        .options(
            joinedload(MrRequest.creator),
            joinedload(MrRequest.assignee),
            selectinload(MrRequest.lines),
            selectinload(MrRequest.approvals).joinedload(MrApproval.user),
        )
        .order_by(MrRequest.created_at.desc())
    ).unique().first()


def linked_mr_brief(db: Session, ncr_id: uuid.UUID) -> dict[str, Any] | None:
    row = linked_mr_for_ncr(db, ncr_id)
    if not row:
        return None
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "is_closed": row.status == "closed",
    }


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


def _cell_text(cell: _Cell) -> str:
    return (cell.text or "").strip()


def _replace_checkbox_in_cell(cell: _Cell, checked: bool) -> None:
    mark = "☑" if checked else "☐"
    for p in cell.paragraphs:
        for r in p.runs:
            if "☐" in (r.text or "") or "☑" in (r.text or "") or "☒" in (r.text or ""):
                r.text = re.sub(r"[☐☑☒]", mark, r.text)
    full = _cell_text(cell)
    if full in {"☐", "☑", "☒", ""}:
        _set_cell_text(cell, mark)


def _sdt_list_items(sdt) -> list[str]:
    items = []
    for li in sdt.iter(qn("w:listItem")):
        val = (li.get(qn("w:value")) or li.get(qn("w:displayText")) or "").strip()
        if val and "выберите" not in val.lower():
            items.append(val)
    return items


def _sdt_kind(sdt) -> str | None:
    """category | person | None — по содержимому listItem comboBox."""
    items = _sdt_list_items(sdt)
    if not items:
        return None
    joined = " | ".join(items).lower()
    if any(k in joined for k in ("цех", "workshop", "запас", "overconsumption", "категор")):
        return "category"
    return "person"


def _set_sdt_display_text(sdt, value: str) -> bool:
    """Записать значение в comboBox SDT и снять placeholder (showingPlcHdr)."""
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
    """Точное или нечёткое совпадение значения с пунктами списка."""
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


def _fill_combo_sdts(doc: Document, *, category: str, initiator: str) -> None:
    for sdt in doc.element.body.iter(qn("w:sdt")):
        kind = _sdt_kind(sdt)
        items = _sdt_list_items(sdt)
        if kind == "category" and category:
            _set_sdt_display_text(sdt, _pick_sdt_item(items, category) or category)
        elif kind == "person" and initiator:
            _set_sdt_display_text(sdt, _pick_sdt_item(items, initiator) or initiator)


def _tr_direct_tcs(tr) -> list:
    """Прямые дочерние w:tc строки, включая tc внутри cell-level SDT."""
    out = []
    for child in tr:
        tag = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
        if tag == "tc":
            out.append(child)
        elif tag == "sdt":
            content = child.find(qn("w:sdtContent"))
            root = content if content is not None else child
            for tc in root.findall(qn("w:tc")):
                out.append(tc)
    return out


def _set_tc_text(tc, text: str) -> None:
    from docx.oxml import OxmlElement

    text = text or ""
    texts = list(tc.iter(qn("w:t")))
    if texts:
        texts[0].text = text
        for t in texts[1:]:
            t.text = ""
        return
    p = tc.find(qn("w:p"))
    if p is None:
        p = OxmlElement("w:p")
        tc.append(p)
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    if text.startswith(" ") or text.endswith(" "):
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = text
    r.append(t)
    p.append(r)


def _fill_initiator_block(table: Table, row: MrRequest) -> None:
    """Дата / подпись инициатора / основание — с учётом cell-level comboBox SDT в строке."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    from backend.signature_font import set_docx_cell_signature

    date_s = _fmt_date_ru(row.created_at)
    basis = (row.basis or "").strip()
    initiator = (row.initiator_short_name or _short(row.creator) or "").strip()

    for i, trow in enumerate(table.rows):
        joined = " ".join(_cell_text(c) for c in trow.cells).lower()
        if "дата" in joined and "инициатор" in joined and i + 1 < len(table.rows):
            tcs = _tr_direct_tcs(table.rows[i + 1]._tr)
            # дата | инициатор(SDT) | подпись
            if tcs:
                _set_tc_text(tcs[0], date_s)
            if initiator and len(tcs) >= 3:
                sig_cell = _Cell(tcs[2], table)
                set_docx_cell_signature(sig_cell, initiator)
                for p in sig_cell.paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif initiator and tcs:
                sig_cell = _Cell(tcs[-1], table)
                set_docx_cell_signature(sig_cell, initiator)
                for p in sig_cell.paragraphs:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if "категор" in joined or "request category" in joined:
            if i + 1 < len(table.rows) and basis:
                val_tcs = _tr_direct_tcs(table.rows[i + 1]._tr)
                # Основание — только в нижней ячейке «Для цеха / Workshop need».
                if len(val_tcs) >= 2:
                    _set_tc_text(val_tcs[-1], basis)
        elif ("основан" in joined or "based on" in joined) and "категор" not in joined:
            val_tcs = _tr_direct_tcs(trow._tr)
            if len(val_tcs) >= 2 and basis:
                _set_tc_text(val_tcs[-1], basis)
            elif basis:
                uniq = _unique_cells(trow)
                target = uniq[-1] if uniq else trow.cells[0]
                cur = _cell_text(target).lower()
                if "основан" not in cur and "based on" not in cur:
                    _set_cell_text(target, basis)


def _fill_header(doc: Document, row: MrRequest) -> None:
    number = row.number or ""
    project = row.project_name or ""
    rev = row.rev or ""
    for section in doc.sections:
        header = section.header
        for table in header.tables:
            if len(table.rows) < 2:
                continue
            # Row 1 (values): doc title | project | rev | MR number
            vals = table.rows[1].cells
            # Unique logical cells: logo, title, project, rev, number
            seen: set[int] = set()
            logical: list[_Cell] = []
            for cell in vals:
                eid = id(cell._tc)
                if eid in seen:
                    continue
                seen.add(eid)
                logical.append(cell)
            if len(logical) >= 5:
                if project:
                    _set_cell_text(logical[2], project)
                if rev:
                    _set_cell_text(logical[3], rev)
                if number:
                    _set_cell_text(logical[4], number)
            elif len(logical) >= 3 and number:
                _set_cell_text(logical[-1], number)
        for p in header.paragraphs:
            for r in p.runs:
                t = r.text or ""
                if "MR-WT-0000" in t:
                    r.text = t.replace("MR-WT-0000*", number).replace("MR-WT-0000", number)


def _ensure_line_rows(table: Table, data_start: int, count: int) -> None:
    approval_idx = None
    for i, trow in enumerate(table.rows):
        joined = " ".join(_cell_text(c) for c in trow.cells).lower()
        if "согласован" in joined or "approval" in joined:
            approval_idx = i
            break
    if approval_idx is None:
        approval_idx = len(table.rows)
    available = max(0, approval_idx - data_start)
    need = count - available
    if need <= 0:
        return
    template_row = table.rows[data_start]
    for _ in range(need):
        new_tr = copy.deepcopy(template_row._tr)
        for tc in new_tr.iter(qn("w:t")):
            tc.text = ""
        template_row._tr.addnext(new_tr)


def _unique_cells(row) -> list[_Cell]:
    seen: set[int] = set()
    out: list[_Cell] = []
    for cell in row.cells:
        eid = id(cell._tc)
        if eid in seen:
            continue
        seen.add(eid)
        out.append(cell)
    return out


def export_docx(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> bytes:
    row = _load_mr(db, mr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail=f"Шаблон не найден: {TEMPLATE_PATH.name}")

    doc = Document(str(TEMPLATE_PATH))
    _fill_header(doc, row)
    initiator = (row.initiator_short_name or _short(row.creator) or "").strip()
    _fill_combo_sdts(doc, category=row.category or "", initiator=initiator)

    if doc.tables:
        table = doc.tables[0]
        try:
            _fill_initiator_block(table, row)
        except Exception:
            pass

        header_idx = None
        for i, trow in enumerate(table.rows):
            joined = " ".join(_cell_text(c) for c in trow.cells).lower()
            if "наименование" in joined and ("чертеж" in joined or "drawing" in joined):
                header_idx = i
                break
        lines = sorted(row.lines, key=lambda x: x.sort_order)
        if header_idx is not None:
            data_start = header_idx + 1
            _ensure_line_rows(table, data_start, max(len(lines), 1))
            approval_idx = len(table.rows)
            for i, trow in enumerate(table.rows):
                joined = " ".join(_cell_text(c) for c in trow.cells).lower()
                if "согласован" in joined or "approval" in joined:
                    approval_idx = i
                    break
            for li, ln in enumerate(lines):
                ri = data_start + li
                if ri >= approval_idx:
                    break
                cells = table.rows[ri].cells
                # № | Description | Drawing | Rev | Qty — учитываем merge нового шаблона
                mapping = [
                    (0, str(li + 1)),
                    (1, ln.name or ""),
                    (4, ln.drawing_no or ""),
                    (7, ln.edition or ""),
                    (8, ln.qty or ""),
                ]
                for ci, v in mapping:
                    if ci < len(cells):
                        _set_cell_text(cells[ci], v)

        by_role = {a.role: a for a in row.approvals}
        role_row_hints = {
            "project_manager": ("проектный менеджер", "project manager"),
            "qa_head": ("инженер отк", "qc engineer", "контроль качества", "qa "),
            "workshop_head": ("начальник цеха", "workshop manager"),
        }
        for trow in table.rows:
            joined = " ".join(_cell_text(c) for c in trow.cells).lower()
            matched_role = None
            for role, hints in role_row_hints.items():
                if any(h in joined for h in hints):
                    matched_role = role
                    break
            if matched_role:
                a = by_role.get(matched_role)
                cells = trow.cells
                name = _short(a.user) if a and a.user else ""
                if a and a.status == "approved":
                    sig, dt = name, _fmt_date_ru(a.decided_at)
                elif a and a.status == "rejected":
                    sig, dt = "Отклонено", _fmt_date_ru(a.decided_at)
                else:
                    sig, dt = "", ""
                if len(cells) > 3 and name:
                    _set_cell_text(cells[3], name)
                if len(cells) > 6:
                    if a and a.status == "approved" and sig:
                        from backend.signature_font import set_docx_cell_signature

                        set_docx_cell_signature(cells[6], sig)
                    else:
                        _set_cell_text(cells[6], sig)
                if len(cells) > 7:
                    _set_cell_text(cells[7], dt)
                continue
            if "технический директор" in joined or "technical director" in joined:
                td = _position_holder(db, "technical_director")
                name = _short(td) if td else ""
                if name and len(trow.cells) > 3:
                    _set_cell_text(trow.cells[3], name)
                if row.status == "closed" and len(trow.cells) > 6:
                    from backend.signature_font import set_docx_cell_signature

                    set_docx_cell_signature(trow.cells[6], name)
                    _set_cell_text(trow.cells[7], _fmt_date_ru(row.closed_at or row.om_print_at))

    buf = BytesIO()
    doc.save(buf)
    raw = buf.getvalue()
    try:
        src = BytesIO(raw)
        out = BytesIO()
        with ZipFile(src, "r") as zin, ZipFile(out, "w", ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith(".xml"):
                    try:
                        text = data.decode("utf-8")
                    except UnicodeDecodeError:
                        zout.writestr(item, data)
                        continue
                    text = text.replace("MR-WT-0000*", row.number).replace("MR-WT-0000", row.number)
                    data = text.encode("utf-8")
                zout.writestr(item, data)
        raw = out.getvalue()
    except Exception:
        pass
    return raw
