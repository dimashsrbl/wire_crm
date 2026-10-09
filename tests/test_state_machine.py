from backend.state_machine import can_transition, check_role_permission


def test_transitions():
    assert can_transition("draft", "submitted")
    assert not can_transition("draft", "closed")
    assert can_transition("review", "completed")


def test_role_permission():
    assert check_role_permission(
        "submitted", "accepted",
        is_initiator=False, is_assignee=False, is_head=True,
        is_management=False, is_admin=False,
    )
    assert check_role_permission(
        "submitted", "assigned",
        is_initiator=False, is_assignee=False, is_head=True,
        is_management=False, is_admin=False,
    )
    assert not check_role_permission(
        "submitted", "assigned",
        is_initiator=False, is_assignee=False, is_head=False,
        is_management=False, is_admin=False,
        is_department_member=True,
    )
    assert check_role_permission(
        "completed", "closed",
        is_initiator=True, is_assignee=False, is_head=False,
        is_management=False, is_admin=False,
    )
