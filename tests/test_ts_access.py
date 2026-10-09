from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from backend.services import ts_service as ts


def test_can_view_all_ts_admin_and_management() -> None:
    assert ts.can_view_all_ts({"role": "admin"}) is True
    assert ts.can_view_all_ts({"role": "management"}) is True
    assert ts.can_view_all_ts({"role": "employee"}) is False


def test_can_manage_ts_admin_only() -> None:
    assert ts.can_manage_ts({"role": "admin"}) is True
    assert ts.can_manage_ts({"role": "management"}) is False
    assert ts.can_manage_ts({"role": "employee"}) is False


def test_can_access_ts_any_user_with_id() -> None:
    assert ts.can_access_ts(None, {"id": str(uuid4())}) is True
    assert ts.can_access_ts(None, {"role": "employee"}) is False


def test_ts_photo_formats_include_jpeg() -> None:
    assert ".jpeg" in ts.TS_PHOTO_SUFFIXES
    assert ".jpg" in ts.TS_PHOTO_SUFFIXES
    assert ".png" in ts.TS_PHOTO_SUFFIXES


def test_can_chat_ts_creator_and_admin_only() -> None:
    creator_id = str(uuid4())
    row = SimpleNamespace(status="open", creator_id=creator_id)
    assert ts.can_chat_ts({"id": creator_id, "role": "employee"}, row) is True
    assert ts.can_chat_ts({"id": str(uuid4()), "role": "admin"}, row) is True
    assert ts.can_chat_ts({"id": str(uuid4()), "role": "management"}, row) is False
    closed = SimpleNamespace(status="closed", creator_id=creator_id)
    assert ts.can_chat_ts({"id": creator_id, "role": "employee"}, closed) is False
