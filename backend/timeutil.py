"""Единый часовой пояс CRM для экрана, Word и Excel.

В БД всё хранится в UTC. Показ — Asia/Almaty (UTC+5): 16:00 MSK → 18:00.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from backend.config import get_settings

DEFAULT_TZ = "Asia/Almaty"


def app_tz() -> ZoneInfo:
    name = (get_settings().wiretech_timezone or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def to_app_tz(dt: datetime | date | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(app_tz())
    return datetime(dt.year, dt.month, dt.day, tzinfo=app_tz())


def fmt_date_ru(dt: datetime | date | None) -> str:
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        return to_app_tz(dt).strftime("%d.%m.%Y")
    return dt.strftime("%d.%m.%Y")


def fmt_datetime_ru(dt: datetime | date | None) -> str:
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        return to_app_tz(dt).strftime("%d.%m.%Y %H:%M")
    return dt.strftime("%d.%m.%Y")
