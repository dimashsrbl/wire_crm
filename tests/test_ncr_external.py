"""Внешний NCR: тот же маршрут, что и внутренний (технологи / закрытие)."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from backend.services import ncr_service as ns


def test_external_flag_helpers():
    assert ns._is_external(SimpleNamespace(ncr_kind="external")) is True
    assert ns._is_external(SimpleNamespace(ncr_kind="internal")) is False
    assert ns._is_external(SimpleNamespace()) is False


def test_tech_can_fill_external_on_route():
    """Внешний kind больше не блокирует раздел 5 — важен только статус tech_*."""
    row = SimpleNamespace(
        ncr_kind="external",
        status="tech_work",
        initiator_edit_unlocked_at=None,
    )
    db = SimpleNamespace()
    user = {"id": str(uuid4()), "role": "admin"}
    assert ns._can_fill_tech(db, user, row) is True


def test_legacy_external_status_not_tech_fillable():
    row = SimpleNamespace(
        ncr_kind="external",
        status="external",
        initiator_edit_unlocked_at=None,
    )
    db = SimpleNamespace()
    user = {"id": str(uuid4()), "role": "admin"}
    assert ns._can_fill_tech(db, user, row) is False


def test_status_labels_include_external():
    assert ns.STATUS_LABELS["external"] == "Внешний"
    assert ns.NCR_KIND_LABELS["external"] == "Внешний"
