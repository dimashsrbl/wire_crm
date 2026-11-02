from __future__ import annotations

from datetime import datetime, timezone
import logging
import time

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.db import SessionLocal, engine
from backend.config import get_settings
from backend.health import write_scheduler_status
from backend.logging_config import configure_logging
from backend.models.orm import Request, SlaRule, User
from backend.meeting_reminder_worker import run_meeting_reminder_job
from backend.planner_reminder_worker import run_planner_reminder_job
from backend.pr_reminder_worker import run_pr_reminder_job
from backend.services.notification_service import notify
from backend.services.sla_service import find_sla_rule
from backend.sla_utils import add_business_hours, business_hours_between

logger = logging.getLogger("wiretech.sla")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def check_sla(db: Session) -> None:
    now = _now()
    open_requests = db.scalars(
        select(Request).where(Request.status.notin_(["closed", "rejected", "draft"]))
    ).all()

    for req in open_requests:
        rule = db.get(SlaRule, req.sla_rule_id) if req.sla_rule_id else find_sla_rule(
            db, req.type_id, req.status
        )
        deadline = req.sla_deadline_at or req.due_at
        if not deadline:
            continue

        if (
            req.status == "submitted"
            and req.head_id
            and req.first_responded_at is None
            and not req.first_response_escalated
        ):
            response_rule = find_sla_rule(db, req.type_id, "submitted")
            response_hours = response_rule.limit_hours if response_rule else 8
            first_response_deadline = add_business_hours(req.created_at, float(response_hours))
            if now > first_response_deadline:
                role = response_rule.escalate_to_role if response_rule else "management"
                targets = db.scalars(
                    select(User).where(User.role == role, User.is_active.is_(True))
                ).all()
                for m in targets:
                    notify(
                        db,
                        user_id=m.id,
                        ntype="sla.overdue",
                        title=f"First response SLA: {req.number}",
                        body="Начальник не ответил на заявку в срок",
                        entity_type="request",
                        entity_id=req.number,
                    )
                req.first_response_escalated = True
                log_audit(
                    db, request=None, actor=None, action="sla.first_response_escalated",
                    entity_type="request", entity_id=req.number,
                )

        if now <= deadline:
            started_at = req.sla_started_at or req.created_at
            elapsed = business_hours_between(started_at, now)
            total = business_hours_between(started_at, deadline)
            warning_pct = rule.warning_pct if rule else 75
            if total > 0 and elapsed / total >= warning_pct / 100 and not req.sla_warning_sent:
                req.sla_warning_sent = True
                targets = []
                if req.assignee_id:
                    targets.append(req.assignee_id)
                if req.head_id:
                    targets.append(req.head_id)
                for uid in set(targets):
                    notify(
                        db,
                        user_id=uid,
                        ntype="sla.warning",
                        title=f"{warning_pct}% SLA: {req.number}",
                        body=req.title,
                        entity_type="request",
                        entity_id=req.number,
                    )
                log_audit(
                    db,
                    request=None,
                    actor=None,
                    action="sla.warning",
                    entity_type="request",
                    entity_id=req.number,
                )
            continue

        if not req.overdue:
            req.overdue = True
            if req.head_id:
                notify(
                    db,
                    user_id=req.head_id,
                    ntype="sla.overdue",
                    title=f"Просрочка: {req.number}",
                    body=req.title,
                    entity_type="request",
                    entity_id=req.number,
                )
            log_audit(
                db,
                request=None,
                actor=None,
                action="sla.overdue",
                entity_type="request",
                entity_id=req.number,
            )

        started_at = req.sla_started_at or req.created_at
        total_hours = business_hours_between(started_at, deadline) or 1
        elapsed_hours = business_hours_between(started_at, now)
        escalation_pct = rule.escalation_pct if rule else 150
        if elapsed_hours >= total_hours * escalation_pct / 100 and not req.escalated:
            req.escalated = True
            req.sla_escalated_at = now
            role = rule.escalate_to_role if rule else "management"
            targets = db.scalars(select(User).where(User.role == role, User.is_active.is_(True))).all()
            for m in targets:
                notify(
                    db,
                    user_id=m.id,
                    ntype="sla.escalated",
                    title=f"Эскалация: {req.number}",
                    body=req.title,
                    entity_type="request",
                    entity_id=req.number,
                )
            log_audit(
                db,
                request=None,
                actor=None,
                action="sla.escalated",
                entity_type="request",
                entity_id=req.number,
            )

    db.commit()


def run_sla_job() -> None:
    db = SessionLocal()
    locked = False
    started = _now()
    started_perf = time.perf_counter()
    try:
        bind = db.get_bind()
        if bind.dialect.name == "postgresql":
            locked = bool(db.scalar(text("SELECT pg_try_advisory_lock(8723419501)")))
            if not locked:
                logger.warning("sla_lock_busy", extra={"event": "sla.skipped"})
                return
        logger.info("sla_started", extra={"event": "sla.start"})
        write_scheduler_status("running", job="sla", last_started_at=started.isoformat(), error=None)
        check_sla(db)
        finished = _now()
        write_scheduler_status(
            "ok",
            job="sla",
            last_started_at=started.isoformat(),
            last_finished_at=finished.isoformat(),
            duration_ms=round((time.perf_counter() - started_perf) * 1000, 2),
            error=None,
        )
        logger.info(
            "sla_finished",
            extra={
                "event": "sla.finish",
                "duration_ms": round((time.perf_counter() - started_perf) * 1000, 2),
            },
        )
    except Exception as exc:
        db.rollback()
        write_scheduler_status(
            "error",
            job="sla",
            last_started_at=started.isoformat(),
            last_finished_at=_now().isoformat(),
            duration_ms=round((time.perf_counter() - started_perf) * 1000, 2),
            error=type(exc).__name__,
        )
        logger.exception(
            "sla_error",
            extra={
                "event": "sla.error",
                "duration_ms": round((time.perf_counter() - started_perf) * 1000, 2),
                "error": type(exc).__name__,
            },
        )
        raise
    finally:
        if locked:
            db.execute(text("SELECT pg_advisory_unlock(8723419501)"))
        db.close()


def main() -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler

    settings = get_settings()
    configure_logging("scheduler")
    if not settings.wiretech_scheduler_enabled:
        raise RuntimeError("SLA scheduler выключен настройкой WIRETECH_SCHEDULER_ENABLED")
    lock_connection = engine.connect()
    if lock_connection.dialect.name == "postgresql":
        acquired = bool(lock_connection.scalar(text("SELECT pg_try_advisory_lock(8723419502)")))
        if not acquired:
            lock_connection.close()
            raise RuntimeError("Другой standalone SLA scheduler уже запущен")
    scheduler = BlockingScheduler()
    scheduler.add_job(
        run_sla_job,
        "interval",
        minutes=settings.wiretech_sla_check_interval_min,
        id="sla_check",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_planner_reminder_job,
        "interval",
        minutes=1,
        id="planner_reminders",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_meeting_reminder_job,
        "interval",
        minutes=1,
        id="meeting_reminders",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_pr_reminder_job,
        "interval",
        minutes=60,
        id="pr_reminders",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    try:
        run_sla_job()
        run_planner_reminder_job()
        run_pr_reminder_job()
        scheduler.start()
    finally:
        if lock_connection.dialect.name == "postgresql":
            lock_connection.execute(text("SELECT pg_advisory_unlock(8723419502)"))
        lock_connection.close()


if __name__ == "__main__":
    main()
