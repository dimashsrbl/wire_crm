from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import dwg_service as ds


class _FakeSession:
    def __init__(self, users: dict | None = None) -> None:
        self._users = users or {}

    def get(self, _model, key):
        return self._users.get(key)


def test_parse_tech_assignee_requires_selection(monkeypatch) -> None:
    db = _FakeSession()
    with pytest.raises(HTTPException) as exc:
        ds._parse_tech_assignee(db, {})
    assert exc.value.status_code == 400


def test_parse_tech_assignee_validates_tech_role(monkeypatch) -> None:
    tech_id = uuid4()
    db = _FakeSession({tech_id: SimpleNamespace(id=tech_id, is_active=True)})
    monkeypatch.setattr(ds.ncr_svc, "is_tech_user_id", lambda _db, uid: uid == tech_id)
    assert ds._parse_tech_assignee(db, {"tech_id": str(tech_id)}) == tech_id
