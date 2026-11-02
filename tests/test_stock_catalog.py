"""Остатки: одинаковые товары схлопываются, выдача и возврат двигают количество."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from backend.services import catalog_service as catalog
from backend.services.stock_service import _receipt, apply_delta, parse_qty, qty_str, stock_effect


def test_part_number_is_taken_out_of_the_name() -> None:
    assert catalog.split_embedded_part("1B жгут, WT001, 01,02,03") == ("1B жгут, 01,02,03", "WT001")
    assert catalog.split_embedded_part("18 жгут. WT001, 01/02/03") == ("18 жгут, 01/02/03", "WT001")
    assert catalog.split_embedded_part("HARNESS 1D EXTENSION", "WT-AL-9014") == ("HARNESS 1D EXTENSION", "WT-AL-9014")
    assert catalog.split_embedded_part("труба 10 на 10") == ("труба 10 на 10", "")
    assert catalog.split_embedded_part("стяжка Hellerman mini 100mm (500pcs)") == ("стяжка Hellerman mini 100mm (500pcs)", "")
    assert catalog.split_embedded_part("маска") == ("маска", "")


def test_catalog_import_skips_placeholders() -> None:
    assert catalog.worth_catalog_text("  Болт М8 ") is True
    assert catalog.worth_catalog_text("Описание") is False
    assert catalog.worth_catalog_text("—") is False
    assert catalog.worth_catalog_text("а") is False


def test_warehouse_otk_buyer_and_technician_can_edit_catalog(monkeypatch) -> None:
    user = {"id": "11111111-1111-1111-1111-111111111111", "role": "employee"}

    def flags(*, otk=False, buyer=False, tech=False, warehouse=False) -> None:
        monkeypatch.setattr(catalog.ncr_svc, "is_otk_user_id", lambda db, uid: otk)
        monkeypatch.setattr(catalog.pr_svc, "is_procurement_user_id", lambda db, uid: buyer)
        monkeypatch.setattr(catalog, "is_technician_user_id", lambda db, uid: tech)
        monkeypatch.setattr("backend.services.wh_service.can_record_issue", lambda db, person: warehouse)

    flags()
    assert catalog.can_view_catalog(None, user) is False
    assert catalog.can_manage_catalog(None, user) is False
    for key in ("otk", "buyer", "tech", "warehouse"):
        flags(**{key: True})
        assert catalog.can_view_catalog(None, user) is True
        assert catalog.can_manage_catalog(None, user) is True
    assert catalog.can_view_catalog(None, {"role": "management"}) is True
    assert catalog.can_manage_catalog(None, {"role": "management"}) is False
    assert catalog.can_manage_catalog(None, {"role": "admin"}) is True


def test_update_good_keeps_part_number(monkeypatch) -> None:
    monkeypatch.setattr(catalog, "_require_manage", lambda db, user: None)
    row = SimpleNamespace(
        id=uuid4(),
        name="жгут",
        part_number="",
        unit="шт",
        part_key="",
        name_key="жгут",
        unit_key="шт",
        is_active=True,
    )

    class _Db:
        def get(self, _model, _id):
            return row

        def scalar(self, _query):
            return None

        def commit(self):
            return None

    saved = catalog.update_good(_Db(), {"role": "admin"}, row.id, {"name": "1B жгут", "part_number": "WT001", "unit": "шт"})
    assert saved["name"] == "1B жгут"
    assert saved["part_number"] == "WT001"
    assert row.part_key == "wt001"

    catalog.delete_good(_Db(), {"role": "admin"}, row.id)
    assert row.is_active is False


def test_same_part_number_is_one_key() -> None:
    assert catalog.norm_key("  Болт   М8 ") == catalog.norm_key("болт м8")
    assert catalog.unit_key("") == "шт"
    assert catalog.unit_key("Кг") == "кг"


def test_parse_qty_accepts_comma_and_ignores_words() -> None:
    assert parse_qty("10") == Decimal("10")
    assert parse_qty("2,5") == Decimal("2.5")
    assert parse_qty("3 шт") == Decimal("3")
    assert parse_qty("") == Decimal("0")
    assert qty_str(Decimal("10.500")) == "10.5"


def test_loan_and_return_restore_free_qty() -> None:
    free, issued = stock_effect(Decimal("4"), True, False)
    assert (free, issued) == (Decimal("-4"), Decimal("4"))
    back_free, back_issued = stock_effect(Decimal("4"), True, True)
    assert (back_free - free, back_issued - issued) == (Decimal("4"), Decimal("-4"))


def test_consumed_issue_does_not_stay_on_loan() -> None:
    free, issued = stock_effect(Decimal("2"), False, False)
    assert free == Decimal("-2")
    assert issued == Decimal("0")


def test_issue_cannot_exceed_free_qty() -> None:
    pile = SimpleNamespace(free_qty=Decimal("1"), issued_qty=Decimal("0"), updated_at=None)
    try:
        apply_delta(pile, Decimal("-2"), Decimal("2"))
        raise AssertionError("expected HTTPException")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "недостаточно" in exc.detail
    assert pile.free_qty == Decimal("1")


def test_receipt_twice_is_skipped_when_move_exists() -> None:
    class _Db:
        def __init__(self):
            self.added = []

        def scalar(self, _query):
            return "already"

        def begin_nested(self):
            raise AssertionError("повторный приход не должен писаться")

    pile = SimpleNamespace(free_qty=Decimal("5"), hold_qty=Decimal("0"), updated_at=None)
    _receipt(_Db(), pile, Decimal("5"), "receipt_free", "ic_line", uuid4(), "IC-1", "")
    assert pile.free_qty == Decimal("5")
