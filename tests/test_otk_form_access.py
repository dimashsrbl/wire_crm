"""ОТК должен открывать связанные с NCR формы (DEV-CON / ECP / MR)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from backend.services import devcon_service as devcon
from backend.services import ecp_service as ecp
from backend.services import mr_service as mr


def test_otk_can_access_devcon():
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    db = SimpleNamespace()
    with (
        patch.object(devcon, "can_create_devcon", return_value=False),
        patch.object(devcon, "is_otk_user_id", return_value=True),
        patch.object(devcon, "_signer_users", return_value={}),
    ):
        assert devcon.can_access_devcon(db, user) is True


def test_otk_can_access_ecp():
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    db = SimpleNamespace()
    with (
        patch.object(ecp, "can_create_ecp", return_value=False),
        patch.object(ecp, "is_otk_user_id", return_value=True),
        patch.object(ecp, "_signer_users", return_value={}),
    ):
        assert ecp.can_access_ecp(db, user) is True


def test_otk_can_view_mr():
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = SimpleNamespace(
        creator_id=uuid4(),
        assignee_id=None,
        approvals=[],
        status="in_approval",
        ncr_id=None,
    )
    db = SimpleNamespace()
    with (
        patch.object(mr, "is_workshop_head_user_id", return_value=False),
        patch.object(mr.ncr_svc, "is_tech_user_id", return_value=False),
        patch.object(mr.ncr_svc, "is_otk_user_id", return_value=True),
    ):
        assert mr._can_view(db, user, row) is True
