from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import pr_payment_service as pps


def _line(ordered: str, status: str | None = None, **buckets):
    return SimpleNamespace(
        id=uuid4(),
        item_name="Кабель",
        unit="шт.",
        quantity=ordered,
        logistics_status=status,
        log_qty_in_transit=buckets.get("in_transit", 0),
        log_qty_cargo_pickup=buckets.get("cargo_pickup", 0),
        log_qty_customs=buckets.get("customs", 0),
        log_qty_warehouse=buckets.get("warehouse", 0),
    )


def _payment(line, qty: str, status: str = "paid"):
    pl = SimpleNamespace(line_id=line.id, quantity=Decimal(qty), line=line)
    return SimpleNamespace(status=status, lines=[pl])


def test_paid_volume_moves_through_stages_as_whole() -> None:
    """Оплатили 2 из 5 — по этапам едут ровно эти 2, без повторного ввода количества."""
    line = _line("5", "paid")
    payments = [_payment(line, "2")]

    assert pps._line_qty_at_paid(line, payments) == Decimal("2")

    for status in ("in_transit", "cargo_pickup", "customs", "warehouse"):
        line.logistics_status = status
        buckets = pps._line_log_buckets(line, payments)
        assert buckets[status] == Decimal("2")
        assert sum(buckets.values()) == Decimal("2")
        assert pps._line_qty_at_paid(line, payments) == Decimal("0")

    summary = pps._line_qty_summary(line, payments)
    assert summary["warehouse_num"] == Decimal("2")
    assert summary["unpaid_num"] == Decimal("3")
    assert summary["is_partially_paid"] is True


def test_sync_buckets_heals_stage_jump_and_legacy_rows() -> None:
    """Старые строки со «складом» и нулевыми количествами лечатся синхронизацией."""
    line = _line("5", "warehouse", cargo_pickup=1)
    payments = [_payment(line, "2")]

    assert pps._sync_logistics_buckets(line, payments) is True
    assert pps._parse_qty(line.log_qty_warehouse) == Decimal("2")
    assert pps._parse_qty(line.log_qty_cargo_pickup) == Decimal("0")
    # Повторный вызов ничего не меняет.
    assert pps._sync_logistics_buckets(line, payments) is False


def test_unpaid_line_has_no_stage() -> None:
    line = _line("5")
    assert pps._derive_logistics_status(line, []) is None
    assert pps._line_log_buckets(line, []) == {
        "in_transit": Decimal("0"),
        "cargo_pickup": Decimal("0"),
        "customs": Decimal("0"),
        "warehouse": Decimal("0"),
    }


def test_close_state_ready_when_paid_volume_on_warehouse() -> None:
    paid_line = _line("5", "warehouse")
    untouched = _line("3")
    row = SimpleNamespace(id=uuid4(), lines=[paid_line, untouched])
    payments = [_payment(paid_line, "2")]

    state = pps._pr_close_state(MagicMock(), row, payments)
    assert state["paid_delivered"] is True
    assert state["pending"] == []
    assert state["unpaid_units"] == Decimal("6")  # 3 остатка + 3 неоплаченной позиции


def test_close_state_blocks_while_paid_volume_in_transit() -> None:
    line = _line("5", "in_transit")
    row = SimpleNamespace(id=uuid4(), lines=[line])
    state = pps._pr_close_state(MagicMock(), row, [_payment(line, "2")])
    assert state["paid_delivered"] is False
    assert state["pending"] == ["Кабель"]


def test_autoclose_only_when_nothing_left_unpaid() -> None:
    line = _line("5", "warehouse")
    row = SimpleNamespace(id=uuid4(), number="00065", status="approved", lines=[line], updated_at=None)
    with patch.object(pps, "_load_payments", return_value=[_payment(line, "2")]):
        assert pps._maybe_close_pr_if_all_warehouse(MagicMock(), row) is False
    assert row.status == "approved"

    with patch.object(pps, "_load_payments", return_value=[_payment(line, "5")]):
        with patch.object(pps, "_close_pr_row") as closer:
            assert pps._maybe_close_pr_if_all_warehouse(MagicMock(), row) is True
    closer.assert_called_once()


def test_manual_close_rejects_line_not_on_warehouse() -> None:
    line = _line("5", "customs")
    row = SimpleNamespace(id=uuid4(), number="00065", status="approved", lines=[line], updated_at=None)
    db = MagicMock()
    with patch.object(pps, "_get_pr", return_value=row), \
         patch.object(pps, "_can_manage", return_value=True), \
         patch.object(pps, "_load_payments", return_value=[_payment(line, "2")]):
        with pytest.raises(HTTPException) as exc:
            pps.close_pr(db, {"id": str(uuid4()), "role": "user"}, row.id)
    assert exc.value.status_code == 400
    assert "Кабель" in exc.value.detail
    assert row.status == "approved"


def test_closed_pr_rejects_new_payments() -> None:
    row = SimpleNamespace(id=uuid4(), number="00065", status="closed", lines=[_line("5", "warehouse")])
    with patch.object(pps, "_get_pr", return_value=row), \
         patch.object(pps, "_can_manage", return_value=True):
        with pytest.raises(HTTPException) as exc:
            pps.create_payment(
                MagicMock(),
                {"id": str(uuid4()), "role": "user"},
                row.id,
                line_ids=[],
                partner_id=None,
                comment="",
                payment_files=[],
                contract_files=[],
            )
    assert exc.value.status_code == 400
    assert "закрыта" in exc.value.detail


def test_manual_close_allows_unpaid_remainder() -> None:
    line = _line("5", "warehouse")
    row = SimpleNamespace(id=uuid4(), number="00065", status="approved", lines=[line], updated_at=None)
    db = MagicMock()
    with patch.object(pps, "_get_pr", return_value=row), \
         patch.object(pps, "_can_manage", return_value=True), \
         patch.object(pps, "_load_payments", return_value=[_payment(line, "2")]), \
         patch.object(pps, "_close_pr_row") as closer, \
         patch.object(pps, "payments_view", return_value={"ok": True}):
        assert pps.close_pr(db, {"id": str(uuid4()), "role": "user"}, row.id) == {"ok": True}
    body = closer.call_args[0][2]
    assert "3" in body
    db.commit.assert_called_once()
