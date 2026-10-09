from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from backend.services import dr_service as drs
from backend.services import edit_request_service as ers


def test_dr_responsible_can_request_pdf_edit() -> None:
    uid = uuid4()
    row = SimpleNamespace(
        status="await_lead_review",
        responsible_designer_id=uid,
        responsible_edit_unlocked_at=None,
    )
    user = {"id": str(uid)}
    assert drs.dr_responsible_can_request_pdf_edit(MagicMock(), user, row) is True
    other = {"id": str(uuid4())}
    assert drs.dr_responsible_can_request_pdf_edit(MagicMock(), other, row) is False


def test_dr_has_approved_steps() -> None:
    row = SimpleNamespace(approvals=[SimpleNamespace(status="pending"), SimpleNamespace(status="approved")])
    assert drs.dr_has_approved_steps(row) is True
    row2 = SimpleNamespace(approvals=[SimpleNamespace(status="pending")])
    assert drs.dr_has_approved_steps(row2) is False


def test_dr_edit_unlock_without_approvals_keeps_status() -> None:
    entity = SimpleNamespace(
        status="await_pm",
        approvals=[SimpleNamespace(status="pending")],
        initiator_edit_unlocked_at=None,
        revision_comment=None,
        updated_at=None,
    )
    req = SimpleNamespace(
        entity_type="dr",
        entity_id=str(uuid4()),
        previous_status=None,
        assigned_approver_id=None,
    )
    db = MagicMock()
    with patch.object(ers, "_load_entity", return_value=entity):
        ers._execute_edit_unlock(db, req, decision_comment="Правка")
    assert entity.initiator_edit_unlocked_at is not None
    assert entity.status == "await_pm"


def test_dr_responsible_edit_unlock_keeps_workflow() -> None:
    entity = SimpleNamespace(
        status="await_lead_review",
        approvals=[SimpleNamespace(role="lead_review", status="pending", user_id=uuid4())],
        responsible_edit_unlocked_at=None,
        revision_comment=None,
        updated_at=None,
    )
    req = SimpleNamespace(
        entity_type="dr",
        entity_id=str(uuid4()),
        previous_status=None,
        assigned_approver_id=uuid4(),
    )
    db = MagicMock()
    with patch.object(ers, "_load_entity", return_value=entity):
        ers._execute_edit_unlock(db, req, decision_comment="Добавить PDF")
    assert entity.responsible_edit_unlocked_at is not None
    assert entity.status == "await_responsible"


def test_dr_edit_unlock_with_approval_goes_draft() -> None:
    entity = SimpleNamespace(
        status="await_lead_designer",
        approvals=[SimpleNamespace(status="approved")],
        initiator_edit_unlocked_at=None,
        responsible_edit_unlocked_at=None,
        revision_comment=None,
        td_scan_path="x",
        td_scan_name="x.pdf",
        responsible_designer_id=uuid4(),
        lead_designer_id=uuid4(),
        configurator_id=uuid4(),
        submitted_at="2026-01-01",
        updated_at=None,
        id=uuid4(),
    )
    req = SimpleNamespace(
        entity_type="dr",
        entity_id=str(entity.id),
        previous_status=None,
        assigned_approver_id=None,
    )
    db = MagicMock()
    with patch.object(ers, "_load_entity", return_value=entity):
        with patch.object(drs, "_clear_approvals"):
            ers._execute_edit_unlock(db, req, decision_comment="Полный откат")
    assert entity.status == "draft"
    assert entity.initiator_edit_unlocked_at is None
