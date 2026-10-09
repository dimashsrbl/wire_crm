"""Строка «Инженер ОТК» в блоке согласования переделки подписывается тем, кто согласовал от ОТК."""

from __future__ import annotations

import inspect
from datetime import datetime, timezone
from types import SimpleNamespace

from backend.services import rw_service as rw

HEAD = SimpleNamespace(first_name="Айдан", last_name="Есман", display_name="Есман Айдан")
ENGINEER = SimpleNamespace(first_name="Максат", last_name="Айтмаганов", display_name="Айтмаганов Максат")
HEAD_AT = datetime(2026, 9, 18, 13, 40, tzinfo=timezone.utc)  # 18:40 по Алматы
QC_AT = datetime(2026, 9, 20, 4, 18, tzinfo=timezone.utc)  # 09:18 по Алматы


def _approval(role, status, user, decided_at):
    return SimpleNamespace(role=role, status=status, user=user, decided_at=decided_at)


def _row(*, approvals, qc_engineer=ENGINEER, otk_head=HEAD, status="await_pm"):
    return SimpleNamespace(approvals=approvals, qc_engineer=qc_engineer, otk_head=otk_head, status=status)


def test_head_approval_signs_the_otk_row_before_qc_closes():
    row = _row(approvals=[_approval("otk_head", "approved", HEAD, HEAD_AT)])
    name, dt = rw._otk_approval_name_date(row)
    assert name == "Есман А."
    assert dt == rw._fmt_datetime_ru(HEAD_AT)


def test_head_approval_signs_even_while_request_is_back_in_draft():
    """Возврат на доработку не должен стирать уже поставленную подпись ОТК."""
    row = _row(approvals=[_approval("otk_head", "approved", HEAD, HEAD_AT)], status="draft")
    name, dt = rw._otk_approval_name_date(row)
    assert (name, dt) == ("Есман А.", rw._fmt_datetime_ru(HEAD_AT))


def test_final_qc_signature_replaces_head_signature():
    row = _row(
        approvals=[
            _approval("otk_head", "approved", HEAD, HEAD_AT),
            _approval("qc", "approved", ENGINEER, QC_AT),
        ],
        status="closed",
    )
    name, dt = rw._otk_approval_name_date(row)
    assert name == "Айтмаганов М."
    assert dt == rw._fmt_datetime_ru(QC_AT)


def test_pending_qc_keeps_head_signature():
    row = _row(
        approvals=[
            _approval("otk_head", "approved", HEAD, HEAD_AT),
            _approval("qc", "pending", ENGINEER, None),
        ],
        status="await_qc",
    )
    assert rw._otk_approval_name_date(row) == ("Есман А.", rw._fmt_datetime_ru(HEAD_AT))


def test_assigned_engineer_is_named_without_signature_until_otk_approves():
    row = _row(approvals=[_approval("otk_head", "pending", HEAD, None)], status="await_otk_head")
    name, dt = rw._otk_approval_name_date(row)
    assert name == "Айтмаганов М."
    assert dt == ""


def test_rejected_head_decision_does_not_sign():
    row = _row(approvals=[_approval("otk_head", "rejected", HEAD, HEAD_AT)])
    name, dt = rw._otk_approval_name_date(row)
    assert name == "Айтмаганов М."
    assert dt == ""


def test_empty_row_when_nobody_from_otk_is_set():
    row = _row(approvals=[], qc_engineer=None, otk_head=None, status="draft")
    assert rw._otk_approval_name_date(row) == ("", "")


def test_export_uses_the_helper_and_draws_signature_only_with_date():
    src = inspect.getsource(rw.export_docx)
    assert "qc_name, qc_dt = _otk_approval_name_date(row)" in src
    assert "if len(cells) > 2 and name and dt:" in src
