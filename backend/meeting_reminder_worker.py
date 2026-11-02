from __future__ import annotations

import logging

from backend.db import SessionLocal
from backend.health import write_scheduler_status
from backend.logging_config import configure_logging
from backend.services.meeting_service import process_reminders

logger = logging.getLogger("wiretech.meetings")


def run_meeting_reminder_job() -> None:
    configure_logging("meetings")
    try:
        db = SessionLocal()
        try:
            sent = process_reminders(db)
        finally:
            db.close()
        if sent:
            logger.info("meeting_reminders_finished", extra={"event": "meetings.reminders.finish", "sent": sent})
        write_scheduler_status("ok", job="meeting_reminders", mode="meeting_reminders", sent=sent)
    except Exception:
        logger.exception("meeting_reminders_failed", extra={"event": "meetings.reminders.error"})
        write_scheduler_status("error", job="meeting_reminders", mode="meeting_reminders")
        raise


if __name__ == "__main__":
    run_meeting_reminder_job()
