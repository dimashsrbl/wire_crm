from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from backend.services import ncr_service as ns


class _FakeSession:
    def __init__(self, user: SimpleNamespace | None) -> None:
        self._user = user

    def get(self, _model, key):
        if self._user and key == self._user.id:
            return self._user
        return None


def test_any_active_user_can_view_ncr_nav() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=True))
    user = {"id": str(uid), "role": "employee"}
    assert ns.can_access_ncr_nav(db, user) is True
    assert ns.can_see_ncr_dashboard(db, user) is True
    row = SimpleNamespace(id=uuid4())
    assert ns._can_view(db, user, row) is True


def test_inactive_user_cannot_view_ncr() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=False))
    user = {"id": str(uid), "role": "employee"}
    assert ns.can_access_ncr_nav(db, user) is False
    row = SimpleNamespace(id=uuid4())
    assert ns._can_view(db, user, row) is False


def test_only_otk_can_create_ncr() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=True))
    user = {"id": str(uid), "role": "employee"}
    with patch.object(ns, "is_otk_user_id", return_value=False):
        assert ns.can_create_ncr(db, user) is False
    with patch.object(ns, "is_otk_user_id", return_value=True):
        assert ns.can_create_ncr(db, user) is True


def test_admin_can_create_ncr_without_otk_flag() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=True))
    user = {"id": str(uid), "role": "admin"}
    with patch.object(ns, "is_otk_user_id", return_value=False):
        assert ns.can_create_ncr(db, user) is True
