"""Конференц-зал: календарь занятости и бронирование интервалов."""

from __future__ import annotations

import calendar as calendar_mod
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.models.orm import ConferenceBooking, User
from backend.timeutil import app_tz
from backend.user_names import user_name_fields

# Бронь: минимум 15 минут, максимум рабочий день, шаг — 5 минут.
MIN_MINUTES = 15
MAX_MINUTES = 12 * 60
STEP_MINUTES = 5
MAX_TITLE_LEN = 256


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_adminish(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"}


def _short(row: User | None) -> str:
    if not row:
        return ""
    names = user_name_fields(row)
    return names["short_name"] or row.display_name or ""


def _local(dt: datetime) -> datetime:
    value = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return value.astimezone(app_tz())


def _parse_day(raw: Any) -> date:
    text = str(raw or "").strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректная дата брони") from exc


def _parse_time(raw: Any, label: str) -> time:
    text = str(raw or "").strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not match:
        raise HTTPException(status_code=400, detail=f"Укажите {label} в формате ЧЧ:ММ")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise HTTPException(status_code=400, detail=f"Некорректное {label}")
    if minute % STEP_MINUTES != 0:
        raise HTTPException(status_code=400, detail=f"Шаг времени — {STEP_MINUTES} минут")
    return time(hour=hour, minute=minute)


def _to_utc(day: date, value: time) -> datetime:
    return datetime.combine(day, value, tzinfo=app_tz()).astimezone(timezone.utc)


def _month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    if month < 1 or month > 12:
        raise HTTPException(status_code=400, detail="Некорректный месяц")
    if year < 2000 or year > 2100:
        raise HTTPException(status_code=400, detail="Некорректный год")
    first = date(year, month, 1)
    last_day = calendar_mod.monthrange(year, month)[1]
    start = _to_utc(first, time.min)
    end = _to_utc(date(year, month, last_day) + timedelta(days=1), time.min)
    return start, end


def _booking_dict(row: ConferenceBooking, user: dict[str, Any]) -> dict[str, Any]:
    start = _local(row.start_at)
    end = _local(row.end_at)
    mine = str(row.user_id) == user.get("id")
    return {
        "id": str(row.id),
        "day": start.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "end_at": row.end_at.isoformat() if row.end_at else None,
        "minutes": int((row.end_at - row.start_at).total_seconds() // 60),
        "title": row.title or "",
        "user_id": str(row.user_id),
        "user": _short(getattr(row, "user", None)),
        "is_mine": mine,
        "is_past": row.end_at <= _now(),
        "can_cancel": (mine or _is_adminish(user)) and row.end_at > _now(),
    }


def _overlapping(
    db: Session, start_at: datetime, end_at: datetime, *, exclude_id: uuid.UUID | None = None
) -> ConferenceBooking | None:
    stmt = (
        select(ConferenceBooking)
        .options(joinedload(ConferenceBooking.user))
        .where(ConferenceBooking.start_at < end_at, ConferenceBooking.end_at > start_at)
        .order_by(ConferenceBooking.start_at)
    )
    if exclude_id:
        stmt = stmt.where(ConferenceBooking.id != exclude_id)
    return db.scalars(stmt).first()


def list_month(db: Session, user: dict[str, Any], *, year: int, month: int) -> dict[str, Any]:
    """Занятость зала за месяц: по дням, для календаря."""
    start, end = _month_bounds(year, month)
    rows = db.scalars(
        select(ConferenceBooking)
        .options(joinedload(ConferenceBooking.user))
        .where(ConferenceBooking.start_at >= start, ConferenceBooking.start_at < end)
        .order_by(ConferenceBooking.start_at)
    ).unique().all()
    from backend.services.meeting_service import meetings_by_booking

    meetings = meetings_by_booking(db, [r.id for r in rows])
    items = []
    for r in rows:
        item = _booking_dict(r, user)
        meeting = meetings.get(r.id)
        if meeting:
            item["meeting_id"] = str(meeting.id)
            item["meeting_participants"] = len(meeting.participants)
            item["can_cancel"] = False
        items.append(item)
    today = _local(_now()).date()
    return {
        "year": year,
        "month": month,
        "today": today.isoformat(),
        "items": items,
        "total": len(items),
        "min_minutes": MIN_MINUTES,
        "max_minutes": MAX_MINUTES,
        "step_minutes": STEP_MINUTES,
        "can_book": True,
    }


def create_booking(
    db: Session,
    user: dict[str, Any],
    *,
    day: Any,
    start_time: Any,
    end_time: Any,
    title: str = "",
) -> dict[str, Any]:
    """Забронировать зал: день + начало и конец. Пересечения запрещены."""
    booking_day = _parse_day(day)
    start_value = _parse_time(start_time, "время начала")
    end_value = _parse_time(end_time, "время окончания")
    start_at = _to_utc(booking_day, start_value)
    end_at = _to_utc(booking_day, end_value)
    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="Конец брони должен быть позже начала")
    minutes = int((end_at - start_at).total_seconds() // 60)
    if minutes < MIN_MINUTES:
        raise HTTPException(status_code=400, detail=f"Минимальная бронь — {MIN_MINUTES} минут")
    if minutes > MAX_MINUTES:
        raise HTTPException(status_code=400, detail=f"Максимальная бронь — {MAX_MINUTES // 60} часов")
    if end_at <= _now():
        raise HTTPException(status_code=400, detail="Нельзя бронировать зал на прошедшее время")

    clash = _overlapping(db, start_at, end_at)
    if clash:
        busy = f"{_local(clash.start_at):%H:%M}–{_local(clash.end_at):%H:%M}"
        who = _short(getattr(clash, "user", None))
        raise HTTPException(
            status_code=409,
            detail=f"Зал уже занят {busy}{f' ({who})' if who else ''}",
        )

    row = ConferenceBooking(
        title=str(title or "").strip()[:MAX_TITLE_LEN],
        start_at=start_at,
        end_at=end_at,
        user_id=uuid.UUID(user["id"]),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _booking_dict(row, user)


def delete_booking(db: Session, user: dict[str, Any], booking_id: uuid.UUID) -> None:
    """Снять бронь: автор или руководство/админ."""
    row = db.get(ConferenceBooking, booking_id)
    if not row:
        raise HTTPException(status_code=404, detail="Бронь не найдена")
    if str(row.user_id) != user.get("id") and not _is_adminish(user):
        raise HTTPException(status_code=403, detail="Снять бронь может автор или руководство")
    if row.end_at <= _now():
        raise HTTPException(status_code=400, detail="Прошедшую бронь снять нельзя")
    from backend.services.meeting_service import meetings_by_booking

    if meetings_by_booking(db, [row.id]):
        raise HTTPException(
            status_code=400,
            detail="Эта бронь — собрание. Перенесите или отмените его в разделе «Собрания».",
        )
    db.delete(row)
    db.commit()
