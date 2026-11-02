"""Остатки склада: приход из акта и входного контроля, списание выдачей."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.models.orm import (
    NIL_SUPPLIER_ID,
    CatalogGood,
    CatalogSupplier,
    IncomingCheck,
    StockMove,
    StockPile,
    TransferAct,
)
from backend.services import catalog_service as catalog
from backend.services import wh_service as wh_svc
from backend.timeutil import app_tz

logger = logging.getLogger(__name__)

MOVE_LABELS = {
    "receipt_free": "Приход",
    "receipt_hold": "Изолировано",
    "issue": "Выдача",
    "return": "Возврат",
    "restore": "Удаление выдачи",
    "adjust": "Правка выдачи",
}


def parse_qty(raw: Any) -> Decimal:
    text = str(raw or "").strip().replace(" ", "").replace(",", ".")
    if not text:
        return Decimal("0")
    number = ""
    for index, char in enumerate(text):
        if char.isdigit() or char == "." or (char in "+-" and index == 0):
            number += char
            continue
        break
    if number in {"", "+", "-", "."}:
        return Decimal("0")
    try:
        return Decimal(number)
    except InvalidOperation:
        return Decimal("0")


def qty_str(value: Decimal | int | str | None) -> str:
    try:
        number = Decimal(str(value if value is not None else 0))
    except InvalidOperation:
        return "0"
    text = format(number.quantize(Decimal("0.001")), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def stock_effect(qty: Decimal, expect_return: bool, returned: bool) -> tuple[Decimal, Decimal]:
    """Сколько свободного и выданного держит запись относительно нуля."""
    if returned or qty <= 0:
        return Decimal("0"), Decimal("0")
    if expect_return:
        return -qty, qty
    return -qty, Decimal("0")


def can_view_stock(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if not user.get("id"):
        return False
    try:
        return wh_svc.can_record_issue(db, user) or wh_svc._is_warehouse_user(db, uuid.UUID(str(user["id"])))
    except (TypeError, ValueError):
        return False


def _require_stock(db: Session, user: dict[str, Any]) -> None:
    if not can_view_stock(db, user):
        raise HTTPException(status_code=403, detail="Остатки видят склад, руководство и админ")


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value if value is not None else 0))
    except InvalidOperation:
        return Decimal("0")


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def apply_delta(pile: StockPile, free_delta: Decimal, issued_delta: Decimal) -> None:
    new_free = _dec(pile.free_qty) + free_delta
    new_issued = _dec(pile.issued_qty) + issued_delta
    if new_free < 0:
        raise HTTPException(
            status_code=400,
            detail=f"На складе недостаточно: свободно {qty_str(pile.free_qty)}",
        )
    if new_issued < 0:
        raise HTTPException(status_code=400, detail="Количество выдачи не сходится с остатком")
    pile.free_qty = new_free
    pile.issued_qty = new_issued
    pile.updated_at = _now()


def _has_receipt(db: Session, source_type: str, source_id: uuid.UUID, kind: str) -> bool:
    found = db.scalar(
        select(StockMove.id).where(
            StockMove.source_type == source_type,
            StockMove.source_id == source_id,
            StockMove.kind == kind,
        )
    )
    return found is not None


def _lock_pile(db: Session, good: CatalogGood, supplier_id: uuid.UUID | None) -> StockPile:
    key = supplier_id or NIL_SUPPLIER_ID
    pile = db.scalar(
        select(StockPile)
        .where(StockPile.good_id == good.id, StockPile.supplier_key == key)
        .with_for_update()
    )
    if pile:
        return pile
    pile = StockPile(
        good_id=good.id,
        supplier_id=supplier_id,
        supplier_key=key,
        free_qty=Decimal("0"),
        hold_qty=Decimal("0"),
        issued_qty=Decimal("0"),
    )
    try:
        with db.begin_nested():
            db.add(pile)
            db.flush()
    except IntegrityError:
        pile = db.scalar(
            select(StockPile)
            .where(StockPile.good_id == good.id, StockPile.supplier_key == key)
            .with_for_update()
        )
        if not pile:
            raise
    return pile


def _receipt(
    db: Session,
    pile: StockPile,
    qty: Decimal,
    kind: str,
    source_type: str,
    source_id: uuid.UUID,
    number: str,
    project: str,
) -> None:
    if qty <= 0 or _has_receipt(db, source_type, source_id, kind):
        return
    try:
        with db.begin_nested():
            if kind == "receipt_hold":
                pile.hold_qty = _dec(pile.hold_qty) + qty
            else:
                pile.free_qty = _dec(pile.free_qty) + qty
            pile.updated_at = _now()
            db.add(
                StockMove(
                    pile_id=pile.id,
                    kind=kind,
                    qty=qty,
                    source_type=source_type,
                    source_id=source_id,
                    source_number=number[:64],
                    project=(project or "")[:256],
                )
            )
            db.flush()
    except IntegrityError:
        return


def _good_for_line(db: Session, line, user_id: uuid.UUID | None) -> CatalogGood | None:
    if getattr(line, "good_id", None):
        found = db.get(CatalogGood, line.good_id)
        if found:
            return found
    good = catalog.find_or_create_good(
        db,
        getattr(line, "description", "") or "",
        getattr(line, "part_number", "") or "",
        getattr(line, "unit", "") or "шт",
        user_id,
    )
    if good:
        line.good_id = good.id
    return good


def post_incoming_check(db: Session, row: IncomingCheck) -> None:
    if row.status != "closed":
        return
    supplier = None
    if row.supplier_id:
        from backend.models.orm import CatalogSupplier

        supplier = db.get(CatalogSupplier, row.supplier_id)
    if supplier is None and (row.supplier or "").strip():
        supplier = catalog.find_or_create_supplier(db, row.supplier, row.creator_id)
        if supplier:
            row.supplier_id = supplier.id
    for line in row.lines:
        free = parse_qty(line.transfer_qty)
        hold = parse_qty(line.hold_qty)
        if free <= 0 and hold <= 0:
            continue
        good = _good_for_line(db, line, row.creator_id)
        if not good:
            continue
        pile = _lock_pile(db, good, supplier.id if supplier else None)
        _receipt(db, pile, free, "receipt_free", "ic_line", line.id, row.number, row.project_name or "")
        _receipt(db, pile, hold, "receipt_hold", "ic_line", line.id, row.number, row.project_name or "")


def void_receipts(db: Session, source_type: str, source_ids: list[uuid.UUID]) -> None:
    """Снимает приход документа, если админ его удаляет."""
    ids = [item for item in source_ids if item]
    if not ids:
        return
    moves = db.scalars(
        select(StockMove).where(
            StockMove.source_type == source_type,
            StockMove.source_id.in_(ids),
            StockMove.kind.in_(("receipt_free", "receipt_hold")),
        )
    ).all()
    for move in moves:
        pile = db.scalar(select(StockPile).where(StockPile.id == move.pile_id).with_for_update())
        qty = _dec(move.qty)
        if pile and qty > 0:
            if move.kind == "receipt_hold":
                if _dec(pile.hold_qty) < qty:
                    raise HTTPException(
                        status_code=400,
                        detail="Нельзя удалить: изолированный остаток уже меньше прихода по этому документу",
                    )
                pile.hold_qty = _dec(pile.hold_qty) - qty
            else:
                if _dec(pile.free_qty) < qty:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Нельзя удалить: со склада уже выдано, свободно {qty_str(pile.free_qty)}",
                    )
                pile.free_qty = _dec(pile.free_qty) - qty
            pile.updated_at = _now()
        db.delete(move)


def post_transfer_act(db: Session, row: TransferAct) -> None:
    if row.status != "closed":
        return
    for line in row.lines:
        qty = parse_qty(line.qty)
        if qty <= 0:
            continue
        good = _good_for_line(db, line, row.creator_id)
        if not good:
            continue
        pile = _lock_pile(db, good, None)
        _receipt(db, pile, qty, "receipt_free", "ta_line", line.id, row.number, line.project or "")


def backfill(db: Session) -> dict[str, int]:
    catalog.import_known_catalog(db)
    checks = db.scalars(
        select(IncomingCheck)
        .where(IncomingCheck.status == "closed")
        .options(selectinload(IncomingCheck.lines))
    ).unique().all()
    acts = db.scalars(
        select(TransferAct).where(TransferAct.status == "closed").options(selectinload(TransferAct.lines))
    ).unique().all()
    for row in checks:
        post_incoming_check(db, row)
    for row in acts:
        post_transfer_act(db, row)
    logger.info("stock_backfill", extra={"event": "stock.backfill", "checks": len(checks), "acts": len(acts)})
    return {"checks": len(checks), "acts": len(acts)}


def _pile_dict(pile: StockPile) -> dict[str, Any]:
    good = pile.good
    supplier = pile.supplier
    return {
        "id": str(pile.id),
        "good_id": str(pile.good_id),
        "name": good.name if good else "",
        "part_number": good.part_number if good else "",
        "unit": good.unit if good else "",
        "supplier_id": str(pile.supplier_id) if pile.supplier_id else "",
        "supplier_name": supplier.name if supplier else "",
        "free_qty": qty_str(pile.free_qty),
        "hold_qty": qty_str(pile.hold_qty),
        "issued_qty": qty_str(pile.issued_qty),
    }


_backfilled = False


def ensure_backfill(db: Session) -> None:
    global _backfilled
    if _backfilled:
        return
    backfill(db)
    _backfilled = True


def list_stock(db: Session, user: dict[str, Any], query: str = "") -> dict[str, Any]:
    _require_stock(db, user)
    ensure_backfill(db)
    db.commit()
    q = (
        select(StockPile)
        .join(CatalogGood, StockPile.good_id == CatalogGood.id)
        .outerjoin(CatalogSupplier, StockPile.supplier_id == CatalogSupplier.id)
        .options(joinedload(StockPile.good), joinedload(StockPile.supplier))
        .order_by(CatalogGood.name)
    )
    needle = catalog.norm_key(query)
    if needle:
        like = f"%{needle}%"
        q = q.where(
            or_(
                CatalogGood.name_key.ilike(like),
                CatalogGood.part_key.ilike(like),
                CatalogSupplier.name_key.ilike(like),
            )
        )
    rows = db.scalars(q.limit(500)).unique().all()
    return {"items": [_pile_dict(row) for row in rows]}


def pile_history(db: Session, user: dict[str, Any], pile_id: uuid.UUID) -> dict[str, Any]:
    _require_stock(db, user)
    pile = db.scalar(
        select(StockPile)
        .where(StockPile.id == pile_id)
        .options(joinedload(StockPile.good), joinedload(StockPile.supplier))
    )
    if not pile:
        raise HTTPException(status_code=404, detail="Позиция не найдена")
    moves = db.scalars(
        select(StockMove).where(StockMove.pile_id == pile.id).order_by(StockMove.created_at.desc()).limit(200)
    ).all()
    return {
        "item": _pile_dict(pile),
        "moves": [
            {
                "id": str(move.id),
                "kind": move.kind,
                "kind_label": MOVE_LABELS.get(move.kind, move.kind),
                "qty": qty_str(move.qty),
                "source_number": move.source_number or "",
                "project": move.project or "",
                "note": move.note or "",
                "created_at": move.created_at.isoformat() if move.created_at else None,
            }
            for move in moves
        ],
    }


def lock_pile_by_id(db: Session, pile_id: uuid.UUID) -> StockPile:
    pile = db.scalar(select(StockPile).where(StockPile.id == pile_id).with_for_update())
    if not pile:
        raise HTTPException(status_code=400, detail="Позиции нет на складе")
    return pile


def apply_issue_change(
    db: Session,
    pile: StockPile,
    *,
    old_qty: Decimal,
    old_expect: bool,
    old_returned: bool,
    new_qty: Decimal,
    new_expect: bool,
    new_returned: bool,
    issue_id: uuid.UUID,
    number: str,
    kind: str,
) -> None:
    old_free, old_issued = stock_effect(old_qty, old_expect, old_returned)
    new_free, new_issued = stock_effect(new_qty, new_expect, new_returned)
    apply_delta(pile, new_free - old_free, new_issued - old_issued)
    db.add(
        StockMove(
            pile_id=pile.id,
            kind=kind,
            qty=abs(new_qty - old_qty) or new_qty or old_qty,
            source_type="wh_issue",
            source_id=issue_id,
            source_number=(number or "")[:64],
            note=kind,
        )
    )
