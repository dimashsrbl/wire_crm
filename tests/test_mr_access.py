from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from backend.services import mr_service as ms


class _FakeSession:
    def __init__(self, user: SimpleNamespace | None) -> None:
        self._user = user

    def get(self, _model, key):
        if self._user and key == self._user.id:
            return self._user
        return None


def test_any_active_user_can_create_mr() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=True))
    user = {"id": str(uid), "role": "employee"}
    assert ms.can_create_mr(db, user) is True
    assert ms.can_access_mr_nav(db, user) is True


def test_inactive_user_cannot_create_mr() -> None:
    uid = uuid4()
    db = _FakeSession(SimpleNamespace(id=uid, is_active=False))
    user = {"id": str(uid), "role": "employee"}
    assert ms.can_create_mr(db, user) is False
