from __future__ import annotations

from backend.services import redline_service as rls


def test_ensure_redline_title_appends_suffix() -> None:
    assert rls._ensure_redline_title("Корпус") == "Корпус redline"
    assert rls._ensure_redline_title("Корпус redline") == "Корпус redline"
    assert rls._ensure_redline_title("Корпус RedLine") == "Корпус RedLine"
    assert rls._ensure_redline_title("Корпус red-line") == "Корпус red-line"
    assert rls._ensure_redline_title("") == ""


def test_status_decide_roles() -> None:
    assert rls.STATUS_DECIDE_ROLE["await_lead"] == "lead"
    assert rls.STATUS_DECIDE_ROLE["await_configurator"] == "configurator"
    assert "await_tech" not in rls.STATUS_DECIDE_ROLE
