from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import conference_service as cs

NOW = datetime(2026, 9, 17, 6, 0, tzinfo=timezone.utc)  # 11:00 по Алматы


class FakeDb:
    """Минимальная замена Session: отдаёт заранее заданное пересечение."""

    def __init__(self, clash=None):
        self.clash = clash
        self.added = []
        self.deleted = []
        self.committed = 0
        self.stored = {}

    def scalars(self, _stmt):
        clash = self.clash
        return SimpleNamespace(first=lambda: clash, unique=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def refresh(self, _row):
        return None

    def delete(self, row):
        self.deleted.append(row)

    def get(self, _model, key):
        return self.stored.get(key)


def _booking(*, start, end, user_id=None, title="Планёрка", user=None):
    return SimpleNamespace(
        id=uuid4(),
        title=title,
        start_at=start,
        end_at=end,
        user_id=user_id or uuid4(),
        user=user,
    )


def _user(role="employee", uid=None):
    return {"id": str(uid or uuid4()), "role": role}


def test_local_times_are_shown_in_company_tz():
    user = _user()
    row = _booking(
        start=datetime(2026, 9, 18, 5, 0, tzinfo=timezone.utc),
        end=datetime(2026, 9, 18, 6, 30, tzinfo=timezone.utc),
        user_id=uuid4(),
    )
    with patch.object(cs, "_now", return_value=NOW):
        data = cs._booking_dict(row, user)
    assert data["day"] == "2026-09-18"
    assert (data["start_time"], data["end_time"]) == ("10:00", "11:30")
    assert data["minutes"] == 90
    assert data["is_mine"] is False
    assert data["is_past"] is False


def test_own_future_booking_can_be_cancelled_by_author_and_management():
    uid = uuid4()
    row = _booking(
        start=datetime(2026, 9, 18, 5, 0, tzinfo=timezone.utc),
        end=datetime(2026, 9, 18, 6, 0, tzinfo=timezone.utc),
        user_id=uid,
    )
    with patch.object(cs, "_now", return_value=NOW):
        mine = cs._booking_dict(row, _user(uid=uid))
        other = cs._booking_dict(row, _user())
        boss = cs._booking_dict(row, _user(role="management"))
    assert mine["is_mine"] is True and mine["can_cancel"] is True
    assert other["can_cancel"] is False
    assert boss["can_cancel"] is True


def test_past_booking_is_not_cancellable():
    row = _booking(
        start=datetime(2026, 9, 16, 5, 0, tzinfo=timezone.utc),
        end=datetime(2026, 9, 16, 6, 0, tzinfo=timezone.utc),
    )
    with patch.object(cs, "_now", return_value=NOW):
        data = cs._booking_dict(row, _user(role="admin"))
    assert data["is_past"] is True
    assert data["can_cancel"] is False


@pytest.mark.parametrize("value", ["", "9", "25:00", "10:70", "abc", "10:07"])
def test_bad_time_is_rejected(value):
    with pytest.raises(HTTPException) as exc:
        cs._parse_time(value, "время начала")
    assert exc.value.status_code == 400


def test_time_step_of_five_minutes_is_accepted():
    assert cs._parse_time("10:05", "время начала").minute == 5
    assert cs._parse_time("9:30", "время начала").hour == 9


def test_month_bounds_cover_whole_month_in_company_tz():
    start, end = cs._month_bounds(2026, 9)
    assert start == datetime(2026, 8, 31, 19, 0, tzinfo=timezone.utc)  # 1 сентября 00:00 +05
    assert end == datetime(2026, 9, 30, 19, 0, tzinfo=timezone.utc)  # 1 октября 00:00 +05


@pytest.mark.parametrize("month", [0, 13])
def test_bad_month_is_rejected(month):
    with pytest.raises(HTTPException):
        cs._month_bounds(2026, month)


def test_booking_is_created_for_selected_day_and_times():
    db = FakeDb()
    user = _user()
    with patch.object(cs, "_now", return_value=NOW):
        data = cs.create_booking(db, user, day="2026-09-18", start_time="14:00", end_time="15:30", title="  Планёрка  ")
    assert db.committed == 1 and len(db.added) == 1
    row = db.added[0]
    assert row.title == "Планёрка"
    assert row.start_at == datetime(2026, 9, 18, 9, 0, tzinfo=timezone.utc)
    assert row.end_at == datetime(2026, 9, 18, 10, 30, tzinfo=timezone.utc)
    assert (data["start_time"], data["end_time"], data["day"]) == ("14:00", "15:30", "2026-09-18")


def test_end_before_start_is_rejected():
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as exc:
            cs.create_booking(FakeDb(), _user(), day="2026-09-18", start_time="15:00", end_time="14:00")
    assert exc.value.status_code == 400
    assert "позже" in exc.value.detail


def test_too_short_and_too_long_bookings_are_rejected():
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as short:
            cs.create_booking(FakeDb(), _user(), day="2026-09-18", start_time="10:00", end_time="10:05")
        with pytest.raises(HTTPException) as long:
            cs.create_booking(FakeDb(), _user(), day="2026-09-18", start_time="08:00", end_time="23:00")
    assert short.value.status_code == 400 and long.value.status_code == 400


def test_booking_in_the_past_is_rejected():
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as exc:
            cs.create_booking(FakeDb(), _user(), day="2026-09-17", start_time="09:00", end_time="10:00")
    assert exc.value.status_code == 400
    assert "прошедшее" in exc.value.detail


def test_overlapping_booking_is_rejected_with_busy_range():
    clash = _booking(
        start=datetime(2026, 9, 18, 9, 0, tzinfo=timezone.utc),  # 14:00–15:00 по Алматы
        end=datetime(2026, 9, 18, 10, 0, tzinfo=timezone.utc),
        user=SimpleNamespace(first_name="Иван", last_name="Петров", display_name="Иван Петров"),
    )
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as exc:
            cs.create_booking(FakeDb(clash), _user(), day="2026-09-18", start_time="14:30", end_time="16:00")
    assert exc.value.status_code == 409
    assert "14:00–15:00" in exc.value.detail


def test_touching_intervals_do_not_overlap():
    """Бронь 14:00–15:00 не мешает следующей 15:00–16:00 — проверка условий выборки."""
    db = FakeDb()
    with patch.object(cs, "_now", return_value=NOW):
        cs.create_booking(db, _user(), day="2026-09-18", start_time="15:00", end_time="16:00")
    assert db.committed == 1


def test_only_author_or_management_can_remove_booking():
    uid = uuid4()
    row = _booking(
        start=datetime(2026, 9, 18, 5, 0, tzinfo=timezone.utc),
        end=datetime(2026, 9, 18, 6, 0, tzinfo=timezone.utc),
        user_id=uid,
    )
    db = FakeDb()
    db.stored[row.id] = row
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as exc:
            cs.delete_booking(db, _user(), row.id)
        assert exc.value.status_code == 403
        cs.delete_booking(db, _user(uid=uid), row.id)
    assert db.deleted == [row]


def test_removing_past_booking_is_rejected():
    row = _booking(
        start=datetime(2026, 9, 15, 5, 0, tzinfo=timezone.utc),
        end=datetime(2026, 9, 15, 6, 0, tzinfo=timezone.utc),
    )
    db = FakeDb()
    db.stored[row.id] = row
    with patch.object(cs, "_now", return_value=NOW):
        with pytest.raises(HTTPException) as exc:
            cs.delete_booking(db, _user(role="admin"), row.id)
    assert exc.value.status_code == 400


def test_missing_booking_gives_404():
    with pytest.raises(HTTPException) as exc:
        cs.delete_booking(FakeDb(), _user(role="admin"), uuid4())
    assert exc.value.status_code == 404


def test_bad_day_is_rejected():
    with pytest.raises(HTTPException):
        cs._parse_day("18.09.2026")
