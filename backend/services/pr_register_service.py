"""Справочник Cost Code и регистр PR."""

from __future__ import annotations

import io
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.models.orm import PrCostCode, PurchaseRequisition, User
from backend.services import pr_service as prs

REGISTER_STATUS_LABELS = {
    "draft": "Черновик",
    "in_approval": "На согласовании",
    "approved": "Одобрено",
    "revision": "На доработке",
    "rejected": "Отклонено",
    "closed": "Выполнено",
}


def _can_manage_cost_codes(user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    # закуп по должности/отделу — мягкая проверка через список procurement
    return False


def can_access_pr_register(db: Session, user: dict[str, Any]) -> bool:
    """Регистр PR — только закуп и admin/management."""
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        uid = uuid.UUID(user["id"])
    except Exception:
        return False
    return prs.is_procurement_user_id(db, uid)


def require_pr_register_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access_pr_register(db, user):
        raise HTTPException(status_code=403, detail="Регистр PR доступен только отделу закупа")


def _can_manage_cost_codes_db(db: Session, user: dict[str, Any]) -> bool:
    if _can_manage_cost_codes(user):
        return True
    u = db.get(User, uuid.UUID(user["id"]))
    if not u:
        return False
    return prs._is_procurement_user(u)


def cost_code_dict(row: PrCostCode) -> dict[str, Any]:
    return {
        "code": row.code,
        "title": row.title or "",
        "description": row.description or "",
        "is_active": bool(row.is_active),
        "sort_order": row.sort_order,
        "label": f"{row.code} — {row.title}".strip(" —") if row.title else row.code,
    }


def list_cost_codes(
    db: Session,
    user: dict[str, Any],
    *,
    active_only: bool = True,
    q: str | None = None,
) -> list[dict[str, Any]]:
    require_user = user  # noqa: F841 — доступен любому авторизованному
    stmt = select(PrCostCode).order_by(PrCostCode.sort_order, PrCostCode.code)
    if active_only and not _can_manage_cost_codes_db(db, user):
        stmt = stmt.where(PrCostCode.is_active.is_(True))
    elif active_only:
        stmt = stmt.where(PrCostCode.is_active.is_(True))
    rows = db.scalars(stmt).all()
    needle = (q or "").strip().lower()
    out = [cost_code_dict(r) for r in rows]
    if needle:
        out = [
            c
            for c in out
            if needle in c["code"].lower()
            or needle in c["title"].lower()
            or needle in c["description"].lower()
        ]
    return out


def create_cost_code(db: Session, user: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    if not _can_manage_cost_codes_db(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для справочника Cost Code")
    code = (payload.get("code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="Укажите код")
    code = code[:64]
    if db.get(PrCostCode, code):
        raise HTTPException(status_code=400, detail="Такой Cost Code уже есть")
    max_sort = db.scalar(select(PrCostCode.sort_order).order_by(PrCostCode.sort_order.desc()).limit(1)) or 0
    row = PrCostCode(
        code=code,
        title=(payload.get("title") or "").strip()[:256],
        description=(payload.get("description") or "").strip(),
        is_active=bool(payload.get("is_active", True)),
        sort_order=int(payload.get("sort_order") or (max_sort + 1)),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return cost_code_dict(row)


def update_cost_code(
    db: Session, user: dict[str, Any], code: str, payload: dict[str, Any]
) -> dict[str, Any]:
    if not _can_manage_cost_codes_db(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для справочника Cost Code")
    row = db.get(PrCostCode, code)
    if not row:
        raise HTTPException(status_code=404, detail="Cost Code не найден")
    if "title" in payload and payload["title"] is not None:
        row.title = str(payload["title"]).strip()[:256]
    if "description" in payload and payload["description"] is not None:
        row.description = str(payload["description"]).strip()
    if "is_active" in payload and payload["is_active"] is not None:
        row.is_active = bool(payload["is_active"])
    if "sort_order" in payload and payload["sort_order"] is not None:
        row.sort_order = int(payload["sort_order"])
    db.commit()
    db.refresh(row)
    return cost_code_dict(row)


def delete_cost_code(db: Session, user: dict[str, Any], code: str) -> dict[str, Any]:
    if not _can_manage_cost_codes_db(db, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для справочника Cost Code")
    row = db.get(PrCostCode, code)
    if not row:
        raise HTTPException(status_code=404, detail="Cost Code не найден")
    in_use = db.scalar(
        select(PurchaseRequisition.id).where(PurchaseRequisition.cost_code == code).limit(1)
    )
    if in_use:
        row.is_active = False
        db.commit()
        return {"ok": True, "deactivated": True, "code": code}
    db.delete(row)
    db.commit()
    return {"ok": True, "deleted": True, "code": code}


def _register_row_dict(row: PurchaseRequisition) -> dict[str, Any]:
    cc = row.cost_code_row
    creator = row.creator
    applicant = row.register_applicant_name or (
        creator.display_name if creator else ""
    )
    return {
        "id": str(row.id),
        "number": row.number,
        "display_number": prs.display_pr_number(row.number),
        "date": row.created_at.isoformat() if row.created_at else None,
        "cost_code": row.cost_code or "",
        "cost_code_title": (cc.title if cc else "") or "",
        "cost_code_description": (cc.description if cc else "") or "",
        "description": row.request_reason or "",
        "applicant": applicant,
        "executor": row.register_executor_name or "",
        "status": row.status,
        "status_label": REGISTER_STATUS_LABELS.get(row.status, row.status),
        "comment": row.register_comment or "",
        "from_register_import": bool(row.from_register_import),
        "can_edit": True,
        "can_delete": True,
    }


def list_register(
    db: Session,
    user: dict[str, Any],
    *,
    q: str | None = None,
    cost_code: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    require_pr_register_access(db, user)
    stmt = (
        select(PurchaseRequisition)
        .options(
            joinedload(PurchaseRequisition.creator),
            joinedload(PurchaseRequisition.cost_code_row),
        )
        .order_by(PurchaseRequisition.created_at.desc())
    )
    if cost_code:
        stmt = stmt.where(PurchaseRequisition.cost_code == cost_code.strip())
    if status:
        stmt = stmt.where(PurchaseRequisition.status == status.strip())
    rows = db.scalars(stmt).unique().all()
    is_mgr = user.get("role") in {"admin", "management"}
    visible: list[PurchaseRequisition] = []
    for row in rows:
        if is_mgr or prs._can_view(db, user, row):
            visible.append(row)

    items = [_register_row_dict(r) for r in visible]
    needle = (q or "").strip().lower()
    if needle:
        items = [
            i
            for i in items
            if needle in i["display_number"].lower()
            or needle in (i["cost_code"] or "").lower()
            or needle in (i["description"] or "").lower()
            or needle in (i["applicant"] or "").lower()
            or needle in (i["executor"] or "").lower()
            or needle in (i["comment"] or "").lower()
        ]

    def sort_key(item: dict[str, Any]):
        m = re.fullmatch(r"\d+", item["number"] or "")
        return (0, int(item["number"])) if m else (1, item["number"])

    items_sorted = sorted(items, key=sort_key)
    for idx, item in enumerate(items_sorted, start=1):
        item["row_no"] = idx
        item["can_edit"] = is_mgr or _can_manage_cost_codes_db(db, user)
        item["can_delete"] = is_mgr

    return {
        "items": items_sorted,
        "can_manage_cost_codes": _can_manage_cost_codes_db(db, user),
        "can_export": True,
    }

def _normalize_register_number(raw: str | None) -> str:
    s = (raw or "").strip().upper().replace(" ", "")
    if s.startswith("PR-"):
        s = s[3:]
    elif s.startswith("P-"):
        s = s[2:]
    elif s.startswith("P"):
        s = s[1:].lstrip("-")
    digits = re.sub(r"\D", "", s)
    if not digits:
        raise HTTPException(status_code=400, detail="Укажите номер PR (например PR-00043 или 00043)")
    if len(digits) > 12:
        raise HTTPException(status_code=400, detail="Слишком длинный номер PR")
    return digits.zfill(5) if len(digits) <= 5 else digits


def _bump_number_seq_if_needed(db: Session, number: str) -> None:
    """Чтобы следующий автономер не столл с вручную заданным."""
    if not re.fullmatch(r"\d+", number or ""):
        return
    try:
        value = int(number)
    except ValueError:
        return
    from backend.models.orm import PrNumberSeq

    seq = db.scalar(select(PrNumberSeq).where(PrNumberSeq.year == 0).with_for_update())
    if seq is None:
        db.add(PrNumberSeq(year=0, last_number=value))
        db.flush()
        return
    if value > int(seq.last_number or 0):
        seq.last_number = value
        db.flush()


def update_register_row(
    db: Session, user: dict[str, Any], pr_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    require_pr_register_access(db, user)
    row = prs._get_pr(db, pr_id)
    is_mgr = user.get("role") in {"admin", "management"}
    if not (
        is_mgr
        or _can_manage_cost_codes_db(db, user)
    ):
        raise HTTPException(status_code=403, detail="Недостаточно прав для правки регистра")

    if "number" in payload and payload.get("number") is not None:
        if not is_mgr:
            raise HTTPException(status_code=403, detail="Номер PR может менять только руководство / admin")
        new_number = _normalize_register_number(payload.get("number"))
        clash = db.scalar(
            select(PurchaseRequisition).where(
                PurchaseRequisition.number == new_number,
                PurchaseRequisition.id != row.id,
            )
        )
        if clash:
            raise HTTPException(status_code=409, detail=f"Номер PR-{new_number} уже занят")
        row.number = new_number
        row.request_no = new_number
        _bump_number_seq_if_needed(db, new_number)

    if "cost_code" in payload:
        code = (payload.get("cost_code") or "").strip() or None
        if code and not db.get(PrCostCode, code):
            raise HTTPException(status_code=400, detail="Неизвестный Cost Code")
        row.cost_code = code
    if "description" in payload:
        row.request_reason = (payload.get("description") or "").strip() or None
    if "comment" in payload:
        row.register_comment = (payload.get("comment") or "").strip() or None
    if "executor" in payload:
        row.register_executor_name = (payload.get("executor") or "").strip()[:256] or None
    if "applicant" in payload:
        row.register_applicant_name = (payload.get("applicant") or "").strip()[:256] or None
    if "status" in payload and payload["status"]:
        st = str(payload["status"]).strip()
        if st not in REGISTER_STATUS_LABELS:
            raise HTTPException(status_code=400, detail="Некорректный статус")
        row.status = st
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    row = db.scalar(
        select(PurchaseRequisition)
        .where(PurchaseRequisition.id == pr_id)
        .options(
            joinedload(PurchaseRequisition.creator),
            joinedload(PurchaseRequisition.cost_code_row),
        )
    )
    return _register_row_dict(row)


def export_register_xlsx(db: Session, user: dict[str, Any]) -> bytes:
    require_pr_register_access(db, user)
    data = list_register(db, user)
    wb = Workbook()
    ws = wb.active
    ws.title = "PR"
    ws.append(
        ["№", "Дата", "PR №", "Cost Code", "Описание", "Заявитель", "Исполнитель", "Статус", "Комментарий"]
    )
    for item in data["items"]:
        dt = ""
        if item.get("date"):
            try:
                dt = datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y")
            except ValueError:
                dt = item["date"][:10]
        ws.append(
            [
                item.get("row_no"),
                dt,
                item["display_number"],
                item.get("cost_code") or "",
                item.get("description") or "",
                item.get("applicant") or "",
                item.get("executor") or "",
                item.get("status_label") or item.get("status") or "",
                item.get("comment") or "",
            ]
        )

    ws_cc = wb.create_sheet("COST CODE")
    ws_cc.append(["Project cost code", "Full project title", "Описание проекта"])
    codes = db.scalars(select(PrCostCode).order_by(PrCostCode.sort_order, PrCostCode.code)).all()
    for c in codes:
        if not c.is_active:
            continue
        ws_cc.append([c.code, c.title, c.description])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def require_active_cost_code(db: Session, code: str | None) -> str:
    from backend.services import pr_service as prs

    return prs.require_active_cost_code(db, code)