"""NCR (ПНС) — протокол о несоответствии: ОТК → технологи → закрытие ОТК."""

from __future__ import annotations

import re
import shutil
import uuid
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import is_workshop_head, is_workshop_head_user_id
from backend.config import ROOT_DIR
from backend.models.orm import Department, NcrAttachment, NcrReport, User
from backend.services.notification_service import notify
from backend.services.risk_hints import ncr_risk_hint
from backend.timeutil import to_app_tz
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

NCR_DIR = ROOT_DIR / "data" / "ncr"
NCR_MAX_BYTES = 15 * 1024 * 1024
NCR_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEMPLATE_CANDIDATES = (
    ROOT_DIR / "data" / "docs" / "NCR_template.docx",
)

STATUS_LABELS = {
    "tech_assign": "Открыт",
    "tech_work": "Открыт",
    "otk_close": "Закрытие ОТК",
    "closed": "Закрыт",
    "external": "Внешний",
}

NCR_KIND_INTERNAL = "internal"
NCR_KIND_EXTERNAL = "external"
NCR_KIND_LABELS = {
    NCR_KIND_INTERNAL: "Внутренний",
    NCR_KIND_EXTERNAL: "Внешний",
}

YESNO = {"yes", "no"}

DETECTION_STAGES = [
    "Визуальный контроль / Visual Inspection",
    "Входной контроль / Incoming inspection",
    "Производство / Production",
    "Испытания / Testing",
    "Склад / Warehouse",
    "Другое / Other",
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _yn(value: str | None) -> str:
    if value == "yes":
        return "Да/Yes"
    if value == "no":
        return "Нет/No"
    return ""


def _parse_yn(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    s = str(raw).strip().lower()
    if s in {"yes", "y", "да", "true", "1"}:
        return "yes"
    if s in {"no", "n", "нет", "false", "0"}:
        return "no"
    if s in YESNO:
        return s
    raise HTTPException(status_code=400, detail=f"Ожидается Да/Нет, получено: {raw}")


def _is_external(row: NcrReport) -> bool:
    return (getattr(row, "ncr_kind", None) or NCR_KIND_INTERNAL) == NCR_KIND_EXTERNAL


def _can_edit_external(db: Session, user: dict[str, Any], row: NcrReport) -> bool:
    """Legacy soft-edit: только старые карточки со status=external (до общего маршрута)."""
    if not _is_external(row) or (getattr(row, "status", None) or "") != "external":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        uid = uuid.UUID(user["id"])
    except (TypeError, ValueError):
        return False
    return is_otk_user_id(db, uid)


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


def _is_dept_user(user: User, *, codes: set[str], hints: tuple[str, ...]) -> bool:
    jt = (user.job_title or "").lower()
    if any(h in jt for h in hints):
        return True
    dept = getattr(user, "department", None)
    if dept is not None:
        code = (getattr(dept, "code", None) or "").lower()
        name = (getattr(dept, "name", None) or "").lower()
        if code in codes or any(h in name for h in hints):
            return True
    pos = getattr(user, "position", None)
    if pos is not None:
        title = (getattr(pos, "title", None) or "").lower()
        if any(h in title for h in hints):
            return True
    return False


def _is_otk_user(user: User) -> bool:
    return _is_dept_user(user, codes={"otk"}, hints=("отк", "otk", "quality", "контрол качест"))


def _is_tech_user(user: User) -> bool:
    """Только отдел технологов. Hint «tech» нельзя — матчится на «WireTech» в должности (склад)."""
    dept = getattr(user, "department", None)
    code = (getattr(dept, "code", None) or "").lower()
    if code in {"warehouse", "otk", "production", "procurement", "logistics"}:
        return False
    return _is_dept_user(
        user,
        codes={"tech"},
        hints=("технолог", "technolog", "инженер-технолог"),
    )


def _load_user(db: Session, user_id: uuid.UUID) -> User | None:
    return db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.department), joinedload(User.position))
    ).unique().first()


def is_otk_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = _load_user(db, user_id)
    return bool(u and u.is_active and _is_otk_user(u))


OTK_EXCLUDED_LOGINS = frozenset({"adminotk"})
OTK_EXCLUDED_USER_IDS = frozenset({
    uuid.UUID("a7cfa6fd-e923-4c1c-acd3-37bb44b74d7c"),
})
DEFAULT_OTK_QC_LOGIN = "yerlikhan.s"


def is_valid_otk_assignee_id(db: Session, user_id: uuid.UUID) -> bool:
    if user_id in OTK_EXCLUDED_USER_IDS:
        return False
    u = _load_user(db, user_id)
    if not u or not u.is_active:
        return False
    if (u.login or "").lower() in OTK_EXCLUDED_LOGINS:
        return False
    return _is_otk_user(u)


def resolve_default_otk_qc(db: Session) -> User:
    sher = db.scalar(select(User).where(User.login == DEFAULT_OTK_QC_LOGIN, User.is_active.is_(True)))
    if sher and is_valid_otk_assignee_id(db, sher.id):
        return sher
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    for u in rows:
        if is_valid_otk_assignee_id(db, u.id):
            return u
    raise HTTPException(status_code=400, detail="Не удалось определить инженера ОТК")


def is_tech_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = _load_user(db, user_id)
    return bool(u and u.is_active and _is_tech_user(u))


def list_otk_candidates(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    return [_user_brief(u) for u in rows if is_valid_otk_assignee_id(db, u.id)]


def list_tech_candidates(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    return [_user_brief(u) for u in rows if _is_tech_user(u)]


def _is_active_user(db: Session, user: dict[str, Any]) -> bool:
    u = db.get(User, uuid.UUID(user["id"]))
    return bool(u and u.is_active)


def can_create_ncr(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return is_otk_user_id(db, uuid.UUID(user["id"]))


def _tech_dept_id(db: Session) -> uuid.UUID | None:
    d = _dept_by_code(db, "tech")
    if d:
        return d.id
    # fallback by name
    d = db.scalar(select(Department).where(Department.name.ilike("%технолог%")))
    return d.id if d else None


def is_tech_head(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    dept_id = _tech_dept_id(db)
    if not dept_id:
        return False
    from backend.access import is_head_of_department

    return is_head_of_department(db, uuid.UUID(user["id"]), dept_id)


def can_access_ncr_nav(db: Session, user: dict[str, Any]) -> bool:
    """Пункт меню / список NCR: любой активный сотрудник."""
    return _is_active_user(db, user)


def can_see_ncr_dashboard(db: Session, user: dict[str, Any]) -> bool:
    """NCR на дашборде: любой активный сотрудник."""
    return _is_active_user(db, user)


def _can_view(db: Session, user: dict[str, Any], row: NcrReport) -> bool:
    """Просмотр NCR: любой активный сотрудник."""
    return _is_active_user(db, user)



def _get(db: Session, ncr_id: uuid.UUID) -> NcrReport:
    row = db.scalar(
        select(NcrReport)
        .where(NcrReport.id == ncr_id)
        .options(
            joinedload(NcrReport.creator),
            joinedload(NcrReport.closer),
            joinedload(NcrReport.tech_assignee),
            selectinload(NcrReport.attachments),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="NCR не найден")
    return row


def _can_edit_initiator(db: Session, user: dict[str, Any], row: NcrReport) -> bool:
    if row.status == "closed" or row.initiator_edit_unlocked_at is None:
        return False
    uid = uuid.UUID(user["id"])
    return row.creator_id == uid or user.get("role") in {"admin", "management"}


def _can_manage_attachments(db: Session, user: dict[str, Any], row: NcrReport) -> bool:
    if _can_edit_external(db, user, row):
        return True
    if row.status == "closed":
        return False
    if _can_edit_initiator(db, user, row):
        return True
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.creator_id == uid or row.closer_id == uid:
        return True
    return is_otk_user_id(db, uid)


def _attachment_dicts(row: NcrReport) -> list[dict[str, Any]]:
    items = sorted(row.attachments or [], key=lambda a: a.sort_order)
    return [
        {
            "id": str(a.id),
            "url": f"/api/ncr/{row.id}/attachments/{a.id}",
            "original_name": a.original_name or "",
            "caption": a.caption or "",
            "sort_order": a.sort_order,
        }
        for a in items
    ]


def _legacy_illustration_url(row: NcrReport) -> str | None:
    atts = _attachment_dicts(row)
    if atts:
        return atts[0]["url"]
    if row.illustration_path:
        return f"/api/ncr/{row.id}/illustration"
    return None


def _display_number(year_yy: str, suffix: str) -> str:
    return f"WT-NCR-{year_yy}-{suffix}"


def _normalize_suffix(raw: str) -> str:
    s = (raw or "").strip().upper()
    s = re.sub(r"^WT-NCR-\d{2}-", "", s, flags=re.I)
    s = re.sub(r"[^A-Z0-9_-]", "", s)
    if not s or s == "####":
        raise HTTPException(status_code=400, detail="Укажите номер NCR (вместо ####)")
    if len(s) > 32:
        raise HTTPException(status_code=400, detail="Номер слишком длинный")
    return s


def _active_tech_ids(db: Session) -> list[uuid.UUID]:
    rows = db.scalars(select(User).where(User.is_active.is_(True))).all()
    return [u.id for u in rows if _is_tech_user(u)]


def _notify_techs(db: Session, row: NcrReport, title: str, body: str) -> None:
    for uid in _active_tech_ids(db):
        notify(
            db,
            user_id=uid,
            ntype="ncr",
            title=title,
            body=body,
            entity_type="ncr",
            entity_id=str(row.id),
        )


def _can_fill_tech(db: Session, user: dict[str, Any], row: NcrReport) -> bool:
    """Раздел 5 открыт всем технологам, пока NCR не сдан на закрытие (и внутренний, и внешний)."""
    if row.initiator_edit_unlocked_at is not None:
        return False
    if row.status not in {"tech_assign", "tech_work"}:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        uid = uuid.UUID(user["id"])
    except (TypeError, ValueError):
        return False
    return is_tech_user_id(db, uid)


def _ncr_dict(db: Session, user: dict[str, Any], row: NcrReport) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    status = row.status
    edit_unlocked = row.initiator_edit_unlocked_at is not None
    can_edit_initiator = _can_edit_initiator(db, user, row)
    can_edit_external = _can_edit_external(db, user, row)
    can_assign = False
    can_tech_edit = _can_fill_tech(db, user, row)
    can_close = (
        status == "otk_close"
        and not edit_unlocked
        and (user.get("role") in {"admin", "management"} or row.closer_id == uid)
    )
    ncr_kind = getattr(row, "ncr_kind", None) or NCR_KIND_INTERNAL
    return {
        "id": str(row.id),
        "display_number": row.display_number,
        "number_suffix": row.number_suffix,
        "year_yy": row.year_yy,
        "ncr_kind": ncr_kind,
        "ncr_kind_label": NCR_KIND_LABELS.get(ncr_kind, ncr_kind),
        "project_name": row.project_name or "",
        "product_name": row.product_name or "",
        "part_number": row.part_number or "",
        "serial_number": row.serial_number or "",
        "description": row.description or "",
        "supplier_name": getattr(row, "supplier_name", None) or "",
        "illustration_url": _legacy_illustration_url(row),
        "illustration_name": (row.attachments[0].original_name if row.attachments else None)
        or row.illustration_name
        or "",
        "attachments": _attachment_dicts(row),
        "can_upload_attachments": _can_manage_attachments(db, user, row),
        "similar_defect": row.similar_defect,
        "similar_qty": row.similar_qty or "",
        "detection_stage": row.detection_stage or "",
        "has_tag": row.has_tag,
        "quarantine": row.quarantine,
        "supplier_issue": row.supplier_issue,
        "car_number": row.car_number or "",
        "identification_remarks": row.identification_remarks or "",
        "cause_operator": row.cause_operator,
        "cause_equipment": row.cause_equipment,
        "cause_drawing": row.cause_drawing,
        "cause_supplier": row.cause_supplier,
        "cause_storage": row.cause_storage,
        "cause_other": row.cause_other,
        "cause_remarks": row.cause_remarks or "",
        "root_cause_analysis": row.root_cause_analysis or "",
        "corrective_requirements": row.corrective_requirements or "",
        "disp_concession": row.disp_concession,
        "disp_concession_qty": row.disp_concession_qty or "",
        "disp_concession_doc": row.disp_concession_doc or "",
        "disp_rework": row.disp_rework,
        "disp_rework_qty": row.disp_rework_qty or "",
        "disp_rework_doc": row.disp_rework_doc or "",
        "disp_scrap": row.disp_scrap,
        "disp_scrap_qty": row.disp_scrap_qty or "",
        "disp_scrap_doc": row.disp_scrap_doc or "",
        "disp_mfg": row.disp_mfg,
        "disp_mfg_qty": row.disp_mfg_qty or "",
        "disp_mfg_doc": row.disp_mfg_doc or "",
        "disp_ecp": row.disp_ecp,
        "disp_ecp_qty": row.disp_ecp_qty or "",
        "disp_ecp_doc": row.disp_ecp_doc or "",
        "actions_completed": row.actions_completed,
        "register_updated": row.register_updated,
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "creator": _user_brief(row.creator),
        "closer": _user_brief(row.closer),
        "tech_assignee": _user_brief(row.tech_assignee),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "tech_assigned_at": row.tech_assigned_at.isoformat() if row.tech_assigned_at else None,
        "tech_submitted_at": row.tech_submitted_at.isoformat() if row.tech_submitted_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "can_assign": can_assign,
        "can_tech_edit": can_tech_edit,
        "can_close": can_close,
        "can_edit_initiator": can_edit_initiator,
        "can_edit_external": can_edit_external,
        "can_resubmit_initiator": can_edit_initiator,
        "initiator_edit_unlocked_at": (
            row.initiator_edit_unlocked_at.isoformat() if row.initiator_edit_unlocked_at else None
        ),
        "can_export": True,
        "can_delete": user.get("role") == "admin",
        "detection_stages": DETECTION_STAGES,
        "kind": "ncr",
        **_linked_doc_fields(db, row),
    }


def _linked_doc_fields(db: Session, row: NcrReport) -> dict[str, Any]:
    try:
        from backend.services import mr_service as mr_svc

        linked_mr = mr_svc.linked_mr_brief(db, row.id)
    except Exception:
        linked_mr = None
    try:
        from backend.services import dr_service as dr_svc

        linked_dr = dr_svc.linked_dr_brief(db, row.id)
    except Exception:
        linked_dr = None
    try:
        from backend.services import rw_service as rw_svc

        linked_rw = rw_svc.linked_rw_brief(db, row.id)
    except Exception:
        linked_rw = None
    try:
        from backend.services import devcon_service as devcon_svc

        linked_devcon = devcon_svc.linked_devcon_brief(db, row.id)
    except Exception:
        linked_devcon = None
    try:
        from backend.services import ecp_service as ecp_svc

        linked_ecp = ecp_svc.linked_ecp_brief(db, row.id)
    except Exception:
        linked_ecp = None
    return {
        "linked_mr": linked_mr,
        "linked_dr": linked_dr,
        "linked_rw": linked_rw,
        "linked_devcon": linked_devcon,
        "linked_ecp": linked_ecp,
        "mfg_blocks_submit": False,
        "ecp_blocks_submit": False,
        "rework_blocks_submit": False,
        "can_submit_tech": True,  # refined in UI; backend enforces in submit_tech
    }


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    year_yy = date.today().strftime("%y")
    next_suffix = None
    next_display = None
    if can_create_ncr(db, user):
        from backend.services import ncr_register_service as ncr_reg

        next_suffix = ncr_reg.peek_next_ncr_suffix(db, year_yy)
        next_display = _display_number(year_yy, next_suffix)
    return {
        "can_create": can_create_ncr(db, user),
        "can_access_nav": can_access_ncr_nav(db, user),
        "can_see_dashboard": can_see_ncr_dashboard(db, user),
        "is_otk": is_otk_user_id(db, uuid.UUID(user["id"]))
        or user.get("role") in {"admin", "management"},
        "is_tech_head": is_tech_head(db, user),
        "otk_candidates": list_otk_candidates(db) if can_create_ncr(db, user) else [],
        "tech_candidates": list_tech_candidates(db) if is_tech_head(db, user) else [],
        "detection_stages": DETECTION_STAGES,
        "year_yy": year_yy,
        "next_number_suffix": next_suffix,
        "next_display_number": next_display,
        "status_labels": STATUS_LABELS,
        "ncr_kind_labels": NCR_KIND_LABELS,
    }


def _alloc_ncr_number(db: Session, body: dict[str, Any]) -> tuple[str, str, str]:
    from backend.services import ncr_register_service as ncr_reg

    year_yy = date.today().strftime("%y")
    raw_suffix = (body.get("number_suffix") or "").strip()
    if not raw_suffix:
        suffix = ncr_reg.next_ncr_suffix(db, year_yy)
    else:
        suffix = _normalize_suffix(raw_suffix)
        ncr_reg.bump_ncr_number_seq(db, year_yy, suffix)
    display = _display_number(year_yy, suffix)
    exists = db.scalar(select(NcrReport.id).where(NcrReport.display_number == display))
    if exists:
        raise HTTPException(status_code=409, detail=f"Номер {display} уже занят")
    return year_yy, suffix, display


def _apply_soft_text(row: NcrReport, body: dict[str, Any]) -> None:
    """Мягкое заполнение: пустые поля допустимы (внешний NCR)."""
    row.project_name = str(body.get("project_name") or "").strip()[:256]
    row.product_name = str(body.get("product_name") or "").strip()[:512]
    row.part_number = str(body.get("part_number") or "").strip()[:256]
    row.serial_number = str(body.get("serial_number") or "").strip()[:256]
    row.description = str(body.get("description") or "").strip()
    row.supplier_name = str(body.get("supplier_name") or "").strip()[:256]
    row.similar_defect = _parse_yn(body.get("similar_defect"))
    row.similar_qty = str(body.get("similar_qty") or "").strip()[:64] or None
    row.detection_stage = str(body.get("detection_stage") or "").strip()[:256] or None
    row.has_tag = _parse_yn(body.get("has_tag"))
    row.quarantine = _parse_yn(body.get("quarantine"))
    row.supplier_issue = _parse_yn(body.get("supplier_issue"))
    row.car_number = str(body.get("car_number") or "").strip()[:128] or None
    row.identification_remarks = str(body.get("identification_remarks") or "").strip() or None
    row.cause_operator = _parse_yn(body.get("cause_operator"))
    row.cause_equipment = _parse_yn(body.get("cause_equipment"))
    row.cause_drawing = _parse_yn(body.get("cause_drawing"))
    row.cause_supplier = _parse_yn(body.get("cause_supplier"))
    row.cause_storage = _parse_yn(body.get("cause_storage"))
    row.cause_other = _parse_yn(body.get("cause_other"))
    row.cause_remarks = str(body.get("cause_remarks") or "").strip() or None
    row.root_cause_analysis = str(body.get("root_cause_analysis") or "").strip() or None
    row.corrective_requirements = str(body.get("corrective_requirements") or "").strip() or None
    for prefix in ("concession", "rework", "scrap", "mfg", "ecp"):
        yn = body.get(f"disp_{prefix}")
        if yn is not None:
            setattr(row, f"disp_{prefix}", _parse_yn(yn))
        qty = body.get(f"disp_{prefix}_qty")
        if qty is not None:
            setattr(row, f"disp_{prefix}_qty", str(qty).strip()[:64] or None)
        doc = body.get(f"disp_{prefix}_doc")
        if doc is not None:
            setattr(row, f"disp_{prefix}_doc", str(doc).strip()[:128] or None)
    if "actions_completed" in body:
        row.actions_completed = _parse_yn(body.get("actions_completed"))
    if "register_updated" in body:
        row.register_updated = _parse_yn(body.get("register_updated"))


def create_ncr(
    db: Session,
    user: dict[str, Any],
    body: dict[str, Any],
    illustrations: list[UploadFile] | None = None,
) -> dict[str, Any]:
    if not can_create_ncr(db, user):
        raise HTTPException(status_code=403, detail="NCR могут создавать только сотрудники ОТК")
    kind = str(body.get("ncr_kind") or NCR_KIND_INTERNAL).strip().lower()
    if kind not in {NCR_KIND_INTERNAL, NCR_KIND_EXTERNAL}:
        raise HTTPException(status_code=400, detail="Укажите тип NCR: внутренний или внешний")

    from backend.services import ncr_register_service as ncr_reg

    year_yy, suffix, display = _alloc_ncr_number(db, body)

    closer_raw = body.get("closer_id")
    if not closer_raw:
        raise HTTPException(status_code=400, detail="Назначьте ответственного на закрытие (п.6)")
    try:
        closer_id = uuid.UUID(str(closer_raw))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный ответственный") from exc
    if not is_valid_otk_assignee_id(db, closer_id):
        raise HTTPException(status_code=400, detail="Ответственный на закрытие должен быть из ОТК")

    required = {
        "project_name": "Наименование проекта",
        "product_name": "Название детали",
        "part_number": "Номер детали",
        "description": "Описание несоответствия",
    }
    for key, label in required.items():
        if not str(body.get(key) or "").strip():
            raise HTTPException(status_code=400, detail=f"Заполните поле: {label}")

    for key in ("similar_defect", "has_tag", "quarantine", "supplier_issue"):
        if _parse_yn(body.get(key)) is None:
            raise HTTPException(status_code=400, detail="Заполните все ответы Да/Нет в блоке «Выявление»")
    for key in (
        "cause_operator",
        "cause_equipment",
        "cause_drawing",
        "cause_supplier",
        "cause_storage",
        "cause_other",
    ):
        if _parse_yn(body.get(key)) is None:
            raise HTTPException(status_code=400, detail="Отметьте Да/Нет по всем причинам (п.4.1)")

    if not str(body.get("detection_stage") or "").strip():
        raise HTTPException(status_code=400, detail="Укажите стадию выявления")

    row = NcrReport(
        number_suffix=suffix,
        display_number=display,
        year_yy=year_yy,
        ncr_kind=kind,
        project_name=str(body.get("project_name") or "").strip()[:256],
        product_name=str(body.get("product_name") or "").strip()[:512],
        part_number=str(body.get("part_number") or "").strip()[:256],
        serial_number=str(body.get("serial_number") or "").strip()[:256],
        description=str(body.get("description") or "").strip(),
        supplier_name=str(body.get("supplier_name") or "").strip()[:256],
        similar_defect=_parse_yn(body.get("similar_defect")),
        similar_qty=str(body.get("similar_qty") or "").strip()[:64] or None,
        detection_stage=str(body.get("detection_stage") or "").strip()[:256],
        has_tag=_parse_yn(body.get("has_tag")),
        quarantine=_parse_yn(body.get("quarantine")),
        supplier_issue=_parse_yn(body.get("supplier_issue")),
        car_number=str(body.get("car_number") or "").strip()[:128] or None,
        identification_remarks=str(body.get("identification_remarks") or "").strip() or None,
        cause_operator=_parse_yn(body.get("cause_operator")),
        cause_equipment=_parse_yn(body.get("cause_equipment")),
        cause_drawing=_parse_yn(body.get("cause_drawing")),
        cause_supplier=_parse_yn(body.get("cause_supplier")),
        cause_storage=_parse_yn(body.get("cause_storage")),
        cause_other=_parse_yn(body.get("cause_other")),
        cause_remarks=str(body.get("cause_remarks") or "").strip() or None,
        creator_id=uuid.UUID(user["id"]),
        closer_id=closer_id,
        status="tech_work",
        submitted_at=_now(),
    )
    db.add(row)
    db.flush()

    for file in illustrations or []:
        if file is not None and getattr(file, "filename", None):
            _add_attachment_file(db, row, file)

    _notify_techs(
        db,
        row,
        f"{display}: NCR у технологов",
        f"ОТК отправил NCR «{row.product_name}». Раздел 5 может заполнить любой технолог. Подпись поставит тот, кто отправит на согласование.",
    )
    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, row.id))


def save_external_ncr(
    db: Session, user: dict[str, Any], ncr_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    """Сохранение legacy-карточек со status=external (до общего маршрута с технологами)."""
    row = _get(db, ncr_id)
    if not _can_edit_external(db, user, row):
        raise HTTPException(status_code=403, detail="Внешний NCR может править только ОТК")
    closer_raw = body.get("closer_id")
    if closer_raw:
        try:
            closer_id = uuid.UUID(str(closer_raw))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный ответственный") from exc
        if not is_valid_otk_assignee_id(db, closer_id):
            raise HTTPException(status_code=400, detail="Ответственный должен быть из ОТК")
        row.closer_id = closer_id
    _apply_soft_text(row, body)
    row.updated_at = _now()
    from backend.services import ncr_register_service as ncr_reg

    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def _add_attachment_file(db: Session, row: NcrReport, file: UploadFile, *, caption: str = "") -> NcrAttachment:
    dest = NCR_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=NCR_MAX_BYTES)
    if path.suffix.lower() not in NCR_IMAGE_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Изображение: PNG, JPG, WEBP или GIF")
    max_sort = max((a.sort_order for a in (row.attachments or [])), default=0)
    att = NcrAttachment(
        ncr_id=row.id,
        sort_order=max_sort + 1,
        path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
        original_name=(original_name or path.name)[:256],
        caption=(caption or "").strip()[:512],
    )
    db.add(att)
    db.flush()
    # Keep legacy columns pointing at first photo for old clients / Word fallback.
    if not row.illustration_path:
        row.illustration_path = att.path
        row.illustration_name = att.original_name
    return att


def add_attachment(
    db: Session,
    user: dict[str, Any],
    ncr_id: uuid.UUID,
    file: UploadFile,
    *,
    caption: str = "",
) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_manage_attachments(db, user, row):
        raise HTTPException(status_code=403, detail="Нельзя добавлять фото к закрытому NCR")
    if file is None or not getattr(file, "filename", None):
        raise HTTPException(status_code=400, detail="Файл не передан")
    _add_attachment_file(db, row, file, caption=caption)
    row.updated_at = _now()
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def delete_attachment(db: Session, user: dict[str, Any], ncr_id: uuid.UUID, att_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_manage_attachments(db, user, row):
        raise HTTPException(status_code=403, detail="Нельзя удалять фото у закрытого NCR")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    removed_path = att.path
    rest = sorted((a for a in row.attachments if a.id != att_id), key=lambda a: a.sort_order)
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    if row.illustration_path == removed_path:
        if rest:
            row.illustration_path = rest[0].path
            row.illustration_name = rest[0].original_name
        else:
            row.illustration_path = None
            row.illustration_name = None
    row.updated_at = _now()
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def get_attachment_path(
    db: Session, user: dict[str, Any], ncr_id: uuid.UUID, att_id: uuid.UUID
) -> tuple[Path, str]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    att = next((a for a in row.attachments if a.id == att_id), None)
    if not att:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.original_name or path.name


def assign_tech(db: Session, user: dict[str, Any], ncr_id: uuid.UUID, assignee_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if row.status != "tech_assign":
        raise HTTPException(status_code=400, detail="Назначение уже выполнено")
    if not is_tech_head(db, user):
        raise HTTPException(status_code=403, detail="Назначает только начальник отдела технологов")
    if not is_tech_user_id(db, assignee_id):
        raise HTTPException(status_code=400, detail="Исполнитель должен быть из отдела технологов")
    row.tech_assignee_id = assignee_id
    row.status = "tech_work"
    row.tech_assigned_at = _now()
    row.updated_at = _now()
    notify(
        db,
        user_id=assignee_id,
        ntype="ncr",
        title=f"{row.display_number}: вам назначен NCR",
        body=f"Заполните раздел 5 (анализ, корректирующие действия, disposition).",
        entity_type="ncr",
        entity_id=str(row.id),
    )
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def save_tech(db: Session, user: dict[str, Any], ncr_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not _can_fill_tech(db, user, row):
        raise HTTPException(status_code=403, detail="Раздел 5 заполняют технологи")

    row.root_cause_analysis = str(body.get("root_cause_analysis") or "").strip() or None
    row.corrective_requirements = str(body.get("corrective_requirements") or "").strip() or None

    for prefix in ("concession", "rework", "scrap", "mfg", "ecp"):
        yn = body.get(f"disp_{prefix}")
        if yn is not None and yn != "":
            setattr(row, f"disp_{prefix}", _parse_yn(yn))
        qty = body.get(f"disp_{prefix}_qty")
        if qty is not None:
            setattr(row, f"disp_{prefix}_qty", str(qty).strip()[:64] or None)
        doc = body.get(f"disp_{prefix}_doc")
        if doc is not None:
            setattr(row, f"disp_{prefix}_doc", str(doc).strip()[:128] or None)

    row.updated_at = _now()
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def submit_tech(db: Session, user: dict[str, Any], ncr_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    save_tech(db, user, ncr_id, body)
    row = _get(db, ncr_id)
    if not (row.root_cause_analysis or "").strip():
        raise HTTPException(status_code=400, detail="Заполните п.5.1 — анализ причин")
    if not (row.corrective_requirements or "").strip():
        raise HTTPException(status_code=400, detail="Заполните п.5.2 — требуемые корректирующие действия")
    for prefix, label in (
        ("concession", "Разрешение на отступление"),
        ("rework", "Доработка"),
        ("scrap", "Утилизация"),
        ("mfg", "Запрос на производство"),
        ("ecp", "Инженерное изменение"),
    ):
        if getattr(row, f"disp_{prefix}") not in YESNO:
            raise HTTPException(status_code=400, detail=f"Отметьте Да/Нет: {label}")

    if row.disp_mfg == "yes":
        from backend.services import mr_service as mr_svc

        linked = mr_svc.linked_mr_brief(db, row.id)
        if not linked:
            raise HTTPException(
                status_code=400,
                detail="При «Запрос на производство = Да» создайте связанное ПЗ (кнопка в п.5.3), затем сдайте раздел 5",
            )

    if row.disp_concession == "yes":
        from backend.services import devcon_service as devcon_svc

        linked_devcon = devcon_svc.linked_devcon_brief(db, row.id)
        if not linked_devcon:
            raise HTTPException(
                status_code=400,
                detail="При «Разрешение на отступление = Да» создайте связанный DEV-CON (кнопка в п.5.3), затем сдайте раздел 5",
            )

    if row.disp_ecp == "yes":
        from backend.services import ecp_service as ecp_svc

        linked_ecp = ecp_svc.linked_ecp_brief(db, row.id)
        if not linked_ecp:
            raise HTTPException(
                status_code=400,
                detail="При «Инженерное изменение = Да» создайте связанный ECP (кнопка в п.5.3), затем сдайте раздел 5",
            )

    if row.disp_rework == "yes":
        from backend.services import rw_service as rw_svc

        linked_rw = rw_svc.linked_rw_brief(db, row.id)
        if not linked_rw:
            raise HTTPException(
                status_code=400,
                detail="При «Доработка = Да» создайте связанный Rework (кнопка в п.5.3), затем сдайте раздел 5",
            )

    row.status = "otk_close"
    row.tech_assignee_id = uuid.UUID(user["id"])
    row.tech_submitted_at = _now()
    if not row.tech_assigned_at:
        row.tech_assigned_at = row.tech_submitted_at
    row.updated_at = _now()
    who = user.get("display_name") or user.get("login") or "Технолог"
    notify(
        db,
        user_id=row.closer_id,
        ntype="ncr",
        title=f"{row.display_number}: на закрытие",
        body=f"{who} проверил раздел 5 и отправил NCR на согласование / закрытие (п.6).",
        entity_type="ncr",
        entity_id=str(row.id),
    )
    from backend.services import ncr_register_service as ncr_reg

    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def _validate_initiator_body(body: dict[str, Any]) -> None:
    required = {
        "project_name": "Наименование проекта",
        "product_name": "Название детали",
        "part_number": "Номер детали",
        "description": "Описание несоответствия",
    }
    for key, label in required.items():
        if not str(body.get(key) or "").strip():
            raise HTTPException(status_code=400, detail=f"Заполните поле: {label}")

    for key in ("similar_defect", "has_tag", "quarantine", "supplier_issue"):
        if _parse_yn(body.get(key)) is None:
            raise HTTPException(status_code=400, detail="Заполните все ответы Да/Нет в блоке «Выявление»")
    for key in (
        "cause_operator",
        "cause_equipment",
        "cause_drawing",
        "cause_supplier",
        "cause_storage",
        "cause_other",
    ):
        if _parse_yn(body.get(key)) is None:
            raise HTTPException(status_code=400, detail="Отметьте Да/Нет по всем причинам (п.4.1)")

    if not str(body.get("detection_stage") or "").strip():
        raise HTTPException(status_code=400, detail="Укажите стадию выявления")


def _apply_initiator_fields(row: NcrReport, body: dict[str, Any], db: Session) -> None:
    closer_raw = body.get("closer_id")
    if closer_raw:
        try:
            closer_id = uuid.UUID(str(closer_raw))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный ответственный") from exc
        if not is_valid_otk_assignee_id(db, closer_id):
            raise HTTPException(status_code=400, detail="Ответственный на закрытие должен быть из ОТК")
        row.closer_id = closer_id

    row.project_name = str(body.get("project_name") or "").strip()[:256]
    row.product_name = str(body.get("product_name") or "").strip()[:512]
    row.part_number = str(body.get("part_number") or "").strip()[:256]
    row.serial_number = str(body.get("serial_number") or "").strip()[:256]
    row.description = str(body.get("description") or "").strip()
    row.similar_defect = _parse_yn(body.get("similar_defect"))
    row.similar_qty = str(body.get("similar_qty") or "").strip()[:64] or None
    row.detection_stage = str(body.get("detection_stage") or "").strip()[:256]
    row.has_tag = _parse_yn(body.get("has_tag"))
    row.quarantine = _parse_yn(body.get("quarantine"))
    row.supplier_issue = _parse_yn(body.get("supplier_issue"))
    row.car_number = str(body.get("car_number") or "").strip()[:128] or None
    row.identification_remarks = str(body.get("identification_remarks") or "").strip() or None
    row.cause_operator = _parse_yn(body.get("cause_operator"))
    row.cause_equipment = _parse_yn(body.get("cause_equipment"))
    row.cause_drawing = _parse_yn(body.get("cause_drawing"))
    row.cause_supplier = _parse_yn(body.get("cause_supplier"))
    row.cause_storage = _parse_yn(body.get("cause_storage"))
    row.cause_other = _parse_yn(body.get("cause_other"))
    row.cause_remarks = str(body.get("cause_remarks") or "").strip() or None
    row.updated_at = _now()


def _clear_ncr_workflow(row: NcrReport) -> None:
    row.root_cause_analysis = None
    row.corrective_requirements = None
    row.disp_concession = None
    row.disp_concession_qty = None
    row.disp_concession_doc = None
    row.disp_rework = None
    row.disp_rework_qty = None
    row.disp_rework_doc = None
    row.disp_scrap = None
    row.disp_scrap_qty = None
    row.disp_scrap_doc = None
    row.disp_mfg = None
    row.disp_mfg_qty = None
    row.disp_mfg_doc = None
    row.disp_ecp = None
    row.disp_ecp_qty = None
    row.disp_ecp_doc = None
    row.actions_completed = None
    row.register_updated = None
    row.tech_assignee_id = None
    row.tech_assigned_at = None
    row.tech_submitted_at = None
    row.closed_at = None


def update_ncr_initiator(
    db: Session, user: dict[str, Any], ncr_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_edit_initiator(db, user, row):
        raise HTTPException(status_code=403, detail="Редактирование недоступно")
    _validate_initiator_body(body)
    _apply_initiator_fields(row, body, db)
    from backend.services import ncr_register_service as ncr_reg

    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def resubmit_ncr_after_edit(db: Session, user: dict[str, Any], ncr_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_edit_initiator(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только после одобрения редактирования")
    _clear_ncr_workflow(row)
    row.status = "tech_work"
    row.initiator_edit_unlocked_at = None
    row.submitted_at = _now()
    row.updated_at = _now()
    _notify_techs(
        db,
        row,
        f"{row.display_number}: NCR снова у технологов",
        f"ОТК повторно отправил NCR «{row.product_name}». Раздел 5 может заполнить любой технолог.",
    )
    from backend.services import ncr_register_service as ncr_reg

    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def close_ncr(db: Session, user: dict[str, Any], ncr_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    uid = uuid.UUID(user["id"])
    if row.status != "otk_close" or not (
        user.get("role") in {"admin", "management"} or row.closer_id == uid
    ):
        raise HTTPException(status_code=403, detail="Закрывает только назначенный ответственный ОТК")
    row.actions_completed = _parse_yn(body.get("actions_completed"))
    row.register_updated = _parse_yn(body.get("register_updated"))
    if row.actions_completed not in YESNO or row.register_updated not in YESNO:
        raise HTTPException(status_code=400, detail="Отметьте Да/Нет по пунктам закрытия")
    row.status = "closed"
    row.closed_at = _now()
    row.updated_at = _now()
    notify(
        db,
        user_id=row.creator_id,
        ntype="ncr",
        title=f"{row.display_number}: закрыт",
        body="NCR закрыт ответственным ОТК.",
        entity_type="ncr",
        entity_id=str(row.id),
    )
    from backend.services import ncr_register_service as ncr_reg

    ncr_reg.sync_register_from_ncr(db, row)
    db.commit()
    return _ncr_dict(db, user, _get(db, ncr_id))


def get_ncr(db: Session, user: dict[str, Any], ncr_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _ncr_dict(db, user, row)


def list_ncrs(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    uid = uuid.UUID(user["id"])
    stmt = select(NcrReport).options(
        joinedload(NcrReport.creator),
        joinedload(NcrReport.closer),
        joinedload(NcrReport.tech_assignee),
    ).order_by(NcrReport.updated_at.desc())
    rows = db.scalars(stmt.limit(400)).unique().all()
    items = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        pending = False
        step = None
        if row.status in {"tech_assign", "tech_work"} and is_tech_user_id(db, uid):
            pending, step = True, "Заполнить раздел 5"
        elif row.status == "otk_close" and row.closer_id == uid:
            pending, step = True, "Закрытие п.6"
        ncr_kind = getattr(row, "ncr_kind", None) or NCR_KIND_INTERNAL
        items.append(
            {
                "kind": "ncr",
                "id": str(row.id),
                "number": row.display_number,
                "display_number": row.display_number,
                "title": f"NCR {row.display_number}",
                "ncr_kind": ncr_kind,
                "ncr_kind_label": NCR_KIND_LABELS.get(ncr_kind, ncr_kind),
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "NCR",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "my_pending": pending,
                "my_pending_step": step,
                "initiator_name": _short(row.creator),
                "closer_name": _short(row.closer),
                "tech_assignee_name": _short(row.tech_assignee),
                "product_name": row.product_name or "",
                "project_name": row.project_name or "",
                "part_number": row.part_number or "",
                "serial_number": row.serial_number or "",
                "description": row.description or "",
                "detection_stage": row.detection_stage or "",
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "closed_at": row.closed_at.isoformat() if row.closed_at else None,
                "tech_assigned_at": row.tech_assigned_at.isoformat() if row.tech_assigned_at else None,
                "tech_submitted_at": row.tech_submitted_at.isoformat() if row.tech_submitted_at else None,
                "risk": ncr_risk_hint(
                    status=row.status,
                    created_at=row.created_at,
                    tech_assigned_at=row.tech_assigned_at,
                    tech_submitted_at=row.tech_submitted_at,
                    updated_at=row.updated_at,
                    current_stage=STATUS_LABELS.get(row.status, row.status),
                ),
            }
        )
    return items


def get_illustration_path(db: Session, user: dict[str, Any], ncr_id: uuid.UUID) -> tuple[Path, str]:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if row.illustration_path:
        path = ROOT_DIR / row.illustration_path
        if path.exists():
            return path, row.illustration_name or path.name
    atts = sorted(row.attachments or [], key=lambda a: a.sort_order)
    if atts:
        path = ROOT_DIR / atts[0].path
        if path.exists():
            return path, atts[0].original_name or path.name
    raise HTTPException(status_code=404, detail="Изображение не прикреплено")


def _template_path() -> Path:
    stable = ROOT_DIR / "data" / "docs" / "NCR_template.docx"
    if stable.exists():
        return stable
    docs = ROOT_DIR / "data" / "docs"
    for p in docs.iterdir():
        if p.suffix.lower() == ".docx" and "NCR" in p.name.upper():
            try:
                shutil.copy2(p, stable)
            except OSError:
                return p
            return stable if stable.exists() else p
    raise HTTPException(status_code=500, detail="Шаблон NCR.docx не найден в data/docs")


def _set_text(cell, text: str) -> None:
    text = text or ""
    cell.text = text


def _add_picture_fit(cell, image_path: Path, max_width_cm: float = 14.0, max_height_cm: float = 6.5) -> None:
    # clear cell
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    try:
        from PIL import Image

        with Image.open(image_path) as im:
            w_px, h_px = im.size
        # aim ~96 dpi
        width_cm = w_px / 96 * 2.54
        height_cm = h_px / 96 * 2.54
        scale = min(max_width_cm / max(width_cm, 0.01), max_height_cm / max(height_cm, 0.01), 1.0)
        run.add_picture(str(image_path), width=Cm(width_cm * scale))
    except Exception:
        run.add_picture(str(image_path), width=Cm(max_width_cm))


def export_docx(db: Session, user: dict[str, Any], ncr_id: uuid.UUID) -> bytes:
    row = _get(db, ncr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")

    doc = Document(str(_template_path()))
    # Header: project + number
    for sec in doc.sections:
        if not sec.header.tables:
            continue
        ht = sec.header.tables[0]
        if len(ht.rows) >= 2 and len(ht.rows[1].cells) >= 5:
            _set_text(ht.rows[1].cells[2], row.project_name)
            _set_text(ht.rows[1].cells[4], row.display_number)

    tables = doc.tables
    # Table 0 registration
    if len(tables) > 0:
        t = tables[0]
        creator = row.creator
        origin_date = to_app_tz(row.submitted_at or row.created_at or _now()).date()
        if len(t.rows) > 1:
            _set_text(t.rows[1].cells[1], row.product_name)
            _set_text(t.rows[1].cells[3], creator.display_name if creator else "")
        if len(t.rows) > 2:
            _set_text(t.rows[2].cells[1], row.part_number)
            _set_text(t.rows[2].cells[3], origin_date.isoformat())
        if len(t.rows) > 3:
            _set_text(t.rows[3].cells[1], row.serial_number)
            _set_text(t.rows[3].cells[3], _short(creator))

    # Table 1 description + images (несколько фото)
    if len(tables) > 1:
        t = tables[1]
        if len(t.rows) > 1:
            _set_text(t.rows[1].cells[0], row.description or "")
        if len(t.rows) > 3:
            imgs: list[Path] = []
            for att in sorted(row.attachments or [], key=lambda a: a.sort_order):
                p = ROOT_DIR / att.path
                if p.exists():
                    imgs.append(p)
            if not imgs and row.illustration_path:
                p = ROOT_DIR / row.illustration_path
                if p.exists():
                    imgs.append(p)
            if imgs:
                cell = t.rows[3].cells[0]
                first = True
                for img in imgs:
                    if first:
                        _add_picture_fit(cell, img)
                        first = False
                    else:
                        p = cell.add_paragraph()
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        run = p.add_run()
                        try:
                            from PIL import Image

                            with Image.open(img) as im:
                                w_px, h_px = im.size
                            width_cm = w_px / 96 * 2.54
                            height_cm = h_px / 96 * 2.54
                            scale = min(14.0 / max(width_cm, 0.01), 6.5 / max(height_cm, 0.01), 1.0)
                            run.add_picture(str(img), width=Cm(width_cm * scale))
                        except Exception:
                            run.add_picture(str(img), width=Cm(14.0))

    # Table 2 identification
    if len(tables) > 2:
        t = tables[2]
        if len(t.rows) > 1:
            _set_text(t.rows[1].cells[2], _yn(row.similar_defect))
            # «Количество / Quantity» — подпись в cells[4]; цифра стоит в последней ячейке.
            if len(t.rows[1].cells) > 6:
                _set_text(t.rows[1].cells[6], row.similar_qty or "")
        if len(t.rows) > 2:
            _set_text(t.rows[2].cells[2], row.detection_stage or "")
        if len(t.rows) > 3:
            _set_text(t.rows[3].cells[2], _yn(row.has_tag))
        if len(t.rows) > 4:
            _set_text(t.rows[4].cells[2], _yn(row.quarantine))
        if len(t.rows) > 5:
            _set_text(t.rows[5].cells[2], _yn(row.supplier_issue))
            if len(t.rows[5].cells) > 5:
                _set_text(t.rows[5].cells[5], row.car_number or "")
        if len(t.rows) > 6 and len(t.rows[6].cells) > 1:
            _set_text(t.rows[6].cells[1], row.identification_remarks or "")

    # Table 3 causes
    if len(tables) > 3:
        t = tables[3]
        causes = [
            row.cause_operator,
            row.cause_equipment,
            row.cause_drawing,
            row.cause_supplier,
            row.cause_storage,
            row.cause_other,
        ]
        if len(t.rows) > 2:
            for i, val in enumerate(causes):
                if i < len(t.rows[2].cells):
                    _set_text(t.rows[2].cells[i], _yn(val))
        if len(t.rows) > 3 and len(t.rows[3].cells) > 2:
            _set_text(t.rows[3].cells[2], row.cause_remarks or "")

    # Table 4 NCR review — tech responsible
    if len(tables) > 4:
        t = tables[4]
        tech = row.tech_assignee
        tech_date = to_app_tz(row.tech_submitted_at or row.tech_assigned_at or _now()).date()
        if len(t.rows) > 1 and len(t.rows[1].cells) >= 6:
            _set_text(t.rows[1].cells[1], tech.display_name if tech else "")
            _set_text(t.rows[1].cells[3], tech_date.isoformat() if tech else "")
            tech_sig = _short(tech) if tech else ""
            if tech_sig and row.tech_submitted_at:
                from backend.signature_font import set_docx_cell_signature

                set_docx_cell_signature(t.rows[1].cells[5], tech_sig)
            else:
                _set_text(t.rows[1].cells[5], tech_sig)

    # Table 5 analysis
    if len(tables) > 5 and len(tables[5].rows) > 1:
        _set_text(tables[5].rows[1].cells[0], row.root_cause_analysis or "")

    # Table 6 corrective requirements (single cell header-only in template — append row text)
    if len(tables) > 6:
        t = tables[6]
        if len(t.rows) == 1:
            # put text in header cell after title
            _set_text(t.rows[0].cells[0], f"Требуемые корректирующие действия / Corrective action requirements\n\n{row.corrective_requirements or ''}")
        elif len(t.rows) > 1:
            _set_text(t.rows[1].cells[0], row.corrective_requirements or "")

    # Table 8 disposition
    if len(tables) > 8:
        t = tables[8]
        disp_rows = [
            (1, row.disp_concession, row.disp_concession_qty, row.disp_concession_doc),
            (2, row.disp_rework, row.disp_rework_qty, row.disp_rework_doc),
            (3, row.disp_scrap, row.disp_scrap_qty, row.disp_scrap_doc),
            (4, row.disp_mfg, row.disp_mfg_qty, row.disp_mfg_doc),
            (5, row.disp_ecp, row.disp_ecp_qty, row.disp_ecp_doc),
        ]
        for ri, yn, qty, docn in disp_rows:
            if ri >= len(t.rows):
                continue
            cells = t.rows[ri].cells
            if len(cells) > 2:
                _set_text(cells[2], _yn(yn))
            if qty and len(cells) > 4:
                label = cells[4].text.strip() or "Количество / Quantity"
                _set_text(cells[4], f"{label}\n{qty}")
            if docn and len(cells) > 7:
                label = cells[7].text.strip() or "№ документа / Document №"
                _set_text(cells[7], f"{label}\n{docn}")
        # §6 close-out: ФИО / дата / подпись — только после фактического закрытия.
        # closer_id назначается уже при создании NCR, но в бланк это не пишем заранее.
        closer = row.closer if row.closed_at else None
        close_date = to_app_tz(row.closed_at).date() if row.closed_at else None
        if len(t.rows) > 7 and len(t.rows[7].cells) > 1:
            _set_text(t.rows[7].cells[1], closer.display_name if closer else "")
            if len(t.rows[7].cells) > 5:
                _set_text(t.rows[7].cells[5], close_date.isoformat() if close_date else "")
            sig = _short(closer) if closer else ""
            if sig:
                from backend.signature_font import set_docx_cell_signature

                if len(t.rows[7].cells) > 8:
                    set_docx_cell_signature(t.rows[7].cells[8], sig)
                elif len(t.rows[7].cells) > 6:
                    set_docx_cell_signature(t.rows[7].cells[6], sig)
        if len(t.rows) > 8:
            _set_text(t.rows[8].cells[-1], _yn(row.actions_completed) if row.closed_at else "")
        if len(t.rows) > 9:
            _set_text(t.rows[9].cells[-1], _yn(row.register_updated) if row.closed_at else "")

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
