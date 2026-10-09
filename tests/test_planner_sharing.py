from __future__ import annotations

from uuid import uuid4

import pytest

from backend.services import planner_service as ps


def test_normalize_visibility_notes_always_private() -> None:
    assert ps._normalize_visibility("shared", kind="note") == "private"
    assert ps._normalize_visibility("shared", kind="task") == "shared"


def test_can_view_task_shared_requires_share_row(monkeypatch: pytest.MonkeyPatch) -> None:
    owner_id = uuid4()
    viewer_id = uuid4()
    task_id = uuid4()

    class Task:
        def __init__(self) -> None:
            self.id = task_id
            self.user_id = owner_id
            self.parent_id = None
            self.visibility = "shared"

    task = Task()

    monkeypatch.setattr(ps, "_has_share", lambda _db, _tid, uid: uid == viewer_id)
    assert ps._can_view_task(None, owner_id, task) is True
    assert ps._can_view_task(None, viewer_id, task) is True

    monkeypatch.setattr(ps, "_has_share", lambda _db, _tid, _uid: False)
    assert ps._can_view_task(None, viewer_id, task) is False

    task.visibility = "private"
    assert ps._can_view_task(None, viewer_id, task) is False
