from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from docx import Document
from docx.table import _Cell as DocxCell
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.timeutil import fmt_date_ru, to_app_tz
from backend.models.orm import PrCostCode, PrNumberSeq, PurchaseRequisition, PurchaseRequisitionLine, User
from backend.services import approval_service as approvals
from backend.services.entity_history_service import list_form_revisions
from backend.services.notification_service import notify
from backend.services.risk_hints import pr_risk_hint
from backend.user_names import format_short_name, user_name_fields

PR_TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "PR.xlsx"
PR_DOCX_TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "Заполняется инициатором.docx"
PR_LOGO_PATH = ROOT_DIR / "data" / "docs" / "wirelogo.png"
PR_PRIORITY_ALLOWED = (1, 2, 3)
PR_PRIORITY_LABELS = {
    1: "1 — высший",
    2: "2 — средний",
    3: "3 — низший",
}
SHEET_REQUISITION = 0
SHEET_ITEMS = 1
ITEMS_FIRST_ROW = 7
ITEMS_TABLE_COLS = (1, 7)  # A–G, как в шапке таблицы шаблона
_TABLE_BORDER = Border(
    left=Side(style="thin"),
    right=Side(style="thin"),
    top=Side(style="thin"),
    bottom=Side(style="thin"),
)


def _ensure_pr_logo(ws) -> None:
    """Логотип WireTech в зоне A1:A5 титульного листа."""
    logo = PR_LOGO_PATH
    if not logo.exists():
        fallback = ROOT_DIR / "logo" / "wirelogo_transparent.png"
        if fallback.exists():
            logo = fallback
        else:
            return
    try:
        from openpyxl.drawing.image import Image as XLImage
    except ImportError:
        return
    # Логотип ставится до PNG-подписей; очистка только здесь в начале выгрузки.
    ws._images = []
    img = XLImage(str(logo))
    max_w, max_h = 230, 110
    if img.width and img.height:
        ratio = min(max_w / img.width, max_h / img.height)
        img.width = int(img.width * ratio)
        img.height = int(img.height * ratio)
    img.anchor = "A1"
    ws.add_image(img)


URGENCY_DAYS_ALLOWED = (3, 7, 14, 30)
URGENCY_LABELS = {
    3: "Срочно · 3 дня",
    7: "7 дней",
    14: "14 дней",
    30: "30 дней",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "short_name": names["short_name"],
        "job_title": user.job_title or "",
    }


def next_pr_number(db: Session) -> str:
    """Глобальный номер регистра: 00043, 00044… (display P-00043). year=0 в pr_number_seq."""
    global_year = 0
    for _ in range(5):
        seq = db.scalar(select(PrNumberSeq).where(PrNumberSeq.year == global_year).with_for_update())
        if seq is None:
            try:
                with db.begin_nested():
                    db.add(PrNumberSeq(year=global_year, last_number=0))
                    db.flush()
            except Exception:
                continue
            continue
        seq.last_number += 1
        db.flush()
        return f"{seq.last_number:05d}"
    raise HTTPException(status_code=500, detail="Не удалось выделить номер PR")


def sync_pr_number_seq(db: Session) -> None:
    """Счётчик = max существующих цифровых номеров. После удаления верхний номер снова свободен."""
    numbers = db.scalars(select(PurchaseRequisition.number)).all()
    max_n = 0
    for raw in numbers:
        n = (raw or "").strip()
        if re.fullmatch(r"\d+", n):
            max_n = max(max_n, int(n))
    seq = db.scalar(select(PrNumberSeq).where(PrNumberSeq.year == 0).with_for_update())
    if seq is None:
        db.add(PrNumberSeq(year=0, last_number=max_n))
    else:
        seq.last_number = max_n
    db.flush()


def _pr_number_suffix(number: str | None) -> str:
    n = (number or "").strip()
    if not n:
        return ""
    upper = n.upper()
    if upper.startswith("PR-"):
        n = n[3:]
    elif upper.startswith("P-"):
        n = n[2:]
    digits = re.sub(r"\D", "", n)
    if digits:
        return f"{int(digits):05d}"
    return n


def display_pr_number(number: str) -> str:
    suffix = _pr_number_suffix(number)
    return f"PR-{suffix}" if suffix else ""

def _can_view(db: Session, user: dict[str, Any], row: PurchaseRequisition) -> bool:
    """Свои PR + цепочка согласования + временный логист по позициям. Admin/management — все."""
    if user.get("role") in {"management", "admin"}:
        return True
    if user["id"] == str(row.creator_id):
        return True
    uid = uuid.UUID(user["id"])
    if user_is_active_logistics_assignee(db, uid, row.id):
        return True
    return approvals.user_can_view_document(db, user, "pr", row.id)


def _can_edit(user: dict[str, Any], row: PurchaseRequisition) -> bool:
    if row.status not in {"draft", "revision"}:
        return False
    uid = str(row.creator_id)
    return user["id"] == uid or user.get("role") in {"management", "admin"}


def _is_pr_initiator(user: dict[str, Any], row: PurchaseRequisition) -> bool:
    return str(row.creator_id) == user["id"]


PR_DEFAULT_REMOVED_APPROVERS = approvals.PR_DEFAULT_REMOVED_APPROVERS


def _normalize_approval_customization(db: Session, raw: Any) -> dict[str, Any]:
    """Согласующие до офис-менеджера: проектный менеджер всегда, плюс список инициатора."""
    if raw is None:
        raw = {}
    if hasattr(raw, "model_dump"):
        raw = raw.model_dump()
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="Некорректная настройка согласующих")
    removed = list(PR_DEFAULT_REMOVED_APPROVERS)
    customs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw.get("custom_approvers") or []:
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        if not isinstance(item, dict):
            continue
        try:
            uid = uuid.UUID(str(item.get("user_id")))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный доп. согласующий") from exc
        key = str(uid)
        if key in seen:
            continue
        u = db.get(User, uid)
        if not u or not u.is_active:
            raise HTTPException(status_code=400, detail="Доп. согласующий не найден или неактивен")
        seen.add(key)
        names = user_name_fields(u)
        # В цепочке показываем должность из профиля сотрудника.
        # Клиентский job_title мог «залипнуть» от предыдущего выбора (PM → ведущий).
        profile_job = (u.job_title or "").strip()
        client_job = (str(item.get("job_title") or "").strip())
        customs.append(
            {
                "user_id": key,
                "job_title": (profile_job or client_job)[:256],
                "display_name": (str(item.get("display_name") or names["short_name"] or u.display_name or "").strip())[
                    :256
                ],
            }
        )
        if len(customs) >= 10:
            break
    return {"removed_step_keys": removed, "custom_approvers": customs}


def _approval_customization_dict(row: PurchaseRequisition) -> dict[str, Any]:
    raw = getattr(row, "approval_customization_json", None) or {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "removed_step_keys": list(PR_DEFAULT_REMOVED_APPROVERS),
        "custom_approvers": [
            {
                "user_id": str(c.get("user_id")),
                "job_title": str(c.get("job_title") or ""),
                "display_name": str(c.get("display_name") or ""),
            }
            for c in (raw.get("custom_approvers") or [])
            if isinstance(c, dict) and c.get("user_id")
        ][:10],
    }


# Генеральный директор и технический директор не выбираются непосредственным руководителем PR.
PR_MANAGER_EXCLUDED_LOGINS = frozenset({"khamzin.d", "aliyev.a"})


def list_manager_candidates(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True), User.login.notin_(PR_MANAGER_EXCLUDED_LOGINS))
        .order_by(User.display_name)
    ).all()
    return [
        {
            "id": str(u.id),
            "display_name": u.display_name,
            "first_name": names["first_name"],
            "last_name": names["last_name"],
            "short_name": names["short_name"],
            "job_title": u.job_title or "",
            "role": u.role,
        }
        for u in rows
        for names in [user_name_fields(u)]
    ]


def _is_procurement_user(user: User) -> bool:
    """Закупщик: отдел «Закуп», должность/job_title с «закуп»/procurement."""
    hints = ("закуп", "procurement")
    jt = (user.job_title or "").lower()
    if any(h in jt for h in hints):
        return True
    dept = getattr(user, "department", None)
    if dept is not None:
        code = (getattr(dept, "code", None) or "").lower()
        name = (getattr(dept, "name", None) or "").lower()
        if code == "procurement" or any(h in name for h in hints):
            return True
    pos = getattr(user, "position", None)
    if pos is not None:
        title = (getattr(pos, "title", None) or "").lower()
        if any(h in title for h in hints):
            return True
    return False


def _is_logistics_user(user: User) -> bool:
    """Логист: отдел «Логистика» или должность/job_title с «логист»."""
    hints = ("логист", "logistics")
    jt = (user.job_title or "").lower()
    if any(h in jt for h in hints):
        return True
    dept = getattr(user, "department", None)
    if dept is not None:
        code = (getattr(dept, "code", None) or "").lower()
        name = (getattr(dept, "name", None) or "").lower()
        if code == "logistics" or any(h in name for h in hints):
            return True
    pos = getattr(user, "position", None)
    if pos is not None:
        title = (getattr(pos, "title", None) or "").lower()
        if any(h in title for h in hints):
            return True
    return False


def _user_candidate_dict(u: User) -> dict[str, Any]:
    names = user_name_fields(u)
    return {
        "id": str(u.id),
        "display_name": u.display_name,
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "short_name": names["short_name"],
        "job_title": u.job_title or "",
        "role": u.role,
        "department_name": (u.department.name if u.department else "") or "",
        "is_procurement": _is_procurement_user(u),
        "is_logistics": _is_logistics_user(u),
    }


def list_procurement_candidates(db: Session) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    return [_user_candidate_dict(u) for u in rows if _is_procurement_user(u)]


def list_buyer_assignee_candidates(db: Session) -> list[dict[str, Any]]:
    """Кандидаты ответственного после техдира: все из Закуп + Логистика."""
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department), joinedload(User.position))
        .order_by(User.display_name)
    ).unique().all()
    return [
        _user_candidate_dict(u)
        for u in rows
        if _is_procurement_user(u) or _is_logistics_user(u)
    ]


def list_logistics_assignee_candidates(db: Session) -> list[dict[str, Any]]:
    """Кандидаты в ответственные по логистике: закуп + логистика."""
    return list_buyer_assignee_candidates(db)


def is_procurement_user_id(db: Session, user_id: uuid.UUID) -> bool:
    u = db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.department), joinedload(User.position))
    ).unique().first()
    return bool(u and u.is_active and _is_procurement_user(u))


def is_buyer_assignee_candidate_id(db: Session, user_id: uuid.UUID) -> bool:
    u = db.scalars(
        select(User)
        .where(User.id == user_id)
        .options(joinedload(User.department), joinedload(User.position))
    ).unique().first()
    return bool(u and u.is_active and (_is_procurement_user(u) or _is_logistics_user(u)))


def is_logistics_assignee_candidate_id(db: Session, user_id: uuid.UUID) -> bool:
    return is_buyer_assignee_candidate_id(db, user_id)

def pr_ids_for_logistics_assignee(db: Session, user_id: uuid.UUID) -> set[uuid.UUID]:
    """PR, где пользователь временно ведёт логистику (оплачено / в пути)."""
    rows = db.scalars(
        select(PurchaseRequisitionLine.requisition_id).where(
            PurchaseRequisitionLine.logistics_assignee_id == user_id,
            PurchaseRequisitionLine.logistics_status.in_(("paid", "in_transit")),
        )
    ).all()
    return set(rows)


def user_is_active_logistics_assignee(db: Session, user_id: uuid.UUID, pr_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(PurchaseRequisitionLine.id)
            .where(
                PurchaseRequisitionLine.requisition_id == pr_id,
                PurchaseRequisitionLine.logistics_assignee_id == user_id,
                PurchaseRequisitionLine.logistics_status.in_(("paid", "in_transit")),
            )
            .limit(1)
        )
        is not None
    )

def _parse_money(raw: str) -> Decimal:
    cleaned = (raw or "").strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not cleaned:
        raise InvalidOperation("empty")
    return Decimal(cleaned)


def _format_money(amount: Decimal) -> str:
    normalized = amount.quantize(Decimal("0.01"))
    if normalized == normalized.to_integral_value():
        return f"{int(normalized):,}".replace(",", " ")
    whole, frac = f"{normalized:.2f}".split(".")
    return f"{int(whole):,}".replace(",", " ") + "," + frac


def _pr_line_amount(quantity: str | None, price_to: str | None) -> Decimal | None:
    price_raw = (price_to or "").strip()
    if not price_raw:
        return None
    try:
        price = _parse_money(price_raw)
    except InvalidOperation:
        return None
    qty_raw = (quantity or "").strip()
    try:
        qty = _parse_money(qty_raw) if qty_raw else Decimal("1")
    except InvalidOperation:
        qty = Decimal("1")
    return (qty * price).quantize(Decimal("0.01"))


def _line_dict(line: PurchaseRequisitionLine) -> dict[str, Any]:
    amount = _pr_line_amount(line.quantity, line.price_to)
    return {
        "id": str(line.id),
        "sort_order": line.sort_order,
        "item_name": line.item_name,
        "specification": line.specification,
        "unit": line.unit,
        "quantity": line.quantity,
        "price_from": line.price_from or "",
        "price_to": line.price_to or "",
        "line_amount": _format_money(amount) if amount is not None else "",
        "product_url": line.product_url or "",
        "review_decision": line.review_decision or None,
        "review_comment": line.review_comment or "",
        "kp_status": line.kp_status or "none",
        "delivery_days_after_payment": line.delivery_days_after_payment,
    }


def _pr_dict(row: PurchaseRequisition) -> dict[str, Any]:
    cc = getattr(row, "cost_code_row", None)
    return {
        "id": str(row.id),
        "number": row.number,
        "display_number": display_pr_number(row.number),
        "request_no": row.request_no or row.number or "",
        "cost_code": row.cost_code or "",
        "cost_code_title": (cc.title if cc else "") or "",
        "cost_code_description": (cc.description if cc else "") or "",
        "register_comment": row.register_comment or "",
        "status": row.status,
        "buyer_sets_prices": bool(getattr(row, "buyer_sets_prices", False)),
        "request_reason": row.request_reason,
        "priority": int(row.priority or 2),
        "priority_label": PR_PRIORITY_LABELS.get(int(row.priority or 2)),
        "due_date": row.due_date.isoformat() if row.due_date else None,
        "urgency_days": row.urgency_days,
        "urgency_label": URGENCY_LABELS.get(row.urgency_days) if row.urgency_days else None,
        "creator": _user_brief(row.creator),
        "direct_manager": _user_brief(row.direct_manager),
        "lines": [_line_dict(line) for line in row.lines],
        "total_amount": _format_money(
            sum(
                (a for a in (_pr_line_amount(line.quantity, line.price_to) for line in row.lines) if a is not None),
                Decimal("0"),
            )
        )
        if row.lines
        else "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "from_register_import": bool(getattr(row, "from_register_import", False)),
        "approval_customization": _approval_customization_dict(row),
    }


def _get_pr(db: Session, pr_id: uuid.UUID) -> PurchaseRequisition:
    row = db.scalar(
        select(PurchaseRequisition)
        .where(PurchaseRequisition.id == pr_id)
        .options(
            joinedload(PurchaseRequisition.creator),
            joinedload(PurchaseRequisition.direct_manager),
            joinedload(PurchaseRequisition.lines),
            joinedload(PurchaseRequisition.cost_code_row),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="PR не найден")
    return row


def _user_pr_participation(
    inst: Any | None, uid: uuid.UUID, *, is_creator: bool
) -> dict[str, Any]:
    """Флаги участия текущего пользователя в цепочке согласования PR."""
    pending = False
    signed = False
    involved = is_creator
    pending_step = None
    if inst:
        for task in inst.tasks or []:
            if task.assignee_id != uid:
                continue
            involved = True
            if task.status == "pending":
                pending = True
                if not pending_step:
                    pending_step = task.title
            if task.decision in {"approved", "rejected", "revision"} or task.status in {
                "approved",
                "rejected",
                "revision",
            }:
                signed = True
    return {
        "is_mine": involved,
        "my_pending": pending,
        "my_signed": signed,
        "my_pending_step": pending_step,
    }


def _pr_lifecycle_phase(
    row: PurchaseRequisition,
    inst: Any | None,
    *,
    line_pay_status: dict[uuid.UUID, str] | None = None,
) -> str:
    """Текущий крупный этап PR: approval | payment | logistics | closed | rejected."""
    if row.status == "closed":
        return "closed"
    if row.status == "rejected":
        return "rejected"
    if row.status in {"draft", "in_approval", "revision"}:
        return "approval"
    approval_done = row.status == "approved" or (inst is not None and inst.status == "approved")
    if not approval_done:
        return "approval"
    lines = list(row.lines or [])
    if not lines:
        return "payment"
    pay = line_pay_status or {}
    all_paid = True
    for line in lines:
        st = pay.get(line.id)
        if not st:
            if line.logistics_status:
                st = "paid"
            else:
                st = "open"
        if st != "paid":
            all_paid = False
            break
    if all_paid:
        return "logistics"
    return "payment"


def _procurement_buyer(inst) -> tuple[uuid.UUID | None, str | None]:
    """Назначенный закупщик: исполнитель шага procurement, если он уже выбран."""
    if not inst:
        return None, None
    for task in inst.tasks or []:
        if task.step_key != "procurement" or not task.assignee_id:
            continue
        brief = _user_brief(getattr(task, "assignee", None))
        name = None
        if brief:
            name = brief.get("short_name") or brief.get("display_name")
        return task.assignee_id, name
    return None, None


def _short_names_ordered(db: Session, user_ids: list[uuid.UUID | None]) -> list[str]:
    """Уникальные short_name в порядке первого появления."""
    ordered: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for uid in user_ids:
        if not uid or uid in seen:
            continue
        seen.add(uid)
        ordered.append(uid)
    if not ordered:
        return []
    users = {
        u.id: u
        for u in db.scalars(select(User).where(User.id.in_(ordered))).all()
    }
    names: list[str] = []
    for uid in ordered:
        u = users.get(uid)
        if not u:
            continue
        fields = user_name_fields(u)
        label = (fields.get("short_name") or u.display_name or "").strip()
        if label:
            names.append(label)
    return names


def _pr_active_holder_names(
    db: Session,
    row: PurchaseRequisition,
    *,
    line_pay_status: dict[uuid.UUID, str] | None,
    phase: str,
    buyer_id: uuid.UUID | None,
    om_id: uuid.UUID | None,
) -> list[str]:
    """Кто сейчас ведёт незакрытые шаги по позициям (оплата / логистика)."""
    if phase not in {"payment", "logistics"}:
        return []
    from backend.services.pr_payment_service import (
        LOGISTICS_BUYER_ONLY_STATUSES,
        LOGISTICS_HANDOFF_STATUSES,
    )

    pay = line_pay_status or {}
    holder_ids: list[uuid.UUID | None] = []
    for line in row.lines or []:
        st = pay.get(line.id)
        if not st:
            st = "paid" if line.logistics_status else "open"
        kp = line.kp_status or "none"
        log_st = line.logistics_status or ""

        if st != "paid":
            # КП / платёжка ещё не закрыты по позиции.
            if kp == "pending":
                holder_ids.append(row.creator_id)  # инициатор согласовывает ТС
            elif kp in {"none", "rejected"}:
                holder_ids.append(buyer_id)  # закупщик готовит ТС / «Без ТС»
            elif kp in {"approved", "skipped"}:
                holder_ids.append(buyer_id)  # закупщик грузит файл оплаты
            continue

        # Оплачено → логистика
        if not log_st or log_st in LOGISTICS_HANDOFF_STATUSES:
            if line.logistics_assignee_id and log_st in LOGISTICS_HANDOFF_STATUSES:
                holder_ids.append(line.logistics_assignee_id)
            else:
                holder_ids.append(buyer_id)  # назначить логиста / старт
        elif log_st == "cargo_pickup" or log_st in LOGISTICS_BUYER_ONLY_STATUSES:
            holder_ids.append(buyer_id)

    return _short_names_ordered(db, holder_ids)


def list_prs(db: Session, user: dict[str, Any], filter_key: str = "all") -> dict[str, Any]:
    stmt = select(PurchaseRequisition).options(
        joinedload(PurchaseRequisition.creator),
        joinedload(PurchaseRequisition.direct_manager),
    )
    uid = uuid.UUID(user["id"])
    if user.get("role") not in {"management", "admin"}:
        from sqlalchemy import or_

        approval_ids = approvals.document_ids_for_user(db, user, "pr") or set()
        logistics_ids = pr_ids_for_logistics_assignee(db, uid)
        visible_ids = set(approval_ids) | logistics_ids
        if visible_ids:
            stmt = stmt.where(
                or_(PurchaseRequisition.creator_id == uid, PurchaseRequisition.id.in_(list(visible_ids)))
            )
        else:
            stmt = stmt.where(PurchaseRequisition.creator_id == uid)
    rows = db.scalars(
        stmt.order_by(PurchaseRequisition.updated_at.desc()).options(selectinload(PurchaseRequisition.lines))
    ).all()

    key = (filter_key or "all").strip().lower()
    if key not in {"all", "approval", "payment", "logistics", "closed", "rejected"}:
        # Старые значения вкладок → все
        key = "all"

    # Пакетно подтянуть статусы оплаты для утверждённых PR
    from backend.models.orm import PrPayment, PrPaymentLine
    from backend.services.pr_payment_service import (
        _line_payment_status_map,
        _office_manager_holder_id,
    )

    approved_ids = [r.id for r in rows if r.status in {"approved", "closed"}]
    pay_by_pr: dict[uuid.UUID, dict[uuid.UUID, str]] = {pid: {} for pid in approved_ids}
    if approved_ids:
        payments = db.scalars(
            select(PrPayment)
            .where(PrPayment.requisition_id.in_(approved_ids))
            .options(selectinload(PrPayment.lines))
        ).unique().all()
        by_pr_payments: dict[uuid.UUID, list] = {}
        for p in payments:
            by_pr_payments.setdefault(p.requisition_id, []).append(p)
        for pid, plist in by_pr_payments.items():
            pr_lines = next((r.lines for r in rows if r.id == pid), []) or []
            pay_by_pr[pid] = {
                lid: (info.get("status") or "open")
                for lid, info in _line_payment_status_map(plist, list(pr_lines)).items()
            }

    om_id = _office_manager_holder_id(db)
    buyer_by_pr: dict[uuid.UUID, uuid.UUID | None] = {}

    result = []
    counts = {"all": 0, "approval": 0, "payment": 0, "logistics": 0, "closed": 0, "rejected": 0}
    phase_labels = {
        "approval": "Согласование",
        "payment": "Оплата / договор",
        "logistics": "Логистика",
        "closed": "Закрыты",
        "rejected": "Отклонённые",
    }
    for r in rows:
        if not _can_view(db, user, r):
            continue
        inst = approvals.latest_instance(db, "pr", r.id)
        phase = _pr_lifecycle_phase(r, inst, line_pay_status=pay_by_pr.get(r.id))
        stage = approvals.current_stage_label(inst)
        # «Завершено» = маршрут согласования закончен, а не весь PR.
        # На этапах оплаты/логистики/закрытия показываем фазу жизненного цикла.
        if stage in {"Завершено", "Отклонено"} and phase in {"payment", "logistics", "closed", "rejected"}:
            stage = phase_labels.get(phase)
        if not stage:
            stage = phase_labels.get(phase) or {
                "draft": "Черновик",
                "in_approval": "На согласовании",
                "approved": "Утверждён",
                "rejected": "Отклонён",
                "revision": "Доработка",
                "closed": "Закрыт",
            }.get(r.status, r.status)
        flags = _user_pr_participation(inst, uid, is_creator=r.creator_id == uid)
        logistics_pending = any(
            (line.logistics_assignee_id == uid and (line.logistics_status or "") in {"paid", "in_transit"})
            for line in (r.lines or [])
        )
        if logistics_pending:
            flags["is_mine"] = True
            flags["my_pending"] = True
            if not flags["my_pending_step"]:
                flags["my_pending_step"] = "Логистика"
        counts["all"] += 1
        counts[phase] = counts.get(phase, 0) + 1

        if key != "all" and phase != key:
            continue

        buyer_id, buyer_name = _procurement_buyer(inst)
        if phase in {"payment", "logistics"}:
            buyer_by_pr[r.id] = buyer_id
        holders = _pr_active_holder_names(
            db,
            r,
            line_pay_status=pay_by_pr.get(r.id),
            phase=phase,
            buyer_id=buyer_by_pr.get(r.id),
            om_id=om_id,
        )
        risk = pr_risk_hint(
            status=r.status,
            phase=phase,
            due_date=r.due_date,
            priority=getattr(r, "priority", None),
            urgency_days=r.urgency_days,
            current_stage=stage,
            updated_at=r.updated_at,
            approval_instance=inst,
        )

        result.append(
            {
                "id": str(r.id),
                "number": r.number,
                "display_number": display_pr_number(r.number),
                "status": r.status,
                "phase": phase,
                "phase_label": phase_labels.get(phase, phase),
                "current_stage": stage,
                "creator": _user_brief(r.creator),
                "direct_manager": _user_brief(r.direct_manager),
                "lines_count": len(r.lines) if r.lines else 0,
                "priority": int(getattr(r, "priority", None) or 2),
                "urgency_days": r.urgency_days,
                "urgency_label": URGENCY_LABELS.get(r.urgency_days) if r.urgency_days else None,
                "due_date": r.due_date.isoformat() if r.due_date else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                "kind": "pr",
                "is_mine": flags["is_mine"],
                "is_initiator": r.creator_id == uid,
                "creator_id": str(r.creator_id) if r.creator_id else None,
                "buyer_id": str(buyer_id) if buyer_id else None,
                "buyer_name": buyer_name,
                "my_pending": flags["my_pending"],
                "my_signed": flags["my_signed"],
                "my_pending_step": flags["my_pending_step"],
                "active_holders": holders,
                "active_holders_label": " / ".join(holders),
                "risk": risk,
            }
        )
    return {"filter": key, "counts": counts, "items": result}


def _normalize_lines(lines: list[dict[str, Any]], *, require_price: bool = True) -> list[dict[str, Any]]:
    if not lines:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну позицию")
    normalized = []
    for i, line in enumerate(lines):
        item_name = (line.get("item_name") or "").strip()
        if not item_name:
            raise HTTPException(status_code=400, detail=f"Строка {i + 1}: укажите наименование")
        qty = str(line.get("quantity") or "").strip()
        if qty:
            try:
                Decimal(qty.replace(",", "."))
            except InvalidOperation as exc:
                raise HTTPException(status_code=400, detail=f"Строка {i + 1}: некорректное количество") from exc
        price_from = str(line.get("price_from") or "").strip()
        price_to = str(line.get("price_to") or "").strip()
        if require_price and not price_to:
            raise HTTPException(status_code=400, detail=f"Строка {i + 1}: укажите цену до")
        for label, raw in (("цена от", price_from), ("цена до", price_to)):
            if not raw:
                continue
            try:
                _parse_money(raw)
            except InvalidOperation as exc:
                raise HTTPException(status_code=400, detail=f"Строка {i + 1}: некорректная {label}") from exc
        product_url = (line.get("product_url") or "").strip()[:1024]
        normalized.append(
            {
                "sort_order": i,
                "item_name": item_name,
                "specification": (line.get("specification") or "").strip(),
                "unit": (line.get("unit") or "").strip(),
                "quantity": qty,
                "price_from": price_from,
                "price_to": price_to,
                "product_url": product_url or None,
            }
        )
    return normalized


def require_active_cost_code(db: Session, code: str | None) -> str:
    value = (code or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail="Выберите Cost Code")
    row = db.get(PrCostCode, value)
    if not row or not row.is_active:
        raise HTTPException(status_code=400, detail="Некорректный или неактивный Cost Code")
    return row.code


def _normalize_priority(value: Any) -> int:
    try:
        priority = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Выберите приоритет 1, 2 или 3") from None
    if priority not in PR_PRIORITY_ALLOWED:
        raise HTTPException(status_code=400, detail="Приоритет должен быть 1 (высший), 2 или 3 (низший)")
    return priority


def create_pr(db: Session, user: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    creator = db.get(User, uuid.UUID(user["id"]))
    if not creator:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    manager_id = data.get("direct_manager_id")
    manager = None
    if manager_id:
        manager = db.get(User, uuid.UUID(str(manager_id)))
        if not manager or not manager.is_active or manager.login in PR_MANAGER_EXCLUDED_LOGINS:
            raise HTTPException(status_code=400, detail="Руководитель не найден")
    cost_code = require_active_cost_code(db, data.get("cost_code"))
    lines = _normalize_lines(data.get("lines") or [], require_price=False)
    number = next_pr_number(db)
    customization = _normalize_approval_customization(db, data.get("approval_customization"))
    priority = _normalize_priority(data.get("priority", 2))
    row = PurchaseRequisition(
        number=number,
        request_no=number,
        cost_code=cost_code,
        creator_id=creator.id,
        direct_manager_id=manager.id if manager else None,
        request_reason=(data.get("request_reason") or "").strip() or None,
        priority=priority,
        register_comment=(data.get("register_comment") or "").strip() or None,
        due_date=data.get("due_date"),
        status="draft",
        buyer_sets_prices=True,
        approval_customization_json=customization,
    )
    db.add(row)
    db.flush()
    for line in lines:
        line["price_from"] = ""
        line["price_to"] = ""
        db.add(PurchaseRequisitionLine(requisition_id=row.id, **line))
    db.commit()
    return _pr_dict(_get_pr(db, row.id))


def update_pr(db: Session, user: dict[str, Any], pr_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="Нельзя редактировать этот PR")
    if "direct_manager_id" in data:
        manager_id = data.get("direct_manager_id")
        if manager_id:
            manager = db.get(User, uuid.UUID(str(manager_id)))
            if not manager or not manager.is_active or manager.login in PR_MANAGER_EXCLUDED_LOGINS:
                raise HTTPException(status_code=400, detail="Руководитель не найден")
            row.direct_manager_id = manager.id
        else:
            row.direct_manager_id = None
    if "request_reason" in data:
        row.request_reason = (data.get("request_reason") or "").strip() or None
    if "priority" in data and data.get("priority") is not None:
        row.priority = _normalize_priority(data.get("priority"))
    if "register_comment" in data:
        row.register_comment = (data.get("register_comment") or "").strip() or None
    if "cost_code" in data:
        row.cost_code = require_active_cost_code(db, data.get("cost_code"))
    if "due_date" in data:
        row.due_date = data.get("due_date")
    if "lines" in data:
        lines = _normalize_lines(
            data["lines"],
            require_price=not bool(getattr(row, "buyer_sets_prices", False)),
        )
        if bool(getattr(row, "buyer_sets_prices", False)):
            for line in lines:
                line["price_from"] = ""
                line["price_to"] = ""
        for old in list(row.lines):
            db.delete(old)
        db.flush()
        for line in lines:
            db.add(PurchaseRequisitionLine(requisition_id=row.id, **line))
    if "approval_customization" in data and data.get("approval_customization") is not None:
        # Только инициатор и только до отправки (draft/revision уже проверены в _can_edit).
        if not _is_pr_initiator(user, row):
            raise HTTPException(status_code=403, detail="Согласующих может менять только инициатор PR")
        row.approval_customization_json = _normalize_approval_customization(db, data["approval_customization"])
    if not (row.request_no or "").strip():
        row.request_no = row.number
    row.updated_at = _now()
    db.commit()
    return _pr_dict(_get_pr(db, row.id))


QUANTITY_EDIT_STEPS = {"direct_manager", "technical_director"}


def _user_active_step_keys(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> set[str]:
    """Ключи шагов, где пользователь сейчас является исполнителем ожидающей задачи PR."""
    from backend.models.orm import ApprovalInstance, ApprovalTask

    uid = uuid.UUID(user["id"])
    inst = approvals.latest_instance(db, "pr", pr_id)
    if not inst or inst.status != "in_progress":
        return set()
    return {
        t.step_key
        for t in inst.tasks
        if t.status == "pending" and t.assignee_id == uid
    }


def update_line_quantities(
    db: Session, user: dict[str, Any], pr_id: uuid.UUID, items: list[dict[str, Any]]
) -> dict[str, Any]:
    """Руководитель / техдир могут менять только количество позиций на своём шаге согласования."""
    row = _get_pr(db, pr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    allowed = _user_active_step_keys(db, user, pr_id) & QUANTITY_EDIT_STEPS
    is_admin = user.get("role") in {"admin", "management"}
    if not allowed and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Менять количество можно только на шаге руководителя или техдиректора",
        )
    by_id = {str(l.id): l for l in row.lines}
    for item in items or []:
        line = by_id.get(str(item.get("line_id")))
        if not line:
            continue
        qty = str(item.get("quantity") or "").strip()
        if qty:
            try:
                Decimal(qty.replace(",", "."))
            except InvalidOperation as exc:
                raise HTTPException(status_code=400, detail=f"Некорректное количество: {qty}") from exc
        line.quantity = qty
    row.updated_at = _now()
    db.commit()
    return get_pr(db, user, pr_id)


def apply_procurement_prices(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    items: list[dict[str, Any]] | None,
) -> None:
    """Сохраняет цену «до» на новом шаге закупщика перед офис-менеджером."""
    row = _get_pr(db, pr_id)
    if not bool(getattr(row, "buyer_sets_prices", False)):
        return
    active = _user_active_step_keys(db, user, pr_id)
    if "procurement" not in active:
        raise HTTPException(status_code=403, detail="Цены заполняет назначенный закупщик на своём шаге")
    by_id = {str(line.id): line for line in row.lines}
    supplied: dict[str, str] = {}
    for item in items or []:
        line_id = str(item.get("line_id") or "")
        if line_id not in by_id:
            raise HTTPException(status_code=400, detail="Некорректная позиция PR")
        supplied[line_id] = str(item.get("price_to") or "").strip()
    missing = [line.item_name for line in row.lines if not supplied.get(str(line.id))]
    if missing:
        raise HTTPException(
            status_code=400,
            detail="Укажите цену для каждой позиции: " + ", ".join(missing[:5]),
        )
    for line_id, raw in supplied.items():
        try:
            amount = _parse_money(raw)
        except InvalidOperation as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Некорректная цена: {by_id[line_id].item_name}",
            ) from exc
        if amount <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"Цена должна быть больше нуля: {by_id[line_id].item_name}",
            )
        by_id[line_id].price_from = ""
        by_id[line_id].price_to = raw
    row.updated_at = _now()


def apply_urgency(db: Session, pr_id: uuid.UUID, urgency_days: int) -> None:
    """Техдир задаёт срочность при назначении закупщика; срок = дата решения + N дней."""
    from datetime import timedelta

    row = db.get(PurchaseRequisition, pr_id)
    if not row:
        return
    row.urgency_days = urgency_days
    row.due_date = _now() + timedelta(days=urgency_days)
    row.urgency_reminder_sent_at = None
    row.updated_at = _now()
    db.commit()


def get_pr(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    data = _pr_dict(row)
    data["can_edit"] = _can_edit(user, row)
    data["can_submit"] = _can_edit(user, row) and bool(row.lines)
    data["can_delete"] = user.get("role") == "admin"
    data["can_set_request_no"] = False
    data["has_register_number"] = True
    inst = approvals.latest_instance(db, "pr", row.id)
    data["approval"] = approvals.instance_dict(inst, user)
    if data["approval"] is not None:
        shown = {
            (t.comment or "").strip()
            for t in (inst.tasks if inst else [])
            if (t.comment or "").strip() and t.status in {"revision", "pending", "rejected"}
        }
        data["approval"]["revisions"] = list_form_revisions(
            db, "pr", row.id, hide_comments=shown
        )
    return data


def _can_set_request_no(db: Session, user: dict[str, Any], row: PurchaseRequisition) -> bool:
    """№ запроса для Excel — закупщик по PR (или admin/management) после назначения."""
    if row.status not in {"in_approval", "approved", "closed"}:
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    from backend.services import pr_payment_service as pps

    proc_id = pps._pr_procurement_user_id(db, row.id)
    return proc_id is not None and str(proc_id) == user["id"]


def set_request_no(db: Session, user: dict[str, Any], pr_id: uuid.UUID, request_no: str) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_set_request_no(db, user, row):
        raise HTTPException(status_code=403, detail="Только закупщик по этому PR может указать № запроса")
    value = (request_no or "").strip()[:64]
    if not value:
        raise HTTPException(status_code=400, detail="Укажите номер запроса для Excel")
    row.request_no = value
    db.commit()
    return get_pr(db, user, pr_id)


def _purge_approval_files_for_pr(db: Session, pr_id: uuid.UUID) -> None:
    import shutil

    from backend.models.orm import ApprovalInstance
    from backend.upload_security import remove_file

    instances = db.scalars(
        select(ApprovalInstance)
        .where(
            ApprovalInstance.document_type == "pr",
            ApprovalInstance.document_id == pr_id,
        )
        .options(selectinload(ApprovalInstance.tasks))
    ).all()
    for inst in instances:
        for task in list(inst.tasks or []):
            if task.signature_path:
                remove_file(ROOT_DIR / task.signature_path)
            if task.attachment_path:
                remove_file(ROOT_DIR / task.attachment_path)
            task_dir = approvals.STAMP_DIR / str(task.id)
            if task_dir.exists():
                shutil.rmtree(task_dir, ignore_errors=True)
        db.delete(inst)


def delete_pr(
    db: Session,
    user: dict[str, Any],
    pr_id: uuid.UUID,
    http_request: Any | None = None,
) -> dict[str, Any]:
    """Полное удаление PR без следа. Админ — любой статус; автор — только черновик."""
    from backend.audit import log_audit
    from backend.models.orm import Notification

    row = _get_pr(db, pr_id)
    is_admin = user.get("role") == "admin"
    if not is_admin and not _can_edit(user, row):
        raise HTTPException(
            status_code=403,
            detail="Удалять PR может администратор (или автор — только черновик)",
        )

    number = row.number
    display = f"P-{number}"

    _purge_approval_files_for_pr(db, row.id)
    for n in db.scalars(
        select(Notification).where(
            Notification.entity_type == "pr",
            Notification.entity_id.in_([str(row.id), number, display]),
        )
    ).all():
        db.delete(n)

    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="pr.deleted",
            entity_type="pr",
            entity_id=display,
            before={"number": number, "status": row.status},
        )

    db.delete(row)
    db.flush()
    # Освобождаем номер для автонумерации (если удалили последний — следующий PR возьмёт его снова).
    sync_pr_number_seq(db)
    db.commit()
    return {"ok": True}


def submit_pr(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> dict[str, Any]:
    row = _get_pr(db, pr_id)
    if not _can_edit(user, row):
        raise HTTPException(status_code=403, detail="Нельзя отправить этот PR")
    if not row.lines:
        raise HTTPException(status_code=400, detail="Добавьте позиции в PR")
    if not bool(getattr(row, "buyer_sets_prices", False)):
        for i, line in enumerate(row.lines):
            if not (line.price_to or "").strip():
                raise HTTPException(status_code=400, detail=f"Строка {i + 1}: укажите цену до")
            try:
                _parse_money(line.price_to)
            except InvalidOperation as exc:
                raise HTTPException(status_code=400, detail=f"Строка {i + 1}: некорректная цена до") from exc
    if not (row.cost_code or "").strip():
        raise HTTPException(status_code=400, detail="Укажите Cost Code перед отправкой")
    if not (row.request_no or "").strip():
        row.request_no = row.number

    cust = _approval_customization_dict(row)

    # Очищаем пометки по позициям перед повторной/первой отправкой.
    for line in row.lines:
        line.review_decision = None
        line.review_comment = None

    if row.status == "revision":
        # Продолжаем ту же цепочку: уже APP не пересогласовывают.
        revision_tasks = approvals.resume_approval_after_revision(
            db,
            user,
            document_type="pr",
            document_id=row.id,
        )
        row.status = "in_approval"
        row.updated_at = _now()
        who = user.get("short_name") or user.get("display_name") or "Инициатор"
        for task in revision_tasks:
            if task.assignee_id and str(task.assignee_id) != str(user.get("id")):
                notify(
                    db,
                    user_id=task.assignee_id,
                    ntype="approval_resubmitted",
                    title=f"PR P-{row.number}: доработано, проверьте снова",
                    body=f"{who} внёс правки. Нужно ваше повторное согласование — дальше цепочка продолжится.",
                    entity_type="pr",
                    entity_id=str(row.id),
                )
        db.commit()
        return get_pr(db, user, pr_id)

    approvals.start_approval(
        db,
        user,
        document_type="pr",
        document_id=row.id,
        creator_id=row.creator_id,
        direct_manager_id=row.direct_manager_id,
    )
    row.status = "in_approval"
    row.updated_at = _now()
    db.commit()
    return get_pr(db, user, pr_id)


def apply_approval_document_status(db: Session, pr_id: uuid.UUID, document_status: str) -> None:
    row = db.get(PurchaseRequisition, pr_id)
    if not row:
        return
    if document_status in {"approved", "rejected", "in_approval", "revision"}:
        # Не перезаписываем финальное закрытие по логистике.
        if row.status == "closed":
            return
        row.status = document_status
        row.updated_at = _now()
        db.commit()


def _set_merged_cell(ws, addr: str, value: str | None, *, signature: bool = False) -> None:
    if value is None:
        return
    if signature:
        from backend.signature_font import set_xlsx_signature

        set_xlsx_signature(ws, addr, value)
        return
    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

    r, c = coordinate_to_tuple(addr)
    # Если ячейка внутри объединённого диапазона — писать нужно в его левый верхний угол,
    # иначе openpyxl бросает «MergedCell is read-only».
    for m in ws.merged_cells.ranges:
        if m.min_row <= r <= m.max_row and m.min_col <= c <= m.max_col:
            ws[f"{get_column_letter(m.min_col)}{m.min_row}"].value = value
            return
    ws[addr].value = value


def _prepare_pr_mid_excel_slots(ws) -> None:
    """В шаблоне 26–27 — двойная высота под PM. Для PE/PM/кастом нужны 3 независимых строки."""
    # Снимаем вертикальные merge, из‑за которых запись в B27/A27 затирает PM в B26/A26.
    for ref in ("A26:A27", "B26:E27", "F26:F27", "G26:I27", "J26:J27"):
        try:
            ws.unmerge_cells(ref)
        except (KeyError, ValueError):
            pass
    # Одинаковые горизонтальные merge, как у строки технолога (B25:E25) и финдира.
    for ref in ("B26:E26", "B27:E27", "G26:I26", "G27:I27"):
        try:
            ws.merge_cells(ref)
        except ValueError:
            pass


def _apply_pr_approval_block_borders(ws) -> None:
    """Сетка блока согласования A18:J33 — всегда, в т.ч. после unmerge строки 27."""
    thin = Side(style="thin")
    medium = Side(style="medium")
    first_row, last_row = 18, 33
    first_col, last_col = 1, 10
    for r in range(first_row, last_row + 1):
        for c in range(first_col, last_col + 1):
            ws.cell(r, c).border = Border(
                left=medium if c == first_col else thin,
                right=medium if c == last_col else thin,
                top=medium if r == first_row else thin,
                bottom=medium if r == last_row else thin,
            )


def _apply_product_row_borders(ws, row: int) -> None:
    col_from, col_to = ITEMS_TABLE_COLS
    for col in range(col_from, col_to + 1):
        ws.cell(row, col).border = _TABLE_BORDER


PR_STATUS_LABELS = {
    "draft": "Черновик",
    "in_approval": "На согласовании",
    "approved": "Утверждён",
    "rejected": "Отклонён",
    "revision": "Доработка",
    "closed": "Закрыт",
}


def _visible_prs_for_export(db: Session, user: dict[str, Any]):
    stmt = select(PurchaseRequisition).options(
        joinedload(PurchaseRequisition.creator),
        joinedload(PurchaseRequisition.direct_manager),
        selectinload(PurchaseRequisition.lines),
    )
    if user.get("role") not in {"management", "admin"}:
        from sqlalchemy import or_

        uid = uuid.UUID(user["id"])
        approval_ids = approvals.document_ids_for_user(db, user, "pr") or set()
        logistics_ids = pr_ids_for_logistics_assignee(db, uid)
        visible_ids = set(approval_ids) | logistics_ids
        if visible_ids:
            stmt = stmt.where(
                or_(PurchaseRequisition.creator_id == uid, PurchaseRequisition.id.in_(list(visible_ids)))
            )
        else:
            stmt = stmt.where(PurchaseRequisition.creator_id == uid)
    return db.scalars(stmt.order_by(PurchaseRequisition.created_at.desc())).unique().all()


def export_prs_xlsx(
    db: Session,
    user: dict[str, Any],
    *,
    date_mode: str = "all",
    date_field: str = "created_at",
    day: Any = None,
    from_date: Any = None,
    to_date: Any = None,
    status: str | None = None,
) -> bytes:
    from backend.services.request_export_service import _format_dt, resolve_export_range

    field = "updated_at" if date_field == "updated_at" else "created_at"
    start, end = resolve_export_range(date_mode=date_mode, day=day, from_date=from_date, to_date=to_date)

    rows = [r for r in _visible_prs_for_export(db, user) if _can_view(db, user, r)]
    if status:
        rows = [r for r in rows if r.status == status]
    if start is not None and end is not None:
        def _dt(r):
            return r.updated_at if field == "updated_at" else r.created_at
        picked = []
        for r in rows:
            val = _dt(r)
            if val is None:
                continue
            v = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
            if start <= v < end:
                picked.append(r)
        rows = picked

    wb = Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E79")

    def _style_header(ws, headers, widths):
        for col, title in enumerate(headers, start=1):
            c = ws.cell(row=1, column=col, value=title)
            c.font = header_font
            c.fill = header_fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(idx)].width = width
        ws.freeze_panes = "A2"

    # Лист 1 — сводка по PR
    ws = wb.active
    ws.title = "PR"
    summary_headers = [
        "Номер", "Статус", "Текущий этап", "Инициатор", "Руководитель",
        "Причина запроса", "Кол-во позиций", "Срочность", "Срок", "Создан", "Обновлён",
    ]
    _style_header(ws, summary_headers, [16, 16, 28, 24, 24, 34, 14, 16, 18, 18, 18])
    for i, r in enumerate(rows, start=2):
        inst = approvals.latest_instance(db, "pr", r.id)
        stage = approvals.current_stage_label(inst) or PR_STATUS_LABELS.get(r.status, r.status)
        ws.cell(i, 1, f"P-{r.number}")
        ws.cell(i, 2, PR_STATUS_LABELS.get(r.status, r.status))
        ws.cell(i, 3, stage)
        ws.cell(i, 4, r.creator.display_name if r.creator else "")
        ws.cell(i, 5, r.direct_manager.display_name if r.direct_manager else "")
        ws.cell(i, 6, r.request_reason or "")
        ws.cell(i, 7, len(r.lines or []))
        ws.cell(i, 8, URGENCY_LABELS.get(r.urgency_days, "") if r.urgency_days else "")
        ws.cell(i, 9, _format_dt(r.due_date))
        ws.cell(i, 10, _format_dt(r.created_at))
        ws.cell(i, 11, _format_dt(r.updated_at))
    ws.auto_filter.ref = f"A1:{get_column_letter(len(summary_headers))}{max(len(rows) + 1, 1)}"

    # Лист 2 — позиции всех PR
    ws_lines = wb.create_sheet("Позиции")
    line_headers = [
        "PR", "№", "Наименование", "Характеристика", "Ед.", "Кол-во",
        "Цена до, ₸", "Ссылка на товар", "Отметка закупщика", "Комментарий закупщика",
    ]
    _style_header(ws_lines, line_headers, [14, 6, 34, 30, 8, 10, 12, 40, 18, 34])
    lr = 2
    review_labels = {"ok": "В наличии", "reject": "Проблема / нет"}
    for r in rows:
        for j, line in enumerate(sorted(r.lines or [], key=lambda x: x.sort_order), start=1):
            ws_lines.cell(lr, 1, f"P-{r.number}")
            ws_lines.cell(lr, 2, j)
            ws_lines.cell(lr, 3, line.item_name)
            ws_lines.cell(lr, 4, line.specification)
            ws_lines.cell(lr, 5, line.unit)
            ws_lines.cell(lr, 6, line.quantity)
            ws_lines.cell(lr, 7, line.price_to or "")
            url = line.product_url or ""
            ucell = ws_lines.cell(lr, 8, url)
            if url:
                ucell.hyperlink = url
                ucell.style = "Hyperlink"
            ws_lines.cell(lr, 9, review_labels.get(line.review_decision or "", ""))
            ws_lines.cell(lr, 10, line.review_comment or "")
            lr += 1
    ws_lines.auto_filter.ref = f"A1:{get_column_letter(len(line_headers))}{max(lr - 1, 1)}"

    # Лист 3 — согласование
    ws_appr = wb.create_sheet("Согласование")
    appr_headers = ["PR", "Шаг", "Согласующий", "Статус", "Решение", "Дата решения", "Комментарий"]
    _style_header(ws_appr, appr_headers, [14, 28, 24, 16, 16, 18, 40])
    status_map = {
        "waiting": "Ожидает очереди", "pending": "Ожидает решения", "needs_assignee": "Нужен исполнитель",
        "approved": "Согласовано", "rejected": "Отклонено", "revision": "На доработку", "skipped": "Пропущено",
    }
    decision_map = {"approved": "Согласовано", "rejected": "Отклонено", "revision": "На доработку"}
    ar = 2
    for r in rows:
        inst = approvals.latest_instance(db, "pr", r.id)
        if not inst:
            continue
        for task in sorted(inst.tasks, key=lambda t: (t.sort_order, t.step_key)):
            ws_appr.cell(ar, 1, f"P-{r.number}")
            ws_appr.cell(ar, 2, task.title)
            ws_appr.cell(ar, 3, task.assignee.display_name if task.assignee else "")
            ws_appr.cell(ar, 4, status_map.get(task.status, task.status))
            ws_appr.cell(ar, 5, decision_map.get(task.decision or "", ""))
            ws_appr.cell(ar, 6, _format_dt(task.decided_at))
            ws_appr.cell(ar, 7, task.comment or "")
            ar += 1
    ws_appr.auto_filter.ref = f"A1:{get_column_letter(len(appr_headers))}{max(ar - 1, 1)}"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _position_holder_short_name(db: Session, code: str) -> str:
    pos = next((p for p in approvals.list_positions(db) if p.get("code") == code), None)
    if not pos:
        return ""
    du = pos.get("default_user") or {}
    return str(du.get("short_name") or du.get("display_name") or "").strip()


def _draft_mandatory_tail_rows(db: Session) -> list[tuple[str, str, str, str]]:
    """Строки техдира и гендира в Word/Excel для черновика (без шага согласования финдира)."""
    ceo_name = approvals._ceo_excel_name(db)  # noqa: SLF001 — ФИО гендира в B31
    rows: list[tuple[str, str, str, str]] = []
    tech = _position_holder_short_name(db, "technical_director")
    if tech:
        rows.append(("A29", "B29", "Технический директор", tech))
    if ceo_name:
        rows.append(("A31", "B31", "Генеральный директор", ceo_name))
    return rows


def _draft_mid_excel_rows(db: Session, row: PurchaseRequisition) -> list[tuple[str, str, str, str]]:
    """Строки A/B 25–27 для черновика: проектный менеджер и согласующие инициатора."""
    cust = _approval_customization_dict(row)
    positions = approvals.list_positions(db)
    pm = next((p for p in positions if p.get("code") == "project_manager"), None)
    pm_user = (pm or {}).get("default_user") or {}
    pm_id = str(pm_user.get("id") or "")
    slots: list[tuple[str, str]] = []
    if pm_user:
        slots.append(
            (
                (pm_user.get("job_title") or "Проектный менеджер").strip(),
                (pm_user.get("short_name") or pm_user.get("display_name") or "").strip(),
            )
        )
    for ca in cust["custom_approvers"]:
        if pm_id and str(ca.get("user_id") or "") == pm_id:
            continue
        title = (ca.get("job_title") or "Согласующий").strip()
        name = (ca.get("display_name") or "").strip()
        try:
            u = db.get(User, uuid.UUID(str(ca["user_id"])))
        except (ValueError, TypeError):
            u = None
        if u:
            names = user_name_fields(u)
            name = name or names["short_name"]
            title = title or (u.job_title or "Согласующий")
        slots.append((title, name))
    out: list[tuple[str, str, str, str]] = []
    for i, (title, name) in enumerate(slots[: len(approvals.PR_MID_EXCEL_ROWS)]):
        r = approvals.PR_MID_EXCEL_ROWS[i]
        out.append((f"A{r}", f"B{r}", title, name))
    return out


def export_pr_xlsx(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> tuple[bytes, str]:
    row = _get_pr(db, pr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not PR_TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail="Шаблон PR.xlsx не найден")
    if not row.lines:
        raise HTTPException(status_code=400, detail="Добавьте позиции в PR")

    wb = load_workbook(PR_TEMPLATE_PATH)
    ws = wb.worksheets[SHEET_REQUISITION]
    ws_items = wb.worksheets[SHEET_ITEMS]
    _ensure_pr_logo(ws)

    created = to_app_tz(row.created_at or _now())

    pr_suffix = _pr_number_suffix(row.number)
    if pr_suffix:
        _set_merged_cell(ws, "C6", "PR-")
        _set_merged_cell(ws, "D6", pr_suffix)
    _set_merged_cell(ws, "H6", created.strftime("%d.%m.%Y"))
    if len(wb.worksheets) > SHEET_ITEMS:
        _set_merged_cell(wb.worksheets[SHEET_ITEMS], "D1", display_pr_number(row.number))
    cost_code_val = (row.cost_code or "").strip()
    if cost_code_val:
        _set_merged_cell(ws, "B7", cost_code_val)
    creator = row.creator
    manager = row.direct_manager
    _set_merged_cell(ws, "A19", creator.job_title or "")
    _set_merged_cell(
        ws,
        "B19",
        format_short_name(first_name=creator.first_name, last_name=creator.last_name, display_name=creator.display_name),
    )
    if manager:
        _set_merged_cell(ws, "A22", manager.job_title or "")
        _set_merged_cell(
            ws,
            "B22",
            format_short_name(
                first_name=manager.first_name, last_name=manager.last_name, display_name=manager.display_name
            ),
        )

    if row.request_reason:
        _set_merged_cell(ws, "E10", row.request_reason)

    # ФИО начальника финансов — только подстановка, без шага согласования.
    finance_pos = next((p for p in approvals.list_positions(db) if p.get("code") == "head_of_finance"), None)
    if finance_pos and finance_pos.get("default_user"):
        _set_merged_cell(ws, "B28", finance_pos["default_user"].get("short_name") or "")

    excel_cells = approvals.approval_excel_values(db, "pr", row.id)
    removed_steps = set(_approval_customization_dict(row)["removed_step_keys"])
    if excel_cells and removed_steps:
        excel_cells = [c for c in excel_cells if (c.get("step_key") or "") not in removed_steps]

    # Волна PE/PM/кастом: должности и ФИО в A25–A27 / B25–B27 до финдира (всегда, не только после APP).
    _prepare_pr_mid_excel_slots(ws)
    _apply_pr_approval_block_borders(ws)
    for r in approvals.PR_MID_EXCEL_ROWS:
        _set_merged_cell(ws, f"A{r}", "")
        _set_merged_cell(ws, f"B{r}", "")
    if excel_cells:
        for cell in excel_cells:
            if cell.get("parallel_group") != 30:
                continue
            if cell.get("title_cell") and cell.get("title"):
                _set_merged_cell(ws, cell["title_cell"], cell["title"])
            if cell.get("name_cell") and cell.get("name"):
                _set_merged_cell(ws, cell["name_cell"], cell["name"])
    else:
        # Черновик до отправки: кастомные согласующие + обязательная цепочка.
        for title_cell, name_cell, title, name in _draft_mid_excel_rows(db, row):
            if title_cell and title:
                _set_merged_cell(ws, title_cell, title)
            if name_cell and name:
                _set_merged_cell(ws, name_cell, name)
        for title_cell, name_cell, title, name in _draft_mandatory_tail_rows(db):
            if title_cell and title:
                _set_merged_cell(ws, title_cell, title)
            if name_cell and name:
                _set_merged_cell(ws, name_cell, name)

    # В графы согласования (в т.ч. «Получено» / закупщик) — только после APP/REJ:
    # Ф.И.О. (B), дата (F), APP/REJ (G), и в ПОДПИСЬ (J) — та же фамилия с инициалами.
    # Для строки гендира (B31/J31) ФИО берётся из должности CEO, не от инициатора со сканом.
    for cell in excel_cells:
        if cell.get("decision") not in {"APP", "REJ"}:
            continue
        # Имена mid-волны уже записаны выше (в т.ч. до решения).
        if cell.get("parallel_group") == 30:
            if cell.get("date_cell") and cell.get("date"):
                _set_merged_cell(ws, cell["date_cell"], cell["date"])
            if cell.get("decision_cell") and cell.get("decision"):
                _set_merged_cell(ws, cell["decision_cell"], cell["decision"])
            if (
                cell.get("signature_cell")
                and cell.get("name")
                and _pr_export_puts_mark_signature(cell.get("step_key"), cell.get("decision") or "")
            ):
                _set_merged_cell(ws, cell["signature_cell"], cell["name"], signature=True)
            continue
        if cell["name_cell"] and cell["name"]:
            _set_merged_cell(ws, cell["name_cell"], cell["name"])
        if cell.get("date_cell") and cell.get("date"):
            _set_merged_cell(ws, cell["date_cell"], cell["date"])
        if cell.get("decision_cell") and cell.get("decision"):
            _set_merged_cell(ws, cell["decision_cell"], cell["decision"])
        if (
            cell.get("signature_cell")
            and cell.get("name")
            and _pr_export_puts_mark_signature(cell.get("step_key"), cell.get("decision") or "")
        ):
            _set_merged_cell(ws, cell["signature_cell"], cell["name"], signature=True)

    for i, line in enumerate(row.lines):
        r = ITEMS_FIRST_ROW + i
        ws_items.cell(r, 1, i + 1)
        ws_items.cell(r, 2, line.item_name)
        ws_items.cell(r, 3, line.specification)
        ws_items.cell(r, 4, line.unit)
        ws_items.cell(r, 5, line.quantity)
        _apply_product_row_borders(ws_items, r)

    # Отдельный лист с примерными ценами.
    price_title = "Примерные цены"
    if price_title in wb.sheetnames:
        ws_price = wb[price_title]
    else:
        ws_price = wb.create_sheet(price_title)
    ws_price["A1"] = f"P-{row.number}"
    headers = ("№", "Наименование", "Характеристика", "Ед.", "Кол-во", "Цена до, KZT", "Сумма, KZT", "Ссылка на товар")
    for col, title in enumerate(headers, start=1):
        ws_price.cell(3, col, title)
    total_amount = Decimal("0")
    for i, line in enumerate(row.lines):
        r = 4 + i
        ws_price.cell(r, 1, i + 1)
        ws_price.cell(r, 2, line.item_name)
        ws_price.cell(r, 3, line.specification)
        ws_price.cell(r, 4, line.unit)
        ws_price.cell(r, 5, line.quantity)
        ws_price.cell(r, 6, line.price_to or "")
        line_amount = _pr_line_amount(line.quantity, line.price_to)
        if line_amount is not None:
            total_amount += line_amount
            ws_price.cell(r, 7, _format_money(line_amount))
        url = line.product_url or ""
        cell = ws_price.cell(r, 8, url)
        if url:
            cell.hyperlink = url
            cell.style = "Hyperlink"
        for col in range(1, 9):
            ws_price.cell(r, col).border = _TABLE_BORDER
    if row.lines:
        total_row = 4 + len(row.lines)
        ws_price.cell(total_row, 5, "ИТОГО:")
        ws_price.cell(total_row, 5).font = Font(bold=True)
        ws_price.cell(total_row, 5).alignment = Alignment(horizontal="right")
        ws_price.cell(total_row, 7, _format_money(total_amount))
        ws_price.cell(total_row, 7).font = Font(bold=True)
        for col in range(1, 9):
            ws_price.cell(total_row, col).border = _TABLE_BORDER
    ws_price.column_dimensions["B"].width = 28
    ws_price.column_dimensions["C"].width = 26
    ws_price.column_dimensions["G"].width = 16
    ws_price.column_dimensions["H"].width = 40

    buffer = BytesIO()
    wb.save(buffer)
    filename = f"PR-{row.number}.xlsx"
    return buffer.getvalue(), filename


def _docx_tc_cells(table, row_idx: int) -> list[DocxCell]:
    """Реальные ячейки строки (python-docx .cells путает merge шаблона PR)."""
    row = table.rows[row_idx]
    return [DocxCell(tc, table) for tc in row._tr.tc_lst]


def _docx_set_cell(cell: DocxCell, text: str) -> None:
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


def _docx_fmt_date(dt: datetime | None) -> str:
    return fmt_date_ru(dt)


def _docx_clear_approval_row(cells: list[DocxCell], *, clear_title: bool = True) -> None:
    """Сброс строки согласования — убирает захардкоженные ФИО из шаблона Word."""
    if clear_title and cells:
        _docx_set_cell(cells[0], "")
    for i in range(1, min(len(cells), 5)):
        _docx_set_cell(cells[i], "")


def _pr_export_puts_mark_signature(step_key: str | None, decision: str) -> bool:
    """Цифровая Mark-подпись в бланке после APP. Техдир только назначает закупщика — подпись на бумаге позже."""
    if decision != "APP":
        return False
    if (step_key or "") == "technical_director":
        return False
    return True


def _docx_fill_approval_row(
    cells: list[DocxCell],
    *,
    title: str | None = None,
    name: str = "",
    date_s: str = "",
    decision: str = "",
    sign: bool = False,
) -> None:
    if title is not None and cells:
        _docx_set_cell(cells[0], title)
    if len(cells) > 1 and name:
        _docx_set_cell(cells[1], name)
    if len(cells) > 2 and date_s:
        _docx_set_cell(cells[2], date_s)
    if len(cells) > 3 and decision:
        _docx_set_cell(cells[3], decision)
    if len(cells) > 4 and decision == "REJ":
        _docx_set_cell(cells[4], "REJ")
    elif len(cells) > 4 and sign and name and decision != "REJ":
        # Инициатор подписывает без APP; согласующие — после APP (sign=True).
        from backend.signature_font import set_docx_cell_signature

        set_docx_cell_signature(cells[4], name)


def export_pr_docx(db: Session, user: dict[str, Any], pr_id: uuid.UUID) -> tuple[bytes, str]:
    """Заполнение нового бланка «Заполняется инициатором.docx»."""
    row = _get_pr(db, pr_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not PR_DOCX_TEMPLATE_PATH.exists():
        raise HTTPException(status_code=500, detail="Шаблон Word PR не найден")
    if not row.lines:
        raise HTTPException(status_code=400, detail="Добавьте позиции в PR")

    priority = int(getattr(row, "priority", None) or 2)
    if priority not in PR_PRIORITY_ALLOWED:
        priority = 2

    doc = Document(str(PR_DOCX_TEMPLATE_PATH))
    created = row.created_at or _now()
    date_s = _docx_fmt_date(created)

    pr_no = display_pr_number(row.number)
    cost_code_val = (row.cost_code or "").strip()
    header_tables = doc.sections[0].header.tables
    if header_tables:
        ht = header_tables[0]
        if len(ht.rows) > 1:
            header_cells = _docx_tc_cells(ht, 1)
            if len(header_cells) > 2 and cost_code_val:
                _docx_set_cell(header_cells[2], cost_code_val)
            if len(header_cells) > 4 and pr_no:
                _docx_set_cell(header_cells[4], pr_no)

    # Table 0: причина / приоритет / дата
    if len(doc.tables) >= 1:
        t0 = doc.tables[0]
        if len(t0.rows) >= 2:
            reason_cells = _docx_tc_cells(t0, 1)
            if len(reason_cells) > 1:
                _docx_set_cell(reason_cells[1], (row.request_reason or "").strip())
            if len(reason_cells) > 3:
                _docx_set_cell(reason_cells[3], date_s)
        if len(t0.rows) >= 3:
            prio_cells = _docx_tc_cells(t0, 2)
            # tc: Priority | 1 | 2 | 3 | (date…)
            for idx, pval in ((1, 1), (2, 2), (3, 3)):
                if idx >= len(prio_cells):
                    continue
                mark = "☑" if priority == pval else "☐"
                _docx_set_cell(prio_cells[idx], f"{mark} {pval}")
            if len(prio_cells) > 5 and prio_cells[5].text.strip() == "":
                _docx_set_cell(prio_cells[5], date_s)

    # Table 1: согласование
    if len(doc.tables) >= 2:
        t1 = doc.tables[1]
        creator = row.creator
        creator_name = format_short_name(
            first_name=creator.first_name,
            last_name=creator.last_name,
            display_name=creator.display_name,
        )
        if len(t1.rows) > 2:
            _docx_fill_approval_row(
                _docx_tc_cells(t1, 2),
                name=creator_name,
                date_s=date_s,
                sign=True,
            )
        manager = row.direct_manager
        if manager and len(t1.rows) > 4:
            _docx_fill_approval_row(
                _docx_tc_cells(t1, 4),
                name=format_short_name(
                    first_name=manager.first_name,
                    last_name=manager.last_name,
                    display_name=manager.display_name,
                ),
            )

        # Finance holder always on row 9 (шаблон), даже без задачи.
        finance_pos = next((p for p in approvals.list_positions(db) if p.get("code") == "head_of_finance"), None)
        if finance_pos and finance_pos.get("default_user") and len(t1.rows) > 9:
            cells = _docx_tc_cells(t1, 9)
            if len(cells) > 1:
                _docx_set_cell(cells[1], finance_pos["default_user"].get("short_name") or "")

        word_row_by_step = {
            "direct_manager": 4,
            "head_of_finance": 9,
            "technical_director": 10,
            "office_manager": 12,
            "initiator_ceo_scan": 12,
            "procurement": 14,
        }
        # PE/PM/кастом — только слоты 7–8, по порядку как в Excel (B25–B26).
        mid_slots = [7, 8]
        for ri in mid_slots:
            if ri < len(t1.rows):
                _docx_clear_approval_row(_docx_tc_cells(t1, ri))

        cust = _approval_customization_dict(row)
        removed_steps = set(cust["removed_step_keys"])
        excel_cells = approvals.approval_excel_values(db, "pr", row.id)
        if excel_cells:
            excel_cells = [c for c in excel_cells if (c.get("step_key") or "") not in removed_steps]
            mid_cells = [c for c in excel_cells if c.get("parallel_group") == 30]
            for i, cell in enumerate(mid_cells[: len(mid_slots)]):
                ri = mid_slots[i]
                if ri >= len(t1.rows):
                    continue
                decision = cell.get("decision") or ""
                name = cell.get("name") or ""
                d = cell.get("date") or ""
                _docx_fill_approval_row(
                    _docx_tc_cells(t1, ri),
                    title=cell.get("title") or None,
                    name=name,
                    date_s=d if decision in {"APP", "REJ"} else "",
                    decision=decision,
                    sign=decision == "APP",
                )
            for cell in excel_cells:
                if cell.get("parallel_group") == 30:
                    continue
                step = cell.get("step_key") or ""
                decision = cell.get("decision") or ""
                name = cell.get("name") or ""
                d = cell.get("date") or ""
                ri = word_row_by_step.get(step)
                if ri is None or ri >= len(t1.rows):
                    continue
                fill_decision = decision if decision in {"APP", "REJ"} else ""
                _docx_fill_approval_row(
                    _docx_tc_cells(t1, ri),
                    name=name,
                    date_s=d if fill_decision else "",
                    decision=fill_decision,
                    sign=_pr_export_puts_mark_signature(step, fill_decision),
                )
        else:
            for title_cell, name_cell, title, name in _draft_mid_excel_rows(db, row):
                # A25/B25 → row 7, A26 → 8; третья mid-строка Excel на бланке Word не помещается.
                try:
                    excel_row = int(name_cell[1:])
                except (TypeError, ValueError, IndexError):
                    continue
                mapping = {25: 7, 26: 8}
                ri = mapping.get(excel_row)
                if ri is None or ri >= len(t1.rows):
                    continue
                _docx_fill_approval_row(_docx_tc_cells(t1, ri), title=title or None, name=name)
            for title_cell, name_cell, title, name in _draft_mandatory_tail_rows(db):
                try:
                    excel_row = int(name_cell[1:])
                except (TypeError, ValueError, IndexError):
                    continue
                mapping = {28: 9, 29: 10, 31: 12}
                ri = mapping.get(excel_row)
                if ri is None or ri >= len(t1.rows):
                    continue
                _docx_fill_approval_row(_docx_tc_cells(t1, ri), title=title or None, name=name)

    # Table 2: позиции
    if len(doc.tables) >= 3:
        t2 = doc.tables[2]
        lines = list(row.lines)
        data_start = 1
        available = max(0, len(t2.rows) - data_start)
        for i, line in enumerate(lines[:available]):
            cells = _docx_tc_cells(t2, data_start + i)
            values = (
                str(i + 1),
                line.item_name or "",
                line.specification or "",
                str(line.quantity or ""),
                line.unit or "",
            )
            for ci, val in enumerate(values):
                if ci < len(cells):
                    _docx_set_cell(cells[ci], val)

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue(), f"PR-{row.number}.docx"
