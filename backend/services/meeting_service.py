"""Собрания: организатор, участники, время и место.

Если место — конференц-зал, собрание держит свою бронь в расписании зала.
Другое место в расписание зала не попадает, участники получают только уведомления.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.models.orm import ConferenceBooking, Meeting, MeetingParticipant, User
from backend.services import conference_service as cs
from backend.services.notification_service import notify
from backend.timeutil import fmt_date_ru
from backend.user_names import user_name_fields

PLACE_CONFERENCE = "conference"
PLACE_OTHER = "other"
CONFERENCE_LABEL = "Конференц-зал"
REMIND_BEFORE = timedelta(hours=1)
MAX_PARTICIPANTS = 300
LIST_LIMIT = 200


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_adminish(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"}


def _uid(user: dict[str, Any]) -> uuid.UUID:
    return uuid.UUID(user["id"])


def _short(row: User | None) -> str:
    if not row:
        return ""
    return user_name_fields(row)["short_name"] or row.display_name or ""


def _person(row: User | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": str(row.id),
        "short_name": _short(row),
        "display_name": row.display_name,
        "job_title": row.job_title or "",
    }


def place_label(row: Meeting) -> str:
    return CONFERENCE_LABEL if row.place_kind == PLACE_CONFERENCE else (row.place or "")


def when_label(row: Meeting) -> str:
    start = cs._local(row.start_at)
    end = cs._local(row.end_at)
    return f"{fmt_date_ru(start)}, {start:%H:%M}–{end:%H:%M}"


def _state(row: Meeting, now: datetime) -> str:
    if row.status == "cancelled":
        return "cancelled"
    if row.end_at <= now:
        return "past"
    if row.start_at <= now:
        return "live"
    return "upcoming"


def _load_options():
    return (
        joinedload(Meeting.organizer),
        selectinload(Meeting.participants).joinedload(MeetingParticipant.user),
    )


def _participant_ids(row: Meeting) -> set[uuid.UUID]:
    return {p.user_id for p in row.participants}


def _can_view(user: dict[str, Any], row: Meeting) -> bool:
    uid = _uid(user)
    return _is_adminish(user) or row.organizer_id == uid or uid in _participant_ids(row)


def _can_manage(user: dict[str, Any], row: Meeting) -> bool:
    return row.organizer_id == _uid(user) or user.get("role") == "admin"


def meeting_dict(row: Meeting, user: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    uid = _uid(user)
    start = cs._local(row.start_at)
    end = cs._local(row.end_at)
    state = _state(row, now)
    people = sorted(
        (p.user for p in row.participants if p.user),
        key=lambda u: (_short(u) or "").lower(),
    )
    if row.organizer_id == uid:
        my_role = "organizer"
    elif uid in _participant_ids(row):
        my_role = "participant"
    else:
        my_role = "viewer"
    manage = _can_manage(user, row)
    return {
        "id": str(row.id),
        "title": row.title,
        "agenda": row.agenda or "",
        "day": start.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "start_at": row.start_at.isoformat(),
        "end_at": row.end_at.isoformat(),
        "when_label": when_label(row),
        "place_kind": row.place_kind,
        "place": row.place or "",
        "place_label": place_label(row),
        "organizer": _person(row.organizer),
        "participants": [_person(u) for u in people],
        "participant_count": len(people),
        "status": row.status,
        "state": state,
        "my_role": my_role,
        "can_edit": manage and state == "upcoming",
        "can_cancel": manage and state in {"upcoming", "live"},
    }


def _get(db: Session, meeting_id: uuid.UUID) -> Meeting:
    row = db.scalar(select(Meeting).options(*_load_options()).where(Meeting.id == meeting_id))
    if not row:
        raise HTTPException(status_code=404, detail="Собрание не найдено")
    return row


def _window(data: dict[str, Any]) -> tuple[datetime, datetime]:
    day = cs._parse_day(data.get("day"))
    start_at = cs._to_utc(day, cs._parse_time(data.get("start_time"), "время начала"))
    end_at = cs._to_utc(day, cs._parse_time(data.get("end_time"), "время окончания"))
    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="Собрание должно заканчиваться позже, чем начинается")
    minutes = int((end_at - start_at).total_seconds() // 60)
    if minutes < cs.MIN_MINUTES:
        raise HTTPException(status_code=400, detail=f"Собрание — не короче {cs.MIN_MINUTES} минут")
    if minutes > cs.MAX_MINUTES:
        raise HTTPException(status_code=400, detail=f"Собрание — не дольше {cs.MAX_MINUTES // 60} часов")
    if start_at <= _now():
        raise HTTPException(status_code=400, detail="Время начала уже прошло")
    return start_at, end_at


def _place(data: dict[str, Any]) -> tuple[str, str]:
    kind = str(data.get("place_kind") or "").strip()
    if kind == PLACE_CONFERENCE:
        return PLACE_CONFERENCE, ""
    if kind == PLACE_OTHER:
        place = str(data.get("place") or "").strip()[:256]
        if not place:
            raise HTTPException(status_code=400, detail="Укажите место собрания")
        return PLACE_OTHER, place
    raise HTTPException(status_code=400, detail="Выберите место: конференц-зал или другое")


def _people(db: Session, raw_ids: Any, organizer_id: uuid.UUID) -> list[User]:
    ids: set[uuid.UUID] = set()
    for raw in raw_ids or []:
        try:
            ids.add(uuid.UUID(str(raw)))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный участник") from exc
    ids.discard(organizer_id)
    if not ids:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одного участника")
    if len(ids) > MAX_PARTICIPANTS:
        raise HTTPException(status_code=400, detail=f"Не больше {MAX_PARTICIPANTS} участников")
    rows = db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True))).all()
    if len(rows) != len(ids):
        raise HTTPException(status_code=400, detail="Часть участников не найдена или отключена")
    return list(rows)


def _sync_booking(db: Session, row: Meeting) -> None:
    """Бронь зала живёт вместе с собранием: создаётся, двигается и снимается с ним."""
    booking = db.get(ConferenceBooking, row.conference_booking_id) if row.conference_booking_id else None
    if row.status != "scheduled" or row.place_kind != PLACE_CONFERENCE:
        if booking:
            row.conference_booking_id = None
            db.delete(booking)
        return
    clash = cs._overlapping(db, row.start_at, row.end_at, exclude_id=booking.id if booking else None)
    if clash:
        busy = f"{cs._local(clash.start_at):%H:%M}–{cs._local(clash.end_at):%H:%M}"
        who = cs._short(getattr(clash, "user", None))
        raise HTTPException(
            status_code=409,
            detail=f"Конференц-зал уже занят {busy}{f' ({who})' if who else ''}. Выберите другое время или место.",
        )
    if not booking:
        booking = ConferenceBooking(user_id=row.organizer_id, start_at=row.start_at, end_at=row.end_at)
        db.add(booking)
    booking.title = row.title
    booking.start_at = row.start_at
    booking.end_at = row.end_at
    booking.user_id = row.organizer_id
    db.flush()
    row.conference_booking_id = booking.id


def _arm_reminder(row: Meeting) -> None:
    """Напоминание за час. Если до начала меньше часа, приглашение уже его заменяет."""
    row.reminder_sent_at = _now() if row.start_at - REMIND_BEFORE <= _now() else None


def _summary(row: Meeting) -> str:
    return f"«{row.title}» — {when_label(row)}, {place_label(row)}."


def _notify(db: Session, user_ids: set[uuid.UUID], row: Meeting, title: str, body: str) -> None:
    for uid in user_ids:
        notify(
            db,
            user_id=uid,
            ntype="meeting",
            title=title,
            body=body,
            entity_type="meeting",
            entity_id=str(row.id),
        )


def list_meetings(db: Session, user: dict[str, Any], *, scope: str, show_all: bool) -> dict[str, Any]:
    uid = _uid(user)
    now = _now()
    stmt = select(Meeting).options(*_load_options())
    if not (show_all and _is_adminish(user)):
        mine = select(MeetingParticipant.meeting_id).where(MeetingParticipant.user_id == uid)
        stmt = stmt.where(or_(Meeting.organizer_id == uid, Meeting.id.in_(mine)))
    if scope == "past":
        stmt = stmt.where(or_(Meeting.end_at <= now, Meeting.status == "cancelled")).order_by(Meeting.start_at.desc())
    else:
        stmt = stmt.where(Meeting.status == "scheduled", Meeting.end_at > now).order_by(Meeting.start_at)
    rows = db.scalars(stmt.limit(LIST_LIMIT)).unique().all()
    return {
        "scope": "past" if scope == "past" else "upcoming",
        "items": [meeting_dict(r, user) for r in rows],
        "can_view_all": _is_adminish(user),
        "today": cs._local(now).date().isoformat(),
    }


def get_meeting(db: Session, user: dict[str, Any], meeting_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, meeting_id)
    if not _can_view(user, row):
        raise HTTPException(status_code=403, detail="Вы не участник этого собрания")
    return meeting_dict(row, user)


def _title(data: dict[str, Any]) -> str:
    title = str(data.get("title") or "").strip()[:256]
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название собрания")
    return title


def create_meeting(db: Session, user: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    organizer_id = _uid(user)
    start_at, end_at = _window(data)
    kind, place = _place(data)
    people = _people(db, data.get("participant_ids"), organizer_id)
    row = Meeting(
        title=_title(data),
        agenda=str(data.get("agenda") or "").strip()[:4000],
        start_at=start_at,
        end_at=end_at,
        place_kind=kind,
        place=place,
        organizer_id=organizer_id,
        status="scheduled",
    )
    row.participants = [MeetingParticipant(user_id=u.id) for u in people]
    db.add(row)
    db.flush()
    _sync_booking(db, row)
    _arm_reminder(row)
    organizer = db.get(User, organizer_id)
    _notify(
        db,
        {u.id for u in people},
        row,
        f"Собрание: {row.title}",
        f"{_short(organizer)} зовёт вас на собрание {_summary(row)}",
    )
    db.commit()
    return get_meeting(db, user, row.id)


def update_meeting(db: Session, user: dict[str, Any], meeting_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get(db, meeting_id)
    if not _can_manage(user, row):
        raise HTTPException(status_code=403, detail="Изменить собрание может организатор")
    if _state(row, _now()) != "upcoming":
        raise HTTPException(status_code=400, detail="Изменить можно только собрание, которое ещё не началось")
    before = (row.title, row.start_at, row.end_at, row.place_kind, row.place)
    old_ids = _participant_ids(row)

    start_at, end_at = _window(data)
    kind, place = _place(data)
    people = _people(db, data.get("participant_ids"), row.organizer_id)
    row.title = _title(data)
    row.agenda = str(data.get("agenda") or "").strip()[:4000]
    row.start_at, row.end_at = start_at, end_at
    row.place_kind, row.place = kind, place
    new_ids = {u.id for u in people}
    row.participants = [p for p in row.participants if p.user_id in new_ids] + [
        MeetingParticipant(user_id=uid) for uid in new_ids - old_ids
    ]
    db.flush()
    _sync_booking(db, row)
    if (row.start_at, row.end_at) != (before[1], before[2]):
        _arm_reminder(row)

    organizer = db.get(User, row.organizer_id)
    who = _short(organizer)
    _notify(db, new_ids - old_ids, row, f"Собрание: {row.title}", f"{who} зовёт вас на собрание {_summary(row)}")
    if (row.title, row.start_at, row.end_at, row.place_kind, row.place) != before:
        _notify(db, new_ids & old_ids, row, f"Собрание изменено: {row.title}", f"Теперь: {_summary(row)}")
    _notify(
        db,
        old_ids - new_ids,
        row,
        f"Вы больше не участник: {before[0]}",
        f"{who} убрал вас из списка участников собрания.",
    )
    row.updated_at = _now()
    db.commit()
    return get_meeting(db, user, row.id)


def cancel_meeting(db: Session, user: dict[str, Any], meeting_id: uuid.UUID) -> dict[str, Any]:
    row = _get(db, meeting_id)
    if not _can_manage(user, row):
        raise HTTPException(status_code=403, detail="Отменить собрание может организатор")
    if _state(row, _now()) not in {"upcoming", "live"}:
        raise HTTPException(status_code=400, detail="Собрание уже прошло или отменено")
    row.status = "cancelled"
    row.cancelled_at = _now()
    _sync_booking(db, row)
    _notify(
        db,
        _participant_ids(row),
        row,
        f"Собрание отменено: {row.title}",
        f"{_short(row.organizer)} отменил собрание {_summary(row)}",
    )
    db.commit()
    return get_meeting(db, user, row.id)


def process_reminders(db: Session) -> int:
    """Раз в минуту: «через час собрание» организатору и всем участникам."""
    now = _now()
    rows = db.scalars(
        select(Meeting)
        .options(*_load_options())
        .where(
            Meeting.status == "scheduled",
            Meeting.reminder_sent_at.is_(None),
            Meeting.start_at > now,
            Meeting.start_at <= now + REMIND_BEFORE,
        )
    ).unique().all()
    for row in rows:
        minutes = max(1, round((row.start_at - now).total_seconds() / 60))
        soon = "Через час" if minutes >= 55 else f"Через {minutes} мин"
        _notify(
            db,
            _participant_ids(row) | {row.organizer_id},
            row,
            f"{soon} собрание: {row.title}",
            f"{when_label(row)}, {place_label(row)}.",
        )
        row.reminder_sent_at = now
    if rows:
        db.commit()
    return len(rows)


def meetings_by_booking(db: Session, booking_ids: list[uuid.UUID]) -> dict[uuid.UUID, Meeting]:
    if not booking_ids:
        return {}
    rows = db.scalars(
        select(Meeting)
        .options(selectinload(Meeting.participants))
        .where(Meeting.conference_booking_id.in_(booking_ids), Meeting.status == "scheduled")
    ).unique().all()
    return {r.conference_booking_id: r for r in rows if r.conference_booking_id}
