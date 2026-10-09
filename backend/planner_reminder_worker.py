from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import SessionLocal
from backend.health import write_scheduler_status
from backend.logging_config import configure_logging
from backend.models.orm import PersonalTask
from backend.services.notification_service import notify

logger = logging.getLogger("wiretech.planner")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def process_planner_reminders(db: Session) -> int:
    now = _now()
    rows = db.scalars(
        select(PersonalTask).where(
            PersonalTask.kind == "task",
            PersonalTask.is_done.is_(False),
            PersonalTask.reminder_at.is_not(None),
            PersonalTask.reminder_at <= now,
            PersonalTask.reminder_sent_at.is_(None),
        )
    ).all()
    sent = 0
    for row in rows:
        notify(
            db,
            user_id=row.user_id,
            ntype="planner.reminder",
            title=row.title,
            body=row.content or "Напоминание о личной задаче",
            entity_type="planner_task",
            entity_id=str(row.id),
        )
        row.reminder_sent_at = now
        sent += 1
    if sent:
        db.commit()
    return sent


def run_planner_reminder_job() -> None:
    configure_logging("planner")
    started = _now()
    try:
        db = SessionLocal()
        try:
            sent = process_planner_reminders(db)
            logger.info(
                "planner_reminders_finished",
                extra={"event": "planner.reminders.finish", "sent": sent},
            )
            write_scheduler_status("ok", job="planner_reminders", mode="planner_reminders", sent=sent)
        finally:
            db.close()
    except Exception:
        logger.exception("planner_reminders_failed", extra={"event": "planner.reminders.error"})
        write_scheduler_status("error", job="planner_reminders", mode="planner_reminders")
        raise
    finally:
        elapsed = (_now() - started).total_seconds() * 1000
        logger.debug("planner_reminders_elapsed_ms", extra={"duration_ms": round(elapsed, 2)})


if __name__ == "__main__":
    run_planner_reminder_job()
