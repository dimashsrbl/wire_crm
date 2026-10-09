from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from backend.services import rw_service as rws


def _approval(role: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(role=role, status=status, comment=None, decided_at=None)


def test_rw_resume_status_returns_master_stage() -> None:
    row = SimpleNamespace(
        status="draft",
        approvals=[
            _approval("otk_head", "approved"),
            _approval("pm", "approved"),
            _approval("tech_dir", "approved"),
            _approval("workshop", "approved"),
            _approval("master", "pending"),
        ],
    )
    assert rws._rw_resume_status(row) == "await_master"


def test_rw_resume_status_reopens_revision_role() -> None:
    pm = _approval("pm", "revision")
    row = SimpleNamespace(
        status="draft",
        approvals=[
            _approval("otk_head", "approved"),
            pm,
        ],
    )
    assert rws._rw_resume_status(row) == "await_pm"
    assert pm.status == "pending"
    assert pm.decided_at is None


def test_rw_resume_status_none_for_fresh_draft() -> None:
    row = SimpleNamespace(status="draft", approvals=[])
    assert rws._rw_resume_status(row) is None
