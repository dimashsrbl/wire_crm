from __future__ import annotations

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import approval_service as aps
from backend.services import pr_service as prs


def test_pr_default_includes_project_manager() -> None:
    assert aps.PR_DEFAULT_REMOVED_APPROVERS == ("process_engineer",)
    assert "project_manager" in aps.PR_MANDATORY_STEP_KEYS
    assert "project_manager" not in aps.PR_DEFAULT_REMOVED_APPROVERS
    assert "technical_director" in aps.PR_MANDATORY_STEP_KEYS
    assert "office_manager" in aps.PR_MANDATORY_STEP_KEYS
    assert "head_of_finance" not in aps.PR_MANDATORY_STEP_KEYS


def test_pr_customization_keeps_mandatory_steps() -> None:
    db = MagicMock()
    pr_id = uuid4()
    pr = MagicMock()
    pr.approval_customization_json = {
        "removed_step_keys": ["technical_director", "process_engineer"],
        "custom_approvers": [],
    }
    with patch.object(aps, "PurchaseRequisition", MagicMock):
        with patch.object(db, "get", return_value=pr):
            data = aps._pr_customization(db, pr_id)
    assert set(data["removed_step_keys"]) == {"process_engineer"}


def test_new_pr_route_places_buyer_before_office_manager() -> None:
    import inspect

    source = inspect.getsource(aps.ensure_pr_approval_route)
    tech = source.index('"technical_director"')
    buyer = source.index('"procurement"', tech)
    office = source.index('"office_manager"', buyer)
    assert tech < buyer < office
    assert "and not buyer_prices_flow" in inspect.getsource(aps.decide_task)


def test_tech_director_app_does_not_put_mark_signature_in_export() -> None:
    """Техдир назначает закупщика (APP), но Mark-подпись в бланк не ставится."""
    assert prs._pr_export_puts_mark_signature("technical_director", "APP") is False
    assert prs._pr_export_puts_mark_signature("procurement", "APP") is True
    assert prs._pr_export_puts_mark_signature("direct_manager", "APP") is True
    assert prs._pr_export_puts_mark_signature("technical_director", "REJ") is False


def test_procurement_prices_are_required_for_every_line(monkeypatch) -> None:
    first_id = uuid4()
    second_id = uuid4()
    row = MagicMock()
    row.buyer_sets_prices = True
    row.lines = [
        MagicMock(id=first_id, item_name="Кабель", price_from="", price_to=""),
        MagicMock(id=second_id, item_name="Разъём", price_from="", price_to=""),
    ]
    monkeypatch.setattr(prs, "_get_pr", lambda _db, _id: row)
    monkeypatch.setattr(prs, "_user_active_step_keys", lambda *_args: {"procurement"})

    with pytest.raises(HTTPException) as exc:
        prs.apply_procurement_prices(
            MagicMock(),
            {"id": str(uuid4())},
            uuid4(),
            [{"line_id": first_id, "price_to": "1500"}],
        )
    assert exc.value.status_code == 400
    assert "Разъём" in exc.value.detail

    prs.apply_procurement_prices(
        MagicMock(),
        {"id": str(uuid4())},
        uuid4(),
        [
            {"line_id": first_id, "price_to": "1 500"},
            {"line_id": second_id, "price_to": "2500"},
        ],
    )
    assert row.lines[0].price_to == "1 500"
    assert row.lines[1].price_to == "2500"
