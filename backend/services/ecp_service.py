"""ECP / ПТИ: технолог → ОТК → склад → закуп → проектный менеджер → технический директор."""

from __future__ import annotations

import uuid
from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from backend.config import ROOT_DIR
from backend.models.orm import EcpRequest, NcrReport, User
from backend.services.notification_service import notify
from backend.services.ncr_service import is_otk_user_id, is_tech_user_id
from backend.signature_font import set_docx_cell_signature
from backend.timeutil import app_tz, fmt_date_ru
from backend.user_names import user_name_fields

TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "ECP-FORM.docx"

# Логины текущих ответственных. Порядок — маршрут подписи.
STEP_LOGINS = (
    ("quality", "yesman.a"),
    ("warehouse", "dosmukhambetov.n"),
    ("procurement", "kalymjan.n"),
    ("pm", "alenov.n"),
    ("tech_dir", "aliyev.a"),
)
STEP_FIELDS = {
    "quality": "quality_id",
    "warehouse": "warehouse_id",
    "procurement": "procurement_id",
    "pm": "pm_id",
    "tech_dir": "tech_dir_id",
}
STEP_STATUS = {
    "quality": "await_quality",
    "warehouse": "await_warehouse",
    "procurement": "await_procurement",
    "pm": "await_pm",
    "tech_dir": "await_tech_dir",
}
NEXT_STATUS = {
    "quality": "await_warehouse",
    "warehouse": "await_procurement",
    "procurement": "await_pm",
    "pm": "await_tech_dir",
    "tech_dir": "approved",
}
STATUS_LABELS = {
    "draft": "Черновик",
    "await_quality": "ОТК",
    "await_warehouse": "Склад",
    "await_procurement": "Закуп",
    "await_pm": "Проектный менеджер",
    "await_tech_dir": "Технический директор",
    "approved": "Утверждён",
    "rejected": "Не принят",
}
STEP_TITLES = {
    "quality": "ОТК",
    "warehouse": "Склад",
    "procurement": "Закуп",
    "pm": "Проектный менеджер",
    "tech_dir": "Технический директор",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    text = str(value or "").strip()
    if max_len is not None:
        text = text[:max_len]
    return text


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
        "job_title": user.job_title or "",
        "login": user.login,
    }


def _short(user: User | None) -> str:
    if not user:
        return ""
    return user_name_fields(user)["short_name"]


def _full_name(user: User | None) -> str:
    if not user:
        return ""
    return user_name_fields(user).get("display_name") or ""


def _load_options():
    return (
        joinedload(EcpRequest.creator),
        joinedload(EcpRequest.quality_user),
        joinedload(EcpRequest.warehouse_user),
        joinedload(EcpRequest.procurement_user),
        joinedload(EcpRequest.pm_user),
        joinedload(EcpRequest.tech_dir_user),
    )


def _signer_users(db: Session) -> dict[str, User]:
    found: dict[str, User] = {}
    for step, login in STEP_LOGINS:
        user = db.scalar(select(User).where(User.login == login, User.is_active.is_(True)))
        if user:
            found[step] = user
    return found


def can_create_ecp(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    if not user.get("id"):
        return False
    return is_tech_user_id(db, uuid.UUID(user["id"]))


def can_access_ecp(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if can_create_ecp(db, user):
        return True
    if not user.get("id"):
        return False
    uid = uuid.UUID(user["id"])
    # ОТК смотрит ECP из NCR / по ссылкам disposition
    if is_otk_user_id(db, uid):
        return True
    if any(holder.id == uid for holder in _signer_users(db).values()):
        return True
    return False


def _current_step(row: EcpRequest) -> str | None:
    for step, status in STEP_STATUS.items():
        if row.status == status:
            return step
    return None


def _assignee_id(row: EcpRequest, step: str) -> uuid.UUID | None:
    return getattr(row, STEP_FIELDS[step], None)


def _ecp_dict(user: dict[str, Any], row: EcpRequest) -> dict[str, Any]:
    step = _current_step(row)
    uid = user.get("id")
    mine = bool(step and uid and str(_assignee_id(row, step) or "") == uid)
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "project_name": row.project_name or "",
        "product": row.product or "",
        "component": row.component or "",
        "drawing": row.drawing or "",
        "assembly": row.assembly or "",
        "classification": row.classification or "",
        "reason": row.reason or "",
        "proposal": row.proposal or "",
        "creator": _user_brief(row.creator),
        "quality_user": _user_brief(row.quality_user),
        "warehouse_user": _user_brief(row.warehouse_user),
        "procurement_user": _user_brief(row.procurement_user),
        "pm_user": _user_brief(row.pm_user),
        "tech_dir_user": _user_brief(row.tech_dir_user),
        "quality_quarantine": row.quality_quarantine,
        "quality_receiving": row.quality_receiving,
        "quality_qty": row.quality_qty or "",
        "quality_signed_at": _fmt_dt(row.quality_signed_at),
        "warehouse_in_stock": row.warehouse_in_stock,
        "warehouse_qty": row.warehouse_qty or "",
        "warehouse_signed_at": _fmt_dt(row.warehouse_signed_at),
        "procurement_on_order": row.procurement_on_order,
        "procurement_qty": row.procurement_qty or "",
        "procurement_signed_at": _fmt_dt(row.procurement_signed_at),
        "pm_development": row.pm_development,
        "pm_production": row.pm_production,
        "pm_ordering": row.pm_ordering,
        "pm_comment": row.pm_comment or "",
        "pm_signed_at": _fmt_dt(row.pm_signed_at),
        "td_approved": row.td_approved,
        "td_comment": row.td_comment or "",
        "td_signed_at": _fmt_dt(row.td_signed_at),
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "current_step": step,
        "current_step_label": STEP_TITLES.get(step or "", ""),
        "my_pending": mine,
        "can_edit": row.status == "draft" and (user.get("role") == "admin" or str(row.creator_id) == uid),
        "can_sign": mine,
        "can_delete": row.status == "draft" and (user.get("role") == "admin" or str(row.creator_id) == uid),
        "ncr_id": str(row.ncr_id) if row.ncr_id else None,
    }


def _get(db: Session, ecp_id: uuid.UUID) -> EcpRequest:
    row = db.scalar(select(EcpRequest).where(EcpRequest.id == ecp_id).options(*_load_options()))
    if not row:
        raise HTTPException(status_code=404, detail="ECP не найден")
    return row


def _require_view(db: Session, user: dict[str, Any], row: EcpRequest) -> None:
    if can_access_ecp(db, user):
        return
    raise HTTPException(status_code=403, detail="Нет доступа")


def _alloc_number(db: Session) -> str:
    year = datetime.now(app_tz()).year
    prefix = f"ECP-{year}-"
    rows = db.scalars(select(EcpRequest.number).where(EcpRequest.number.like(prefix + "%"))).all()
    n = 0
    for num in rows:
        tail = str(num)[len(prefix):]
        if tail.isdigit():
            n = max(n, int(tail))
    return f"{prefix}{n + 1:04d}"


def _apply_number(db: Session, row: EcpRequest, data: dict[str, Any]) -> None:
    number = _clean(data.get("number"), 64)
    if not number:
        raise HTTPException(status_code=400, detail="Укажите номер ECP")
    taken = select(EcpRequest.id).where(func.lower(EcpRequest.number) == number.lower())
    if row.id is not None:
        taken = taken.where(EcpRequest.id != row.id)
    if db.scalar(taken):
        raise HTTPException(status_code=400, detail="Такой номер ECP уже есть")
    row.number = number


def _apply_initiator(row: EcpRequest, data: dict[str, Any], *, strict: bool = True) -> None:
    if not strict:
        if _clean(data.get("project_name"), 256):
            row.project_name = _clean(data.get("project_name"), 256)
        if _clean(data.get("product"), 512):
            row.product = _clean(data.get("product"), 512)
        if _clean(data.get("component"), 512):
            row.component = _clean(data.get("component"), 512)
        if _clean(data.get("drawing"), 512):
            row.drawing = _clean(data.get("drawing"), 512)
        if _clean(data.get("assembly"), 512):
            row.assembly = _clean(data.get("assembly"), 512)
        if _clean(data.get("reason")):
            row.reason = _clean(data.get("reason"))
        if _clean(data.get("proposal")):
            row.proposal = _clean(data.get("proposal"))
        classification = _clean(data.get("classification"), 16)
        if classification in {"class1", "class2"}:
            row.classification = classification
        return
    project = _clean(data.get("project_name"), 256)
    product = _clean(data.get("product"), 512)
    classification = _clean(data.get("classification"), 16)
    reason = _clean(data.get("reason"))
    proposal = _clean(data.get("proposal"))
    if not project:
        raise HTTPException(status_code=400, detail="Укажите проект")
    if not product:
        raise HTTPException(status_code=400, detail="Укажите изделие")
    if classification not in {"class1", "class2"}:
        raise HTTPException(status_code=400, detail="Выберите класс 1 или класс 2")
    if not reason:
        raise HTTPException(status_code=400, detail="Укажите причину изменения")
    if not proposal:
        raise HTTPException(status_code=400, detail="Опишите предлагаемое изменение")
    row.project_name = project
    row.product = product
    row.component = _clean(data.get("component"), 512)
    row.drawing = _clean(data.get("drawing"), 512)
    row.assembly = _clean(data.get("assembly"), 512)
    row.classification = classification
    row.reason = reason
    row.proposal = proposal


def _require_ready(row: EcpRequest) -> None:
    if not row.project_name:
        raise HTTPException(status_code=400, detail="Укажите проект")
    if not row.product:
        raise HTTPException(status_code=400, detail="Укажите изделие")
    if row.classification not in {"class1", "class2"}:
        raise HTTPException(status_code=400, detail="Выберите класс 1 или класс 2")
    if not row.reason:
        raise HTTPException(status_code=400, detail="Укажите причину изменения")
    if not row.proposal:
        raise HTTPException(status_code=400, detail="Опишите предлагаемое изменение")


def _prefill_from_ncr(row: EcpRequest, ncr: NcrReport) -> None:
    if not row.project_name:
        row.project_name = (ncr.project_name or "")[:256]
    if not row.product:
        row.product = (ncr.product_name or ncr.part_number or "")[:512]
    if not row.component:
        row.component = (ncr.part_number or "")[:512]
    if not row.reason:
        row.reason = ncr.description or ""
    if not row.proposal:
        row.proposal = ncr.description or ""


def _sync_ncr_ecp(db: Session, row: EcpRequest, *, clear: bool = False) -> None:
    if not row.ncr_id:
        return
    ncr = db.get(NcrReport, row.ncr_id)
    if not ncr:
        return
    if clear:
        if (ncr.disp_ecp_doc or "") == row.number:
            ncr.disp_ecp_doc = None
        return
    ncr.disp_ecp = "yes"
    ncr.disp_ecp_doc = row.number


def linked_ecp_for_ncr(db: Session, ncr_id: uuid.UUID) -> EcpRequest | None:
    return db.scalar(select(EcpRequest).where(EcpRequest.ncr_id == ncr_id))


def linked_ecp_brief(db: Session, ncr_id: uuid.UUID) -> dict[str, Any] | None:
    row = linked_ecp_for_ncr(db, ncr_id)
    if not row:
        return None
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "is_closed": row.status in {"approved", "rejected"},
    }


def _bind_ncr(db: Session, data: dict[str, Any]) -> NcrReport | None:
    raw = data.get("ncr_id")
    if not raw:
        return None
    try:
        ncr_id = uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный NCR") from exc
    ncr = db.get(NcrReport, ncr_id)
    if not ncr:
        raise HTTPException(status_code=404, detail="NCR не найден")
    existing = linked_ecp_for_ncr(db, ncr_id)
    if existing:
        raise HTTPException(status_code=400, detail=f"К этому NCR уже привязан ECP {existing.number}")
    return ncr


def _assign_signers(db: Session, row: EcpRequest) -> None:
    holders = _signer_users(db)
    missing = [STEP_TITLES[step] for step, _login in STEP_LOGINS if step not in holders]
    if missing:
        raise HTTPException(status_code=400, detail="Не найдены согласующие: " + ", ".join(missing))
    for step, _login in STEP_LOGINS:
        setattr(row, STEP_FIELDS[step], holders[step].id)


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    holders = _signer_users(db)
    return {
        "can_create": can_create_ecp(db, user),
        "can_access": can_access_ecp(db, user),
        "signers": [
            {"step": step, "title": STEP_TITLES[step], "user": _user_brief(holders.get(step))}
            for step, _login in STEP_LOGINS
        ],
    }


def list_ecp(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_ecp(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа")
    rows = db.scalars(select(EcpRequest).options(*_load_options()).order_by(EcpRequest.updated_at.desc())).all()
    return [_ecp_dict(user, row) for row in rows]


def list_ecps_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_ecp(db, user):
        return []
    uid = str(user.get("id") or "")
    rows = db.scalars(
        select(EcpRequest).options(*_load_options()).order_by(EcpRequest.updated_at.desc()).limit(200)
    ).all()
    items: list[dict[str, Any]] = []
    for row in rows:
        step = _current_step(row)
        mine = bool(step and uid and str(_assignee_id(row, step) or "") == uid)
        draft_mine = row.status == "draft" and str(row.creator_id) == uid
        title = row.project_name or row.product or row.component or row.number
        stage = STATUS_LABELS.get(row.status, row.status)
        if step:
            stage = STEP_TITLES.get(step, stage)
        items.append(
            {
                "kind": "ecp",
                "id": str(row.id),
                "number": row.number,
                "title": title,
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "ECP",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": stage,
                "my_pending": mine or draft_mine,
                "my_pending_step": "Ваш шаг" if mine else ("Черновик" if draft_mine else None),
                "initiator_name": _short(row.creator),
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_ecp(db: Session, user: dict[str, Any], ecp_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    return _ecp_dict(user, row)


def create_ecp(db: Session, user: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    if not can_create_ecp(db, user):
        raise HTTPException(status_code=403, detail="ECP создаёт инженер-технолог")
    ncr = _bind_ncr(db, data)
    row = EcpRequest(
        status="draft",
        creator_id=uuid.UUID(user["id"]),
        ncr_id=ncr.id if ncr else None,
    )
    payload = dict(data or {})
    if ncr and not _clean(payload.get("number"), 64):
        payload["number"] = _alloc_number(db)
    _apply_number(db, row, payload)
    if ncr:
        _prefill_from_ncr(row, ncr)
        _apply_initiator(row, payload, strict=False)
        _prefill_from_ncr(row, ncr)
    else:
        _apply_initiator(row, payload)
    db.add(row)
    if ncr and payload.get("sync_ncr_doc"):
        _sync_ncr_ecp(db, row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Такой номер ECP уже есть") from None
    return get_ecp(db, user, row.id)


def update_ecp(db: Session, user: dict[str, Any], ecp_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    if row.status != "draft" or not (user.get("role") == "admin" or str(row.creator_id) == user.get("id")):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    _apply_number(db, row, data)
    _apply_initiator(row, data, strict=not row.ncr_id)
    if row.ncr_id:
        _sync_ncr_ecp(db, row)
    row.updated_at = _now()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Такой номер ECP уже есть") from None
    return get_ecp(db, user, ecp_id)


def delete_ecp(db: Session, user: dict[str, Any], ecp_id: uuid.UUID) -> dict[str, str]:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    if row.status != "draft" or not (user.get("role") == "admin" or str(row.creator_id) == user.get("id")):
        raise HTTPException(status_code=403, detail="Удалить можно только черновик")
    _sync_ncr_ecp(db, row, clear=True)
    db.delete(row)
    db.commit()
    return {"ok": "deleted"}


def _notify(db: Session, user_id: uuid.UUID, row: EcpRequest, title: str, body: str) -> None:
    notify(
        db,
        user_id=user_id,
        ntype="ecp",
        title=title,
        body=body,
        entity_type="ecp",
        entity_id=str(row.id),
    )


def submit_ecp(db: Session, user: dict[str, Any], ecp_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    if row.status != "draft" or not (user.get("role") == "admin" or str(row.creator_id) == user.get("id")):
        raise HTTPException(status_code=403, detail="Отправить можно только свой черновик")
    _require_ready(row)
    _assign_signers(db, row)
    row.status = "await_quality"
    row.submitted_at = _now()
    row.updated_at = row.submitted_at
    if row.quality_id:
        _notify(
            db,
            row.quality_id,
            row,
            f"{row.number}: ознакомьтесь и подпишите",
            f"Технолог отправил ECP «{row.project_name}». Ваш шаг: ОТК.",
        )
    db.commit()
    return get_ecp(db, user, ecp_id)


def _need_bool(data: dict[str, Any], key: str, label: str) -> bool:
    if key not in data or data.get(key) is None:
        raise HTTPException(status_code=400, detail=f"Укажите: {label}")
    return bool(data.get(key))


def sign_ecp(db: Session, user: dict[str, Any], ecp_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    step = _current_step(row)
    if not step or str(_assignee_id(row, step) or "") != user.get("id"):
        raise HTTPException(status_code=403, detail="Сейчас не ваш шаг подписи")
    now = _now()
    if step == "quality":
        quarantine = bool(data.get("quality_quarantine"))
        receiving = bool(data.get("quality_receiving"))
        if not quarantine and not receiving:
            raise HTTPException(status_code=400, detail="Отметьте карантин или приёмку")
        row.quality_quarantine = quarantine
        row.quality_receiving = receiving
        row.quality_qty = _clean(data.get("quality_qty"), 64)
        row.quality_signed_at = now
    elif step == "warehouse":
        row.warehouse_in_stock = _need_bool(data, "warehouse_in_stock", "материал в наличии")
        row.warehouse_qty = _clean(data.get("warehouse_qty"), 64)
        row.warehouse_signed_at = now
    elif step == "procurement":
        row.procurement_on_order = _need_bool(data, "procurement_on_order", "материал заказан")
        row.procurement_qty = _clean(data.get("procurement_qty"), 64)
        row.procurement_signed_at = now
    elif step == "pm":
        row.pm_development = _need_bool(data, "pm_development", "влияние на разработку")
        row.pm_production = _need_bool(data, "pm_production", "влияние на производство")
        row.pm_ordering = _need_bool(data, "pm_ordering", "влияние на заказ")
        row.pm_comment = _clean(data.get("pm_comment"))
        row.pm_signed_at = now
    elif step == "tech_dir":
        approved = _need_bool(data, "td_approved", "принятие ECP")
        row.td_approved = approved
        row.td_comment = _clean(data.get("td_comment"))
        row.td_signed_at = now
        row.status = "approved" if approved else "rejected"
        row.closed_at = now
        row.updated_at = now
        if row.creator_id:
            _notify(
                db,
                row.creator_id,
                row,
                f"{row.number}: {'утверждён' if approved else 'не принят'}",
                row.td_comment or row.project_name,
            )
        if approved and row.ncr_id:
            ncr = db.get(NcrReport, row.ncr_id)
            if ncr and ncr.tech_assignee_id:
                notify(
                    db,
                    user_id=ncr.tech_assignee_id,
                    ntype="ncr",
                    title=f"{ncr.display_number}: ECP утверждён",
                    body=f"Связанное изменение {row.number} утверждено.",
                    entity_type="ncr",
                    entity_id=str(ncr.id),
                )
        db.commit()
        return get_ecp(db, user, ecp_id)

    row.status = NEXT_STATUS[step]
    row.updated_at = now
    next_step = _current_step(row)
    if next_step:
        assignee = _assignee_id(row, next_step)
        if assignee:
            _notify(
                db,
                assignee,
                row,
                f"{row.number}: ваш шаг — {STEP_TITLES[next_step]}",
                f"ECP «{row.project_name}» ожидает вашу отметку.",
            )
    db.commit()
    return get_ecp(db, user, ecp_id)


def _fill(cell, text: str) -> None:
    paragraphs = cell.paragraphs
    if not paragraphs:
        cell.text = text
        return
    paragraph = paragraphs[0]
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(text)
    for extra in paragraphs[1:]:
        for run in extra.runs:
            run.text = ""


def _mark(cell, chosen: bool) -> None:
    body = cell.text.replace("☑", "").replace("☐", "").strip()
    _fill(cell, ("☑ " if chosen else "☐ ") + body)


def _insert_initiator_name_cell(table: Table) -> None:
    """В шаблоне строка данных содержит дату и колонку подписи, ячейки инициатора нет."""
    data = table.rows[2]._tr
    cells = data.findall(qn("w:tc"))
    if len(cells) >= 3:
        return
    header = table.rows[1]._tr.findall(qn("w:tc"))
    name_cell = deepcopy(header[1])
    for node in name_cell.iter(qn("w:t")):
        node.text = ""
    cells[0].addnext(name_cell)


def _sign_cell(cell, user: User | None, when: datetime | None) -> None:
    if not when or not user:
        return
    set_docx_cell_signature(cell, _short(user))


def render_docx(row: EcpRequest) -> bytes:
    if not TEMPLATE_PATH.is_file():
        raise HTTPException(status_code=500, detail="Шаблон ECP не найден")
    doc = Document(str(TEMPLATE_PATH))
    header = doc.sections[0].header.tables[0]
    _fill(header.rows[1].cells[2], row.project_name or "")
    _fill(header.rows[1].cells[4], row.number)

    initiator = doc.tables[0]
    _insert_initiator_name_cell(initiator)
    data_row = initiator.rows[2]
    _fill(data_row.cells[0], fmt_date_ru(row.submitted_at or row.created_at))
    _fill(data_row.cells[1], _full_name(row.creator))
    _sign_cell(data_row.cells[2], row.creator, row.submitted_at or row.created_at)

    subject = doc.tables[1]
    _fill(subject.rows[1].cells[0], row.product or "")
    _fill(subject.rows[1].cells[1], row.component or "")
    _fill(subject.rows[1].cells[2], row.drawing or "")
    _fill(subject.rows[1].cells[4], row.assembly or "")
    _mark(subject.rows[2].cells[1], row.classification == "class1")
    _mark(subject.rows[2].cells[3], row.classification == "class2")

    reason = doc.tables[3]
    _fill(reason.rows[0].cells[0], "Причина изменения / Reasons for Proposal:\n" + (row.reason or ""))
    _fill(reason.rows[1].cells[0], "Предложение Технического Изменения (Описание):\n" + (row.proposal or ""))

    impact: Table = doc.tables[4]
    if row.warehouse_signed_at:
        _mark(impact.rows[3].cells[0], bool(row.warehouse_in_stock))
        _mark(impact.rows[3].cells[1], not bool(row.warehouse_in_stock))
        _fill(impact.rows[3].cells[3], row.warehouse_qty or "")
        _sign_cell(impact.rows[3].cells[8], row.warehouse_user, row.warehouse_signed_at)
    if row.quality_signed_at:
        marks = []
        marks.append(("☑" if row.quality_quarantine else "☐") + " Карантин / Quarantine")
        marks.append(("☑" if row.quality_receiving else "☐") + " Приемка / Receiving")
        _fill(impact.rows[6].cells[0], "   ".join(marks))
        _fill(impact.rows[6].cells[3], row.quality_qty or "")
        _sign_cell(impact.rows[6].cells[8], row.quality_user, row.quality_signed_at)
    if row.procurement_signed_at:
        _mark(impact.rows[9].cells[0], bool(row.procurement_on_order))
        _mark(impact.rows[9].cells[1], not bool(row.procurement_on_order))
        _fill(impact.rows[9].cells[3], row.procurement_qty or "")
        _fill(impact.rows[9].cells[5], _short(row.procurement_user))
        _sign_cell(impact.rows[9].cells[8], row.procurement_user, row.procurement_signed_at)
    if row.pm_signed_at:
        _mark(impact.rows[12].cells[0], bool(row.pm_development))
        _mark(impact.rows[12].cells[2], not bool(row.pm_development))
        _mark(impact.rows[12].cells[4], bool(row.pm_production))
        _mark(impact.rows[12].cells[6], not bool(row.pm_production))
        _mark(impact.rows[12].cells[7], bool(row.pm_ordering))
        _mark(impact.rows[12].cells[10], not bool(row.pm_ordering))
        _fill(impact.rows[14].cells[4], row.pm_comment or "")
        _sign_cell(impact.rows[14].cells[9], row.pm_user, row.pm_signed_at)

    director = doc.tables[2]
    if row.td_signed_at:
        _mark(director.rows[2].cells[1], bool(row.td_approved))
        _mark(director.rows[2].cells[2], not bool(row.td_approved))
        _fill(director.rows[2].cells[3], row.td_comment or "")
        _sign_cell(director.rows[2].cells[4], row.tech_dir_user, row.td_signed_at)

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_docx(db: Session, user: dict[str, Any], ecp_id: uuid.UUID) -> bytes:
    row = _get(db, ecp_id)
    _require_view(db, user, row)
    return render_docx(row)
