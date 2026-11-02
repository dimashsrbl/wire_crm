from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import (
    JobPosition,
    Partner,
    PrPayment,
    PrPaymentAttachment,
    PrPaymentLine,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    User,
)
from backend.services import approval_service as approvals
from backend.services import pr_service as prs
from backend.services.notification_service import notify
from backend.upload_security import DOCUMENT_UPLOAD_SUFFIXES, remove_file, save_validated_upload
from backend.user_names import user_name_fields

PAYMENT_DIR = ROOT_DIR / "data" / "pr_payments"
PAYMENT_MAX_BYTES = 25 * 1024 * 1024
PAYMENT_SUFFIXES = set(DOCUMENT_UPLOAD_SUFFIXES)
ACCOUNTANT_POSITION_CODE = "head_of_finance"
OFFICE_MANAGER_POSITION_CODE = "office_manager"
ACCOUNTANT_TITLE_HINTS = (
    "главн бухгалт",
    "главный бухгалт",
    "главбух",
    "chief accountant",
    "head of finance",
    "начальник финанс",
    "нач. финанс",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "job_title": user.job_title or "",
    }


def _title_looks_like_accountant(title: str | None) -> bool:
    t = (title or "").lower().replace("ё", "е")
    if not t:
        return False
    return any(h in t for h in ACCOUNTANT_TITLE_HINTS)


def _is_accountant_profile(user: User) -> bool:
    if _title_looks_like_accountant(user.job_title):
        return True
    pos = getattr(user, "position", None)
    if pos is not None and _title_looks_like_accountant(getattr(pos, "title", None)):
        return True
    return False


def list_accountant_user_ids(db: Session) -> list[uuid.UUID]:
    """Главбух: default_user должности head_of_finance + активные с должностью/title бухгалтера."""
    ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    pos = db.scalar(select(JobPosition).where(JobPosition.code == ACCOUNTANT_POSITION_CODE))
    if pos and pos.default_user_id:
        holder = db.get(User, pos.default_user_id)
        if holder and holder.is_active:
            ids.append(holder.id)
            seen.add(holder.id)
    users = db.scalars(
        select(User).where(User.is_active.is_(True)).options(joinedload(User.position))
    ).unique().all()
    for u in users:
        if u.id in seen:
            continue
        if _is_accountant_profile(u):
            ids.append(u.id)
            seen.add(u.id)
    return ids


def _accountant_holder_id(db: Session) -> uuid.UUID | None:
    ids = list_accountant_user_ids(db)
    return ids[0] if ids else None


def is_accountant_user(db: Session, user_id: uuid.UUID) -> bool:
    return user_id in set(list_accountant_user_ids(db))


def list_office_manager_user_ids(db: Session) -> list[uuid.UUID]:
    """Офис-менеджер: default_user должности office_manager."""
    ids: list[uuid.UUID] = []
    pos = db.scalar(select(JobPosition).where(JobPosition.code == OFFICE_MANAGER_POSITION_CODE))
    if pos and pos.default_user_id:
        holder = db.get(User, pos.default_user_id)
        if holder and holder.is_active:
            ids.append(holder.id)
    return ids


def _office_manager_holder_id(db: Session) -> uuid.UUID | None:
    ids = list_office_manager_user_ids(db)
    return ids[0] if ids else None


def is_office_manager_user(db: Session, user_id: uuid.UUID) -> bool:
    return user_id in set(list_office_manager_user_ids(db))


def _notify_office_managers(
    db: Session,
    *,
    title: str,
    body: str,
    entity_id: str,
    prefer_id: uuid.UUID | None = None,
) -> None:
    targets = list_office_manager_user_ids(db)
    if prefer_id and prefer_id not in targets:
        targets = [prefer_id] + targets
    if not targets:
        return
    for uid in targets:
        notify(
            db,
            user_id=uid,
            ntype="pr_payment",
            title=title,
            body=body,
            entity_type="pr",
            entity_id=entity_id,
        )


def _pr_procurement_user_id(db: Session, pr_id: uuid.UUID) -> uuid.UUID | None:
    inst = approvals.latest_instance(db, "pr", pr_id)
    if not inst:
        return None
    for task in inst.tasks:
        if task.step_key == "procurement" and task.assignee_id:
            return task.assignee_id
    return None


def _can_manage(db: Session, user: dict[str, Any], row: PurchaseRequisition) -> bool:
    """Кто ведёт платежи/логистику по PR: назначенный закупщик (после утверждения) или admin/management."""
    if row.status not in {"approved"}:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    proc_id = _pr_procurement_user_id(db, row.id)
    return proc_id is not None and str(proc_id) == user["id"]


def _can_attach_receipt(db: Session, user: dict[str, Any], payment: PrPayment) -> bool:
    """Скан оплаты грузит офис-менеджер (не главбух)."""
    if user.get("role") in {"admin", "management"}:
        return True
    return is_office_manager_user(db, uuid.UUID(user["id"]))


def _can_access_payments_inbox(db: Session, user: dict[str, Any]) -> bool:
    """Раздел «Платежи»: только admin/management и ОМ (старые платёжки «sent»). Бухгалтер в PR не участвует."""
    if user.get("role") in {"admin", "management"}:
        return True
    return is_office_manager_user(db, uuid.UUID(user["id"]))


def _get_pr(db: Session, pr_id: uuid.UUID) -> PurchaseRequisition:
    row = db.scalar(
        select(PurchaseRequisition)
        .where(PurchaseRequisition.id == pr_id)
        .options(
            joinedload(PurchaseRequisition.lines).joinedload(PurchaseRequisitionLine.logistics_assignee),
            joinedload(PurchaseRequisition.cost_code_row),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="PR не найден")
    return row


LOGISTICS_STATUSES = ("paid", "in_transit", "cargo_pickup", "customs", "warehouse")
LOGISTICS_LABELS = {
    "paid": "Оплачено",
    "in_transit": "В пути",
    "cargo_pickup": "Забор груза",
    "customs": "Таможня",
    "warehouse": "Склад",
}
# Пока позиция у логиста (временная ответственность).
LOGISTICS_HANDOFF_STATUSES = ("paid", "in_transit")
# После «Забор груза» статусы ведёт закупщик.
LOGISTICS_BUYER_ONLY_STATUSES = ("customs", "warehouse")
# Числовые колонки этапов: весь оплаченный объём позиции стоит в колонке текущего этапа.
LOGISTICS_BUCKET_FIELDS = {
    "in_transit": "log_qty_in_transit",
    "cargo_pickup": "log_qty_cargo_pickup",
    "customs": "log_qty_customs",
    "warehouse": "log_qty_warehouse",
}


def _parse_qty(raw: Any) -> Decimal:
    s = str(raw or "").strip().replace(",", ".")
    if not s:
        return Decimal("0")
    try:
        q = Decimal(s)
        return q if q >= 0 else Decimal("0")
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _fmt_qty(q: Decimal) -> str:
    if q == q.to_integral_value():
        return str(int(q))
    return format(q.normalize(), "f")


def _payment_line_qty(pl: PrPaymentLine) -> Decimal:
    if pl.quantity is not None:
        return _parse_qty(pl.quantity)
    if pl.line:
        return _parse_qty(pl.line.quantity)
    return Decimal("0")


def _line_qty_paid(line_id: uuid.UUID, payments: list[PrPayment]) -> Decimal:
    total = Decimal("0")
    for p in payments:
        if p.status != "paid":
            continue
        for pl in p.lines or []:
            if pl.line_id == line_id:
                total += _payment_line_qty(pl)
    return total


def _line_log_buckets(
    line: PurchaseRequisitionLine, payments: list[PrPayment]
) -> dict[str, Decimal]:
    """Оплаченный объём едет по этапам целиком, поэтому стоит в корзине текущего этапа."""
    paid = _line_qty_paid(line.id, payments)
    buckets = {status: Decimal("0") for status in LOGISTICS_BUCKET_FIELDS}
    status = line.logistics_status
    if paid > 0 and status in buckets:
        buckets[status] = paid
    return buckets


def _line_qty_at_paid(line: PurchaseRequisitionLine, payments: list[PrPayment]) -> Decimal:
    """Оплаченный объём, который ещё не ушёл дальше этапа «Оплачено»."""
    status = line.logistics_status
    if status and status != "paid":
        return Decimal("0")
    return _line_qty_paid(line.id, payments)


def _sync_logistics_buckets(line: PurchaseRequisitionLine, payments: list[PrPayment]) -> bool:
    """Приводим числовые колонки этапов к статусу позиции. True — если что-то поменяли."""
    buckets = _line_log_buckets(line, payments)
    changed = False
    for status, field in LOGISTICS_BUCKET_FIELDS.items():
        if _parse_qty(getattr(line, field)) != buckets[status]:
            setattr(line, field, float(buckets[status]))
            changed = True
    return changed


def _line_qty_summary(line: PurchaseRequisitionLine, payments: list[PrPayment]) -> dict[str, Any]:
    ordered = _parse_qty(line.quantity)
    paid = _line_qty_paid(line.id, payments)
    buckets = _line_log_buckets(line, payments)
    at_paid = _line_qty_at_paid(line, payments)
    unpaid = ordered - paid if ordered > paid else Decimal("0")
    return {
        "ordered": _fmt_qty(ordered),
        "paid": _fmt_qty(paid),
        "unpaid": _fmt_qty(unpaid),
        "at_paid": _fmt_qty(at_paid),
        "in_transit": _fmt_qty(buckets["in_transit"]),
        "cargo_pickup": _fmt_qty(buckets["cargo_pickup"]),
        "customs": _fmt_qty(buckets["customs"]),
        "warehouse": _fmt_qty(buckets["warehouse"]),
        "ordered_num": ordered,
        "paid_num": paid,
        "unpaid_num": unpaid,
        "warehouse_num": buckets["warehouse"],
        "is_fully_paid": ordered > 0 and paid >= ordered,
        "is_partially_paid": paid > 0 and (ordered == 0 or paid < ordered),
    }


def _payment_status_from_qty(summary: dict[str, Any]) -> str:
    paid = summary["paid_num"]
    ordered = summary["ordered_num"]
    if paid <= 0:
        return "open"
    if ordered > 0 and paid < ordered:
        return "partial"
    return "paid"


def _derive_logistics_status(line: PurchaseRequisitionLine, payments: list[PrPayment]) -> str | None:
    """Этап позиции: оплаченный объём двигается целиком, этап хранится в logistics_status."""
    if _line_qty_paid(line.id, payments) <= 0:
        return None
    status = line.logistics_status
    return status if status in LOGISTICS_STATUSES else "paid"


def _logistics_qty_breakdown_text(summary: dict[str, Any]) -> str:
    parts: list[str] = []
    if _parse_qty(summary["unpaid"]) > 0:
        parts.append(f"не оплачено {summary['unpaid']}")
    if _parse_qty(summary["at_paid"]) > 0:
        parts.append(f"оплачено {summary['at_paid']}")
    if _parse_qty(summary["in_transit"]) > 0:
        parts.append(f"в пути {summary['in_transit']}")
    if _parse_qty(summary["cargo_pickup"]) > 0:
        parts.append(f"забор {summary['cargo_pickup']}")
    if _parse_qty(summary["customs"]) > 0:
        parts.append(f"таможня {summary['customs']}")
    if _parse_qty(summary["warehouse"]) > 0:
        parts.append(f"склад {summary['warehouse']}")
    return " · ".join(parts)


def _is_adminish(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"}


def _line_can_assign_logistics(
    db: Session, user: dict[str, Any], row: PurchaseRequisition, line: PurchaseRequisitionLine
) -> bool:
    """Закупщик назначает логиста, пока статус оплачено / в пути."""
    if row.status != "approved" or not line.logistics_status:
        return False
    if line.logistics_status not in LOGISTICS_HANDOFF_STATUSES:
        return False
    return _is_adminish(user) or _can_manage(db, user, row)


def _line_can_edit_logistics(
    db: Session, user: dict[str, Any], row: PurchaseRequisition, line: PurchaseRequisitionLine
) -> bool:
    """До забора — только назначенный логист; после — закупщик PR."""
    if row.status not in {"approved", "closed"}:
        return False
    if not line.logistics_status:
        return False
    if row.status == "closed":
        return False
    if _is_adminish(user):
        return True
    uid = uuid.UUID(user["id"])
    status = line.logistics_status
    if status in LOGISTICS_HANDOFF_STATUSES:
        return line.logistics_assignee_id is not None and line.logistics_assignee_id == uid
    # cargo_pickup / customs / warehouse — закупщик
    return _can_manage(db, user, row)


def _add_working_days(start: date, days: int) -> date:
    """Прибавить N рабочих дней (пн–пт), days >= 0."""
    if days <= 0:
        return start
    cur = start
    left = days
    while left > 0:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            left -= 1
    return cur


def _working_days_between(start: date, end: date) -> int:
    """Сколько рабочих дней осталось от start (включительно не считая start) до end включительно? 
    Остаток таймера: рабочие дни строго после сегодня до due (due − today по рабочим)."""
    if end <= start:
        return 0 if end == start else (end - start).days  # отрицательное = просрочка в календарных для простоты
    # Считаем рабочие дни от start+1 до end inclusive
    cur = start
    count = 0
    while cur < end:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            count += 1
    return count


def _remaining_timer_days(due: date | None, *, active: bool) -> int | None:
    if not active or due is None:
        return None
    today = date.today()
    if due < today:
        # Просрочка: отрицательное число календарных дней
        return (due - today).days
    if due == today:
        return 0
    return _working_days_between(today, due)


def _line_payment_status_map(
    payments: list[PrPayment], lines: list[PurchaseRequisitionLine] | None = None
) -> dict[uuid.UUID, dict[str, Any]]:
    """По каждой позиции: open / partial / sent / paid."""
    if lines is None:
        seen: dict[uuid.UUID, PurchaseRequisitionLine] = {}
        for p in payments:
            for pl in p.lines or []:
                if pl.line and pl.line_id not in seen:
                    seen[pl.line_id] = pl.line
        lines = list(seen.values())
    by_line: dict[uuid.UUID, dict[str, Any]] = {}
    line_by_id = {l.id: l for l in lines}
    for p in sorted(payments, key=lambda x: (0 if x.status == "paid" else 1, x.created_at or _now())):
        for pl in p.lines or []:
            lid = pl.line_id
            line = line_by_id.get(lid)
            if not line:
                continue
            summary = _line_qty_summary(line, payments)
            if p.status == "paid":
                status = _payment_status_from_qty(summary)
            else:
                status = "sent" if summary["paid_num"] <= 0 else _payment_status_from_qty(summary)
            prev = by_line.get(lid)
            if prev and prev.get("status") == "paid":
                continue
            by_line[lid] = {
                "status": status,
                "payment_id": str(p.id),
                "payment_status": p.status,
                "qty": summary,
            }
    for line in lines:
        if line.id in by_line:
            continue
        summary = _line_qty_summary(line, payments)
        status = _payment_status_from_qty(summary)
        if status != "open":
            by_line[line.id] = {"status": status, "payment_id": None, "payment_status": None, "qty": summary}
    return by_line


def _logistics_dict(
    db: Session,
    user: dict[str, Any],
    row: PurchaseRequisition,
    line: PurchaseRequisitionLine,
    payments: list[PrPayment],
) -> dict[str, Any] | None:
    summary = _line_qty_summary(line, payments)
    if summary["paid_num"] <= 0:
        return None
    status = line.logistics_status or _derive_logistics_status(line, payments)
    if not status:
        return None
    active_timer = status == "in_transit"
    days_left = _remaining_timer_days(line.logistics_due_date, active=active_timer)
    assignee = getattr(line, "logistics_assignee", None)
    if assignee is None and line.logistics_assignee_id:
        assignee = db.get(User, line.logistics_assignee_id)
    return {
        "status": status,
        "status_label": LOGISTICS_LABELS.get(status, status),
        "due_date": line.logistics_due_date.isoformat() if line.logistics_due_date else None,
        "eta_days": line.logistics_eta_days,
        "delivery_days_after_payment": line.delivery_days_after_payment,
        "days_left": days_left,
        "timer_active": active_timer and line.logistics_due_date is not None,
        "overdue": bool(active_timer and days_left is not None and days_left < 0),
        "assignee_id": str(line.logistics_assignee_id) if line.logistics_assignee_id else None,
        "assignee": _user_brief(assignee),
        "needs_assignee": status in LOGISTICS_HANDOFF_STATUSES and not line.logistics_assignee_id,
        "can_assign": _line_can_assign_logistics(db, user, row, line),
        "can_edit": _line_can_edit_logistics(db, user, row, line),
        "qty": summary,
        "qty_breakdown": _logistics_qty_breakdown_text(summary),
    }


def _line_dict(
    db: Session,
    user: dict[str, Any],
    row: PurchaseRequisition,
    line: PurchaseRequisitionLine,
    pay_info: dict[str, Any] | None = None,
    payments: list[PrPayment] | None = None,
) -> dict[str, Any]:
    payments = payments or []
    qty = (pay_info or {}).get("qty") or _line_qty_summary(line, payments)
    status = (pay_info or {}).get("status") or _payment_status_from_qty(qty)
    kp = line.kp_status or "none"
    remaining = qty["unpaid_num"] if qty["ordered_num"] > 0 else Decimal("1")
    can_select = (
        remaining > 0
        and kp in {"approved", "skipped"}
        and status in {"open", "partial"}
    )
    return {
        "id": str(line.id),
        "item_name": line.item_name,
        "specification": line.specification,
        "unit": line.unit,
        "quantity": line.quantity,
        "product_url": line.product_url or "",
        "procurement_comment": line.procurement_comment or "",
        "kp_status": kp,
        "payment_status": status,
        "payment_id": (pay_info or {}).get("payment_id"),
        "delivery_days_after_payment": line.delivery_days_after_payment,
        "qty": qty,
        "qty_remaining": _fmt_qty(remaining if remaining > 0 else Decimal("0")),
        "can_select": can_select,
        "logistics": _logistics_dict(db, user, row, line, payments),
    }


def _file_info(payment_id: uuid.UUID, kind: str, name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    return {
        "id": f"legacy-{kind}",
        "name": name,
        "size": 0,
        "kind": kind,
        "url": f"/api/pr/payments/{payment_id}/files/{kind}/{uuid.UUID(int=0)}",
    }


def _payment_attachment_dict(payment_id: uuid.UUID, att: PrPaymentAttachment) -> dict[str, Any]:
    return {
        "id": str(att.id),
        "name": att.name,
        "size": int(att.size or 0),
        "kind": att.kind,
        "url": f"/api/pr/payments/{payment_id}/files/{att.kind}/{att.id}",
    }


def _can_view_payment_docs(db: Session, user: dict[str, Any], p: PrPayment) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if _can_attach_receipt(db, user, p):
        return True
    row = p.requisition or db.get(PurchaseRequisition, p.requisition_id)
    if not row:
        return False
    return _can_manage(db, user, row)


def _payment_dict(db: Session, user: dict[str, Any], p: PrPayment) -> dict[str, Any]:
    payment_files = [_payment_attachment_dict(p.id, a) for a in (p.attachments or []) if a.kind == "payment"]
    contract_files = [_payment_attachment_dict(p.id, a) for a in (p.attachments or []) if a.kind == "contract"]
    receipt_files = [_payment_attachment_dict(p.id, a) for a in (p.attachments or []) if a.kind == "receipt"]
    if not payment_files and p.payment_name:
        payment_files = [_file_info(p.id, "payment", p.payment_name)]
    if not contract_files and p.contract_name:
        contract_files = [_file_info(p.id, "contract", p.contract_name)]
    if not receipt_files and p.receipt_name:
        receipt_files = [_file_info(p.id, "receipt", p.receipt_name)]
    can_view_docs = _can_view_payment_docs(db, user, p)
    if not can_view_docs:
        payment_files = []
        contract_files = []
        receipt_files = []
    return {
        "id": str(p.id),
        "requisition_id": str(p.requisition_id),
        "pr_number": f"P-{p.requisition.number}" if p.requisition else None,
        "partner_id": str(p.partner_id) if p.partner_id else None,
        "partner_name": p.partner.name if getattr(p, "partner", None) else "",
        "status": p.status,
        "comment": (p.comment or "") if can_view_docs else "",
        "created_by": _user_brief(p.created_by),
        "accountant": _user_brief(p.accountant),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "receipt_at": p.receipt_at.isoformat() if p.receipt_at else None,
        "payment_file": payment_files[0] if payment_files else None,
        "contract_file": contract_files[0] if contract_files else None,
        "receipt_file": receipt_files[0] if receipt_files else None,
        "payment_files": payment_files,
        "contract_files": contract_files,
        "receipt_files": receipt_files,
        "lines": [
            {
                "id": str(pl.line.id),
                "item_name": pl.line.item_name,
                "unit": pl.line.unit,
                "quantity": pl.line.quantity,
                "pay_quantity": _fmt_qty(_payment_line_qty(pl)),
                "procurement_comment": (pl.line.procurement_comment or "") if can_view_docs else "",
            }
            for pl in sorted(p.lines, key=lambda x: (x.line.sort_order if x.line else 0))
            if pl.line
        ],
        "can_attach_receipt": can_view_docs and p.status != "paid" and _can_attach_receipt(db, user, p),
    }


def _load_payments(db: Session, pr_id: uuid.UUID) -> list[PrPayment]:
    return db.scalars(
        select(PrPayment)
        .where(PrPayment.requisition_id == pr_id)
        .options(
            joinedload(PrPayment.requisition),
            joinedload(PrPayment.partner),
            joinedload(PrPayment.created_by),
            joinedload(PrPayment.accountant),
            selectinload(PrPayment.attachments),
            selectinload(PrPayment.lines).joinedload(PrPaymentLine.line),
        )
        .order_by(PrPayment.created_at.desc())
    ).unique().all()


def payments_view(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not prs._can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    can_manage = _can_manage(db, user, row)
    payments = _load_payments(db, pr_id)
    status_map = _line_payment_status_map(payments, list(row.lines))
    # Хил существующим оплаченным позициям без логистики (чек уже был раньше).
    healed = False
    for line in row.lines:
        info = status_map.get(line.id)
        summary = info.get("qty") if info else _line_qty_summary(line, payments)
        if summary["paid_num"] > 0 and not line.logistics_status:
            line.logistics_status = "paid"
            healed = True
        # Старые позиции могли остаться с рассинхроном «этап ↔ количество».
        if _sync_logistics_buckets(line, payments):
            healed = True
    if healed:
        db.commit()
        row = _get_pr(db, pr_id)
    lines_out = [
        _line_dict(db, user, row, l, status_map.get(l.id), payments)
        for l in sorted(row.lines, key=lambda x: x.sort_order)
    ]
    open_count = sum(1 for l in lines_out if l["payment_status"] == "open")
    partial_count = sum(1 for l in lines_out if l["payment_status"] == "partial")
    sent_count = sum(1 for l in lines_out if l["payment_status"] == "sent")
    paid_count = sum(1 for l in lines_out if l["payment_status"] == "paid")
    units_ordered = sum((_line_qty_summary(l, payments)["ordered_num"] for l in row.lines), Decimal("0"))
    units_paid = sum((_line_qty_summary(l, payments)["paid_num"] for l in row.lines), Decimal("0"))
    units_warehouse = sum((_line_log_buckets(l, payments)["warehouse"] for l in row.lines), Decimal("0"))
    logistics_lines = [l for l in lines_out if l.get("logistics")]
    any_can_assign = any((l.get("logistics") or {}).get("can_assign") for l in logistics_lines)
    any_can_edit = any((l.get("logistics") or {}).get("can_edit") for l in logistics_lines)
    close_state = _pr_close_state(db, row, payments)
    return {
        "pr_id": str(row.id),
        "pr_number": prs.display_pr_number(row.number),
        "request_no": row.request_no or row.number or "",
        "cost_code": row.cost_code or "",
        "cost_code_title": (row.cost_code_row.title if getattr(row, "cost_code_row", None) else "") or "",
        "pr_status": row.status,
        "can_manage": can_manage,
        "can_set_request_no": False,
        "is_closed": row.status == "closed",
        "is_accountant": is_accountant_user(db, uuid.UUID(user["id"])),
        "is_office_manager": is_office_manager_user(db, uuid.UUID(user["id"])),
        "summary": {
            "total": len(lines_out),
            "open": open_count,
            "partial": partial_count,
            "sent": sent_count,
            "paid": paid_count,
            "units_ordered": _fmt_qty(units_ordered),
            "units_paid": _fmt_qty(units_paid),
            "units_warehouse": _fmt_qty(units_warehouse),
        },
        "logistics_statuses": [{"value": k, "label": v} for k, v in LOGISTICS_LABELS.items()],
        "logistics_candidates": prs.list_logistics_assignee_candidates(db) if (can_manage or any_can_assign) else [],
        "lines": lines_out,
        "logistics_lines": logistics_lines,
        "can_edit_any_logistics": any_can_edit,
        "can_assign_any_logistics": any_can_assign,
        "can_close": (
            row.status == "approved"
            and close_state["paid_delivered"]
            and (can_manage or _is_adminish(user))
        ),
        "close_unpaid_units": _fmt_qty(close_state["unpaid_units"]),
        "close_pending": close_state["pending"][:5],
        "payments": [_payment_dict(db, user, p) for p in payments],
    }


def save_procurement_comments(
    db: Session, user: dict[str, Any], pr_id: uuid.UUID, items: list[dict[str, Any]]
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_manage(db, user, row):
        raise HTTPException(status_code=403, detail="Только закупщик по этому PR может вести комментарии")
    by_id = {str(l.id): l for l in row.lines}
    for item in items or []:
        line = by_id.get(str(item.get("line_id")))
        if not line:
            continue
        line.procurement_comment = (item.get("comment") or "").strip()[:2000] or None
    db.commit()
    return payments_view(db, user, pr_id)


def _save_file(payment_id: uuid.UUID, file: UploadFile, label: str) -> tuple[str, str, int]:
    dest = PAYMENT_DIR / str(payment_id)
    path, original_name, _mime, size = save_validated_upload(file, dest, max_bytes=PAYMENT_MAX_BYTES)
    if path.suffix.lower() not in PAYMENT_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail=f"{label}: допустимы PDF, Word, Excel или изображение")
    rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    return rel, (original_name or path.name)[:256], int(size or 0)


def _add_payment_attachment(
    db: Session, payment_id: uuid.UUID, kind: str, file: UploadFile, label: str
) -> PrPaymentAttachment:
    rel, name, size = _save_file(payment_id, file, label)
    att = PrPaymentAttachment(payment_id=payment_id, kind=kind, path=rel, name=name, size=size)
    db.add(att)
    db.flush()
    return att


def create_payment(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    *,
    line_ids: list[uuid.UUID],
    line_quantities: dict[str, str] | None = None,
    partner_id: uuid.UUID | None,
    comment: str,
    payment_files: list[UploadFile],
    contract_files: list[UploadFile],
) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_manage(db, user, row):
        raise HTTPException(status_code=403, detail="Только назначенный закупщик может отправлять платёжки")
    if row.status == "closed":
        raise HTTPException(status_code=400, detail="PR закрыта — новые оплаты не принимаются")
    payment_files = [f for f in (payment_files or []) if f is not None and getattr(f, "filename", None)]
    contract_files = [f for f in (contract_files or []) if f is not None and getattr(f, "filename", None)]
    if not payment_files:
        raise HTTPException(status_code=400, detail="Прикрепите файл оплаты")
    if partner_id is not None and not db.get(Partner, partner_id):
        raise HTTPException(status_code=404, detail="Партнер не найден")
    valid_line_ids = {l.id for l in row.lines}
    chosen = [lid for lid in line_ids if lid in valid_line_ids]
    if not chosen:
        raise HTTPException(status_code=400, detail="Выберите хотя бы одну позицию для платёжки")

    by_id = {l.id: l for l in row.lines}
    not_ready = [
        by_id[lid].item_name
        for lid in chosen
        if (by_id[lid].kp_status or "none") not in {"approved", "skipped"}
    ]
    if not_ready:
        raise HTTPException(
            status_code=400,
            detail="Сначала согласуйте ТС или отметьте «Без ТС»: " + ", ".join(not_ready[:5]),
        )

    # Позиция может оплачиваться частями, пока не закрыт весь заказанный объём.
    existing = _load_payments(db, pr_id)
    already = _line_payment_status_map(existing, list(row.lines))
    line_quantities = line_quantities or {}
    qty_errors: list[str] = []
    payment_lines: list[tuple[uuid.UUID, Decimal]] = []
    for lid in chosen:
        line = by_id.get(lid)
        if not line:
            continue
        summary = already.get(lid, {}).get("qty") or _line_qty_summary(line, existing)
        remaining = summary["unpaid_num"] if summary["ordered_num"] > 0 else Decimal("1")
        if remaining <= 0:
            qty_errors.append(f"{line.item_name}: уже полностью оплачено")
            continue
        raw_qty = line_quantities.get(str(lid)) or line_quantities.get(lid)
        pay_qty = _parse_qty(raw_qty) if raw_qty not in (None, "") else remaining
        if pay_qty <= 0:
            qty_errors.append(f"{line.item_name}: укажите количество больше 0")
            continue
        if summary["ordered_num"] > 0 and pay_qty > remaining:
            qty_errors.append(
                f"{line.item_name}: максимум {_fmt_qty(remaining)} {line.unit or 'шт.'}"
            )
            continue
        payment_lines.append((lid, pay_qty))
    if qty_errors:
        raise HTTPException(status_code=400, detail="; ".join(qty_errors[:5]))
    if not payment_lines:
        raise HTTPException(status_code=400, detail="Нет позиций для оплаты с указанным количеством")

    payment = PrPayment(
        requisition_id=row.id,
        partner_id=partner_id,
        created_by_id=uuid.UUID(user["id"]),
        accountant_id=None,
        comment=(comment or "").strip()[:2000] or None,
        status="paid",
        payment_path="",
        payment_name="",
        receipt_at=_now(),
    )
    db.add(payment)
    db.flush()

    first_payment = _add_payment_attachment(db, payment.id, "payment", payment_files[0], "Платёжка")
    payment.payment_path = first_payment.path
    payment.payment_name = first_payment.name
    for file in payment_files[1:]:
        _add_payment_attachment(db, payment.id, "payment", file, "Платёжка")
    if contract_files:
        first_contract = _add_payment_attachment(db, payment.id, "contract", contract_files[0], "Договор")
        payment.contract_path = first_contract.path
        payment.contract_name = first_contract.name
        for file in contract_files[1:]:
            _add_payment_attachment(db, payment.id, "contract", file, "Договор")
    for lid, pay_qty in payment_lines:
        db.add(PrPaymentLine(payment_id=payment.id, line_id=lid, quantity=float(pay_qty)))
        line = by_id.get(lid)
        if line and not line.logistics_status:
            line.logistics_status = "paid"

    notify(
        db,
        user_id=uuid.UUID(user["id"]),
        ntype="pr_payment",
        title=f"PR P-{row.number}: оплачено",
        body=f"Файл оплаты загружен ({len(payment_lines)} поз.). Назначьте ответственного по логистике.",
        entity_type="pr",
        entity_id=str(row.id),
    )
    if row.creator_id and str(row.creator_id) != user["id"]:
        notify(
            db,
            user_id=row.creator_id,
            ntype="pr_payment",
            title=f"PR P-{row.number}: оплачено",
            body="Закупщик загрузил файл оплаты от бухгалтерии. Позиции перешли в доставку.",
            entity_type="pr",
            entity_id=str(row.id),
        )
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    for att in db.scalars(select(PrPaymentAttachment).where(PrPaymentAttachment.payment_id == payment.id)).all():
        schedule_ingest(att.id, ROOT_DIR / att.path, att.name, row.number)
    return payments_view(db, user, pr_id)


def _get_payment(db: Session, payment_id: uuid.UUID) -> PrPayment:
    p = db.scalar(
        select(PrPayment)
        .where(PrPayment.id == payment_id)
        .options(
            joinedload(PrPayment.requisition),
            joinedload(PrPayment.created_by),
            joinedload(PrPayment.accountant),
            selectinload(PrPayment.attachments),
            selectinload(PrPayment.lines).joinedload(PrPaymentLine.line),
        )
    )
    if not p:
        raise HTTPException(status_code=404, detail="Платёжка не найдена")
    return p


def attach_receipt(
    db: Session, user: dict[str, Any], payment_id: uuid.UUID, receipt_files: list[UploadFile]
) -> dict[str, Any]:
    p = _get_payment(db, payment_id)
    if not _can_attach_receipt(db, user, p):
        raise HTTPException(status_code=403, detail="Скан оплаты может прикрепить только офис-менеджер")
    receipt_files = [f for f in (receipt_files or []) if f is not None and getattr(f, "filename", None)]
    if not receipt_files:
        raise HTTPException(status_code=400, detail="Прикрепите файл(ы) скана оплаты")
    first_receipt = _add_payment_attachment(db, p.id, "receipt", receipt_files[0], "Чек")
    if not p.receipt_path:
        p.receipt_path = first_receipt.path
        p.receipt_name = first_receipt.name
    for file in receipt_files[1:]:
        _add_payment_attachment(db, p.id, "receipt", file, "Чек")
    p.status = "paid"
    p.receipt_at = _now()
    p.updated_at = _now()
    # Следующая ступень: позиции переходят в логистику со статусом «Оплачено».
    for pl in p.lines or []:
        line = pl.line or db.get(PurchaseRequisitionLine, pl.line_id)
        if line and not line.logistics_status:
            line.logistics_status = "paid"
    notify(
        db,
        user_id=p.created_by_id,
        ntype="pr_payment",
        title=f"{('P-' + p.requisition.number) if p.requisition else 'PR'}: оплата подтверждена",
        body="Офис-менеджер загрузил скан оплаты. Назначьте ответственного по логистике по оплаченным позициям.",
        entity_type="pr",
        entity_id=str(p.requisition_id),
    )
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    for att in db.scalars(select(PrPaymentAttachment).where(PrPaymentAttachment.payment_id == p.id, PrPaymentAttachment.kind == "receipt")).all():
        number = p.requisition.number if p.requisition else ""
        schedule_ingest(att.id, ROOT_DIR / att.path, att.name, number)
    return _payment_dict(db, user, _get_payment(db, payment_id))


def assign_logistics(
    db: Session, user: dict[str, Any], pr_id: uuid.UUID, items: list[dict[str, Any]]
) -> dict[str, Any]:
    """Закупщик назначает временного ответственного по логистике на позицию."""
    row = _get_pr(db, pr_id)
    by_id = {str(l.id): l for l in row.lines}
    notified: set[uuid.UUID] = set()
    for item in items or []:
        line = by_id.get(str(item.get("line_id")))
        if not line:
            continue
        if not _line_can_assign_logistics(db, user, row, line):
            raise HTTPException(
                status_code=403,
                detail="Назначить логиста может только закупщик по этому PR (статус «Оплачено» / «В пути»)",
            )
        raw = item.get("assignee_id")
        if not raw:
            raise HTTPException(status_code=400, detail="Выберите ответственного по логистике")
        try:
            assignee_id = uuid.UUID(str(raw))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный пользователь") from exc
        if not prs.is_logistics_assignee_candidate_id(db, assignee_id):
            raise HTTPException(
                status_code=400,
                detail="Ответственный должен быть из закупа или логистики",
            )
        prev = line.logistics_assignee_id
        line.logistics_assignee_id = assignee_id
        if assignee_id != prev and assignee_id not in notified:
            notify(
                db,
                user_id=assignee_id,
                ntype="pr_payment",
                title=f"PR P-{row.number}: логистика",
                body=f"Вам передана позиция «{line.item_name}» (оплачено / в пути). Ведите статусы до «Забор груза».",
                entity_type="pr",
                entity_id=str(row.id),
            )
            notified.add(assignee_id)
    db.commit()
    return payments_view(db, user, pr_id)


def update_logistics(
    db: Session, user: dict[str, Any], pr_id: uuid.UUID, items: list[dict[str, Any]]
) -> dict[str, Any]:
    """Смена статуса/срока: до забора — логист, после — закупщик."""
    row = _get_pr(db, pr_id)
    payments = _load_payments(db, pr_id)
    by_id = {str(l.id): l for l in row.lines}
    today = date.today()
    buyer_id = _pr_procurement_user_id(db, row.id)
    returned_to_buyer: list[str] = []
    for item in items or []:
        line = by_id.get(str(item.get("line_id")))
        if not line or not line.logistics_status:
            continue
        if not _line_can_edit_logistics(db, user, row, line):
            raise HTTPException(
                status_code=403,
                detail="Нет права менять логистику по этой позиции",
            )
        old_status = line.logistics_status
        new_status = old_status
        _sync_logistics_buckets(line, payments)
        if "status" in item and item["status"] is not None:
            new_status = str(item["status"]).strip()
            if new_status not in LOGISTICS_STATUSES:
                raise HTTPException(status_code=400, detail=f"Некорректный статус: {new_status}")
            # Без назначенного логиста нельзя уйти с «Оплачено».
            if new_status != "paid" and old_status == "paid" and not line.logistics_assignee_id:
                raise HTTPException(
                    status_code=400,
                    detail="Сначала назначьте ответственного по логистике",
                )
            # Логист ведёт только до забора включительно.
            if (
                not _is_adminish(user)
                and line.logistics_assignee_id
                and str(line.logistics_assignee_id) == user["id"]
                and old_status in LOGISTICS_HANDOFF_STATUSES
                and new_status in LOGISTICS_BUYER_ONLY_STATUSES
            ):
                raise HTTPException(
                    status_code=400,
                    detail="После «Забор груза» статусы ведёт закупщик. Поставьте «Забор груза».",
                )
            # Закупщик после возврата не откатывает в handoff без повторного назначения (можно, но сбросим assignee).
            if new_status in LOGISTICS_HANDOFF_STATUSES and old_status not in LOGISTICS_HANDOFF_STATUSES:
                # Откат назад — только admin; иначе запрет
                if not _is_adminish(user):
                    raise HTTPException(
                        status_code=400,
                        detail="Нельзя вернуть статус назад на «Оплачено» / «В пути»",
                    )
            # Количество задаётся только при оплате: оплаченный объём едет по этапам целиком.
            line.logistics_status = new_status
            _sync_logistics_buckets(line, payments)
            if new_status == "cargo_pickup" and old_status in LOGISTICS_HANDOFF_STATUSES:
                line.logistics_assignee_id = None
                returned_to_buyer.append(line.item_name)
            elif new_status in LOGISTICS_BUYER_ONLY_STATUSES:
                line.logistics_assignee_id = None
        # Срок: при переходе на «В пути» — из обещания КП (delivery_days_after_payment),
        # если в запросе не передали working_days/due_date явно.
        has_explicit_days = (
            item.get("working_days") is not None and str(item.get("working_days")).strip() != ""
        )
        has_explicit_due = bool(item.get("due_date"))
        entering_transit = new_status == "in_transit" and old_status != "in_transit"
        if entering_transit and not has_explicit_days and not has_explicit_due:
            promised = line.delivery_days_after_payment
            if promised is not None and int(promised) >= 0:
                item = {**item, "working_days": int(promised)}
                has_explicit_days = True
        if has_explicit_days:
            try:
                n = int(item["working_days"])
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Некорректное число рабочих дней") from exc
            if n < 0 or n > 365:
                raise HTTPException(status_code=400, detail="Рабочие дни: от 0 до 365")
            line.logistics_eta_days = n
            line.logistics_due_date = _add_working_days(today, n)
            line.logistics_reminder_sent_at = None
        elif has_explicit_due:
            raw = str(item["due_date"]).strip()[:10]
            try:
                due = date.fromisoformat(raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Некорректная дата") from exc
            line.logistics_due_date = due
            line.logistics_eta_days = _working_days_between(today, due) if due > today else 0
            line.logistics_reminder_sent_at = None
        if entering_transit and not line.logistics_due_date:
            raise HTTPException(
                status_code=400,
                detail=(
                    f'Для «{line.item_name}» укажите срок доставки или задайте его в КП '
                    "(раб. дни после оплаты)"
                ),
            )
    if returned_to_buyer and buyer_id:
        names = ", ".join(returned_to_buyer[:5])
        more = f" и ещё {len(returned_to_buyer) - 5}" if len(returned_to_buyer) > 5 else ""
        notify(
            db,
            user_id=buyer_id,
            ntype="pr_payment",
            title=f"PR P-{row.number}: забор груза",
            body=f"Позиции вернулись к вам после «Забор груза»: {names}{more}. Ведите дальше (таможня / склад).",
            entity_type="pr",
            entity_id=str(row.id),
        )
    closed_now = _maybe_close_pr_if_all_warehouse(db, row)
    db.commit()
    view = payments_view(db, user, pr_id)
    if closed_now:
        view["pr_just_closed"] = True
    return view


def _pr_close_state(
    db: Session, row: PurchaseRequisition, payments: list[PrPayment] | None = None
) -> dict[str, Any]:
    """Готовность PR к закрытию: весь оплаченный объём на складе и сколько осталось не оплачено."""
    payments = _load_payments(db, row.id) if payments is None else payments
    paid_lines = 0
    pending: list[str] = []
    unpaid_units = Decimal("0")
    for line in row.lines or []:
        summary = _line_qty_summary(line, payments)
        if summary["paid_num"] > 0:
            paid_lines += 1
            if line.logistics_status != "warehouse":
                pending.append(line.item_name)
        unpaid_units += summary["unpaid_num"]
    return {
        "has_paid": paid_lines > 0,
        "pending": pending,
        "unpaid_units": unpaid_units,
        "paid_delivered": paid_lines > 0 and not pending,
    }


def _close_pr_row(db: Session, row: PurchaseRequisition, body: str) -> None:
    row.status = "closed"
    row.updated_at = _now()
    # Уведомим инициатора и закупщика.
    recipients = [row.creator_id]
    proc_id = _pr_procurement_user_id(db, row.id)
    if proc_id and proc_id != row.creator_id:
        recipients.append(proc_id)
    for user_id in recipients:
        if not user_id:
            continue
        notify(
            db,
            user_id=user_id,
            ntype="pr_payment",
            title=f"PR P-{row.number}: закрыта",
            body=body,
            entity_type="pr",
            entity_id=str(row.id),
        )


def _maybe_close_pr_if_all_warehouse(db: Session, row: PurchaseRequisition) -> bool:
    """Автозакрытие: весь заказанный объём оплачен и весь оплаченный объём доехал до склада."""
    if row.status == "closed" or not (row.lines or []):
        return False
    state = _pr_close_state(db, row)
    if not state["paid_delivered"] or state["unpaid_units"] > 0:
        return False
    _close_pr_row(db, row, "Все позиции на складе — PR закрыта полностью")
    return True


def close_pr(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    """Ручное закрытие: оплаченный объём на складе, а неоплаченный остаток закупать не будут."""
    row = _get_pr(db, pr_id)
    if not (_is_adminish(user) or _can_manage(db, user, row)):
        raise HTTPException(status_code=403, detail="Закрыть PR может только закупщик по этому PR")
    if row.status == "closed":
        raise HTTPException(status_code=400, detail="PR уже закрыта")
    if row.status != "approved":
        raise HTTPException(status_code=400, detail="Закрыть можно только согласованную PR")
    state = _pr_close_state(db, row)
    if not state["has_paid"]:
        raise HTTPException(status_code=400, detail="По PR ещё нет оплаченных позиций")
    if state["pending"]:
        names = ", ".join(state["pending"][:5])
        more = f" и ещё {len(state['pending']) - 5}" if len(state["pending"]) > 5 else ""
        raise HTTPException(status_code=400, detail=f"Ещё не на складе: {names}{more}")
    body = "Оплаченный объём на складе — PR закрыта"
    if state["unpaid_units"] > 0:
        body += f". Остаток {_fmt_qty(state['unpaid_units'])} ед. закупать не будут"
    _close_pr_row(db, row, body)
    db.commit()
    return payments_view(db, user, pr_id)


def accounting_inbox(db: Session, user: dict[str, Any], *, status: str | None = None) -> list[dict[str, Any]]:
    if not _can_access_payments_inbox(db, user):
        raise HTTPException(status_code=403, detail="Раздел доступен офис-менеджеру")
    stmt = (
        select(PrPayment)
        .options(
            joinedload(PrPayment.requisition),
            joinedload(PrPayment.created_by),
            joinedload(PrPayment.accountant),
            selectinload(PrPayment.attachments),
            selectinload(PrPayment.lines).joinedload(PrPaymentLine.line),
        )
        .order_by(PrPayment.created_at.desc())
    )
    # ОМ и главбух видят все платёжки; действие attach только у ОМ (can_attach_receipt).
    if status in {"sent", "paid"}:
        stmt = stmt.where(PrPayment.status == status)
    rows = db.scalars(stmt).unique().all()
    return [_payment_dict(db, user, p) for p in rows]


def get_payment_file(
    db: Session, user: dict[str, Any], payment_id: uuid.UUID, kind: str, attachment_id: uuid.UUID
) -> tuple[Path, str]:
    if kind not in {"payment", "contract", "receipt"}:
        raise HTTPException(status_code=404, detail="Неизвестный тип файла")
    p = _get_payment(db, payment_id)
    if not _can_view_payment_docs(db, user, p):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if attachment_id.int == 0:
        rel = {"payment": p.payment_path, "contract": p.contract_path, "receipt": p.receipt_path}[kind]
        name = {"payment": p.payment_name, "contract": p.contract_name, "receipt": p.receipt_name}[kind]
    else:
        att = db.get(PrPaymentAttachment, attachment_id)
        if not att or att.payment_id != p.id or att.kind != kind:
            raise HTTPException(status_code=404, detail="Файл не прикреплён")
        rel = att.path
        name = att.name
    if not rel:
        raise HTTPException(status_code=404, detail="Файл не прикреплён")
    path = ROOT_DIR / rel
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, name or path.name
