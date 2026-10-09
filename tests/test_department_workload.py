from __future__ import annotations

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import department_reassign_service as drs
from backend.services import department_workload_service as dws


def test_admin_can_access() -> None:
    db = MagicMock()
    user = {"id": str(uuid4()), "role": "admin"}
    assert dws.can_access(db, user) is True


def test_employee_cannot_access() -> None:
    db = MagicMock()
    user = {"id": str(uuid4()), "role": "employee", "department_id": str(uuid4())}
    with patch.object(dws, "headed_department_ids", return_value=set()):
        assert dws.can_access(db, user) is False


def test_head_with_headed_dept_can_access() -> None:
    db = MagicMock()
    uid = uuid4()
    user = {"id": str(uid), "role": "head", "department_id": str(uuid4())}
    with patch.object(dws, "headed_department_ids", return_value={uuid4()}):
        assert dws.can_access(db, user) is True


def test_can_reassign_in_department_admin() -> None:
    db = MagicMock()
    user = {"id": str(uuid4()), "role": "admin"}
    assert dws.can_reassign_in_department(db, user, uuid4()) is True


def test_can_reassign_in_department_head() -> None:
    db = MagicMock()
    dept_id = uuid4()
    uid = uuid4()
    user = {"id": str(uid), "role": "head", "department_id": str(dept_id)}
    with patch.object(dws, "headed_department_ids", return_value={dept_id}):
        assert dws.can_reassign_in_department(db, user, dept_id) is True


def test_reassign_dr_closed_raises() -> None:
    db = MagicMock()
    dept_id = uuid4()
    user = {"id": str(uuid4()), "role": "admin"}
    dr_id = uuid4()
    row = MagicMock()
    row.status = "closed"
    row.number = "DR-001"
    with patch.object(drs, "_require_reassign_access"):
        with patch.object(drs, "_validate_member", return_value=MagicMock()):
            with patch.object(db, "scalar", return_value=row):
                with pytest.raises(HTTPException) as exc:
                    drs.reassign(
                        db,
                        user,
                        department_id=dept_id,
                        kind="dr",
                        entity_id=dr_id,
                        role_key="responsible_designer",
                        new_user_id=uuid4(),
                    )
    assert exc.value.status_code == 400


def test_reassign_dr_responsible_success() -> None:
    db = MagicMock()
    dept_id = uuid4()
    user = {"id": str(uuid4()), "role": "admin"}
    dr_id = uuid4()
    old_uid = uuid4()
    new_uid = uuid4()
    new_user = MagicMock()
    new_user.id = new_uid
    new_user.display_name = "Новый"
    new_user.job_title = ""
    row = MagicMock()
    row.id = dr_id
    row.status = "await_responsible"
    row.number = "DR-001"
    row.responsible_designer_id = old_uid
    row.approvals = []
    with patch.object(drs, "_require_reassign_access"):
        with patch.object(drs, "_validate_member", return_value=new_user):
            with patch.object(db, "scalar", return_value=row):
                with patch.object(drs, "_notify_reassign"):
                    with patch.object(drs, "user_name_fields", return_value={"short_name": "Новый"}):
                        result = drs.reassign(
                            db,
                            user,
                            department_id=dept_id,
                            kind="dr",
                            entity_id=dr_id,
                            role_key="responsible_designer",
                            new_user_id=new_uid,
                        )
    assert result["ok"] is True
    assert row.responsible_designer_id == new_uid
    db.commit.assert_called_once()
