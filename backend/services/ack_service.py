"""Лист ознакомления с приказом: офис-менеджер загружает приказ, сотрудники подписывают."""

from __future__ import annotations

import copy
import io
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import AckFile, AckSheet, AckSigner, ChatChannel, ChatMessage, Notification, User
from backend.services.notification_service import notify
from backend.signature_font import set_docx_cell_signature
from backend.timeutil import fmt_date_ru
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

ACK_DIR = ROOT_DIR / "data" / "ack"
ACK_MAX_BYTES = 25 * 1024 * 1024
ACK_ZIP_MAX_BYTES = 200 * 1024 * 1024
TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "ЛИСТ ОЗНАКОМЛЕНИЯ.docx"
# Генеральный директор, технический директор и финансовый директор
# подписывают лист на бумаге и не блокируют цепочку в системе.
PAPER_SIGN_LOGINS = frozenset({"khamzin.d", "aliyev.a", "bilyalova.a"})
_PAPER_UNBLOCKED: set[str] = set()
# Форматы проверяет общая загрузка: Word, Excel, PDF, изображения и остальные разрешённые документы.

STATUS_LABELS = {
    "draft": "Черновик",
    "circulating": "На ознакомлении",
    "closed": "Закрыто",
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
        "login": user.login,
    }


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def can_access_ack(_db: Session, user: dict[str, Any]) -> bool:
    return bool(user.get("id"))


def can_create_ack(_db: Session, user: dict[str, Any]) -> bool:
    return bool(user.get("id"))


def _is_privileged(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"}


def _can_view(db: Session, user: dict[str, Any], row: AckSheet) -> bool:
    if _is_privileged(user):
        return True
    uid = uuid.UUID(user["id"])
    if row.creator_id == uid:
        return True
    return any(s.user_id == uid for s in row.signers)


def _can_edit_draft(db: Session, user: dict[str, Any], row: AckSheet) -> bool:
    if row.status != "draft":
        return False
    if _is_privileged(user):
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _can_arrange(db: Session, user: dict[str, Any], row: AckSheet) -> bool:
    """Ступени и порядок строк: инициатор, пока лист не закрыт."""
    if row.status not in {"draft", "circulating"}:
        return False
    if _is_privileged(user):
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _signers_in_sheet_order(row: AckSheet) -> list[AckSigner]:
    """Порядок строк на странице и в Word — как расставил инициатор, не по ступени."""
    return sorted(row.signers, key=lambda signer: (signer.sort_order, str(getattr(signer, "id", ""))))


def _signer_step(signer: AckSigner) -> int:
    try:
        number = int(getattr(signer, "step", 1) or 1)
    except (TypeError, ValueError):
        number = 1
    return number if number >= 1 else 1


def _signer_login(signer: AckSigner) -> str:
    user = getattr(signer, "user", None)
    return (getattr(user, "login", None) or "").strip().lower()


def _is_paper_signer(signer: AckSigner) -> bool:
    return _signer_login(signer) in PAPER_SIGN_LOGINS


def _system_signers(row: AckSheet) -> list[AckSigner]:
    return [signer for signer in row.signers if not _is_paper_signer(signer)]


def _system_signers_done(row: AckSheet) -> bool:
    if not row.signers:
        return False
    system = _system_signers(row)
    if not system:
        return True
    return all(signer.status == "approved" for signer in system)


def _active_step(row: AckSheet) -> int | None:
    """Текущая ступень среди тех, кто подписывает в системе."""
    open_steps = [
        _signer_step(signer)
        for signer in _system_signers(row)
        if signer.status != "approved"
    ]
    if not open_steps:
        return None
    return min(open_steps)


def _is_current_signer(row: AckSheet, signer: AckSigner) -> bool:
    if _is_paper_signer(signer):
        return False
    step = _active_step(row)
    return step is not None and signer.status == "pending" and _signer_step(signer) == step


def _pending_for_user(row: AckSheet, uid: uuid.UUID) -> AckSigner | None:
    if row.status != "circulating":
        return None
    return next((s for s in row.signers if s.user_id == uid and _is_current_signer(row, s)), None)


def _sorted_files(row: AckSheet) -> list[AckFile]:
    return sorted(getattr(row, "files", None) or [], key=lambda f: (f.sort_order, str(f.id)))


def _sheet_file_entries(row: AckSheet) -> list[tuple[Path, str, str | None]]:
    """(путь, имя, id или None для старого единственного файла)."""
    files = _sorted_files(row)
    if files:
        return [
            (ROOT_DIR / f.path, f.original_name or Path(f.path).name, str(f.id))
            for f in files
        ]
    if (row.order_file_path or "").strip():
        return [(ROOT_DIR / row.order_file_path, row.order_file_name or Path(row.order_file_path).name, None)]
    return []


def _sync_primary_file(row: AckSheet) -> None:
    files = _sorted_files(row)
    if files:
        row.order_file_path = files[0].path
        row.order_file_name = (files[0].original_name or "")[:256]
    else:
        row.order_file_path = None
        row.order_file_name = None


def _parse_step(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Укажите номер ступени") from exc
    if number < 1 or number > 99:
        raise HTTPException(status_code=400, detail="Ступень от 1 до 99")
    return number


def _parse_date(value: Any) -> date | None:
    raw = _clean(value)
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail="Некорректная дата приказа")


def _is_legacy_order_number(raw: str) -> bool:
    """Старые листы хранили только номер вроде 260922-1, а не весь заголовок."""
    return bool(re.fullmatch(r"\d[\d\-/.]*", raw or "")) and len(raw) <= 32


def sheet_heading(row: AckSheet) -> str:
    """Строка под «ЛИСТ ОЗНАКОМЛЕНИЯ»: как вписал инициатор, тем же стилем."""
    raw = (row.order_number or "").strip()
    if _is_legacy_order_number(raw) and row.order_date:
        return f"к приказу № {raw} от {fmt_date_ru(row.order_date)} г."
    return raw


def _next_number(db: Session) -> str:
    last = db.scalar(select(AckSheet.number).order_by(AckSheet.number.desc()).limit(1))
    n = 1
    if last:
        m = re.search(r"(\d+)$", last)
        if m:
            n = int(m.group(1)) + 1
    return f"LO-{n:05d}"


def _load_options():
    return (
        joinedload(AckSheet.creator),
        selectinload(AckSheet.signers).joinedload(AckSigner.user),
        selectinload(AckSheet.files),
    )


def _load(db: Session, ack_id: uuid.UUID) -> AckSheet:
    row = db.scalar(select(AckSheet).where(AckSheet.id == ack_id).options(*_load_options()))
    if not row:
        raise HTTPException(status_code=404, detail="Лист ознакомления не найден")
    return row


def _signer_dict(user: dict[str, Any], row: AckSheet, s: AckSigner) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    current = row.status == "circulating" and _is_current_signer(row, s)
    return {
        "id": str(s.id),
        "user": _user_brief(s.user),
        "job_title": s.job_title or "",
        "short_name": s.short_name or _short(s.user),
        "sort_order": s.sort_order,
        "step": _signer_step(s),
        "status": s.status,
        "status_label": (
            "ознакомлен" if s.status == "approved"
            else "на бумаге" if _is_paper_signer(s) else "ожидает"
        ),
        "paper_sign": _is_paper_signer(s),
        "comment": s.comment or "",
        "decided_at": _fmt_dt(s.decided_at),
        "can_approve": current and (s.user_id == uid or _is_privileged(user)),
    }


def _files_payload(row: AckSheet) -> list[dict[str, Any]]:
    items = []
    for index, (path, name, file_id) in enumerate(_sheet_file_entries(row)):
        url = f"/api/ack/{row.id}/order/{file_id}" if file_id else f"/api/ack/{row.id}/order"
        items.append({"id": file_id, "name": name, "url": url, "sort_order": index})
    return items


def _ack_dict(db: Session, user: dict[str, Any], row: AckSheet) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    mine = _pending_for_user(row, uid)
    signed = sum(1 for s in row.signers if s.status == "approved")
    total = len(row.signers)
    return {
        "id": str(row.id),
        "number": row.number,
        "order_number": row.order_number or "",
        "heading": sheet_heading(row),
        "order_date": row.order_date.isoformat() if row.order_date else None,
        "order_date_label": fmt_date_ru(row.order_date) if row.order_date else "",
        "body_text": row.body_text or "",
        "files": _files_payload(row),
        "has_order_file": bool(_sheet_file_entries(row)),
        "order_file_name": (_sheet_file_entries(row)[0][1] if _sheet_file_entries(row) else ""),
        "order_file_url": (_files_payload(row)[0]["url"] if _files_payload(row) else None),
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "current_step": _active_step(row) if row.status == "circulating" else None,
        "signers": [
            _signer_dict(user, row, s)
            for s in _signers_in_sheet_order(row)
        ],
        "signed_count": signed,
        "signers_count": total,
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_edit": _can_edit_draft(db, user, row),
        "can_arrange": _can_arrange(db, user, row),
        "can_submit": _can_edit_draft(db, user, row),
        "can_unlock_edit": _can_unlock_edit(user, row),
        "edit_reason": getattr(row, "edit_reason", None) or "",
        "edited_at": _fmt_dt(getattr(row, "edited_at", None)),
        "can_approve": bool(mine) or (
            _is_privileged(user)
            and row.status == "circulating"
            and any(s.status == "pending" and not _is_paper_signer(s) for s in row.signers)
        ),
        "my_pending": bool(mine) or (row.status == "draft" and row.creator_id == uid),
        "my_pending_step": (
            "Ознакомиться"
            if mine
            else ("Черновик" if row.status == "draft" and row.creator_id == uid else None)
        ),
        "can_export": True,
        "can_export_pack": row.status == "closed" and bool(_sheet_file_entries(row)),
        "can_delete": _can_withdraw(user, row),
        **_ack_datasheet_flags(db, user, row),
    }


def _ack_datasheet_flags(db: Session, user: dict[str, Any], row: AckSheet) -> dict[str, Any]:
    try:
        from backend.services import otk_datasheet_service as otk_ds

        return otk_ds.ack_datasheet_flags(db, user, row)
    except Exception:
        return {"can_send_to_datasheets": False, "datasheet_sent_file_ids": []}


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name, User.login)
    ).unique().all()
    people = []
    for u in rows:
        names = user_name_fields(u)
        people.append(
            {
                "id": str(u.id),
                "display_name": u.display_name,
                "short_name": names["short_name"],
                "job_title": u.job_title or (u.position.title if u.position else "") or "",
                "department_name": u.department.name if u.department else "",
                "login": u.login,
            }
        )
    return {
        "can_access_nav": can_access_ack(db, user),
        "can_create": can_create_ack(db, user),
        "status_labels": STATUS_LABELS,
        "people": people,
    }


def list_acks(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_ack(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа")
    _settle_paper_sheets(db)
    rows = (
        db.scalars(
            select(AckSheet)
            .options(*_load_options())
            .order_by(AckSheet.updated_at.desc())
        )
        .unique()
        .all()
    )
    return [_ack_dict(db, user, row) for row in rows if _can_view(db, user, row)]


def list_acks_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    uid = uuid.UUID(user["id"])
    _settle_paper_sheets(db)
    rows = (
        db.scalars(
            select(AckSheet)
            .options(*_load_options())
            .order_by(AckSheet.updated_at.desc())
            .limit(400)
        )
        .unique()
        .all()
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        mine = _pending_for_user(row, uid)
        pending = bool(mine) or (row.status == "draft" and row.creator_id == uid)
        items.append(
            {
                "kind": "ack",
                "id": str(row.id),
                "number": row.number,
                "title": sheet_heading(row) or f"Лист {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "Ознакомление",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "my_pending": pending,
                "my_pending_step": "Ознакомиться" if mine else ("Черновик" if pending else None),
                "initiator_name": _short(row.creator),
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_ack(db: Session, user: dict[str, Any], ack_id: uuid.UUID) -> dict[str, Any]:
    _settle_paper_sheets(db)
    row = _load(db, ack_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _ack_dict(db, user, row)


def create_ack(db: Session, user: dict[str, Any], body: dict[str, Any] | None = None) -> dict[str, Any]:
    if not can_create_ack(db, user):
        raise HTTPException(status_code=403, detail="Нет прав создать лист ознакомления")
    body = body or {}
    uid = uuid.UUID(user["id"])
    row = AckSheet(
        number=_next_number(db),
        order_number=_clean(body.get("order_number") or body.get("heading"), 512),
        order_date=_parse_date(body.get("order_date")),
        body_text=_clean(body.get("body_text"), 8000),
        status="draft",
        creator_id=uid,
    )
    db.add(row)
    db.flush()
    for item in body.get("signers") or []:
        _add_signer_row(db, row, item)
    db.commit()
    return get_ack(db, user, row.id)


def update_ack(db: Session, user: dict[str, Any], ack_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    row = _load(db, ack_id)
    body = body or {}
    if not _can_edit_draft(db, user, row):
        if not (_can_arrange(db, user, row) and "signer_jobs" in body):
            raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
        before = _eligible_signer_ids(row)
        _apply_signer_steps(row, body.get("signer_jobs"))
        _notify_newly_eligible(
            db,
            row,
            before,
            user.get("display_name") or user.get("login") or "",
        )
        row.updated_at = _now()
        db.commit()
        return get_ack(db, user, ack_id)
    if "order_number" in body or "heading" in body:
        row.order_number = _clean(body.get("heading", body.get("order_number")), 512)
        # Полный заголовок больше не собирается из даты.
        if not _is_legacy_order_number(row.order_number or ""):
            row.order_date = None
    if "order_date" in body:
        row.order_date = _parse_date(body.get("order_date"))
    if "body_text" in body:
        row.body_text = _clean(body.get("body_text"), 8000)
    if "signer_jobs" in body:
        _apply_signer_jobs(row, body.get("signer_jobs"))
    if "signers" in body:
        for s in list(row.signers):
            db.delete(s)
        db.flush()
        for item in body.get("signers") or []:
            _add_signer_row(db, row, item)
    row.updated_at = _now()
    db.commit()
    return get_ack(db, user, ack_id)


def _apply_signer_jobs(row: AckSheet, items: list[Any] | None) -> None:
    """Должность в листе пишет инициатор — не из профиля."""
    by_id = {s.id: s for s in row.signers}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            sid = uuid.UUID(str(item.get("id") or item.get("signer_id") or ""))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный сотрудник") from exc
        signer = by_id.get(sid)
        if not signer:
            continue
        if "job_title" in item:
            signer.job_title = _clean(item.get("job_title"), 256)
        if "step" in item:
            signer.step = _parse_step(item.get("step"))


def _apply_signer_steps(row: AckSheet, items: list[Any] | None) -> None:
    by_id = {s.id: s for s in row.signers}
    for item in items or []:
        if not isinstance(item, dict) or "step" not in item:
            continue
        try:
            sid = uuid.UUID(str(item.get("id") or item.get("signer_id") or ""))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный сотрудник") from exc
        signer = by_id.get(sid)
        if signer:
            signer.step = _parse_step(item.get("step"))


def _eligible_signer_ids(row: AckSheet) -> set[uuid.UUID]:
    step = _active_step(row)
    if row.status != "circulating" or step is None:
        return set()
    return {
        signer.user_id
        for signer in row.signers
        if signer.status == "pending"
        and not _is_paper_signer(signer)
        and _signer_step(signer) == step
    }


def _notify_newly_eligible(
    db: Session, row: AckSheet, before: set[uuid.UUID], who: str
) -> None:
    step = _active_step(row)
    fresh = _eligible_signer_ids(row) - before
    if step is None or not fresh:
        return
    heading = sheet_heading(row) or row.number
    has_file = bool(_sheet_file_entries(row))
    for signer in row.signers:
        if signer.user_id not in fresh or _is_paper_signer(signer):
            continue
        if has_file:
            note = f"{who} направил документ «{heading}». Ваша ступень {step}. Скачайте файлы и нажмите «Ознакомлен»."
        else:
            note = f"{who} направил лист ознакомления «{heading}». Ваша ступень {step}. Нажмите «Ознакомлен»."
        notify(
            db,
            user_id=signer.user_id,
            ntype="ack",
            title=f"{row.number}: ознакомление, ступень {step}",
            body=note,
            entity_type="ack",
            entity_id=str(row.id),
        )


def _add_signer_row(db: Session, row: AckSheet, item: dict[str, Any]) -> AckSigner:
    try:
        uid = uuid.UUID(str(item.get("user_id")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный сотрудник") from exc
    if any(s.user_id == uid for s in row.signers):
        raise HTTPException(status_code=400, detail="Этот сотрудник уже в списке")
    person = db.get(User, uid)
    if not person or not person.is_active:
        raise HTTPException(status_code=400, detail="Сотрудник не найден")
    # Должность заполняет инициатор. Профиль — только подсказка по умолчанию.
    if "job_title" in item:
        job = _clean(item.get("job_title"), 256)
    else:
        job = _clean(person.job_title or (person.position.title if person.position else ""), 256)
    step = _parse_step(item.get("step")) if item.get("step") not in (None, "") else 1
    signer = AckSigner(
        sheet_id=row.id,
        user_id=uid,
        job_title=job,
        short_name=_short(person),
        sort_order=max((s.sort_order for s in row.signers), default=-1) + 1,
        step=step,
        status="pending",
    )
    db.add(signer)
    db.flush()
    row.signers.append(signer)
    return signer


def add_signer(db: Session, user: dict[str, Any], ack_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    _add_signer_row(db, row, body or {})
    row.updated_at = _now()
    db.commit()
    return get_ack(db, user, ack_id)


def update_signer(
    db: Session,
    user: dict[str, Any],
    ack_id: uuid.UUID,
    signer_id: uuid.UUID,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    signer = next((s for s in row.signers if s.id == signer_id), None)
    if not signer:
        raise HTTPException(status_code=404, detail="Сотрудник не найден в списке")
    body = body or {}
    if "job_title" in body:
        signer.job_title = _clean(body.get("job_title"), 256)
    row.updated_at = _now()
    db.commit()
    return get_ack(db, user, ack_id)


def delete_signer(db: Session, user: dict[str, Any], ack_id: uuid.UUID, signer_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Редактировать можно только черновик")
    signer = next((s for s in row.signers if s.id == signer_id), None)
    if not signer:
        raise HTTPException(status_code=404, detail="Сотрудник не найден в списке")
    db.delete(signer)
    row.updated_at = _now()
    db.commit()
    return get_ack(db, user, ack_id)


def reorder_signers(
    db: Session, user: dict[str, Any], ack_id: uuid.UUID, signer_ids: list[Any] | None
) -> dict[str, Any]:
    """Порядок строк в листе и в Word: сверху вниз, как прислал клиент."""
    row = _load(db, ack_id)
    if not _can_arrange(db, user, row):
        raise HTTPException(status_code=403, detail="Менять порядок строк может инициатор, пока лист не закрыт")
    by_id = {s.id: s for s in row.signers}
    parsed: list[uuid.UUID] = []
    for raw in signer_ids or []:
        try:
            parsed.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный сотрудник в порядке") from exc
    if len(parsed) != len(by_id) or set(parsed) != set(by_id):
        raise HTTPException(status_code=400, detail="Передайте полный список сотрудников")
    for index, sid in enumerate(parsed):
        by_id[sid].sort_order = index
    row.updated_at = _now()
    db.commit()
    return get_ack(db, user, ack_id)


def upload_order(db: Session, user: dict[str, Any], ack_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Файлы можно добавлять только в черновике")
    dest = ACK_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    is_zip = Path(file.filename or "").suffix.lower() == ".zip"
    path, original_name, _mime, _size = save_validated_upload(
        file, dest, max_bytes=ACK_ZIP_MAX_BYTES if is_zip else ACK_MAX_BYTES
    )
    stored = AckFile(
        sheet_id=row.id,
        sort_order=max((f.sort_order for f in _sorted_files(row)), default=-1) + 1,
        path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
        original_name=(original_name or path.name)[:256],
    )
    db.add(stored)
    db.flush()
    if stored not in row.files:
        row.files.append(stored)
    _sync_primary_file(row)
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(stored.id, path, stored.original_name, row.number)
    return get_ack(db, user, ack_id)


def delete_order_file(db: Session, user: dict[str, Any], ack_id: uuid.UUID, file_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Файл можно убрать только в черновике")
    stored = next((f for f in _sorted_files(row) if f.id == file_id), None)
    if not stored:
        raise HTTPException(status_code=404, detail="Файл не найден")
    removed_id = stored.id
    remove_file(ROOT_DIR / stored.path)
    row.files.remove(stored)
    db.delete(stored)
    db.flush()
    _sync_primary_file(row)
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(removed_id)
    return get_ack(db, user, ack_id)


def delete_order(db: Session, user: dict[str, Any], ack_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Файлы можно убрать только в черновике")
    removed_ids = [stored.id for stored in _sorted_files(row)]
    for stored in list(_sorted_files(row)):
        remove_file(ROOT_DIR / stored.path)
        db.delete(stored)
    if row.order_file_path:
        remove_file(ROOT_DIR / row.order_file_path)
    row.files.clear()
    row.order_file_path = None
    row.order_file_name = None
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_delete

    for removed_id in removed_ids:
        schedule_delete(removed_id)
    return get_ack(db, user, ack_id)


def get_order_path(db: Session, user: dict[str, Any], ack_id: uuid.UUID, file_id: uuid.UUID | None = None) -> tuple[Path, str]:
    row = _load(db, ack_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    entries = _sheet_file_entries(row)
    if not entries:
        raise HTTPException(status_code=404, detail="Файл не загружен")
    if file_id is None:
        path, name, _fid = entries[0]
    else:
        match = next(((p, n) for p, n, fid in entries if fid == str(file_id)), None)
        if not match:
            raise HTTPException(status_code=404, detail="Файл не найден")
        path, name = match
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, name


def _ensure_signers(db: Session, row: AckSheet, items: list[dict[str, Any]] | None) -> None:
    """Добавляет отмеченных сотрудников. Уже стоящие в списке пропускаются."""
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            uid = uuid.UUID(str(item.get("user_id") or ""))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный сотрудник") from exc
        if any(s.user_id == uid for s in row.signers):
            continue
        _add_signer_row(db, row, item)


def submit_ack(
    db: Session,
    user: dict[str, Any],
    ack_id: uuid.UUID,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только черновик")
    if not sheet_heading(row):
        raise HTTPException(status_code=400, detail="Укажите заголовок")
    # Галочки на форме приходят вместе с отправкой: отдельная кнопка «Добавить» не обязательна.
    _ensure_signers(db, row, (body or {}).get("signers"))
    db.flush()
    if not row.signers:
        raise HTTPException(
            status_code=400,
            detail="Отметьте хотя бы одного сотрудника галочкой в списке",
        )
    if any(not (s.job_title or "").strip() for s in row.signers):
        raise HTTPException(status_code=400, detail="Укажите должность для каждого сотрудника")

    row.status = "circulating"
    row.submitted_at = _now()
    row.updated_at = _now()
    for s in row.signers:
        s.status = "pending"
        s.decided_at = None
    who = user.get("display_name") or user.get("login") or ""
    _notify_step(db, row, _active_step(row), who)
    _notify_paper_signers(db, row, who)
    _close_when_system_done(db, row, who)
    db.commit()
    return get_ack(db, user, ack_id)


def _notify_paper_signers(db: Session, row: AckSheet, who: str) -> None:
    heading = sheet_heading(row) or row.number
    for signer in row.signers:
        if not _is_paper_signer(signer):
            continue
        notify(
            db,
            user_id=signer.user_id,
            ntype="ack",
            title=f"{row.number}: лист на подпись",
            body=(
                f"{who} направил «{heading}». Подпись ставится на бумажном листе, "
                "в системе нажимать «Ознакомлен» не нужно."
            ),
            entity_type="ack",
            entity_id=str(row.id),
        )


def _close_when_system_done(db: Session, row: AckSheet, who: str) -> bool:
    if row.status != "circulating" or not _system_signers_done(row):
        return False
    row.status = "closed"
    row.closed_at = _now()
    heading = sheet_heading(row) or row.number
    if row.creator_id:
        notify(
            db,
            user_id=row.creator_id,
            ntype="ack",
            title=f"{row.number}: все ознакомились",
            body=(
                f"«{heading}»: все, кто подписывает в системе, ознакомились. "
                "Руководство подписывает лист на бумаге."
                if any(_is_paper_signer(s) for s in row.signers)
                else f"«{heading}»: все сотрудники из списка ознакомились."
            ),
            entity_type="ack",
            entity_id=str(row.id),
        )
    try:
        from backend.services import otk_datasheet_service as otk_ds

        otk_ds.notify_otk_head_after_ack_closed(db, row)
    except Exception:
        pass
    return True


def _settle_paper_sheets(db: Session) -> None:
    rows = db.scalars(
        select(AckSheet).options(*_load_options()).where(AckSheet.status == "circulating")
    ).unique().all()
    changed = False
    for row in rows:
        if _close_when_system_done(db, row, "Система"):
            changed = True
            continue
        step = _active_step(row)
        paper_steps = [
            _signer_step(signer)
            for signer in row.signers
            if _is_paper_signer(signer) and signer.status != "approved"
        ]
        if step is None or not paper_steps or min(paper_steps) >= step:
            continue
        key = f"{row.id}:{step}"
        if key in _PAPER_UNBLOCKED:
            continue
        _PAPER_UNBLOCKED.add(key)
        _notify_step(db, row, step, "Система")
        changed = True
    if changed:
        db.commit()


def _notify_step(db: Session, row: AckSheet, step: int | None, who: str) -> None:
    if step is None:
        return
    heading = sheet_heading(row) or row.number
    has_file = bool(_sheet_file_entries(row))
    for signer in row.signers:
        if signer.status != "pending" or _signer_step(signer) != step or _is_paper_signer(signer):
            continue
        if has_file:
            note = f"{who} направил документ «{heading}». Ваша ступень {step}. Скачайте файлы и нажмите «Ознакомлен»."
        else:
            note = f"{who} направил лист ознакомления «{heading}». Ваша ступень {step}. Нажмите «Ознакомлен»."
        notify(
            db,
            user_id=signer.user_id,
            ntype="ack",
            title=f"{row.number}: ознакомление, ступень {step}",
            body=note,
            entity_type="ack",
            entity_id=str(row.id),
        )


def approve_ack(
    db: Session,
    user: dict[str, Any],
    ack_id: uuid.UUID,
    *,
    signer_id: Any = None,
    comment: str = "",
) -> dict[str, Any]:
    row = _load(db, ack_id)
    if row.status != "circulating":
        raise HTTPException(status_code=400, detail="Лист не на ознакомлении")
    uid = uuid.UUID(user["id"])
    mine = _pending_for_user(row, uid)
    if not mine and _is_privileged(user) and signer_id:
        try:
            sid = uuid.UUID(str(signer_id))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный подписант") from exc
        mine = next((s for s in row.signers if s.id == sid and _is_current_signer(row, s)), None)
    if not mine and _is_privileged(user):
        mine = next((s for s in row.signers if _is_current_signer(row, s)), None)
    if not mine:
        raise HTTPException(status_code=403, detail="Сейчас не ваша ступень ознакомления")

    finished_step = _signer_step(mine)
    mine.status = "approved"
    mine.comment = _clean(comment, 2000) or None
    mine.decided_at = _now()
    mine.short_name = mine.short_name or _short(mine.user)
    row.updated_at = _now()

    next_step = _active_step(row)
    if next_step is not None and next_step != finished_step:
        _notify_step(db, row, next_step, mine.short_name or "Сотрудник")

    if not _close_when_system_done(db, row, mine.short_name or "Сотрудник"):
        notify(
            db,
            user_id=row.creator_id,
            ntype="ack",
            title=f"{row.number}: подпись {mine.short_name}",
            body=f"{mine.short_name} ознакомился: {sheet_heading(row) or row.number}.",
            entity_type="ack",
            entity_id=str(row.id),
        )
    db.commit()
    return get_ack(db, user, ack_id)


def _can_withdraw(user: dict[str, Any], row: AckSheet) -> bool:
    if user.get("role") == "admin":
        return True
    try:
        return uuid.UUID(str(user.get("id"))) == row.creator_id
    except (TypeError, ValueError):
        return False


def _can_unlock_edit(user: dict[str, Any], row: AckSheet) -> bool:
    """Инициатор или админ может вернуть лист в черновик для правок файлов и текста."""
    if row.status not in {"circulating", "closed"}:
        return False
    if user.get("role") == "admin":
        return True
    try:
        return uuid.UUID(str(user.get("id"))) == row.creator_id
    except (TypeError, ValueError):
        return False


def unlock_edit_ack(
    db: Session,
    user: dict[str, Any],
    ack_id: uuid.UUID,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = _load(db, ack_id)
    if not _can_unlock_edit(user, row):
        raise HTTPException(status_code=403, detail="Редактировать может инициатор или администратор")
    reason = _clean((body or {}).get("reason") or (body or {}).get("edit_reason"), 2000)
    if not reason:
        raise HTTPException(status_code=400, detail="Укажите причину редактирования")
    heading = sheet_heading(row) or row.number
    who = user.get("display_name") or user.get("login") or "Инициатор"
    for signer in row.signers:
        if _is_paper_signer(signer):
            continue
        signer.status = "pending"
        signer.comment = None
        signer.decided_at = None
    row.status = "draft"
    row.submitted_at = None
    row.closed_at = None
    row.edit_reason = reason
    row.edited_at = _now()
    row.updated_at = row.edited_at
    notify(
        db,
        user_id=row.creator_id,
        ntype="ack",
        title=f"{row.number}: открыто редактирование",
        body=f"Причина: {reason}",
        entity_type="ack",
        entity_id=str(row.id),
    )
    seen: set[uuid.UUID] = {row.creator_id}
    for signer in row.signers:
        if signer.user_id in seen or _is_paper_signer(signer):
            continue
        seen.add(signer.user_id)
        notify(
            db,
            user_id=signer.user_id,
            ntype="ack",
            title=f"{row.number}: документ изменится",
            body=f"{who} вернул лист «{heading}» на правку. Причина: {reason}. После правок лист отправят снова.",
            entity_type="ack",
            entity_id=str(row.id),
        )
    db.commit()
    return get_ack(db, user, ack_id)


def delete_ack(db: Session, user: dict[str, Any], ack_id: uuid.UUID) -> None:
    row = _load(db, ack_id)
    if not _can_withdraw(user, row):
        raise HTTPException(status_code=403, detail="Отозвать лист может инициатор или администратор")
    heading = sheet_heading(row) or row.number
    number = row.number
    status = row.status
    signer_ids = [signer.user_id for signer in row.signers]
    try:
        actor_id = uuid.UUID(str(user.get("id")))
    except (TypeError, ValueError):
        actor_id = None

    seen: set[str] = set()
    for stored in list(getattr(row, "files", None) or []):
        seen.add(stored.path)
        remove_file(ROOT_DIR / stored.path)
    if row.order_file_path and row.order_file_path not in seen:
        remove_file(ROOT_DIR / row.order_file_path)

    channel = db.scalar(
        select(ChatChannel)
        .where(ChatChannel.entity_type == "ack", ChatChannel.entity_id == row.id)
        .options(selectinload(ChatChannel.messages).selectinload(ChatMessage.attachments))
    )
    if channel:
        for message in channel.messages:
            for attachment in message.attachments:
                remove_file(ROOT_DIR / attachment.path)
        db.delete(channel)

    db.query(Notification).filter(
        Notification.entity_type == "ack",
        Notification.entity_id == str(row.id),
    ).delete(synchronize_session=False)

    if status != "draft":
        who = user.get("display_name") or user.get("login") or "Инициатор"
        for uid in signer_ids:
            if not uid or uid == actor_id:
                continue
            notify(
                db,
                user_id=uid,
                ntype="ack",
                title=f"{number}: лист отозван",
                body=f"{who} отозвал лист «{heading}». Ознакомление больше не требуется.",
            )

    db.delete(row)
    db.commit()
    folder = ACK_DIR / str(ack_id)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _set_run_tnr(run, *, size: float = 10.0, bold: bool | None = None) -> None:
    run.font.name = "Times New Roman"
    run.font.size = Pt(size)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = run._element.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), "Times New Roman")
    rfonts.set(qn("w:hAnsi"), "Times New Roman")
    rfonts.set(qn("w:cs"), "Times New Roman")
    rfonts.set(qn("w:eastAsia"), "Times New Roman")
    if bold is not None:
        run.bold = bold


def _set_para_text(para, text: str, *, bold: bool = False, align=None) -> None:
    for r in para.runs:
        r.text = ""
    if not para.runs:
        run = para.add_run(text)
    else:
        para.runs[0].text = text
        run = para.runs[0]
    _set_run_tnr(run, bold=bold)
    if align is not None:
        para.alignment = align


def _set_cell_text(cell, text: str, *, bold: bool = False, align=None) -> None:
    paragraphs = cell.paragraphs
    if not paragraphs:
        cell.text = text
        paragraphs = cell.paragraphs
    _set_para_text(paragraphs[0], text or "", bold=bold, align=align)
    for extra in paragraphs[1:]:
        extra.text = ""


def _ensure_data_rows(table, count: int) -> None:
    data_start = 1
    while len(table.rows) > data_start + max(count, 1):
        table._tbl.remove(table.rows[-1]._tr)
    available = max(0, len(table.rows) - data_start)
    need = max(count, 1) - available
    if need <= 0:
        return
    template_row = table.rows[data_start]
    for _ in range(need):
        new_tr = copy.deepcopy(template_row._tr)
        for tc in new_tr.iter(qn("w:t")):
            tc.text = ""
        table._tbl.append(new_tr)


def _build_sheet_document(row: AckSheet) -> Document:
    if not TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail=f"Шаблон не найден: {TEMPLATE_PATH.name}")

    doc = Document(str(TEMPLATE_PATH))
    subtitle = sheet_heading(row) or ""
    if doc.paragraphs:
        _set_para_text(doc.paragraphs[0], "ЛИСТ ОЗНАКОМЛЕНИЯ", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    if len(doc.paragraphs) > 1:
        _set_para_text(doc.paragraphs[1], subtitle, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    body = (row.body_text or "").strip()
    if len(doc.paragraphs) > 2:
        _set_para_text(doc.paragraphs[2], body, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT)

    if doc.tables:
        table = doc.tables[0]
        signers = _signers_in_sheet_order(row)
        _ensure_data_rows(table, len(signers))
        for i, signer in enumerate(signers):
            cells = table.rows[1 + i].cells
            if len(cells) > 0:
                _set_cell_text(cells[0], signer.job_title or "")
            if len(cells) > 1:
                if signer.status == "approved":
                    name = signer.short_name or _short(signer.user)
                    set_docx_cell_signature(cells[1], name)
                    for p in cells[1].paragraphs:
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                else:
                    _set_cell_text(cells[1], "", align=WD_ALIGN_PARAGRAPH.CENTER)
            if len(cells) > 2:
                _set_cell_text(cells[2], signer.short_name or _short(signer.user))
        if not signers:
            cells = table.rows[1].cells
            for ci in range(min(3, len(cells))):
                _set_cell_text(cells[ci], "")
    return doc


def _remap_blips(src: Document, dst: Document, element) -> None:
    a_blip = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
    r_embed = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
    r_link = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}link"
    for blip in element.iter(a_blip):
        for attr in (r_embed, r_link):
            rid = blip.get(attr)
            if not rid:
                continue
            rel = src.part.rels.get(rid)
            if rel is None:
                continue
            blip.set(attr, dst.part.relate_to(rel.target_part, rel.reltype))


def _copy_section_page(dst_section, src_section) -> None:
    dst_section.page_width = src_section.page_width
    dst_section.page_height = src_section.page_height
    dst_section.orientation = src_section.orientation or WD_ORIENT.PORTRAIT
    dst_section.left_margin = src_section.left_margin
    dst_section.right_margin = src_section.right_margin
    dst_section.top_margin = src_section.top_margin
    dst_section.bottom_margin = src_section.bottom_margin


def _append_document(dst: Document, src: Document) -> None:
    section = dst.add_section(WD_SECTION_START.NEW_PAGE)
    if src.sections:
        _copy_section_page(section, src.sections[-1])
    sects = dst.element.body.findall(qn("w:sectPr"))
    dst_sect = sects[-1] if sects else None
    for child in list(src.element.body):
        if child.tag == qn("w:sectPr"):
            continue
        new_child = copy.deepcopy(child)
        _remap_blips(src, dst, new_child)
        if dst_sect is not None:
            dst_sect.addprevious(new_child)
        else:
            dst.element.body.append(new_child)


def _new_a4_doc() -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.left_margin = Mm(20)
    sec.right_margin = Mm(15)
    sec.top_margin = Mm(15)
    sec.bottom_margin = Mm(15)
    return doc


def _add_fitted_picture(doc: Document, image_stream: io.BytesIO, *, page_break: bool) -> None:
    from PIL import Image

    section = doc.sections[-1]
    usable_w = int(section.page_width) - int(section.left_margin) - int(section.right_margin)
    usable_h = int(section.page_height) - int(section.top_margin) - int(section.bottom_margin)
    image_stream.seek(0)
    with Image.open(image_stream) as im:
        w_px, h_px = im.size
        png = io.BytesIO()
        (im.convert("RGBA") if im.mode not in {"RGB", "RGBA"} else im).save(png, format="PNG")
    if w_px <= 0 or h_px <= 0 or usable_w <= 0 or usable_h <= 0:
        return
    ratio = min(usable_w / w_px, usable_h / h_px)
    width = max(1, int(w_px * ratio))
    png.seek(0)
    empty_first = bool(doc.paragraphs) and not doc.paragraphs[0].text and not doc.paragraphs[0].runs
    if empty_first and not page_break:
        p = doc.paragraphs[0]
    else:
        p = doc.add_paragraph()
        if page_break:
            p.paragraph_format.page_break_before = True
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(png, width=width)


def _add_pdf_pages(doc: Document, path: Path) -> None:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise HTTPException(
            status_code=500,
            detail="Для PDF-приказа в общем Word нужен pypdfium2. Загрузите приказ в формате Word.",
        ) from exc
    pdf = pdfium.PdfDocument(str(path))
    try:
        for i, page in enumerate(pdf):
            bitmap = page.render(scale=2.0)
            pil = bitmap.to_pil()
            buf = io.BytesIO()
            pil.save(buf, format="PNG")
            _add_fitted_picture(doc, buf, page_break=i > 0)
            page.close()
    finally:
        pdf.close()


def _order_into_docx(path: Path, name: str) -> Document:
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    ext = Path(name).suffix.lower() or path.suffix.lower()
    if ext in {".docx", ".docm"}:
        try:
            return Document(str(path))
        except Exception:
            pass
    doc = _new_a4_doc()
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}:
        try:
            _add_fitted_picture(doc, io.BytesIO(path.read_bytes()), page_break=False)
            return doc
        except Exception:
            doc = _new_a4_doc()
    if ext == ".pdf":
        try:
            _add_pdf_pages(doc, path)
            return doc
        except HTTPException:
            doc = _new_a4_doc()
    title = doc.add_paragraph()
    title.add_run(f"Приложенный файл: {name}").bold = True
    doc.add_paragraph("Этот формат скачивается отдельным файлом с листа ознакомления.")
    return doc


def export_docx(db: Session, user: dict[str, Any], ack_id: uuid.UUID) -> bytes:
    row = _load(db, ack_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    buf = io.BytesIO()
    _build_sheet_document(row).save(buf)
    return buf.getvalue()


def export_pack_docx(db: Session, user: dict[str, Any], ack_id: uuid.UUID) -> bytes:
    row = _load(db, ack_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if row.status != "closed":
        raise HTTPException(status_code=400, detail="Общий файл доступен после всех подписей")
    entries = [(path, name) for path, name, _fid in _sheet_file_entries(row) if path.is_file()]
    if not entries:
        raise HTTPException(status_code=400, detail="Нет файла")
    pack = _order_into_docx(entries[0][0], entries[0][1])
    for path, name in entries[1:]:
        _append_document(pack, _order_into_docx(path, name))
    _append_document(pack, _build_sheet_document(row))
    buf = io.BytesIO()
    pack.save(buf)
    return buf.getvalue()
