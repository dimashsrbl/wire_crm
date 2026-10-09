"""Ведущий забирает чертёж у технолога, пока тот не согласовал."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import dwg_service as ds


def _row(*, status="await_tech", lead_id=None, tech_status="pending"):
    lead_id = lead_id or uuid4()
    tech = SimpleNamespace(role="tech", status=tech_status, user_id=uuid4())
    lead = SimpleNamespace(role="lead", status="approved", comment="ok", decided_at="x", user_id=lead_id)
    return SimpleNamespace(
        id=uuid4(),
        number="DWG-2026-0001",
        status=status,
        lead_id=lead_id,
        tech_id=uuid4(),
        tech_comment="было",
        lead_comment="ок",
        title="Кронштейн",
        approvals=[lead, tech],
        updated_at=None,
    )


def test_only_sending_lead_can_recall_while_tech_is_pending():
    lead_id = uuid4()
    row = _row(lead_id=lead_id)
    assert ds._can_recall_from_tech({"id": str(lead_id)}, row) is True
    assert ds._can_recall_from_tech({"id": str(uuid4())}, row) is False
    row.status = "await_configurator"
    assert ds._can_recall_from_tech({"id": str(lead_id)}, row) is False


def test_recall_returns_drawing_to_lead_and_drops_tech_step(monkeypatch):
    lead_id = uuid4()
    row = _row(lead_id=lead_id)
    tech_id = row.tech_id
    deleted = []

    class Db:
        def delete(self, obj):
            deleted.append(obj)

        def commit(self):
            self.committed = True

        def add(self, _obj):
            raise AssertionError("lead approval already exists")

    notes = []
    monkeypatch.setattr(ds, "_load", lambda _db, _id: row)
    monkeypatch.setattr(ds, "_can_view", lambda *_a, **_k: True)
    monkeypatch.setattr(ds, "notify", lambda *_a, **kwargs: notes.append(kwargs))
    monkeypatch.setattr(ds, "get_dwg", lambda *_a, **_k: {"status": row.status})

    result = ds.recall_from_tech(Db(), {"id": str(lead_id)}, row.id)
    assert result["status"] == "await_lead"
    assert row.status == "await_lead"
    assert row.tech_id is None
    assert row.lead_comment is None
    assert deleted[0].role == "tech"
    assert all(a.role != "tech" for a in row.approvals)
    lead = next(a for a in row.approvals if a.role == "lead")
    assert lead.status == "pending"
    assert lead.decided_at is None
    assert notes[0]["user_id"] == tech_id


def test_recall_refuses_after_tech_approved(monkeypatch):
    lead_id = uuid4()
    row = _row(lead_id=lead_id, tech_status="approved")
    assert ds._can_recall_from_tech({"id": str(lead_id)}, row) is False

    class Db:
        def delete(self, _obj):
            raise AssertionError("must not delete")

    monkeypatch.setattr(ds, "_load", lambda _db, _id: row)
    monkeypatch.setattr(ds, "_can_view", lambda *_a, **_k: True)
    with pytest.raises(HTTPException) as exc:
        ds.recall_from_tech(Db(), {"id": str(lead_id), "role": "employee"}, row.id)
    assert exc.value.status_code == 400
    assert row.status == "await_tech"


def test_creator_can_edit_until_lead_approves():
    creator_id = uuid4()
    user = {"id": str(creator_id), "role": "employee"}
    row = SimpleNamespace(status="await_lead", creator_id=creator_id, lead_id=uuid4())
    assert ds._can_edit_fields(None, user, row) is True
    row.status = "await_tech"
    assert ds._can_edit_fields(None, user, row) is False
    row.status = "draft"
    assert ds._can_edit_fields(None, user, row) is True
