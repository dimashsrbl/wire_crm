from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import AuditEvent, RequestType, SlaRule
from backend.schemas.api import SlaRuleCreate, SlaRuleUpdate

router = APIRouter(tags=["audit-sla"])


def _csv_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def _require_audit_access(request: Request) -> dict:
    user = require_user(request)
    if user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def _audit_query(
    *,
    from_date: datetime | None,
    to_date: datetime | None,
    actor: str | None,
    action: str | None,
    entity_id: str | None,
):
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail="from_date не может быть позже to_date")
    q = select(AuditEvent).order_by(AuditEvent.at.desc())
    if from_date:
        q = q.where(AuditEvent.at >= from_date)
    if to_date:
        q = q.where(AuditEvent.at <= to_date)
    if action:
        q = q.where(AuditEvent.action == action)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    if actor:
        q = q.where(AuditEvent.actor_login == actor)
    return q


@router.get("/api/audit")
def list_audit(
    request: Request,
    db: Session = Depends(get_db),
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    actor: str | None = Query(default=None, max_length=64),
    action: str | None = Query(default=None, max_length=64),
    entity_id: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=500, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    _require_audit_access(request)
    q = _audit_query(
        from_date=from_date, to_date=to_date, actor=actor, action=action, entity_id=entity_id
    )
    rows = db.scalars(q.offset(offset).limit(limit)).all()
    return [
        {
            "id": str(r.id),
            "at": r.at.isoformat() if r.at else None,
            "actor_login": r.actor_login,
            "actor_role": r.actor_role,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "before": r.before_json,
            "after": r.after_json,
            "ip": r.ip,
            "meta": r.meta_json,
        }
        for r in rows
    ]


@router.get("/api/audit/export.csv")
def export_audit(
    request: Request,
    db: Session = Depends(get_db),
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    actor: str | None = Query(default=None, max_length=64),
    action: str | None = Query(default=None, max_length=64),
    entity_id: str | None = Query(default=None, max_length=128),
):
    _require_audit_access(request)
    q = _audit_query(
        from_date=from_date, to_date=to_date, actor=actor, action=action, entity_id=entity_id
    )
    rows = db.scalars(q.limit(5000)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["at", "actor_login", "action", "entity_type", "entity_id"])
    for r in rows:
        w.writerow([_csv_cell(value) for value in (r.at, r.actor_login, r.action, r.entity_type, r.entity_id)])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit.csv"'},
    )


@router.get("/api/admin/sla")
def list_sla_rules(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    rows = db.scalars(select(SlaRule)).all()
    return [
        {
            "id": str(r.id),
            "request_type_id": str(r.request_type_id) if r.request_type_id else None,
            "status": r.status,
            "limit_hours": r.limit_hours,
            "warning_pct": r.warning_pct,
            "escalation_pct": r.escalation_pct,
            "escalate_to_role": r.escalate_to_role,
        }
        for r in rows
    ]


@router.post("/api/admin/sla")
def create_sla_rule(body: SlaRuleCreate, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    if body.request_type_id is None and body.status is not None:
        raise HTTPException(status_code=422, detail="Глобальное правило не может быть привязано к статусу")
    if body.request_type_id and not db.get(RequestType, body.request_type_id):
        raise HTTPException(status_code=404, detail="Тип заявки не найден")
    _ensure_unique_rule(db, body.request_type_id, body.status)
    rule = SlaRule(
        request_type_id=body.request_type_id,
        status=body.status,
        limit_hours=body.limit_hours,
        warning_pct=body.warning_pct,
        escalation_pct=body.escalation_pct,
        escalate_to_role=body.escalate_to_role,
    )
    db.add(rule)
    db.flush()
    log_audit(
        db, request=request, actor=actor, action="sla_rule.created",
        entity_type="sla_rule", entity_id=str(rule.id),
        after=_sla_rule_dict(rule),
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такое правило SLA уже существует") from exc
    return {"id": str(rule.id)}


def _sla_rule_dict(rule: SlaRule) -> dict:
    return {
        "id": str(rule.id),
        "request_type_id": str(rule.request_type_id) if rule.request_type_id else None,
        "status": rule.status,
        "limit_hours": rule.limit_hours,
        "warning_pct": rule.warning_pct,
        "escalation_pct": rule.escalation_pct,
        "escalate_to_role": rule.escalate_to_role,
    }


def _ensure_unique_rule(
    db: Session,
    request_type_id: uuid.UUID | None,
    status: str | None,
    *,
    exclude_id: uuid.UUID | None = None,
) -> None:
    q = select(SlaRule).where(
        SlaRule.request_type_id.is_(None)
        if request_type_id is None
        else SlaRule.request_type_id == request_type_id,
        SlaRule.status.is_(None) if status is None else SlaRule.status == status,
    )
    existing = db.scalar(q)
    if existing and existing.id != exclude_id:
        raise HTTPException(status_code=409, detail="Такое правило SLA уже существует")


@router.patch("/api/admin/sla/{rule_id}")
def update_sla_rule(
    rule_id: uuid.UUID,
    body: SlaRuleUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    actor = require_admin(request)
    rule = db.get(SlaRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Правило SLA не найдено")
    data = body.model_dump(exclude_unset=True)
    type_id = data.get("request_type_id", rule.request_type_id)
    status = data.get("status", rule.status)
    if type_id is None and status is not None:
        raise HTTPException(status_code=422, detail="Глобальное правило не может быть привязано к статусу")
    if type_id and not db.get(RequestType, type_id):
        raise HTTPException(status_code=404, detail="Тип заявки не найден")
    _ensure_unique_rule(db, type_id, status, exclude_id=rule.id)
    before = _sla_rule_dict(rule)
    for field, value in data.items():
        setattr(rule, field, value)
    log_audit(
        db, request=request, actor=actor, action="sla_rule.updated",
        entity_type="sla_rule", entity_id=str(rule.id), before=before,
        after=_sla_rule_dict(rule),
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такое правило SLA уже существует") from exc
    return _sla_rule_dict(rule)


@router.delete("/api/admin/sla/{rule_id}")
def delete_sla_rule(rule_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    rule = db.get(SlaRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Правило SLA не найдено")
    before = _sla_rule_dict(rule)
    db.delete(rule)
    log_audit(
        db, request=request, actor=actor, action="sla_rule.deleted",
        entity_type="sla_rule", entity_id=str(rule.id), before=before,
    )
    db.commit()
    return {"ok": True}
