from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from backend.services import edit_request_service as ers


class _FakeSession:
    def __init__(self) -> None:
        self._pending = None

    def scalar(self, _stmt):
        return self._pending

    def set_pending(self, row) -> None:
        self._pending = row


def test_admin_cannot_request_edit() -> None:
    db = _FakeSession()
    user = {"id": str(uuid4()), "role": "admin"}
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                assert ers.can_request_edit(db, user, "dr", str(uuid4())) is False


def test_non_creator_cannot_request_edit() -> None:
    db = _FakeSession()
    creator_id = uuid4()
    user = {"id": str(uuid4()), "role": "employee"}
    row = SimpleNamespace(
        creator_id=creator_id,
        status="await_pm",
        initiator_edit_unlocked_at=None,
        responsible_edit_unlocked_at=None,
        responsible_designer_id=None,
    )
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                with patch.object(ers, "_load_entity", return_value=row):
                    with patch("backend.services.ncr_service.is_tech_user_id", return_value=False):
                        assert ers.can_request_edit(db, user, "dr", str(uuid4())) is False


def test_creator_can_request_when_in_workflow() -> None:
    db = _FakeSession()
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = SimpleNamespace(
        creator_id=uid,
        status="await_pm",
        initiator_edit_unlocked_at=None,
        responsible_edit_unlocked_at=None,
        responsible_designer_id=None,
    )
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                with patch.object(ers, "_load_entity", return_value=row):
                    assert ers.can_request_edit(db, user, "dr", str(uuid4())) is True


def test_draft_blocks_edit_request() -> None:
    db = _FakeSession()
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = SimpleNamespace(
        creator_id=uid,
        status="draft",
        initiator_edit_unlocked_at=None,
        responsible_edit_unlocked_at=None,
        responsible_designer_id=None,
    )
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                with patch.object(ers, "_load_entity", return_value=row):
                    assert ers.can_request_edit(db, user, "rw", str(uuid4())) is False


def test_pr_not_supported() -> None:
    db = _FakeSession()
    user = {"id": str(uuid4()), "role": "employee"}
    try:
        ers.can_request_edit(db, user, "pr", str(uuid4()))
        assert False, "expected HTTPException"
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 400
