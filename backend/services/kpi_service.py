from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.auth import is_management
from backend.models.orm import Department, Request, RequestAttachment, RequestComment, RequestStage, User
from backend.services.profile_service import avatar_url_for

ACTIVE_STATUSES = ("assigned", "in_progress", "review", "revision")
DONE_STATUSES = ("completed", "closed")
OPEN_STATUSES = ("submitted", "accepted", "assigned", "in_progress", "review", "revision", "completed")


def _require_kpi_access(user: dict[str, Any]) -> None:
    if not is_management(user):
        raise HTTPException(status_code=403, detail="KPI доступен руководству и администратору")


def _employee_stats(db: Session, user_id: uuid.UUID, *, since: datetime | None = None) -> dict[str, Any]:
    active = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.assignee_id == user_id,
            Request.status.in_(ACTIVE_STATUSES),
        )
    ) or 0
    completed = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.assignee_id == user_id,
            Request.status.in_(DONE_STATUSES),
        )
    ) or 0
    overdue_active = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.assignee_id == user_id,
            Request.overdue.is_(True),
            Request.status.notin_(["closed", "rejected", "draft"]),
        )
    ) or 0
    overdue_total = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.assignee_id == user_id,
            Request.overdue.is_(True),
        )
    ) or 0
    rejected = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.assignee_id == user_id,
            Request.status == "rejected",
        )
    ) or 0
    total_assigned = db.scalar(
        select(func.count()).select_from(Request).where(Request.assignee_id == user_id)
    ) or 0
    initiated = db.scalar(
        select(func.count()).select_from(Request).where(Request.initiator_id == user_id)
    ) or 0

    closed_q = select(Request).where(
        Request.assignee_id == user_id,
        Request.status.in_(DONE_STATUSES),
        Request.closed_at.isnot(None),
    )
    if since:
        closed_q = closed_q.where(Request.closed_at >= since)
    closed_rows = db.scalars(closed_q).all()
    completed_period = len(closed_rows)

    avg_close_hours: float | None = None
    on_time_count = 0
    if closed_rows:
        total_hours = 0.0
        for req in closed_rows:
            if req.created_at and req.closed_at:
                delta = req.closed_at - req.created_at
                total_hours += delta.total_seconds() / 3600
            if req.due_at and req.closed_at and req.closed_at <= req.due_at:
                on_time_count += 1
            elif not req.due_at:
                on_time_count += 1
        avg_close_hours = round(total_hours / len(closed_rows), 1)
    on_time_pct = round(on_time_count / max(len(closed_rows), 1) * 100, 1) if closed_rows else None

    return {
        "active": active,
        "completed": completed,
        "completed_period": completed_period,
        "overdue_active": overdue_active,
        "overdue_total": overdue_total,
        "rejected": rejected,
        "total_assigned": total_assigned,
        "initiated": initiated,
        "avg_close_hours": avg_close_hours,
        "on_time_pct": on_time_pct,
    }


def _request_list_item(db: Session, req: Request) -> dict[str, Any]:
    initiator = db.get(User, req.initiator_id)
    assignee = db.get(User, req.assignee_id) if req.assignee_id else None
    dept = db.get(Department, req.target_department_id)
    comments_n = db.scalar(
        select(func.count()).select_from(RequestComment).where(RequestComment.request_id == req.id)
    ) or 0
    attachments_n = db.scalar(
        select(func.count()).select_from(RequestAttachment).where(RequestAttachment.request_id == req.id)
    ) or 0
    stages_n = db.scalar(
        select(func.count()).select_from(RequestStage).where(RequestStage.request_id == req.id)
    ) or 0
    return {
        "id": str(req.id),
        "number": req.number,
        "title": req.title,
        "status": req.status,
        "priority": req.priority,
        "initiator_name": initiator.display_name if initiator else None,
        "assignee_name": assignee.display_name if assignee else None,
        "department_name": dept.name if dept else None,
        "overdue": req.overdue,
        "escalated": req.escalated,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        "closed_at": req.closed_at.isoformat() if req.closed_at else None,
        "due_at": req.due_at.isoformat() if req.due_at else None,
        "comments_count": comments_n,
        "attachments_count": attachments_n,
        "stages_count": stages_n,
    }


def get_kpi_summary(db: Session, user: dict[str, Any], *, period_days: int = 30) -> dict[str, Any]:
    _require_kpi_access(user)
    since = datetime.now(timezone.utc) - timedelta(days=period_days)

    employees = db.scalars(
        select(User).where(User.is_active.is_(True), User.role.in_(["employee", "head", "management"]))
    ).all()

    total_active = db.scalar(
        select(func.count()).select_from(Request).where(Request.status.in_(ACTIVE_STATUSES))
    ) or 0
    total_completed = db.scalar(
        select(func.count()).select_from(Request).where(Request.status.in_(DONE_STATUSES))
    ) or 0
    total_overdue = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.overdue.is_(True),
            Request.status.notin_(["closed", "rejected", "draft"]),
        )
    ) or 0
    completed_period = db.scalar(
        select(func.count()).select_from(Request).where(
            Request.status.in_(DONE_STATUSES),
            Request.closed_at >= since,
        )
    ) or 0

    dept_stats: list[dict[str, Any]] = []
    for dept in db.scalars(select(Department).order_by(Department.name)).all():
        active = db.scalar(
            select(func.count()).select_from(Request).where(
                Request.target_department_id == dept.id,
                Request.status.in_(ACTIVE_STATUSES),
            )
        ) or 0
        overdue = db.scalar(
            select(func.count()).select_from(Request).where(
                Request.target_department_id == dept.id,
                Request.overdue.is_(True),
                Request.status.notin_(["closed", "rejected", "draft"]),
            )
        ) or 0
        dept_stats.append({"department": dept.name, "active": active, "overdue": overdue})

    return {
        "period_days": period_days,
        "employees_count": len(employees),
        "total_active": total_active,
        "total_completed": total_completed,
        "total_overdue": total_overdue,
        "completed_period": completed_period,
        "by_department": dept_stats,
    }


def list_employee_kpi(
    db: Session,
    user: dict[str, Any],
    *,
    department_id: uuid.UUID | None = None,
    period_days: int = 30,
) -> dict[str, Any]:
    _require_kpi_access(user)
    since = datetime.now(timezone.utc) - timedelta(days=period_days)

    query = select(User).where(User.is_active.is_(True), User.role.in_(["employee", "head", "management"]))
    if department_id:
        query = query.where(User.department_id == department_id)
    rows = db.scalars(query.order_by(User.display_name)).all()

    items = []
    for u in rows:
        dept = db.get(Department, u.department_id) if u.department_id else None
        stats = _employee_stats(db, u.id, since=since)
        items.append(
            {
                "id": str(u.id),
                "login": u.login,
                "display_name": u.display_name,
                "role": u.role,
                "department_id": str(u.department_id) if u.department_id else None,
                "department_name": dept.name if dept else None,
                "avatar_url": avatar_url_for(u),
                "stats": stats,
            }
        )

    items.sort(key=lambda x: (-x["stats"]["active"], -x["stats"]["completed"], x["display_name"]))
    return {"period_days": period_days, "items": items}


def get_employee_kpi(
    db: Session,
    user: dict[str, Any],
    employee_id: uuid.UUID,
    *,
    period_days: int = 30,
) -> dict[str, Any]:
    _require_kpi_access(user)
    since = datetime.now(timezone.utc) - timedelta(days=period_days)
    emp = db.get(User, employee_id)
    if not emp or not emp.is_active:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")

    dept = db.get(Department, emp.department_id) if emp.department_id else None
    stats = _employee_stats(db, emp.id, since=since)

    status_breakdown: dict[str, int] = {}
    for st in (*OPEN_STATUSES, "rejected", "closed", "draft"):
        cnt = db.scalar(
            select(func.count()).select_from(Request).where(
                Request.assignee_id == emp.id,
                Request.status == st,
            )
        ) or 0
        if cnt:
            status_breakdown[st] = cnt

    return {
        "period_days": period_days,
        "employee": {
            "id": str(emp.id),
            "login": emp.login,
            "display_name": emp.display_name,
            "role": emp.role,
            "department_id": str(emp.department_id) if emp.department_id else None,
            "department_name": dept.name if dept else None,
            "avatar_url": avatar_url_for(emp),
            "created_at": emp.created_at.isoformat() if emp.created_at else None,
        },
        "stats": stats,
        "status_breakdown": status_breakdown,
    }


def list_employee_requests(
    db: Session,
    user: dict[str, Any],
    employee_id: uuid.UUID,
    *,
    filter: str = "all",
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    _require_kpi_access(user)
    emp = db.get(User, employee_id)
    if not emp:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")

    query = select(Request).where(
        or_(Request.assignee_id == employee_id, Request.initiator_id == employee_id)
    )

    if filter == "active":
        query = query.where(Request.assignee_id == employee_id, Request.status.in_(ACTIVE_STATUSES))
    elif filter == "completed":
        query = query.where(Request.assignee_id == employee_id, Request.status.in_(DONE_STATUSES))
    elif filter == "overdue":
        query = query.where(
            Request.assignee_id == employee_id,
            Request.overdue.is_(True),
        )
    elif filter == "rejected":
        query = query.where(Request.assignee_id == employee_id, Request.status == "rejected")
    elif filter == "assigned":
        query = query.where(Request.assignee_id == employee_id)
    elif filter == "initiated":
        query = query.where(Request.initiator_id == employee_id)

    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Request.number.ilike(like), Request.title.ilike(like)))

    query = query.order_by(Request.updated_at.desc())
    count_q = select(func.count()).select_from(query.subquery())
    total = db.scalar(count_q) or 0
    rows = db.scalars(query.offset(offset).limit(min(limit, 200))).all()

    return {
        "total": total,
        "filter": filter,
        "items": [_request_list_item(db, r) for r in rows],
    }
