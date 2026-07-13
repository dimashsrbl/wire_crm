from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import Request, RequestType, SlaRule
from backend.sla_utils import add_business_hours


def find_sla_rule(
    db: Session,
    request_type_id: uuid.UUID,
    status: str,
) -> SlaRule | None:
    rule = db.scalar(
        select(SlaRule).where(
            SlaRule.request_type_id == request_type_id,
            SlaRule.status == status,
        )
    )
    if rule:
        return rule
    rule = db.scalar(
        select(SlaRule).where(
            SlaRule.request_type_id == request_type_id,
            SlaRule.status.is_(None),
        )
    )
    if rule:
        return rule
    return db.scalar(
        select(SlaRule).where(
            SlaRule.request_type_id.is_(None),
            SlaRule.status.is_(None),
        )
    )


def apply_sla(
    db: Session,
    req: Request,
    *,
    status: str,
    started_at: datetime,
) -> SlaRule | None:
    rule = find_sla_rule(db, req.type_id, status)
    request_type = db.get(RequestType, req.type_id)
    hours = rule.limit_hours if rule else (request_type.default_sla_hours if request_type else 0)
    req.sla_rule_id = rule.id if rule else None
    req.sla_started_at = started_at
    req.sla_deadline_at = add_business_hours(started_at, float(hours)) if hours else None
    if req.due_at is None:
        req.due_at = req.sla_deadline_at
    req.sla_warning_sent = False
    req.overdue = False
    req.escalated = False
    req.sla_escalated_at = None
    return rule
