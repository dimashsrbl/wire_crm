from __future__ import annotations

TRANSITIONS: dict[str, list[str]] = {
    "draft": ["planning", "cancelled"],
    "planning": ["active", "cancelled"],
    "active": ["on_hold", "completed", "cancelled"],
    "on_hold": ["active", "cancelled"],
    "completed": ["archived"],
    "cancelled": ["archived"],
    "archived": [],
}

TERMINAL_STATUSES = {"archived", "cancelled"}


def can_transition(from_status: str, to_status: str) -> bool:
    return to_status in TRANSITIONS.get(from_status, [])


def check_status_permission(
    from_status: str,
    to_status: str,
    *,
    is_project_owner: bool,
    is_project_manager: bool,
    is_owner_department_head: bool,
    is_management: bool,
) -> bool:
    if not can_transition(from_status, to_status):
        return False
    if is_management or is_project_owner:
        return True
    if to_status == "archived":
        return is_project_owner or is_management
    if to_status == "cancelled":
        return is_project_owner or is_owner_department_head or is_management
    if to_status == "completed":
        return is_project_owner or is_project_manager or is_management
    if is_project_manager or is_owner_department_head:
        return True
    return False
