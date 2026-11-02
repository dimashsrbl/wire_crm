from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.services import meeting_service as ms


def test_place_requires_text_for_other_location() -> None:
    assert ms._place({"place_kind": "conference", "place": "игнор"}) == ("conference", "")
    assert ms._place({"place_kind": "other", "place": " Цех 2 "}) == ("other", "Цех 2")
    with pytest.raises(HTTPException):
        ms._place({"place_kind": "other", "place": ""})
    with pytest.raises(HTTPException):
        ms._place({})


def test_reminder_is_skipped_when_meeting_starts_within_hour() -> None:
    now = datetime.now(timezone.utc)
    soon = SimpleNamespace(start_at=now + timedelta(minutes=30), reminder_sent_at=None)
    ms._arm_reminder(soon)
    assert soon.reminder_sent_at is not None
    later = SimpleNamespace(start_at=now + timedelta(hours=3), reminder_sent_at=now)
    ms._arm_reminder(later)
    assert later.reminder_sent_at is None


def test_window_rejects_past_and_reversed_time() -> None:
    with pytest.raises(HTTPException):
        ms._window({"day": "2020-01-01", "start_time": "10:00", "end_time": "11:00"})
    with pytest.raises(HTTPException):
        ms._window({"day": "2099-01-01", "start_time": "11:00", "end_time": "10:00"})
    start, end = ms._window({"day": "2099-01-01", "start_time": "10:00", "end_time": "11:30"})
    assert end - start == timedelta(minutes=90)
