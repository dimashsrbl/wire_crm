"""Напоминания закупщику: за 1 день до срока срочности PR и до прибытия товара."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.db import SessionLocal
from backend.health import write_scheduler_status
from backend.logging_config import configure_logging
from backend.models.orm import PurchaseRequisition, PurchaseRequisitionLine
from backend.services import approval_service as approvals
from backend.services.notification_service import notify
from backend.services.pr_payment_service import _remaining_timer_days

logger = logging.getLogger("wiretech.pr_reminders")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_date(val: datetime | date | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date()
    return val


def _procurement_user_id(db: Session, pr_id) -> object | None:
    inst = approvals.latest_instance(db, "pr", pr_id)
    if not inst:
        return None
    for task in inst.tasks:
        if task.step_key == "procurement" and task.assignee_id:
            return task.assignee_id
    return None


def process_pr_reminders(db: Session) -> dict[str, int]:
    today = _now().date()
    tomorrow = today + timedelta(days=1)
    sent_urgency = 0
    sent_logistics = 0

    # 1) Срок срочности PR (КП / реализация закупа) — завтра дедлайн.
    prs = db.scalars(
        select(PurchaseRequisition).where(
            PurchaseRequisition.status.in_(["approved", "in_approval"]),
            PurchaseRequisition.due_date.is_not(None),
            PurchaseRequisition.urgency_reminder_sent_at.is_(None),
        )
    ).all()
    for pr in prs:
        due = _as_date(pr.due_date)
        if due != tomorrow:
            continue
        buyer_id = _procurement_user_id(db, pr.id)
        if not buyer_id:
            continue
        label = f"P-{pr.number}"
        notify(
            db,
            user_id=buyer_id,
            ntype="pr.reminder",
            title=f"PR {label}: завтра срок",
            body="Завтра подходит срок по срочности PR (реализация / КП). Проверьте статусы и сроки.",
            entity_type="pr",
            entity_id=str(pr.id),
        )
        pr.urgency_reminder_sent_at = _now()
        sent_urgency += 1

    # 2) Логистика «В пути» — остался 1 день до прибытия (или срок завтра).
    lines = db.scalars(
        select(PurchaseRequisitionLine)
        .where(
            PurchaseRequisitionLine.logistics_status == "in_transit",
            PurchaseRequisitionLine.logistics_due_date.is_not(None),
            PurchaseRequisitionLine.logistics_reminder_sent_at.is_(None),
        )
        .options(selectinload(PurchaseRequisitionLine.requisition))
    ).all()
    for line in lines:
        pr = line.requisition
        if not pr or pr.status in {"closed", "rejected", "draft"}:
            continue
        due = line.logistics_due_date
        days_left = _remaining_timer_days(due, active=True)
        # «Завтра» по календарю или остался 1 рабочий день по таймеру.
        if not (due == tomorrow or days_left == 1):
            continue
        buyer_id = _procurement_user_id(db, pr.id)
        notify_id = line.logistics_assignee_id or buyer_id
        if not notify_id:
            continue
        label = f"P-{pr.number}"
        notify(
            db,
            user_id=notify_id,
            ntype="pr.reminder",
            title=f"PR {label}: завтра прибытие",
            body=f'Позиция «{line.item_name}»: завтра подходит срок прибытия (статус «В пути»).',
            entity_type="pr",
            entity_id=str(pr.id),
        )
        line.logistics_reminder_sent_at = _now()
        sent_logistics += 1

    if sent_urgency or sent_logistics:
        db.commit()
    return {"urgency": sent_urgency, "logistics": sent_logistics}


def run_pr_reminder_job() -> None:
    configure_logging("pr_reminders")
    started = _now()
    try:
        db = SessionLocal()
        try:
            stats = process_pr_reminders(db)
            logger.info(
                "pr_reminders_finished",
                extra={"event": "pr.reminders.finish", **stats},
            )
            write_scheduler_status(
                "ok",
                job="pr_reminders",
                mode="pr_reminders",
                urgency=stats["urgency"],
                logistics=stats["logistics"],
            )
        finally:
            db.close()
    except Exception:
        logger.exception("pr_reminders_failed", extra={"event": "pr.reminders.error"})
        write_scheduler_status("error", job="pr_reminders", mode="pr_reminders")
        raise
    finally:
        elapsed = (_now() - started).total_seconds() * 1000
        logger.debug("pr_reminders_elapsed_ms", extra={"duration_ms": round(elapsed, 2)})


if __name__ == "__main__":
    run_pr_reminder_job()
