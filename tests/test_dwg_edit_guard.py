"""Чертёж: правка не обгоняет подпись технолога и не двигает маршрут, пока её не решили."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from backend.services import dwg_service as dwg
from backend.services import edit_request_service as ers
from backend.services.dwg_service import DWG_EDIT_AFTER_TECH, tech_already_approved


def _approval(role: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(role=role, status=status)


def _drawing(status: str, approvals: list | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        status=status,
        approvals=approvals or [],
        revision_comment=None,
        updated_at=None,
        creator_id=uuid4(),
        initiator_edit_unlocked_at=None,
        responsible_edit_unlocked_at=None,
    )


def test_tech_signature_blocks_new_edit_request() -> None:
    assert tech_already_approved(_drawing("await_configurator")) is True
    assert tech_already_approved(_drawing("closed")) is True
    assert tech_already_approved(_drawing("await_tech", [_approval("tech", "approved")])) is True
    assert tech_already_approved(_drawing("await_tech", [_approval("tech", "pending")])) is False
    assert tech_already_approved(_drawing("await_lead", [_approval("lead", "pending")])) is False


def test_creator_cannot_request_edit_after_tech() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = _drawing("await_configurator")
    row.creator_id = uid
    db = SimpleNamespace()
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                with patch.object(ers, "_load_entity", return_value=row):
                    assert ers.can_request_edit(db, user, "dwg", str(uuid4())) is False


def test_creator_can_request_edit_before_tech() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = _drawing("await_tech", [_approval("tech", "pending")])
    row.creator_id = uid
    db = SimpleNamespace()
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "pending_for_entity", return_value=None):
            with patch.object(ers, "_pending_deletion_for_entity", return_value=False):
                with patch.object(ers, "_load_entity", return_value=row):
                    assert ers.can_request_edit(db, user, "dwg", str(uuid4())) is True


def test_create_names_the_tech_block() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = _drawing("closed")
    row.creator_id = uid
    with patch.object(ers, "_assert_can_view"):
        with patch.object(ers, "_load_entity", return_value=row):
            try:
                ers.create(SimpleNamespace(), user, entity_type="dwg", entity_id=str(uuid4()), comment="")
                raise AssertionError("expected HTTPException")
            except HTTPException as exc:
                assert exc.status_code == 400
                assert exc.detail == DWG_EDIT_AFTER_TECH


def test_admin_approve_does_not_reopen_after_tech() -> None:
    drawing = _drawing("closed")
    req = SimpleNamespace(
        id=uuid4(),
        status="pending",
        entity_type="dwg",
        entity_id=str(uuid4()),
        entity_label="DWG-1",
        requester_id=uuid4(),
    )
    user = {"id": str(uuid4()), "role": "admin"}
    with patch.object(ers, "_load", return_value=req):
        with patch.object(ers, "_can_decide_edit_request", return_value=True):
            with patch.object(ers, "_load_entity", return_value=drawing):
                with patch.object(ers, "notify") as notify:
                    try:
                        ers.decide(SimpleNamespace(), user, req.id, decision="approved", comment="")
                        raise AssertionError("expected HTTPException")
                    except HTTPException as exc:
                        assert exc.status_code == 400
                        assert "Отклоните запрос" in exc.detail
                    notify.assert_not_called()
    assert drawing.status == "closed"
    assert req.status == "pending"


def test_admin_approve_before_tech_returns_draft() -> None:
    drawing = _drawing("await_lead", [_approval("lead", "pending")])
    req = SimpleNamespace(
        id=uuid4(),
        status="pending",
        entity_type="dwg",
        entity_id=str(uuid4()),
        entity_label="DWG-2",
        requester_id=uuid4(),
        assigned_approver_id=None,
        assigned_approver=None,
        requester=None,
        decided_by=None,
        decided_by_id=None,
        decided_at=None,
        decision_comment=None,
        previous_status="",
        comment="",
        created_at=None,
    )
    db = SimpleNamespace(commit=lambda: None)
    user = {"id": str(uuid4()), "role": "admin"}
    with patch.object(ers, "_load", return_value=req):
        with patch.object(ers, "_can_decide_edit_request", return_value=True):
            with patch.object(ers, "_load_entity", return_value=drawing):
                with patch.object(ers, "notify"):
                    result = ers.decide(db, user, req.id, decision="approved", comment="поправить подпись")
    assert drawing.status == "draft"
    assert req.status == "approved"
    assert result["status"] == "approved"


def test_route_stands_while_edit_is_pending() -> None:
    row = SimpleNamespace(id=uuid4(), status="await_tech")
    user = {"id": str(uuid4()), "role": "employee"}
    pending = SimpleNamespace(id=uuid4())
    with patch.object(dwg, "_load", return_value=row):
        with patch.object(dwg, "_can_decide", return_value=True):
            with patch("backend.services.edit_request_service.pending_for_entity", return_value=pending):
                try:
                    dwg.decide_dwg(SimpleNamespace(), user, row.id, decision="approved")
                    raise AssertionError("expected HTTPException")
                except HTTPException as exc:
                    assert exc.status_code == 400
                    assert "нерассмотренный запрос" in exc.detail
    with patch.object(dwg, "_load", return_value=row):
        with patch.object(dwg, "_can_view", return_value=True):
            with patch("backend.services.edit_request_service.pending_for_entity", return_value=pending):
                try:
                    dwg.recall_from_tech(SimpleNamespace(), user, row.id)
                    raise AssertionError("expected HTTPException")
                except HTTPException as exc:
                    assert exc.status_code == 400
