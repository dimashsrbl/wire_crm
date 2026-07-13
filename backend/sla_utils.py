from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from dateutil import tz

from backend.config import get_settings

TZ = tz.gettz("Asia/Almaty")


def _parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def _to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ)


def _is_workday(dt: datetime) -> bool:
    local = _to_local(dt)
    return local.weekday() < 5


def _work_bounds(local_date) -> tuple[datetime, datetime]:
    settings = get_settings()
    start = datetime.combine(local_date, _parse_hhmm(settings.wiretech_work_hours_start), tzinfo=TZ)
    end = datetime.combine(local_date, _parse_hhmm(settings.wiretech_work_hours_end), tzinfo=TZ)
    return start, end


def add_business_hours(start: datetime, hours: float) -> datetime:
    if hours <= 0:
        return start
    current = _to_local(start)
    remaining = hours * 3600

    while remaining > 0:
        if not _is_workday(current):
            current = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)
            continue
        day_start, day_end = _work_bounds(current.date())
        if current < day_start:
            current = day_start
        if current >= day_end:
            current = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)
            continue
        available = (day_end - current).total_seconds()
        if remaining <= available:
            return current + timedelta(seconds=remaining)
        remaining -= available
        current = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)

    return current


def business_hours_between(start: datetime, end: datetime) -> float:
    if end <= start:
        return 0.0
    current = _to_local(start)
    end_local = _to_local(end)
    total = 0.0

    while current < end_local:
        if not _is_workday(current):
            current = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)
            continue
        day_start, day_end = _work_bounds(current.date())
        window_start = max(current, day_start)
        window_end = min(end_local, day_end)
        if window_start < window_end:
            total += (window_end - window_start).total_seconds()
        current = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)

    return total / 3600.0
