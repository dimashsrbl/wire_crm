"""Статусы на 24 часа."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import status_service as svc
from backend.timeutil import app_tz


def test_clean_text_rejects_empty() -> None:
    with pytest.raises(HTTPException) as ei:
        svc._clean_text("   ")
    assert ei.value.status_code == 400


def test_clean_text_trims_and_limits() -> None:
    assert svc._clean_text("  hello   world  ") == "hello world"
    with pytest.raises(HTTPException):
        svc._clean_text("x" * (svc.MAX_TEXT + 1))


def test_status_to_dict_expires_in() -> None:
    now = svc._now()
    user = SimpleNamespace(
        id=uuid4(),
        login="a.b",
        display_name="A B",
        first_name="A",
        last_name="B",
        role="employee",
        department_id=None,
        position_id=None,
        is_active=True,
        job_title="Tech",
        bio=None,
        email=None,
        email_notifications=True,
        avatar_path=None,
        created_at=None,
        department=None,
    )
    row = SimpleNamespace(
        id=uuid4(),
        user_id=user.id,
        text="На месте",
        mood="👋",
        created_at=now,
        expires_at=now + timedelta(hours=12),
        user=user,
    )
    d = svc.status_to_dict(row, viewer_id=user.id)
    assert d["is_mine"] is True
    assert d["mood"] == "👋"
    assert 11 * 3600 < d["expires_in_seconds"] <= 12 * 3600
    assert d["user"]["login"] == "a.b"


def test_meta_has_presets() -> None:
    m = svc.meta()
    assert m["ttl_hours"] == 24
    assert m["presets"]
    assert any("обед" in p["text"].lower() for p in m["presets"])
