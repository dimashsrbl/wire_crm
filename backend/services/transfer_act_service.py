"""Акт приёма-передачи ТМЦ: техник → (нач. цеха ∥ ОТК) → склад."""

from __future__ import annotations

import re
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from io import BytesIO

from docx import Document
from docx.shared import Pt
from fastapi import HTTPException
from openpyxl import load_workbook
from openpyxl.styles import Alignment
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import is_workshop_head, is_workshop_head_user_id
from backend.config import ROOT_DIR
from backend.models.orm import TransferAct, TransferActApproval, TransferActLine, User
from backend.services import ncr_service as ncr_svc
from backend.services import wh_service as wh_svc
from backend.services.notification_service import notify
from backend.signature_font import apply_docx_run_mark, render_signature_png
from backend.timeutil import app_tz, fmt_date_ru
from backend.user_names import user_name_fields

XLSX_TEMPLATE = ROOT_DIR / "data" / "docs" / "7 АКТ2 на приема-передачи 20.10.2026.xlsx"
DOCX_TEMPLATE = ROOT_DIR / "data" / "docs" / "7 АКТ2 на приема-передачи 20.10.2026.docx"
TA_DIR = ROOT_DIR / "data" / "ta"

STATUS_LABELS = {
    "draft": "Черновик",
    "await_parallel": "Нач. цеха + ОТК",
    "await_warehouse": "Склад",
    "closed": "Закрыт",
}
ROLE_LABELS = {
    "workshop": "Начальник цеха",
    "otk": "ОТК",
    "warehouse": "Нач. склада",
}
WORKSHOP_LOGIN = "amankeldyev.a"
WAREHOUSE_LOGIN = "dosmukhambetov.n"


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def _clean(val: Any, limit: int | None = None) -> str:
    text = str(val or "").strip()
    if limit is not None:
        return text[:limit]
    return text


def _parse_date(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    s = str(val).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=app_tz())
    return dt.astimezone(app_tz()).isoformat()


def _short(user: User | None) -> str:
    if not user:
        return ""
    return user_name_fields(user)["short_name"] or user.display_name or user.login or ""


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "login": user.login,
        "display_name": user.display_name or "",
        "short_name": names["short_name"] or user.display_name or "",
    }


def _qty_number(raw: str) -> float:
    s = (raw or "").strip().replace(",", ".")
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def total_qty(row: TransferAct) -> int:
    total = sum(_qty_number(ln.qty) for ln in row.lines)
    return int(round(total)) if abs(total - round(total)) < 1e-9 else int(total)


def is_technician_user(user: User | None) -> bool:
    if not user or not user.is_active:
        return False
    blob = " ".join(
        part
        for part in (
            user.job_title or "",
            getattr(user.position, "title", None) or "",
        )
        if part
    ).lower()
    if "технолог" in blob:
        return False
    return "техник" in blob or "technician" in blob


def is_technician_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.position), joinedload(User.department))
    ).unique().first()
    return is_technician_user(u)


def can_create_ta(db: Session, user: dict[str, Any]) -> bool:
    """Создавать акт может техник или админ."""
    if user.get("role") == "admin":
        return True
    if not user.get("id"):
        return False
    return is_technician_user_id(db, uuid.UUID(user["id"]))


def can_access_ta_nav(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if can_create_ta(db, user):
        return True
    if is_workshop_head(db, user):
        return True
    if ncr_svc.is_otk_user_id(db, uid):
        return True
    if wh_svc._is_warehouse_user(db, uid):  # noqa: SLF001 — общий хелпер склада
        return True
    return False


def _resolve_workshop(db: Session) -> User:
    person = db.scalar(select(User).where(User.login == WORKSHOP_LOGIN, User.is_active.is_(True)))
    if person:
        return person
    # fallback: head of production
    from backend.models.orm import Department
    from backend.access import get_head_for_department

    prod = db.scalar(select(Department).where(Department.code == "production"))
    if prod:
        head = get_head_for_department(db, prod.id)
        if head and head.is_active:
            return head
    raise HTTPException(status_code=400, detail="Не найден начальник цеха")


def _workshop_notify_user_ids(db: Session, workshop: User) -> list[uuid.UUID]:
    """Кому слать «согласуйте акт»: назначенный нач. цеха + все heads отдела production."""
    from backend.models.orm import Department, DepartmentHead

    ids: set[uuid.UUID] = {workshop.id}
    prod = db.scalar(select(Department).where(Department.code == "production"))
    if prod:
        for hid in db.scalars(
            select(DepartmentHead.user_id).where(DepartmentHead.department_id == prod.id)
        ).all():
            u = db.get(User, hid)
            if u and u.is_active:
                ids.add(hid)
    return list(ids)


def _resolve_warehouse_head(db: Session) -> User:
    person = db.scalar(select(User).where(User.login == WAREHOUSE_LOGIN, User.is_active.is_(True)))
    if person:
        return person
    try:
        return wh_svc._resolve_wh_head(db)  # noqa: SLF001
    except HTTPException as exc:
        raise HTTPException(status_code=400, detail="Не найден начальник склада") from exc


def is_ta_warehouse_signer(db: Session, user: dict[str, Any]) -> bool:
    """Подписывает акт на складе только нач. склада (dosmukhambetov.n)."""
    if user.get("role") in {"admin", "management"}:
        return True
    if not user.get("id"):
        return False
    uid = uuid.UUID(user["id"])
    try:
        return _resolve_warehouse_head(db).id == uid
    except HTTPException:
        return False


def _load(db: Session, act_id: uuid.UUID) -> TransferAct:
    # Drop cached collections so selectinload re-reads after clear()/commit.
    cached = db.get(TransferAct, act_id)
    if cached is not None:
        db.expire(cached, ["lines", "approvals", "creator", "workshop_user"])
    row = db.scalars(
        select(TransferAct)
        .where(TransferAct.id == act_id)
        .options(
            selectinload(TransferAct.lines),
            selectinload(TransferAct.approvals).joinedload(TransferActApproval.user),
            joinedload(TransferAct.creator),
            joinedload(TransferAct.workshop_user),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Акт не найден")
    return row


def _approval(row: TransferAct, role: str) -> TransferActApproval | None:
    return next((a for a in row.approvals if a.role == role), None)


def _can_view(db: Session, user: dict[str, Any], row: TransferAct) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.creator_id == uid:
        return True
    if is_workshop_head_user_id(db, uid) or row.workshop_user_id == uid:
        return True
    if ncr_svc.is_otk_user_id(db, uid):
        return True
    if wh_svc._is_warehouse_user(db, uid):  # noqa: SLF001
        return True
    for a in row.approvals:
        if a.user_id == uid:
            return True
    return False


def _has_any_approved(row: TransferAct) -> bool:
    return any((a.status or "") == "approved" for a in (row.approvals or []))


def _can_edit_content(db: Session, user: dict[str, Any], row: TransferAct) -> bool:
    """Техник-создатель (и admin) может править акт, пока никто ещё не согласовал."""
    if row.status not in {"draft", "await_parallel"}:
        return False
    if _has_any_approved(row):
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    return uuid.UUID(user["id"]) == row.creator_id


def _can_edit_draft(db: Session, user: dict[str, Any], row: TransferAct) -> bool:
    """Черновик: правки + отправка на согласование."""
    if row.status != "draft":
        return False
    return _can_edit_content(db, user, row)


def _next_number(db: Session) -> str:
    nums = db.scalars(select(TransferAct.number)).all()
    best = 0
    for n in nums:
        m = re.search(r"(\d+)\s*$", n or "")
        if m:
            best = max(best, int(m.group(1)))
    return f"АКТ-{best + 1:05d}"


def _dict(db: Session, user: dict[str, Any], row: TransferAct) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    by_role = {a.role: a for a in row.approvals}
    workshop_a = by_role.get("workshop")
    otk_a = by_role.get("otk")
    wh_a = by_role.get("warehouse")

    is_otk = ncr_svc.is_otk_user_id(db, uid)
    is_wh_signer = is_ta_warehouse_signer(db, user)
    is_ws = is_workshop_head_user_id(db, uid) or (row.workshop_user_id == uid)

    can_approve_workshop = (
        row.status == "await_parallel"
        and workshop_a
        and workshop_a.status == "pending"
        and (is_ws or user.get("role") in {"admin", "management"})
    )
    can_claim_otk = (
        row.status == "await_parallel"
        and otk_a
        and otk_a.status == "pending"
        and not otk_a.user_id
        and (is_otk or user.get("role") in {"admin", "management"})
    )
    can_approve_otk = (
        row.status == "await_parallel"
        and otk_a
        and otk_a.status == "claimed"
        and (otk_a.user_id == uid or user.get("role") in {"admin", "management"})
    )
    # Склад: только нач. склада (dosmukhambetov.n), сразу «Согласовать» — без claim.
    can_claim_wh = False
    can_approve_wh = (
        row.status == "await_warehouse"
        and wh_a
        and wh_a.status in {"pending", "claimed"}
        and is_wh_signer
    )
    can_revision = bool(
        can_approve_workshop
        or can_approve_otk
        or can_approve_wh
        or (
            user.get("role") in {"admin", "management"}
            and row.status in {"await_parallel", "await_warehouse"}
        )
    )

    my_pending = False
    my_step = None
    if can_approve_workshop:
        my_pending, my_step = True, "Согласование нач. цеха"
    elif can_claim_otk:
        my_pending, my_step = True, "Взять в работу (ОТК)"
    elif can_approve_otk:
        my_pending, my_step = True, "Согласование ОТК"
    elif can_approve_wh:
        my_pending, my_step = True, "Согласование нач. склада"

    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "form_date": row.form_date.isoformat() if row.form_date else None,
        "revision_comment": row.revision_comment or "",
        "total_qty": total_qty(row),
        "creator": _user_brief(row.creator),
        "workshop_user": _user_brief(row.workshop_user),
        "lines": [
            {
                "id": str(ln.id),
                "sort_order": ln.sort_order,
                "description": ln.description or "",
                "part_number": ln.part_number or "",
                "comments": ln.comments or "",
                "qty": ln.qty or "",
                "project": ln.project or "",
                "serial_number": ln.serial_number or "",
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
                "claimed_at": _fmt_dt(a.claimed_at),
                "decided_at": _fmt_dt(a.decided_at),
            }
            for a in sorted(row.approvals, key=lambda x: ["workshop", "otk", "warehouse"].index(x.role) if x.role in ROLE_LABELS else 99)
        ],
        "has_xlsx": bool(row.xlsx_path),
        "has_docx": bool(row.docx_path),
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_edit": _can_edit_content(db, user, row),
        "can_submit": _can_edit_draft(db, user, row),
        "can_delete": can_delete_act(user, row),
        "can_approve_workshop": can_approve_workshop,
        "can_claim_otk": can_claim_otk,
        "can_approve_otk": can_approve_otk,
        "can_claim_warehouse": can_claim_wh,
        "can_approve_warehouse": can_approve_wh,
        "can_revision": can_revision,
        "my_pending": my_pending,
        "my_pending_step": my_step,
    }


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "can_create": can_create_ta(db, user),
        "can_access": can_access_ta_nav(db, user),
        "statuses": STATUS_LABELS,
    }


def list_acts(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    if not can_access_ta_nav(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа")
    rows = (
        db.scalars(
            select(TransferAct)
            .options(
                selectinload(TransferAct.lines),
                selectinload(TransferAct.approvals).joinedload(TransferActApproval.user),
                joinedload(TransferAct.creator),
                joinedload(TransferAct.workshop_user),
            )
            .order_by(TransferAct.updated_at.desc())
            .limit(300)
        )
        .unique()
        .all()
    )
    items = [_dict(db, user, r) for r in rows if _can_view(db, user, r)]
    return {"items": items, **meta(db, user)}


def list_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_ta_nav(db, user):
        return []
    rows = (
        db.scalars(
            select(TransferAct)
            .options(
                selectinload(TransferAct.lines),
                selectinload(TransferAct.approvals).joinedload(TransferActApproval.user),
                joinedload(TransferAct.creator),
                joinedload(TransferAct.workshop_user),
            )
            .order_by(TransferAct.updated_at.desc())
            .limit(200)
        )
        .unique()
        .all()
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        if not _can_view(db, user, row):
            continue
        d = _dict(db, user, row)
        out.append(
            {
                "kind": "ta",
                "id": d["id"],
                "number": d["number"],
                "title": f"Акт {d['number']}",
                "status": d["status"],
                "status_label": d["status_label"],
                "type_name": "Акт приёма-передачи",
                "phase": d["status"],
                "phase_label": d["status_label"],
                "my_pending": d["my_pending"],
                "my_pending_step": d["my_pending_step"],
                "initiator_name": (d.get("creator") or {}).get("short_name") or "",
                "updated_at": d["updated_at"],
                "created_at": d["created_at"],
            }
        )
    return out


def get_act(db: Session, user: dict[str, Any], act_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, act_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _dict(db, user, row)


def _apply_lines(row: TransferAct, lines: list[dict[str, Any]] | None) -> None:
    if lines is None:
        return
    row.lines.clear()
    for i, item in enumerate(lines):
        row.lines.append(
            TransferActLine(
                sort_order=i + 1,
                description=_clean(item.get("description"), 1024),
                part_number=_clean(item.get("part_number"), 256),
                comments=_clean(item.get("comments"), 512),
                qty=_clean(item.get("qty"), 64),
                project=_clean(item.get("project"), 128),
                serial_number=_clean(item.get("serial_number")),
            )
        )


def create_act(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_ta(db, user):
        raise HTTPException(status_code=403, detail="Создавать акт может техник или админ")
    uid = uuid.UUID(user["id"])
    workshop = _resolve_workshop(db)
    row = TransferAct(
        number=_next_number(db),
        status="draft",
        form_date=_parse_date(body.get("form_date")) or datetime.now(tz=app_tz()).date(),
        creator_id=uid,
        workshop_user_id=workshop.id,
    )
    _apply_lines(row, body.get("lines") or [{"description": "", "qty": ""}])
    db.add(row)
    from backend.services import catalog_service as catalog

    catalog.attach_act(db, row, uid)
    db.commit()
    _regenerate_files(db, row.id)
    return get_act(db, user, row.id)


def update_act(db: Session, user: dict[str, Any], act_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load(db, act_id)
    if not _can_edit_content(db, user, row):
        raise HTTPException(
            status_code=403,
            detail="Редактировать можно до первой подписи (черновик или на согласовании без утверждений)",
        )
    if "form_date" in body:
        row.form_date = _parse_date(body.get("form_date"))
    if "lines" in body:
        _apply_lines(row, body.get("lines") or [])
        from backend.services import catalog_service as catalog

        catalog.attach_act(db, row, uuid.UUID(str(user["id"])))
    row.updated_at = _now()
    db.commit()
    _regenerate_files(db, row.id)
    return get_act(db, user, act_id)


def can_delete_act(user: dict[str, Any], row: TransferAct) -> bool:
    if user.get("role") == "admin":
        return True
    if row.status != "draft":
        return False
    if user.get("role") == "management":
        return True
    return bool(user.get("id")) and str(user.get("id")) == str(row.creator_id)


def delete_act(db: Session, user: dict[str, Any], act_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, act_id)
    if not can_delete_act(user, row):
        raise HTTPException(status_code=403, detail="Удалить акт может админ, а черновик — его автор")
    from backend.services import stock_service as stock

    stock.void_receipts(db, "ta_line", [line.id for line in row.lines])
    folder = TA_DIR / str(row.id)
    db.delete(row)
    db.commit()
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True}


def submit_act(db: Session, user: dict[str, Any], act_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, act_id)
    if not _can_edit_draft(db, user, row):
        raise HTTPException(status_code=403, detail="Отправить можно только черновик")
    if total_qty(row) <= 0:
        raise HTTPException(status_code=400, detail="Укажите количество хотя бы в одной строке")
    workshop = row.workshop_user or _resolve_workshop(db)
    row.workshop_user_id = workshop.id
    row.approvals.clear()
    db.flush()
    row.approvals.append(TransferActApproval(role="workshop", user_id=workshop.id, status="pending"))
    row.approvals.append(TransferActApproval(role="otk", user_id=None, status="pending"))
    row.approvals.append(TransferActApproval(role="warehouse", user_id=None, status="pending"))
    row.status = "await_parallel"
    row.submitted_at = _now()
    row.revision_comment = None
    row.updated_at = _now()
    db.flush()

    # Уведомления до commit — иначе flush без commit теряется при закрытии сессии.
    for uid in _workshop_notify_user_ids(db, workshop):
        notify(
            db,
            user_id=uid,
            ntype="ta",
            title=f"{row.number}: согласуйте акт",
            body="Акт приёма-передачи отправлен на согласование — нужна ваша подпись (начальник цеха).",
            entity_type="ta",
            entity_id=str(row.id),
        )
    for cand in ncr_svc.list_otk_candidates(db)[:8]:
        try:
            notify(
                db,
                user_id=uuid.UUID(cand["id"]),
                ntype="ta",
                title=f"{row.number}: согласуйте акт (ОТК)",
                body="Новый акт приёма-передачи — возьмите в работу и согласуйте.",
                entity_type="ta",
                entity_id=str(row.id),
            )
        except Exception:
            pass

    db.commit()
    try:
        _regenerate_files(db, row.id)
    except Exception:
        # Файлы не должны блокировать уведомления / статус
        import logging

        logging.getLogger("wiretech.ta").exception("regenerate after submit failed act=%s", act_id)
    return get_act(db, user, act_id)


def _maybe_advance_to_warehouse(db: Session, row: TransferAct) -> None:
    ws = _approval(row, "workshop")
    otk = _approval(row, "otk")
    if ws and ws.status == "approved" and otk and otk.status == "approved":
        row.status = "await_warehouse"
        row.updated_at = _now()
        try:
            head = _resolve_warehouse_head(db)
            notify(
                db,
                user_id=head.id,
                ntype="ta",
                title=f"{row.number}: приём на склад",
                body="Акт согласован цехом и ОТК — требуется подпись начальника склада.",
                entity_type="ta",
                entity_id=str(row.id),
            )
        except Exception:
            pass


def claim(db: Session, user: dict[str, Any], act_id: uuid.UUID, role: str) -> dict[str, Any]:
    row = _load(db, act_id)
    uid = uuid.UUID(user["id"])
    role = (role or "").strip().lower()
    if role not in {"otk", "warehouse"}:
        raise HTTPException(status_code=400, detail="role: otk | warehouse")
    appr = _approval(row, role)
    if not appr:
        raise HTTPException(status_code=400, detail="Нет шага согласования")
    if role == "otk":
        if row.status != "await_parallel":
            raise HTTPException(status_code=400, detail="ОТК согласует на параллельном этапе")
        if not (ncr_svc.is_otk_user_id(db, uid) or user.get("role") in {"admin", "management"}):
            raise HTTPException(status_code=403, detail="Только ОТК")
    else:
        # Склад на акте подписывает только нач. склада — без claim, сразу approve.
        raise HTTPException(status_code=400, detail="Нач. склада согласовывает без взятия в работу")
    if appr.status not in {"pending"} or appr.user_id:
        raise HTTPException(status_code=400, detail="Уже взято в работу")
    appr.user_id = uid
    appr.status = "claimed"
    appr.claimed_at = _now()
    row.updated_at = _now()
    db.commit()
    return get_act(db, user, act_id)


def approve(db: Session, user: dict[str, Any], act_id: uuid.UUID, role: str, comment: str = "") -> dict[str, Any]:
    row = _load(db, act_id)
    uid = uuid.UUID(user["id"])
    role = (role or "").strip().lower()
    appr = _approval(row, role)
    if not appr:
        raise HTTPException(status_code=400, detail="Нет шага")
    if role == "workshop":
        if row.status != "await_parallel" or appr.status != "pending":
            raise HTTPException(status_code=400, detail="Нельзя согласовать")
        if not (
            is_workshop_head_user_id(db, uid)
            or row.workshop_user_id == uid
            or user.get("role") in {"admin", "management"}
        ):
            raise HTTPException(status_code=403, detail="Только начальник цеха")
        if not appr.user_id:
            appr.user_id = uid
    elif role == "otk":
        if row.status != "await_parallel" or appr.status != "claimed":
            raise HTTPException(status_code=400, detail="Сначала возьмите в работу")
        if appr.user_id != uid and user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=403, detail="Согласует тот, кто взял в работу")
    elif role == "warehouse":
        if row.status != "await_warehouse" or appr.status not in {"pending", "claimed"}:
            raise HTTPException(status_code=400, detail="Нельзя согласовать")
        if not is_ta_warehouse_signer(db, user):
            raise HTTPException(status_code=403, detail="Только начальник склада")
        if not appr.user_id:
            appr.user_id = uid
    else:
        raise HTTPException(status_code=400, detail="Неизвестная роль")

    appr.status = "approved"
    appr.comment = _clean(comment) or None
    appr.decided_at = _now()
    row.updated_at = _now()

    if role in {"workshop", "otk"}:
        _maybe_advance_to_warehouse(db, row)
    elif role == "warehouse":
        row.status = "closed"
        row.closed_at = _now()
        notify(
            db,
            user_id=row.creator_id,
            ntype="ta",
            title=f"{row.number}: акт закрыт",
            body="Склад принял ТМЦ. Акт закрыт.",
            entity_type="ta",
            entity_id=str(row.id),
        )
        from backend.services import stock_service as stock

        stock.post_transfer_act(db, row)

    db.commit()
    _regenerate_files(db, row.id)
    return get_act(db, user, act_id)


def revise(db: Session, user: dict[str, Any], act_id: uuid.UUID, comment: str = "") -> dict[str, Any]:
    row = _load(db, act_id)
    if row.status not in {"await_parallel", "await_warehouse"}:
        raise HTTPException(status_code=400, detail="Не на этапе согласования")
    text = _clean(comment)
    if not text:
        raise HTTPException(status_code=400, detail="Укажите комментарий для доработки")
    # любой, кто может approve на текущем шаге, или admin
    d = _dict(db, user, row)
    if not (
        d["can_approve_workshop"]
        or d["can_approve_otk"]
        or d["can_approve_warehouse"]
        or user.get("role") in {"admin", "management"}
    ):
        raise HTTPException(status_code=403, detail="Нет прав вернуть")
    row.status = "draft"
    row.revision_comment = text
    row.updated_at = _now()
    for a in row.approvals:
        a.status = "pending"
        a.comment = None
        a.decided_at = None
        a.claimed_at = None
        if a.role in {"otk", "warehouse"}:
            a.user_id = None
    notify(
        db,
        user_id=row.creator_id,
        ntype="ta",
        title=f"{row.number}: возврат на доработку",
        body=text,
        entity_type="ta",
        entity_id=str(row.id),
    )
    db.commit()
    return get_act(db, user, act_id)


# ─── Excel / Word ─────────────────────────────────────────────


def _regenerate_files(db: Session, act_id: uuid.UUID) -> None:
    row = _load(db, act_id)
    dest = TA_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    xlsx_path = dest / f"{row.number}.xlsx"
    docx_path = dest / f"{row.number}.docx"
    _fill_xlsx(row, xlsx_path)
    _fill_docx(row, docx_path)
    row.xlsx_path = str(xlsx_path.relative_to(ROOT_DIR)).replace("\\", "/")
    row.docx_path = str(docx_path.relative_to(ROOT_DIR)).replace("\\", "/")
    row.updated_at = _now()
    db.commit()


def _fill_xlsx(row: TransferAct, dest: Path) -> None:
    if not XLSX_TEMPLATE.is_file():
        raise HTTPException(status_code=500, detail="Нет шаблона Excel акта")
    shutil.copy2(XLSX_TEMPLATE, dest)
    wb = load_workbook(dest)
    ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else next(
        s for s in wb.worksheets if isinstance(s, Worksheet)
    )
    assert isinstance(ws, Worksheet)
    form_date = row.form_date or datetime.now(tz=app_tz()).date()
    ws["B3"] = form_date
    # clear old data rows 5..66
    for r in range(5, 67):
        for col in ("A", "B", "C", "D", "E", "F", "G"):
            ws[f"{col}{r}"] = None
    lines = sorted(row.lines, key=lambda x: x.sort_order)
    for i, ln in enumerate(lines):
        r = 5 + i
        if r > 66:
            break
        ws[f"A{r}"] = i + 1
        ws[f"B{r}"] = ln.description or ""
        ws[f"C{r}"] = ln.part_number or ""
        ws[f"D{r}"] = ln.comments or ""
        q = _qty_number(ln.qty)
        ws[f"E{r}"] = int(q) if q and abs(q - int(q)) < 1e-9 else (q or None)
        ws[f"F{r}"] = ln.project or ""
        cell_g = ws[f"G{r}"]
        cell_g.value = ln.serial_number or ""
        cell_g.alignment = Alignment(wrap_text=True, vertical="top")
    ws["H2"] = f"=SUM(E5:E{4 + max(len(lines), 1)})"
    wb.save(dest)


def _fill_docx(row: TransferAct, dest: Path) -> None:
    if not DOCX_TEMPLATE.is_file():
        raise HTTPException(status_code=500, detail="Нет шаблона Word акта")
    shutil.copy2(DOCX_TEMPLATE, dest)
    doc = Document(str(dest))
    qty = total_qty(row)
    form_date = row.form_date or datetime.now(tz=app_tz()).date()
    date_ru = f"{fmt_date_ru(form_date)} г."

    qty_re = re.compile(r"(Общее количество переданных деталей)\s+\d+\s*(шт\.?)?", re.I)
    for para in doc.paragraphs:
        text = para.text or ""
        stripped = text.strip()
        if stripped == "Акт" or stripped.startswith("Акт "):
            new_text = f"Акт {row.number}"
            for run in para.runs:
                run.text = ""
            if para.runs:
                para.runs[0].text = new_text
            else:
                para.add_run(new_text)
            continue
        if qty_re.search(text):
            new_text = qty_re.sub(rf"\1 {qty} шт.", text)
            if new_text != text:
                for run in para.runs:
                    run.text = ""
                if para.runs:
                    para.runs[0].text = new_text
                else:
                    para.add_run(new_text)
        if "Астана" in text:
            new_text = re.sub(r"\d{2}\.\d{2}\.\d{4}\s*г\.?", date_ru, text)
            if new_text != text:
                for run in para.runs:
                    run.text = ""
                if para.runs:
                    para.runs[0].text = new_text
                else:
                    para.add_run(new_text)

    # signatures — не ломаем табы шаблона; PNG Mark на линию _______; имя справа обычным шрифтом
    by_role = {a.role: a for a in row.approvals}
    sigs = {
        "technician": _short(row.creator),
        "workshop": _short(by_role["workshop"].user) if by_role.get("workshop") and by_role["workshop"].status == "approved" else "",
        "otk": _short(by_role["otk"].user) if by_role.get("otk") and by_role["otk"].status == "approved" else "",
        "warehouse": _short(by_role["warehouse"].user) if by_role.get("warehouse") and by_role["warehouse"].status == "approved" else "",
    }
    replacements = [
        ("Начальник цеха", "workshop"),
        ("Заведующий складом", "warehouse"),
        ("Инженер по качеству ОТК", "otk"),
        ("Техник", "technician"),
    ]
    for para in doc.paragraphs:
        raw = para.text or ""
        for label, key in replacements:
            if label in raw and sigs.get(key):
                _apply_ta_signature_line(para, sigs[key])
                break

    doc.save(str(dest))


def _is_underscore_run(text: str) -> bool:
    """Run линии подписи: только _ / пробелы / табы, и есть хотя бы один _."""
    s = text or ""
    return bool(s) and "_" in s and set(s) <= set("_ \t")


def _apply_ta_signature_line(para, name: str) -> None:
    """Сохраняет роль/табы шаблона: ______ → WireTech Mark (PNG), справа — печатное имя."""
    name = (name or "").strip()
    if not name or not para.runs:
        return

    under_idxs = [i for i, run in enumerate(para.runs) if _is_underscore_run(run.text or "")]

    if under_idxs:
        for i in under_idxs:
            para.runs[i].text = ""
        target = para.runs[under_idxs[0]]
        png = render_signature_png(name)
        if png:
            target.add_picture(BytesIO(png), height=Pt(14))
        else:
            target.text = name
            apply_docx_run_mark(target)
        after_start = under_idxs[-1] + 1
    else:
        after_start = 0
        png = render_signature_png(name)
        if png:
            para.add_run().add_picture(BytesIO(png), height=Pt(14))
        else:
            r = para.add_run(name)
            apply_docx_run_mark(r)

    # печатное имя справа от линии (после underscores / tabs)
    name_idxs = [
        i
        for i in range(after_start, len(para.runs))
        if (para.runs[i].text or "").strip()
    ]
    if name_idxs:
        para.runs[name_idxs[0]].text = name
        for i in name_idxs[1:]:
            para.runs[i].text = ""
    elif after_start < len(para.runs):
        para.runs[-1].text = (para.runs[-1].text or "") + name
    else:
        para.add_run(f"   {name}")


def file_path(db: Session, user: dict[str, Any], act_id: uuid.UUID, kind: str) -> tuple[Path, str]:
    row = _load(db, act_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if kind == "xlsx":
        name = f"{row.number}.xlsx"
    elif kind == "docx":
        name = f"{row.number}.docx"
    else:
        raise HTTPException(status_code=400, detail="kind: xlsx|docx")
    # всегда пересобираем — подписи/табы актуальны на момент скачивания
    _regenerate_files(db, act_id)
    row = _load(db, act_id)
    rel = row.xlsx_path if kind == "xlsx" else row.docx_path
    path = ROOT_DIR / rel if rel else None
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, name
