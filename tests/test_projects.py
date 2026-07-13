from __future__ import annotations

from backend.project_state_machine import can_transition, check_status_permission


def test_project_status_transitions() -> None:
    assert can_transition("draft", "planning")
    assert can_transition("active", "on_hold")
    assert not can_transition("archived", "active")


def test_project_status_permissions() -> None:
    assert check_status_permission(
        "draft",
        "planning",
        is_project_owner=True,
        is_project_manager=False,
        is_owner_department_head=False,
        is_management=False,
    )
    assert not check_status_permission(
        "active",
        "cancelled",
        is_project_owner=False,
        is_project_manager=True,
        is_owner_department_head=False,
        is_management=False,
    )
    assert check_status_permission(
        "active",
        "cancelled",
        is_project_owner=False,
        is_project_manager=False,
        is_owner_department_head=True,
        is_management=False,
    )
