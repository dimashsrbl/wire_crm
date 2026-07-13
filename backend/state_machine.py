from __future__ import annotations

TRANSITIONS: dict[str, list[str]] = {
    "draft": ["submitted", "assigned"],
    "submitted": ["accepted", "rejected", "assigned"],
    "accepted": ["assigned", "rejected"],
    "assigned": ["in_progress", "rejected"],
    "in_progress": ["review", "rejected"],
    "review": ["completed", "revision", "rejected"],
    "revision": ["in_progress"],
    "completed": ["closed"],
    "rejected": [],
    "closed": [],
}

ROLE_TRANSITIONS: dict[tuple[str, str], set[str]] = {
    ("draft", "submitted"): {"initiator"},
    ("draft", "assigned"): {"initiator"},
    ("submitted", "accepted"): {"head"},
    ("submitted", "rejected"): {"head"},
    ("submitted", "assigned"): {"department_member"},
    ("accepted", "assigned"): {"head"},
    ("accepted", "rejected"): {"head"},
    ("assigned", "in_progress"): {"assignee"},
    ("assigned", "rejected"): {"head"},
    ("in_progress", "review"): {"assignee"},
    ("in_progress", "rejected"): {"head"},
    ("review", "completed"): {"head"},
    ("review", "revision"): {"head"},
    ("review", "rejected"): {"head"},
    ("revision", "in_progress"): {"assignee"},
    ("completed", "closed"): {"initiator", "management"},
}

TERMINAL_STATUSES = {"rejected", "closed"}


def can_transition(from_status: str, to_status: str) -> bool:
    return to_status in TRANSITIONS.get(from_status, [])


def check_role_permission(
    from_status: str,
    to_status: str,
    *,
    is_initiator: bool,
    is_assignee: bool,
    is_head: bool,
    is_management: bool,
    is_admin: bool,
    is_department_member: bool = False,
) -> bool:
    if is_admin:
        return True
    allowed = ROLE_TRANSITIONS.get((from_status, to_status), set())
    if "initiator" in allowed and is_initiator:
        return True
    if "assignee" in allowed and is_assignee:
        return True
    if "head" in allowed and is_head:
        return True
    if "management" in allowed and is_management:
        return True
    if "department_member" in allowed and is_department_member:
        return True
    return False
