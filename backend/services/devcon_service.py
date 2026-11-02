"""DEV-CON: допуск / отклонение. Технолог заполняет бланк, дальше подписи по листу."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from docx import Document
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from backend.config import ROOT_DIR
from backend.models.orm import DevconRequest, NcrReport, User
from backend.services.notification_service import notify
from backend.services.ncr_service import is_otk_user_id, is_tech_user_id
from backend.signature_font import set_docx_cell_signature
from backend.timeutil import app_tz, fmt_date_ru
from backend.user_names import user_name_fields

TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "DEV-CON form RevA.docx"

# Порядок строк блока «Согласование» на бланке.
STEPS = (
    ("tech_dir", "aliyev.a", "Технический директор"),
    ("pm", "alenov.n", "Проектный менеджер"),
    ("workshop", "amankeldyev.a", "Начальник цеха"),
    ("industrial", "duisenkul.s", "Инженер-технолог"),
    ("design", "kanafin.a", "Инженер-конструктор"),
    ("procurement", "yeslyambek.a", "Закуп"),
    ("qc", "yesman.a", "Инженер ОТК"),
)
STEP_STATUS = {step: f"await_{step}" for step, _login, _title in STEPS}
STATUS_LABELS = {
    "draft": "Черновик",
    "await_tech_dir": "Технический директор",
    "await_pm": "Проектный менеджер",
    "await_workshop": "Начальник цеха",
    "await_industrial": "Инженер-технолог",
    "await_design": "Инженер-конструктор",
    "await_procurement": "Закуп",
    "await_qc": "ОТК",
    "approved": "Утверждён",
    "rejected": "Отклонён",
}
FLAG_LABELS = {
    "affect_safety": "Безопасность продукта",
    "affect_maintain": "Ремонтопригодность",
    "affect_reliability": "Надёжность",
    "affect_schedule": "График",
    "affect_spec": "Спецификация продукта",
    "affect_form": "Форма, установка и функция",
    "affect_cost": "Цена",
    "affect_interchange": "Взаимозаменяемость",
    "affect_strength": "Прочность",
    "source_design": "Источник: конструкция",
    "source_production": "Источник: производство",
    "source_supplier": "Источник: поставщик",
    "source_client": "Источник: клиент контракта",
    "impl_rework": "Время переработки",
    "impl_material": "Цена материала",
    "rework_required": "Нужна доработка",
    "special_procedure": "Специальная процедура",
}
TEXT_LIMITS = {
    "project_name": 256,
    "form_rev": 32,
    "ncr_number": 64,
    "drawing_no": 256,
    "drawing_no_2": 256,
    "contract_no": 128,
    "revision": 64,
    "supplier": 256,
    "order_no": 128,
    "quantity": 64,
    "part_no": 128,
    "batch_no": 128,
    "rework_planned_date": 64,
    "rework_serial": 256,
    "procedure_doc_no": 128,
    "retrofit_ref": 128,
}
TEXT_OPEN = (
    "part_description",
    "reason",
    "reference_docs",
    "reference_docs_2",
    "preventive_action",
)
# Строка бланка и ячейки: да, нет. Правая пара — отдельные индексы.
YN_LEFT = {
    "affect_safety": 14,
    "affect_reliability": 15,
    "affect_spec": 16,
    "affect_cost": 17,
    "affect_strength": 18,
    "source_design": 21,
    "source_supplier": 22,
    "impl_rework": 29,
}
YN_RIGHT = {
    "affect_maintain": (14, 11, 13),
    "affect_schedule": (15, 11, 13),
    "affect_form": (16, 11, 13),
    "affect_interchange": (17, 11, 13),
    "source_production": (21, 12, 13),
    "source_client": (22, 12, 13),
    "impl_material": (29, 12, 13),
    "rework_required": (30, 12, 13),
    "special_procedure": (33, 12, 13),
}
APPROVAL_ROW = {
    "tech_dir": 42,
    "pm": 43,
    "workshop": 44,
    "industrial": 45,
    "design": 46,
    "procurement": 47,
    "qc": 48,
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


def _step_title(step: str) -> str:
    for key, _login, title in STEPS:
        if key == step:
            return title
    return step


def _signer_users(db: Session) -> dict[str, User]:
    found: dict[str, User] = {}
    for step, login, _title in STEPS:
        user = db.scalar(select(User).where(User.login == login, User.is_active.is_(True)))
        if user:
            found[step] = user
    return found


def _load_options():
    return (
        joinedload(DevconRequest.creator),
        joinedload(DevconRequest.tech_dir_user),
        joinedload(DevconRequest.pm_user),
        joinedload(DevconRequest.workshop_user),
        joinedload(DevconRequest.industrial_user),
        joinedload(DevconRequest.design_user),
        joinedload(DevconRequest.procurement_user),
        joinedload(DevconRequest.qc_user),
    )


def can_create_devcon(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    if not user.get("id"):
        return False
    return is_tech_user_id(db, uuid.UUID(user["id"]))


def can_access_devcon(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if can_create_devcon(db, user):
        return True
    if not user.get("id"):
        return False
    uid = uuid.UUID(user["id"])
    # ОТК смотрит бланки из NCR (ссылки disposition) без маршрута подписи
    if is_otk_user_id(db, uid):
        return True
    return any(holder.id == uid for holder in _signer_users(db).values())


def _current_step(row: DevconRequest) -> str | None:
    for step, status in STEP_STATUS.items():
        if row.status == status:
            return step
    return None


def _next_status(step: str) -> str:
    keys = [item[0] for item in STEPS]
    idx = keys.index(step)
    if idx + 1 >= len(keys):
        return "approved"
    return STEP_STATUS[keys[idx + 1]]


def _assignee_id(row: DevconRequest, step: str) -> uuid.UUID | None:
    return getattr(row, f"{step}_id")


def _user_of(row: DevconRequest, step: str) -> User | None:
    return getattr(row, f"{step}_user", None)


def _flag(row: DevconRequest, key: str) -> str:
    raw = (row.flags or {}).get(key)
    if raw in {"yes", "no"}:
        return raw
    return ""


def _parse_flag(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"yes", "true", "1", "да"}:
        return "yes"
    if text in {"no", "false", "0", "нет"}:
        return "no"
    if text == "":
        return ""
    return None


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    signers = []
    found = _signer_users(db)
    for step, _login, title in STEPS:
        signers.append({"step": step, "title": title, "user": _user_brief(found.get(step))})
    return {
        "can_access": can_access_devcon(db, user),
        "can_create": can_create_devcon(db, user),
        "signers": signers,
    }


def _get(db: Session, doc_id: uuid.UUID) -> DevconRequest:
    row = db.scalar(select(DevconRequest).where(DevconRequest.id == doc_id).options(*_load_options()))
    if not row:
        raise HTTPException(status_code=404, detail="DEV-CON не найден")
    return row


def _require_view(db: Session, user: dict[str, Any], row: DevconRequest) -> None:
    if can_access_devcon(db, user):
        return
    uid = user.get("id")
    if uid and str(row.creator_id) == uid:
        return
    if uid and any(str(_assignee_id(row, step) or "") == uid for step, _l, _t in STEPS):
        return
    raise HTTPException(status_code=403, detail="Нет доступа")


def _can_edit(user: dict[str, Any], row: DevconRequest) -> bool:
    if row.status != "draft":
        return False
    return user.get("role") == "admin" or str(row.creator_id) == user.get("id")


def _can_return_to_draft(user: dict[str, Any], row: DevconRequest) -> bool:
    """Вернуть технологу: данные бланка остаются, подписи сбрасываются."""
    if row.status == "draft":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = user.get("id")
    if uid and str(row.creator_id) == uid:
        return True
    step = _current_step(row)
    if step and uid and str(_assignee_id(row, step) or "") == uid:
        return True
    return False


def _clear_route_signatures(row: DevconRequest) -> None:
    for step, _login, _title in STEPS:
        setattr(row, f"{step}_decision", "")
        setattr(row, f"{step}_comment", "")
        setattr(row, f"{step}_signed_at", None)
    row.design_comments = ""
    row.closed_at = None
    row.submitted_at = None


def _steps_payload(user: dict[str, Any], row: DevconRequest) -> list[dict[str, Any]]:
    current = _current_step(row)
    uid = user.get("id")
    out = []
    for step, _login, title in STEPS:
        person = _user_of(row, step)
        out.append(
            {
                "step": step,
                "title": title,
                "user": _user_brief(person),
                "decision": getattr(row, f"{step}_decision") or "",
                "comment": getattr(row, f"{step}_comment") or "",
                "signed_at": _fmt_dt(getattr(row, f"{step}_signed_at")),
                "is_current": current == step,
                "can_sign": bool(current == step and uid and str(_assignee_id(row, step) or "") == uid),
            }
        )
    return out


def _dict(user: dict[str, Any], row: DevconRequest) -> dict[str, Any]:
    step = _current_step(row)
    uid = user.get("id")
    mine = bool(step and uid and str(_assignee_id(row, step) or "") == uid)
    flags = {key: _flag(row, key) for key in FLAG_LABELS}
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "project_name": row.project_name or "",
        "form_rev": row.form_rev or "A",
        "priority": row.priority or "",
        "ncr_number": row.ncr_number or "",
        "drawing_no": row.drawing_no or "",
        "drawing_no_2": row.drawing_no_2 or "",
        "contract_no": row.contract_no or "",
        "revision": row.revision or "",
        "part_description": row.part_description or "",
        "supplier": row.supplier or "",
        "order_no": row.order_no or "",
        "quantity": row.quantity or "",
        "part_no": row.part_no or "",
        "batch_no": row.batch_no or "",
        "reason": row.reason or "",
        "classification": row.classification or "",
        "flags": flags,
        "reference_docs": row.reference_docs or "",
        "reference_docs_2": row.reference_docs_2 or "",
        "preventive_action": row.preventive_action or "",
        "rework_planned_date": row.rework_planned_date or "",
        "rework_serial": row.rework_serial or "",
        "procedure_doc_no": row.procedure_doc_no or "",
        "retrofit_ref": row.retrofit_ref or "",
        "design_comments": row.design_comments or "",
        "creator": _user_brief(row.creator),
        "steps": _steps_payload(user, row),
        "current_step": step,
        "current_step_label": _step_title(step) if step else "",
        "can_edit": _can_edit(user, row),
        "can_delete": _can_edit(user, row),
        "can_submit": _can_edit(user, row),
        "can_return_to_draft": _can_return_to_draft(user, row),
        "can_sign": mine,
        "ncr_id": str(row.ncr_id) if row.ncr_id else None,
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
    }


def _alloc_number(db: Session) -> str:
    year = datetime.now(app_tz()).year
    prefix = f"DEV-{year}-"
    rows = db.scalars(select(DevconRequest.number).where(DevconRequest.number.like(prefix + "%"))).all()
    n = 0
    for num in rows:
        tail = str(num)[len(prefix) :]
        if tail.isdigit():
            n = max(n, int(tail))
    return f"{prefix}{n + 1:04d}"


def _apply_body(row: DevconRequest, data: dict[str, Any]) -> None:
    for key, limit in TEXT_LIMITS.items():
        if key in data:
            setattr(row, key, _clean(data.get(key), limit))
    for key in TEXT_OPEN:
        if key in data:
            setattr(row, key, _clean(data.get(key)))
    if "priority" in data:
        priority = _clean(data.get("priority"), 16)
        if priority not in {"", "urgent", "routine"}:
            raise HTTPException(status_code=400, detail="Приоритет: срочно или текущее")
        row.priority = priority
    if "classification" in data:
        classification = _clean(data.get("classification"), 16)
        if classification not in {"", "class1", "class2"}:
            raise HTTPException(status_code=400, detail="Укажите класс 1 или класс 2")
        row.classification = classification
    flags = dict(row.flags or {})
    incoming = data.get("flags") if isinstance(data.get("flags"), dict) else data
    for key in FLAG_LABELS:
        if key not in incoming:
            continue
        parsed = _parse_flag(incoming.get(key))
        if parsed is None:
            raise HTTPException(status_code=400, detail=f"Ответ «да» или «нет»: {FLAG_LABELS[key]}")
        if parsed:
            flags[key] = parsed
        else:
            flags.pop(key, None)
    row.flags = flags


def _validate_submit(row: DevconRequest) -> None:
    """Поставщик и № контракта необязательны — технолог может оставить пустыми."""
    missing = []
    if not row.project_name:
        missing.append("проект")
    if not row.part_description:
        missing.append("описание детали")
    if not row.reason:
        missing.append("причина запроса")
    if row.priority not in {"urgent", "routine"}:
        missing.append("приоритет")
    if row.classification not in {"class1", "class2"}:
        missing.append("класс")
    for key, label in FLAG_LABELS.items():
        if _flag(row, key) not in {"yes", "no"}:
            missing.append(label)
    if _flag(row, "rework_required") == "yes" and not row.rework_planned_date:
        missing.append("плановая дата доработки")
    if _flag(row, "special_procedure") == "yes" and not row.procedure_doc_no:
        missing.append("номер процедуры")
    if missing:
        raise HTTPException(status_code=400, detail="Заполните: " + ", ".join(missing))


def _assign_signers(db: Session, row: DevconRequest) -> None:
    found = _signer_users(db)
    missing = [title for step, _login, title in STEPS if step not in found]
    if missing:
        raise HTTPException(status_code=400, detail="Не найден согласующий: " + ", ".join(missing))
    for step, _login, _title in STEPS:
        setattr(row, f"{step}_id", found[step].id)


def _notify(db: Session, user_id: uuid.UUID, row: DevconRequest, title: str, body: str) -> None:
    notify(
        db,
        user_id=user_id,
        ntype="devcon",
        title=title,
        body=body,
        entity_type="devcon",
        entity_id=str(row.id),
    )


def list_devcon(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_devcon(db, user):
        return []
    rows = db.scalars(
        select(DevconRequest).options(*_load_options()).order_by(DevconRequest.updated_at.desc())
    ).unique().all()
    return [_dict(user, row) for row in rows]


def list_devcons_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_devcon(db, user):
        return []
    uid = user.get("id")
    rows = db.scalars(
        select(DevconRequest).options(*_load_options()).order_by(DevconRequest.updated_at.desc())
    ).unique().all()
    items = []
    for row in rows:
        step = _current_step(row)
        mine = bool(step and uid and str(_assignee_id(row, step) or "") == uid)
        draft_mine = row.status == "draft" and uid and str(row.creator_id) == uid
        title = row.project_name or row.part_description or row.part_no or row.number
        items.append(
            {
                "id": str(row.id),
                "kind": "devcon",
                "number": row.number,
                "title": title[:180],
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": _step_title(step) if step else STATUS_LABELS.get(row.status, row.status),
                "my_pending": mine or draft_mine,
                "my_pending_step": "Ваш шаг" if mine else ("Черновик" if draft_mine else None),
                "initiator_name": _short(row.creator),
                "creator_id": str(row.creator_id),
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_devcon(db: Session, user: dict[str, Any], doc_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    return _dict(user, row)


def _prefill_from_ncr(row: DevconRequest, ncr: NcrReport) -> None:
    if not row.project_name:
        row.project_name = (ncr.project_name or "")[:256]
    if not row.ncr_number:
        row.ncr_number = (ncr.display_number or "")[:64]
    if not row.part_no:
        row.part_no = (ncr.part_number or "")[:128]
    if not row.part_description:
        row.part_description = ncr.product_name or ncr.description or ""
    if not row.reason:
        row.reason = ncr.description or ""
    if not row.quantity and ncr.similar_qty:
        row.quantity = (ncr.similar_qty or "")[:64]
    if not row.rework_serial and ncr.serial_number:
        row.rework_serial = (ncr.serial_number or "")[:256]


def _sync_ncr_concession(db: Session, row: DevconRequest, *, set_doc: bool) -> None:
    if not row.ncr_id:
        return
    ncr = db.get(NcrReport, row.ncr_id)
    if not ncr:
        return
    ncr.disp_concession = "yes"
    if set_doc:
        ncr.disp_concession_doc = row.number
        if ncr.tech_assignee_id:
            notify(
                db,
                user_id=ncr.tech_assignee_id,
                ntype="ncr",
                title=f"{ncr.display_number}: DEV-CON утверждён",
                body=f"Можно сдать раздел 5 NCR — связанный допуск {row.number} утверждён.",
                entity_type="ncr",
                entity_id=str(ncr.id),
            )
    else:
        ncr.disp_concession_doc = None


def linked_devcon_for_ncr(db: Session, ncr_id: uuid.UUID) -> DevconRequest | None:
    return db.scalar(select(DevconRequest).where(DevconRequest.ncr_id == ncr_id))


def linked_devcon_brief(db: Session, ncr_id: uuid.UUID) -> dict[str, Any] | None:
    row = linked_devcon_for_ncr(db, ncr_id)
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
    existing = linked_devcon_for_ncr(db, ncr_id)
    if existing:
        raise HTTPException(status_code=400, detail=f"К этому NCR уже привязан DEV-CON {existing.number}")
    return ncr


def create_devcon(db: Session, user: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    if not can_create_devcon(db, user):
        raise HTTPException(status_code=403, detail="DEV-CON создаёт инженер-технолог")
    ncr = _bind_ncr(db, data)
    row = DevconRequest(
        number=_alloc_number(db),
        status="draft",
        creator_id=uuid.UUID(user["id"]),
        ncr_id=ncr.id if ncr else None,
        flags={},
    )
    _apply_body(row, data)
    if ncr:
        _prefill_from_ncr(row, ncr)
    _assign_signers(db, row)
    db.add(row)
    if ncr and data.get("sync_ncr_doc"):
        _sync_ncr_concession(db, row, set_doc=False)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Не удалось выдать номер DEV-CON") from None
    return get_devcon(db, user, row.id)


def update_devcon(db: Session, user: dict[str, Any], doc_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    _apply_body(row, data)
    row.updated_at = _now()
    db.commit()
    return get_devcon(db, user, doc_id)


def delete_devcon(db: Session, user: dict[str, Any], doc_id: uuid.UUID) -> dict[str, str]:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="Удалить можно только черновик")
    db.delete(row)
    db.commit()
    return {"ok": "deleted"}


def submit_devcon(db: Session, user: dict[str, Any], doc_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только свой черновик")
    _validate_submit(row)
    _assign_signers(db, row)
    row.status = STEP_STATUS["tech_dir"]
    row.submitted_at = _now()
    row.updated_at = row.submitted_at
    if row.tech_dir_id:
        _notify(
            db,
            row.tech_dir_id,
            row,
            f"{row.number}: согласуйте допуск",
            f"Технолог отправил DEV-CON «{row.project_name}». Ваш шаг: технический директор.",
        )
    db.commit()
    return get_devcon(db, user, doc_id)


def sign_devcon(db: Session, user: dict[str, Any], doc_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    step = _current_step(row)
    if not step or str(_assignee_id(row, step) or "") != user.get("id"):
        raise HTTPException(status_code=403, detail="Сейчас не ваш шаг подписи")
    decision = _clean(data.get("decision"), 16)
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Укажите: согласовать или отклонить")
    now = _now()
    comment = _clean(data.get("comment"))
    setattr(row, f"{step}_decision", decision)
    setattr(row, f"{step}_comment", comment)
    setattr(row, f"{step}_signed_at", now)
    if step == "design":
        row.design_comments = _clean(data.get("design_comments") if "design_comments" in data else comment)
    if decision == "rejected":
        row.status = "rejected"
        row.closed_at = now
        row.updated_at = now
        if row.creator_id:
            _notify(
                db,
                row.creator_id,
                row,
                f"{row.number}: отклонён",
                comment or f"{_step_title(step)} отклонил допуск «{row.project_name}».",
            )
        db.commit()
        return get_devcon(db, user, doc_id)
    row.status = _next_status(step)
    row.updated_at = now
    if row.status == "approved":
        row.closed_at = now
        if row.creator_id:
            _notify(
                db,
                row.creator_id,
                row,
                f"{row.number}: утверждён",
                f"Допуск «{row.project_name}» согласован.",
            )
        _sync_ncr_concession(db, row, set_doc=True)
    else:
        next_step = _current_step(row)
        if next_step:
            assignee = _assignee_id(row, next_step)
            if assignee:
                _notify(
                    db,
                    assignee,
                    row,
                    f"{row.number}: ваш шаг — {_step_title(next_step)}",
                    f"DEV-CON «{row.project_name}» ожидает вашу подпись.",
                )
    db.commit()
    return get_devcon(db, user, doc_id)


def return_devcon_to_draft(
    db: Session, user: dict[str, Any], doc_id: uuid.UUID, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Откат технологу: поля бланка сохраняются, маршрут подписей сбрасывается."""
    row = _get(db, doc_id)
    _require_view(db, user, row)
    if not _can_return_to_draft(user, row):
        raise HTTPException(status_code=403, detail="Нет прав вернуть на доработку")
    comment = _clean((data or {}).get("comment"))
    _clear_route_signatures(row)
    row.status = "draft"
    row.updated_at = _now()
    who = user.get("display_name") or user.get("login") or "Согласующий"
    body = comment or f"{who} вернул документ на доработку технологу. Данные бланка сохранены — исправьте и отправьте снова."
    if row.creator_id:
        _notify(
            db,
            row.creator_id,
            row,
            f"{row.number}: возврат технологу",
            body,
        )
    db.commit()
    return get_devcon(db, user, doc_id)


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


def _append(cell, text: str) -> None:
    if not (text or "").strip():
        return
    paragraph = cell.add_paragraph()
    paragraph.add_run(text.strip())


def _mark(cell, chosen: bool) -> None:
    body = cell.text.replace("☑", "").replace("☐", "").strip()
    _fill(cell, ("☑ " if chosen else "☐ ") + body)


def _mark_yn(cell_yes, cell_no, value: str) -> None:
    if value not in {"yes", "no"}:
        return
    _mark(cell_yes, value == "yes")
    _mark(cell_no, value == "no")


def _sign_cell(cell, user: User | None, when: datetime | None) -> None:
    if not when or not user:
        return
    set_docx_cell_signature(cell, _short(user))


def render_docx(row: DevconRequest) -> bytes:
    if not TEMPLATE_PATH.is_file():
        raise HTTPException(status_code=500, detail="Шаблон DEV-CON не найден")
    doc = Document(str(TEMPLATE_PATH))
    header = doc.sections[0].header.tables[0]
    _fill(header.rows[1].cells[2], row.project_name or "")
    _fill(header.rows[1].cells[3], row.form_rev or "A")
    _fill(header.rows[1].cells[4], row.number or "")

    table = doc.tables[0]
    reg = table.rows[2]
    _fill(reg.cells[0], fmt_date_ru(row.submitted_at or row.created_at))
    _fill(reg.cells[1], _full_name(row.creator))
    _sign_cell(reg.cells[7], row.creator, row.submitted_at)

    priority = table.rows[3]
    if row.priority in {"urgent", "routine"}:
        _mark(priority.cells[2], row.priority == "urgent")
        _mark(priority.cells[4], row.priority == "routine")
    _fill(priority.cells[12], row.ncr_number or "")
    # В шаблоне ячейка номера чертежа растянута на две строки: это один и тот же w:tc.
    drawings = [text for text in (row.drawing_no, row.drawing_no_2) if text]
    if drawings:
        _fill(table.rows[4].cells[2], drawings[0])
        for extra in drawings[1:]:
            _append(table.rows[4].cells[2], extra)
    if row.contract_no:
        _fill(table.rows[4].cells[12], row.contract_no)
    _fill(table.rows[5].cells[12], row.revision or "")
    _fill(table.rows[6].cells[2], row.part_description or "")
    if row.supplier:
        _fill(table.rows[7].cells[2], row.supplier)
    _fill(table.rows[7].cells[12], row.order_no or "")
    _fill(table.rows[10].cells[0], row.quantity or "")
    _fill(table.rows[10].cells[2], row.part_no or "")
    _fill(table.rows[10].cells[9], row.batch_no or "")
    _fill(table.rows[12].cells[0], row.reason or "")

    for key, ri in YN_LEFT.items():
        _mark_yn(table.rows[ri].cells[2], table.rows[ri].cells[3], _flag(row, key))
    for key, (ri, yes_i, no_i) in YN_RIGHT.items():
        _mark_yn(table.rows[ri].cells[yes_i], table.rows[ri].cells[no_i], _flag(row, key))
    interchange = _flag(row, "affect_interchange")
    if interchange in {"yes", "no"}:
        _mark_yn(table.rows[18].cells[11], table.rows[18].cells[13], interchange)

    _append(table.rows[19].cells[0], row.reference_docs or "")
    _fill(table.rows[24].cells[0], row.design_comments or "")
    if row.classification == "class1":
        _fill(table.rows[26].cells[14], "☑")
    elif row.classification == "class2":
        _fill(table.rows[27].cells[14], "☑")
    _fill(table.rows[31].cells[12], row.rework_planned_date or "")
    _fill(table.rows[32].cells[12], row.rework_serial or "")
    _fill(table.rows[34].cells[12], row.procedure_doc_no or "")
    _fill(table.rows[35].cells[12], row.retrofit_ref or "")
    _append(table.rows[37].cells[0], row.reference_docs_2 or "")
    _fill(table.rows[39].cells[0], row.preventive_action or "")

    for step, _login, _title in STEPS:
        ri = APPROVAL_ROW[step]
        line = table.rows[ri]
        person = _user_of(row, step)
        if person:
            _fill(line.cells[2], _short(person))
        signed = getattr(row, f"{step}_signed_at")
        decision = getattr(row, f"{step}_decision") or ""
        if signed:
            _fill(line.cells[5], fmt_date_ru(signed))
            decision_cell = 8 if step == "qc" else 7
            sign_cell = 12 if step == "qc" else 9
            if decision == "approved":
                _fill(line.cells[decision_cell], "Согласовано")
            elif decision == "rejected":
                _fill(line.cells[decision_cell], "Отклонено")
            _sign_cell(line.cells[sign_cell], person, signed)

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_docx(db: Session, user: dict[str, Any], doc_id: uuid.UUID) -> bytes:
    row = _get(db, doc_id)
    _require_view(db, user, row)
    return render_docx(row)
