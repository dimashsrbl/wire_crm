"""Согласование чертежей (DWG): конструктор → ведущий → технолог → конфигуратор."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_head_of_department
from backend.config import ROOT_DIR
from backend.models.orm import (
    Department,
    DocumentEditRequest,
    DrawingApproval,
    DrawingPdf,
    DrawingRequest,
    JobPosition,
    User,
)
from backend.services import ncr_service as ncr_svc
from backend.services.entity_history_service import list_form_revisions, log_form_revision
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

DWG_DIR = ROOT_DIR / "data" / "dwg"
DWG_MAX_BYTES = 40 * 1024 * 1024
PDF_SUFFIXES = {".pdf"}

STATUS_LABELS = {
    "draft": "Черновик",
    "await_lead": "У ведущего конструктора",
    "await_tech": "У технолога",
    "await_configurator": "У конфигуратора",
    "closed": "Принято",
}

ROLE_LABELS = {
    "lead": "Ведущий конструктор",
    "tech": "Технолог",
    "configurator": "Конфигуратор",
}

DWG_EDIT_AFTER_TECH = "Технолог уже согласовал чертёж. Запросить правку нельзя."
DWG_EDIT_APPLY_BLOCKED = (
    "Технолог уже согласовал этот чертёж, правку применить нельзя. Отклоните запрос."
)
DWG_ROUTE_HELD = (
    "По чертежу есть нерассмотренный запрос на редактирование. "
    "Согласование остановлено, пока администратор его не решит."
)

STATUS_DECIDE_ROLE = {
    "await_lead": "lead",
    "await_tech": "tech",
    "await_configurator": "configurator",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    s = str(value or "").strip()
    if max_len is not None:
        s = s[:max_len]
    return s


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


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


def _title_blob(user: User) -> str:
    return " ".join(
        [
            user.job_title or "",
            user.position.title if user.position else "",
        ]
    ).lower()


def _dept_by_code(db: Session, code: str) -> Department | None:
    return db.scalar(select(Department).where(Department.code == code))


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


def _is_designer_user(user: User, design_dept_id: uuid.UUID | None) -> bool:
    blob = _title_blob(user)
    if "конструктор" in blob or "design" in blob:
        return True
    return bool(design_dept_id and user.department_id == design_dept_id)


def _is_lead_title(user: User) -> bool:
    blob = _title_blob(user)
    return "ведущ" in blob and "конструктор" in blob


def _skips_lead_review(db: Session, user_id: uuid.UUID) -> bool:
    """Ведущий конструктор или начальник отдела конструкторов — сразу к технологу."""
    u = db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.position), joinedload(User.department))
    ).unique().first()
    if not u or not u.is_active:
        return False
    if _is_lead_title(u):
        return True
    design = _dept_by_code(db, "design")
    if design and is_head_of_department(db, user_id, design.id):
        return True
    return False


def _is_configurator_user(user: User, config_dept_id: uuid.UUID | None) -> bool:
    blob = _title_blob(user)
    dept_code = (user.department.code if user.department else "") or ""
    if "конфигуратор" in blob or "configurator" in blob or dept_code == "configurator":
        return True
    return bool(config_dept_id and user.department_id == config_dept_id)


def is_designer_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = db.scalars(
        select(User).where(User.id == user_id).options(joinedload(User.position), joinedload(User.department))
    ).unique().first()
    if not u:
        return False
    design = _dept_by_code(db, "design")
    return _is_designer_user(u, design.id if design else None)


def is_configurator_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = db.scalars(
        select(User).where(User.id == user_id).options(joinedload(User.position), joinedload(User.department))
    ).unique().first()
    if not u:
        return False
    cfg = _dept_by_code(db, "configurator")
    return _is_configurator_user(u, cfg.id if cfg else None)


def _resolve_lead(db: Session) -> User:
    design = _dept_by_code(db, "design")
    users = _active_users(db)
    leads = [u for u in users if _is_lead_title(u)]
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
        first = next((u for u in users if u.department_id == design.id), None)
        if first:
            return first
    raise HTTPException(status_code=400, detail="Не удалось определить ведущего конструктора")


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
        "process_engineer": ("инженер-технолог", "технолог", "process engineer"),
    }.get(code, ())
    if not hints:
        return None
    for u in _active_users(db):
        blob = _title_blob(u)
        if any(h in blob for h in hints):
            return u
    return None


def _resolve_tech(db: Session) -> User:
    tech = _position_holder(db, "process_engineer")
    if tech:
        return tech
    raise HTTPException(
        status_code=400,
        detail="Не удалось определить технолога (должность process_engineer)",
    )


def _resolve_configurator(db: Session) -> User:
    cfg = _dept_by_code(db, "configurator")
    users = _active_users(db)
    ones = [u for u in users if _is_configurator_user(u, cfg.id if cfg else None)]
    if ones:
        return ones[0]
    raise HTTPException(status_code=400, detail="Не удалось определить конфигуратора (отдел Конфигуратор)")


def _parse_tech_assignee(db: Session, body: dict[str, Any]) -> uuid.UUID:
    raw = body.get("tech_id") or body.get("assignee_id")
    if not raw:
        raise HTTPException(status_code=400, detail="Выберите технолога для проверки")
    try:
        tech_id = uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный технолог") from exc
    if not ncr_svc.is_tech_user_id(db, tech_id):
        raise HTTPException(status_code=400, detail="Выбранный сотрудник не является технологом")
    return tech_id


def list_tech_candidates(db: Session) -> list[dict[str, Any]]:
    return ncr_svc.list_tech_candidates(db)


def is_tech_user_id(db: Session, user_id: uuid.UUID) -> bool:
    try:
        return _resolve_tech(db).id == user_id
    except HTTPException:
        pass
    u = db.scalars(
        select(User).where(User.id == user_id).options(joinedload(User.position), joinedload(User.department))
    ).unique().first()
    if not u:
        return False
    blob = _title_blob(u)
    dept_code = (u.department.code if u.department else "") or ""
    return "технолог" in blob or dept_code == "tech"


def can_show_dwg_nav(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_designer_user_id(db, uid) or is_configurator_user_id(db, uid) or is_tech_user_id(db, uid):
        return True
    return False


def can_create_dwg(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return is_designer_user_id(db, uuid.UUID(user["id"]))


def can_access_dwg(db: Session, user: dict[str, Any]) -> bool:
    if can_show_dwg_nav(db, user):
        return True
    uid = uuid.UUID(user["id"])
    if db.scalar(select(DrawingApproval.id).where(DrawingApproval.user_id == uid).limit(1)):
        return True
    if db.scalar(
        select(DrawingRequest.id)
        .where(
            (DrawingRequest.creator_id == uid)
            | (DrawingRequest.lead_id == uid)
            | (DrawingRequest.tech_id == uid)
            | (DrawingRequest.configurator_id == uid)
        )
        .limit(1)
    ):
        return True
    return False


def _load(db: Session, drawing_id: uuid.UUID) -> DrawingRequest:
    row = db.scalars(
        select(DrawingRequest)
        .where(DrawingRequest.id == drawing_id)
        .options(
            joinedload(DrawingRequest.creator),
            joinedload(DrawingRequest.lead),
            joinedload(DrawingRequest.tech),
            joinedload(DrawingRequest.configurator),
            selectinload(DrawingRequest.approvals).joinedload(DrawingApproval.user),
            selectinload(DrawingRequest.pdfs),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Чертёж не найден")
    return row


def tech_already_approved(row: Any) -> bool:
    """Технолог уже подписал, чертёж у конфигуратора или закрыт."""
    status = getattr(row, "status", "") or ""
    if status in {"await_configurator", "closed"}:
        return True
    approvals = getattr(row, "approvals", None) or []
    return any(getattr(item, "role", "") == "tech" and getattr(item, "status", "") == "approved" for item in approvals)


def edit_apply_block_reason(row: Any) -> str:
    if tech_already_approved(row):
        return DWG_EDIT_APPLY_BLOCKED
    return ""


def _pending_edit_ids(db: Session) -> set[str]:
    return set(
        db.scalars(
            select(DocumentEditRequest.entity_id).where(
                DocumentEditRequest.entity_type == "dwg",
                DocumentEditRequest.status == "pending",
            )
        ).all()
    )


def _edit_route_held(db: Session, drawing_id: uuid.UUID) -> bool:
    from backend.services.edit_request_service import pending_for_entity

    return pending_for_entity(db, "dwg", str(drawing_id)) is not None


def _assert_route_open(db: Session, row: DrawingRequest) -> None:
    if _edit_route_held(db, row.id):
        raise HTTPException(status_code=400, detail=DWG_ROUTE_HELD)


def _can_view(db: Session, user: dict[str, Any], row: DrawingRequest) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.creator_id == uid or row.lead_id == uid or row.tech_id == uid or row.configurator_id == uid:
        return True
    if any(a.user_id == uid for a in row.approvals):
        return True
    if is_designer_user_id(db, uid) or is_configurator_user_id(db, uid) or is_tech_user_id(db, uid):
        return True
    return False


def _can_edit_fields(db: Session, user: dict[str, Any], row: DrawingRequest) -> bool:
    """Черновик и ожидание ведущего. После его согласования карточка закрыта."""
    uid = uuid.UUID(user["id"])
    if row.status not in {"draft", "await_lead"}:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    if row.creator_id == uid:
        return True
    if row.status == "await_lead" and (row.lead_id == uid or _is_acting_lead(db, uid)):
        return True
    return False


def _is_acting_lead(db: Session, uid: uuid.UUID) -> bool:
    try:
        return _resolve_lead(db).id == uid
    except HTTPException:
        return False


def _can_decide(db: Session, user: dict[str, Any], row: DrawingRequest) -> bool:
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        return False
    uid = uuid.UUID(user["id"])
    if user.get("role") in {"admin", "management"}:
        return True
    pending = next((a for a in row.approvals if a.role == role and a.status == "pending"), None)
    if pending and pending.user_id == uid:
        return True
    if role == "lead" and (row.lead_id == uid or _is_acting_lead(db, uid)):
        return True
    if role == "tech" and row.tech_id == uid:
        return True
    if role == "configurator" and is_configurator_user_id(db, uid):
        return True
    return False


def _next_number(db: Session) -> str:
    year = datetime.now().year
    prefix = f"DWG-{year}-"
    rows = db.scalars(select(DrawingRequest.number).where(DrawingRequest.number.like(f"{prefix}%"))).all()
    max_n = 0
    for num in rows:
        m = re.search(rf"^{re.escape(prefix)}(\d+)$", num or "", flags=re.I)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"{prefix}{max_n + 1:04d}"


def _dwg_dict(db: Session, user: dict[str, Any], row: DrawingRequest) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    can_edit = _can_edit_fields(db, user, row)
    can_submit = row.status == "draft" and (
        user.get("role") in {"admin", "management"} or row.creator_id == uid
    )
    skips_lead = bool(can_submit and _skips_lead_review(db, row.creator_id))
    decide_role = STATUS_DECIDE_ROLE.get(row.status)
    can_decide = _can_decide(db, user, row)
    requires_tech_assignee = (
        (row.status == "await_lead" and can_decide and decide_role == "lead")
        or (row.status == "draft" and can_submit and skips_lead)
    )
    return {
        "id": str(row.id),
        "number": row.number,
        "title": row.title or "",
        "part_number": row.part_number or "",
        "drawing_type": row.drawing_type or "",
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "lead": _user_brief(row.lead),
        "tech": _user_brief(row.tech),
        "configurator": _user_brief(row.configurator),
        "initiator_short_name": row.initiator_short_name or "",
        "creator_comment": row.creator_comment or "",
        "lead_comment": row.lead_comment or "",
        "tech_comment": row.tech_comment or "",
        "revision_comment": row.revision_comment or "",
        "has_pdf": _has_pdf(row),
        "pdf_name": _primary_pdf_name(row),
        "pdf_url": f"/api/dwg/{row.id}/pdf" if _has_pdf(row) else None,
        "pdfs": _pdfs_payload(row),
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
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
            "dwg",
            row.id,
            role_labels=ROLE_LABELS,
            hide_comments={a.comment for a in row.approvals if a.status == "revision" and a.comment},
        ),
        "can_edit": can_edit,
        "can_submit": can_submit and _has_pdf(row),
        "skips_lead_on_submit": skips_lead,
        "requires_tech_assignee": requires_tech_assignee,
        "can_upload_pdf": can_edit,
        "can_decide": _can_decide(db, user, row),
        "can_decide_role": STATUS_DECIDE_ROLE.get(row.status),
        "can_recall": _can_recall_from_tech(user, row),
        # FaceID для ведущего временно отключён — обычное согласование как у остальных.
        "requires_face_for_approve": False,
        "can_delete": user.get("role") == "admin",
    }


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    lead = None
    tech = None
    configurator = None
    try:
        lead = _user_brief(_resolve_lead(db))
    except HTTPException:
        pass
    try:
        tech = _user_brief(_resolve_tech(db))
    except HTTPException:
        pass
    try:
        configurator = _user_brief(_resolve_configurator(db))
    except HTTPException:
        pass
    uid = uuid.UUID(user["id"])
    skips_lead = _skips_lead_review(db, uid)
    return {
        "can_access_nav": can_access_dwg(db, user),
        "can_create": can_create_dwg(db, user),
        "status_labels": STATUS_LABELS,
        "role_labels": ROLE_LABELS,
        "lead": lead,
        "tech": tech,
        "configurator": configurator,
        "skips_lead": skips_lead,
        "next_on_submit": "tech" if skips_lead else "lead",
        "tech_candidates": list_tech_candidates(db),
    }


def list_dwgs(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_dwg(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к чертежам")
    rows = db.scalars(
        select(DrawingRequest)
        .options(
            joinedload(DrawingRequest.creator),
            joinedload(DrawingRequest.lead),
            joinedload(DrawingRequest.tech),
            joinedload(DrawingRequest.configurator),
            selectinload(DrawingRequest.approvals).joinedload(DrawingApproval.user),
            selectinload(DrawingRequest.pdfs),
        )
        .order_by(DrawingRequest.updated_at.desc())
    ).unique().all()
    return [_dwg_dict(db, user, row) for row in rows if _can_view(db, user, row)]


def _dwg_inbox_pending(db: Session, user: dict[str, Any], row: DrawingRequest) -> tuple[bool, str | None]:
    """Карточка «ждёт вас» — только у назначенного согласующего, не у всего руководства."""
    uid = uuid.UUID(user["id"])
    if row.status == "draft" and row.creator_id == uid:
        return True, "Черновик / доработка"
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        return False, None
    pending = next((a for a in row.approvals if a.role == role and a.status == "pending"), None)
    if pending and pending.user_id == uid:
        return True, ROLE_LABELS.get(role, role)
    if role == "lead" and (row.lead_id == uid or _is_acting_lead(db, uid)):
        return True, ROLE_LABELS.get(role, role)
    if role == "tech" and row.tech_id == uid:
        return True, ROLE_LABELS.get(role, role)
    if role == "configurator" and is_configurator_user_id(db, uid):
        return True, ROLE_LABELS.get(role, role)
    return False, None


def list_dwgs_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(DrawingRequest)
        .options(
            joinedload(DrawingRequest.creator),
            joinedload(DrawingRequest.lead),
            joinedload(DrawingRequest.tech),
            joinedload(DrawingRequest.configurator),
            selectinload(DrawingRequest.approvals).joinedload(DrawingApproval.user),
            selectinload(DrawingRequest.pdfs),
        )
        .order_by(DrawingRequest.updated_at.desc())
        .limit(400)
    ).unique().all()
    held_ids = _pending_edit_ids(db)
    items: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        pending, step = _dwg_inbox_pending(db, user, row)
        items.append(
            {
                "kind": "dwg",
                "id": str(row.id),
                "number": row.number,
                "title": row.title or f"Чертёж {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "Чертёж",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "my_pending": pending,
                "my_pending_step": "Правка на рассмотрении" if str(row.id) in held_ids and pending else step,
                "edit_route_held": str(row.id) in held_ids,
                "initiator_name": row.initiator_short_name or _short(row.creator),
                "part_number": row.part_number or "",
                "drawing_type": row.drawing_type or "",
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def _sorted_pdfs(row: DrawingRequest) -> list[DrawingPdf]:
    return sorted(getattr(row, "pdfs", None) or [], key=lambda item: (item.sort_order, str(item.id)))


def _has_pdf(row: DrawingRequest) -> bool:
    return bool(_sorted_pdfs(row)) or bool((row.pdf_path or "").strip())


def _primary_pdf_name(row: DrawingRequest) -> str:
    files = _sorted_pdfs(row)
    if files:
        return files[0].original_name or ""
    return row.pdf_name or ""


def _pdfs_payload(row: DrawingRequest) -> list[dict[str, Any]]:
    files = _sorted_pdfs(row)
    if files:
        return [
            {
                "id": str(item.id),
                "name": item.original_name or "drawing.pdf",
                "url": f"/api/dwg/{row.id}/pdf/{item.id}",
                "sort_order": item.sort_order,
            }
            for item in files
        ]
    if (row.pdf_path or "").strip():
        return [
            {
                "id": "",
                "name": row.pdf_name or "drawing.pdf",
                "url": f"/api/dwg/{row.id}/pdf",
                "sort_order": 0,
            }
        ]
    return []


def _sync_primary_pdf(row: DrawingRequest) -> None:
    """Первый файл остаётся в старых колонках: старые ссылки открывают его."""
    files = _sorted_pdfs(row)
    if files:
        row.pdf_path = files[0].path
        row.pdf_name = (files[0].original_name or "")[:256]
    else:
        row.pdf_path = None
        row.pdf_name = None


def _adopt_legacy_pdf(db: Session, row: DrawingRequest) -> bool:
    """Старый единственный PDF переносится в список, чтобы к нему можно было добавить ещё."""
    if _sorted_pdfs(row):
        return False
    legacy = (row.pdf_path or "").strip()
    if not legacy:
        return False
    item = DrawingPdf(
        drawing_id=row.id,
        sort_order=0,
        path=legacy,
        original_name=(row.pdf_name or "drawing.pdf")[:256],
    )
    db.add(item)
    db.flush()
    row.pdfs.append(item)
    return True


def get_dwg(db: Session, user: dict[str, Any], drawing_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if _adopt_legacy_pdf(db, row):
        db.commit()
        row = _load(db, drawing_id)
    payload = _dwg_dict(db, user, row)
    if _edit_route_held(db, row.id):
        payload["edit_route_held"] = True
        payload["can_decide"] = False
        payload["can_recall"] = False
        payload["requires_tech_assignee"] = False
    else:
        payload["edit_route_held"] = False
    return payload


def create_dwg(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_dwg(db, user):
        raise HTTPException(status_code=403, detail="Чертежи создают конструкторы")
    uid = uuid.UUID(user["id"])
    creator = db.get(User, uid)
    if not creator:
        raise HTTPException(status_code=400, detail="Пользователь не найден")
    title = _clean(body.get("title"), 512)
    part_number = _clean(body.get("part_number"), 256)
    drawing_type = _clean(body.get("drawing_type"), 256)
    if not title:
        raise HTTPException(status_code=400, detail="Укажите наименование")
    if not part_number:
        raise HTTPException(status_code=400, detail="Укажите парт-номер")
    if not drawing_type:
        raise HTTPException(status_code=400, detail="Укажите тип")
    row = DrawingRequest(
        id=uuid.uuid4(),
        number=_next_number(db),
        title=title,
        part_number=part_number,
        drawing_type=drawing_type,
        status="draft",
        creator_id=uid,
        initiator_short_name=_short(creator),
        creator_comment=_clean(body.get("creator_comment"), 5000) or None,
    )
    db.add(row)
    db.commit()
    return get_dwg(db, user, row.id)


def update_dwg(db: Session, user: dict[str, Any], drawing_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_edit_fields(db, user, row):
        raise HTTPException(status_code=403, detail="Редактирование недоступно на этом этапе")
    if "title" in body:
        title = _clean(body.get("title"), 512)
        if not title:
            raise HTTPException(status_code=400, detail="Наименование не может быть пустым")
        row.title = title
    if "part_number" in body:
        part_number = _clean(body.get("part_number"), 256)
        if not part_number:
            raise HTTPException(status_code=400, detail="Парт-номер не может быть пустым")
        row.part_number = part_number
    if "drawing_type" in body:
        drawing_type = _clean(body.get("drawing_type"), 256)
        if not drawing_type:
            raise HTTPException(status_code=400, detail="Тип не может быть пустым")
        row.drawing_type = drawing_type
    if "creator_comment" in body and row.status in {"draft", "await_lead"}:
        row.creator_comment = _clean(body.get("creator_comment"), 5000) or None
    row.updated_at = _now()
    db.commit()
    return get_dwg(db, user, drawing_id)


def upload_pdf(db: Session, user: dict[str, Any], drawing_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_edit_fields(db, user, row):
        raise HTTPException(status_code=403, detail="Загрузка PDF недоступна на этом этапе")
    _adopt_legacy_pdf(db, row)
    dest = DWG_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=DWG_MAX_BYTES)
    if path.suffix.lower() not in PDF_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Нужен PDF-файл")
    item = DrawingPdf(
        drawing_id=row.id,
        sort_order=max((pdf.sort_order for pdf in _sorted_pdfs(row)), default=-1) + 1,
        path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
        original_name=(original_name or path.name)[:256],
    )
    db.add(item)
    row.pdfs.append(item)
    _sync_primary_pdf(row)
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(item.id, path, item.original_name, row.number)
    return get_dwg(db, user, drawing_id)


def delete_pdf(db: Session, user: dict[str, Any], drawing_id: uuid.UUID, pdf_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_edit_fields(db, user, row):
        raise HTTPException(status_code=403, detail="Удалить PDF можно только пока чертёж ещё редактируется")
    _adopt_legacy_pdf(db, row)
    item = next((pdf for pdf in _sorted_pdfs(row) if pdf.id == pdf_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="PDF не найден")
    remaining = [pdf for pdf in _sorted_pdfs(row) if pdf.id != pdf_id]
    if not remaining and row.status != "draft":
        raise HTTPException(status_code=400, detail="Нужен хотя бы один PDF")
    removed_id = item.id
    remove_file(ROOT_DIR / item.path)
    db.delete(item)
    row.pdfs.remove(item)
    _sync_primary_pdf(row)
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(removed_id)
    return get_dwg(db, user, drawing_id)


def _resolve_pdf_file(row: DrawingRequest, pdf_id: uuid.UUID | None) -> tuple[Path, str]:
    files = _sorted_pdfs(row)
    if pdf_id is not None:
        item = next((pdf for pdf in files if pdf.id == pdf_id), None)
        if not item and len(files) == 1:
            item = files[0]
        if not item:
            raise HTTPException(status_code=404, detail="PDF не найден")
        path = ROOT_DIR / item.path
        name = item.original_name or path.name
    elif files:
        path = ROOT_DIR / files[0].path
        name = files[0].original_name or path.name
    elif (row.pdf_path or "").strip():
        path = ROOT_DIR / row.pdf_path
        name = row.pdf_name or path.name
    else:
        raise HTTPException(status_code=404, detail="PDF ещё не загружен")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден на диске")
    return path, name


def get_pdf_path(
    db: Session,
    user: dict[str, Any],
    drawing_id: uuid.UUID,
    pdf_id: uuid.UUID | None = None,
) -> tuple[Path, str]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _resolve_pdf_file(row, pdf_id)


def submit_dwg(db: Session, user: dict[str, Any], drawing_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    row = _load(db, drawing_id)
    uid = uuid.UUID(user["id"])
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Отправить можно только черновик")
    if not (user.get("role") in {"admin", "management"} or row.creator_id == uid):
        raise HTTPException(status_code=403, detail="Отправляет автор чертежа")
    if not _has_pdf(row):
        raise HTTPException(status_code=400, detail="Сначала загрузите PDF")
    if not row.title or not row.part_number or not row.drawing_type:
        raise HTTPException(status_code=400, detail="Заполните наименование, парт-номер и тип")

    comment = _clean(body.get("comment") or body.get("creator_comment") or row.creator_comment, 5000)
    row.creator_comment = comment or None
    row.revision_comment = None
    row.submitted_at = _now()
    row.updated_at = _now()

    for a in list(row.approvals):
        db.delete(a)
    db.flush()

    # Ведущий / начальник конструкторов — без повторного согласования ведущим
    if _skips_lead_review(db, row.creator_id):
        tech_id = _parse_tech_assignee(db, body)
        tech = db.get(User, tech_id)
        assert tech
        row.lead_id = row.creator_id
        row.lead_comment = "Пропущено: инициатор — ведущий конструктор / начальник отдела"
        row.tech_id = tech.id
        row.status = "await_tech"
        db.add(
            DrawingApproval(
                id=uuid.uuid4(),
                drawing_id=row.id,
                role="lead",
                user_id=row.creator_id,
                status="approved",
                comment=row.lead_comment,
                decided_at=_now(),
            )
        )
        db.add(
            DrawingApproval(
                id=uuid.uuid4(),
                drawing_id=row.id,
                role="tech",
                user_id=tech.id,
                status="pending",
            )
        )
        notify(
            db,
            user_id=tech.id,
            ntype="dwg",
            title=f"{row.number}: чертёж на согласование технологу",
            body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
            entity_type="dwg",
            entity_id=str(row.id),
        )
        db.commit()
        return get_dwg(db, user, drawing_id)

    lead = _resolve_lead(db)
    row.lead_id = lead.id
    row.status = "await_lead"
    db.add(
        DrawingApproval(
            id=uuid.uuid4(),
            drawing_id=row.id,
            role="lead",
            user_id=lead.id,
            status="pending",
        )
    )
    notify(
        db,
        user_id=lead.id,
        ntype="dwg",
        title=f"{row.number}: чертёж на согласование",
        body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
        entity_type="dwg",
        entity_id=str(row.id),
    )
    db.commit()
    return get_dwg(db, user, drawing_id)


def decide_dwg(
    db: Session,
    user: dict[str, Any],
    drawing_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
    face_token: str | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = body or {}
    row = _load(db, drawing_id)
    if not _can_decide(db, user, row):
        raise HTTPException(status_code=403, detail="Нет прав на решение по этому этапу")
    _assert_route_open(db, row)
    decision = _clean(decision).lower()
    if decision not in {"approved", "revision"}:
        raise HTTPException(status_code=400, detail="decision: approved или revision")
    comment = _clean(comment, 5000)
    role = STATUS_DECIDE_ROLE[row.status]
    uid = uuid.UUID(user["id"])

    # FaceID у ведущего пока не требуем — подпись как у остальных этапов.
    _ = face_token

    approval = next((a for a in row.approvals if a.role == role), None)
    if not approval:
        approval = DrawingApproval(
            id=uuid.uuid4(),
            drawing_id=row.id,
            role=role,
            user_id=uid,
            status="pending",
        )
        db.add(approval)
        db.flush()
    elif approval.user_id != uid and user.get("role") not in {"admin", "management"}:
        # Configurator pool / acting lead / tech may decide even if pending was assigned to another
        if not (
            (role == "configurator" and is_configurator_user_id(db, uid))
            or (role == "lead" and _is_acting_lead(db, uid))
        ):
            raise HTTPException(status_code=403, detail="Этот этап назначен другому сотруднику")
        approval.user_id = uid

    if decision == "revision":
        if not comment:
            raise HTTPException(status_code=400, detail="Укажите комментарий для доработки")
        approval.status = "revision"
        approval.comment = comment
        approval.decided_at = _now()
        row.status = "draft"
        row.revision_comment = comment
        row.updated_at = _now()
        log_form_revision(
            db,
            actor=user,
            entity_type="dwg",
            entity_id=str(row.id),
            role=role,
            role_label=ROLE_LABELS.get(role, role),
            comment=comment,
        )
        notify(
            db,
            user_id=row.creator_id,
            ntype="dwg",
            title=f"{row.number}: возврат на доработку",
            body=comment,
            entity_type="dwg",
            entity_id=str(row.id),
        )
        db.commit()
        return get_dwg(db, user, drawing_id)

    # approved
    approval.status = "approved"
    approval.comment = comment or None
    approval.decided_at = _now()
    row.updated_at = _now()

    if role == "lead":
        tech_id = _parse_tech_assignee(db, body)
        tech = db.get(User, tech_id)
        assert tech
        row.lead_comment = comment or None
        row.lead_id = uid
        row.tech_id = tech.id
        row.status = "await_tech"
        db.add(
            DrawingApproval(
                id=uuid.uuid4(),
                drawing_id=row.id,
                role="tech",
                user_id=tech.id,
                status="pending",
            )
        )
        notify(
            db,
            user_id=tech.id,
            ntype="dwg",
            title=f"{row.number}: чертёж на согласование технологу",
            body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
            entity_type="dwg",
            entity_id=str(row.id),
        )
        notify(
            db,
            user_id=row.creator_id,
            ntype="dwg",
            title=f"{row.number}: согласовано ведущим",
            body="Чертёж передан технологу.",
            entity_type="dwg",
            entity_id=str(row.id),
        )
    elif role == "tech":
        cfg = _resolve_configurator(db)
        row.tech_comment = comment or None
        row.tech_id = uid
        row.configurator_id = cfg.id
        row.status = "await_configurator"
        db.add(
            DrawingApproval(
                id=uuid.uuid4(),
                drawing_id=row.id,
                role="configurator",
                user_id=cfg.id,
                status="pending",
            )
        )
        notify(
            db,
            user_id=cfg.id,
            ntype="dwg",
            title=f"{row.number}: чертёж для конфигуратора",
            body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
            entity_type="dwg",
            entity_id=str(row.id),
        )
        notify(
            db,
            user_id=row.creator_id,
            ntype="dwg",
            title=f"{row.number}: согласовано технологом",
            body="Чертёж передан конфигуратору.",
            entity_type="dwg",
            entity_id=str(row.id),
        )
    else:
        row.status = "closed"
        row.closed_at = _now()
        row.configurator_id = uid
        notify(
            db,
            user_id=row.creator_id,
            ntype="dwg",
            title=f"{row.number}: чертёж принят",
            body="Конфигуратор принял чертёж." + (f"\n{comment}" if comment else ""),
            entity_type="dwg",
            entity_id=str(row.id),
        )
        if row.lead_id:
            notify(
                db,
                user_id=row.lead_id,
                ntype="dwg",
                title=f"{row.number}: чертёж принят конфигуратором",
                body=row.title or "",
                entity_type="dwg",
                entity_id=str(row.id),
            )
        if row.tech_id:
            notify(
                db,
                user_id=row.tech_id,
                ntype="dwg",
                title=f"{row.number}: чертёж принят конфигуратором",
                body=row.title or "",
                entity_type="dwg",
                entity_id=str(row.id),
            )

    db.commit()
    return get_dwg(db, user, drawing_id)


def _can_recall_from_tech(user: dict[str, Any], row: DrawingRequest) -> bool:
    """Ведущий забирает чертёж обратно, пока технолог не согласовал."""
    if row.status != "await_tech" or not row.lead_id:
        return False
    if str(row.lead_id) != str(user.get("id")):
        return False
    return not any(a.role == "tech" and a.status == "approved" for a in row.approvals)


def recall_from_tech(db: Session, user: dict[str, Any], drawing_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, drawing_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    _assert_route_open(db, row)
    if row.status != "await_tech":
        raise HTTPException(status_code=400, detail="Отозвать можно только пока чертёж у технолога")
    if any(a.role == "tech" and a.status == "approved" for a in row.approvals):
        raise HTTPException(status_code=400, detail="Технолог уже согласовал чертёж")
    if not _can_recall_from_tech(user, row):
        raise HTTPException(status_code=403, detail="Отозвать может ведущий, который отправил чертёж")

    tech_id = row.tech_id
    for approval in list(row.approvals):
        if approval.role == "tech":
            db.delete(approval)
            row.approvals.remove(approval)
    lead = next((a for a in row.approvals if a.role == "lead"), None)
    if lead:
        lead.status = "pending"
        lead.comment = None
        lead.decided_at = None
    elif row.lead_id:
        created = DrawingApproval(
            id=uuid.uuid4(),
            drawing_id=row.id,
            role="lead",
            user_id=row.lead_id,
            status="pending",
        )
        db.add(created)
        row.approvals.append(created)
    row.tech_id = None
    row.tech_comment = None
    row.lead_comment = None
    row.status = "await_lead"
    row.updated_at = _now()
    if tech_id:
        notify(
            db,
            user_id=tech_id,
            ntype="dwg",
            title=f"{row.number}: чертёж отозван",
            body="Ведущий конструктор забрал чертёж на исправление.",
            entity_type="dwg",
            entity_id=str(row.id),
        )
    db.commit()
    return get_dwg(db, user, drawing_id)
