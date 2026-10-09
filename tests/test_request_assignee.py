from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.access import validate_request_assignee

class _FakeSession:
    def __init__(self, mapping: dict) -> None:
        self._mapping = mapping

    def get(self, _model, key):
        return self._mapping.get(key)


def test_other_type_allows_cross_department_assignee() -> None:
    type_id = uuid4()
    dept_a = uuid4()
    dept_b = uuid4()
    assignee_id = uuid4()
    db = _FakeSession(
        {
            type_id: SimpleNamespace(code="other"),
            assignee_id: SimpleNamespace(id=assignee_id, is_active=True, department_id=dept_b),
        }
    )
    user = validate_request_assignee(db, assignee_id, dept_a, type_id=type_id)
    assert user.department_id == dept_b


def test_non_other_type_requires_same_department() -> None:
    type_id = uuid4()
    dept_a = uuid4()
    assignee_id = uuid4()
    db = _FakeSession(
        {
            type_id: SimpleNamespace(code="it"),
            assignee_id: SimpleNamespace(id=assignee_id, is_active=True, department_id=dept_a),
        }
    )
    user = validate_request_assignee(db, assignee_id, dept_a, type_id=type_id)
    assert user.department_id == dept_a
