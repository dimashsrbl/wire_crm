from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from backend.services import deletion_request_service as drs


class _FakeSession:
    def __init__(self) -> None:
        self._pending = None

    def scalar(self, _stmt):
        return self._pending

    def set_pending(self, row) -> None:
        self._pending = row


def test_admin_cannot_request_deletion() -> None:
    db = _FakeSession()
    user = {"id": str(uuid4()), "role": "admin"}
    with patch.object(drs, "_assert_can_view"):
        with patch.object(drs, "_pending_for_entity", return_value=None):
            assert drs.can_request_deletion(db, user, "ncr", str(uuid4())) is False


def test_non_admin_can_request_when_no_pending() -> None:
    db = _FakeSession()
    user = {"id": str(uuid4()), "role": "employee"}
    with patch.object(drs, "_assert_can_view"):
        with patch.object(drs, "_pending_for_entity", return_value=None):
            assert drs.can_request_deletion(db, user, "mr", str(uuid4())) is True


def test_pending_blocks_new_request() -> None:
    db = _FakeSession()
    user = {"id": str(uuid4()), "role": "employee"}
    with patch.object(drs, "_assert_can_view"):
        with patch.object(drs, "_pending_for_entity", return_value=SimpleNamespace(id=uuid4())):
            assert drs.can_request_deletion(db, user, "pr", str(uuid4())) is False
