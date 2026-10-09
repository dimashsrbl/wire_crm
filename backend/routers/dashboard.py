from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth import is_management, require_user
from backend.db import get_db
from backend.models.orm import Department, Request as RequestModel, User

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def _require_management(request: Request) -> dict:
    user = require_user(request)
    if not is_management(user):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def _period_days(period: str) -> int:
    if period.endswith("d") and period[:-1].isdigit():
        days = int(period[:-1])
        if 1 <= days <= 365:
            return days
    raise HTTPException(status_code=400, detail="Период должен быть в формате Nd (1–365)")


@router.get("/summary")
def summary(
    request: Request,
    db: Session = Depends(get_db),
    period: str = Query("30d", min_length=2, max_length=8),
):
    _require_management(request)
    days = _period_days(period)
    since = datetime.now(timezone.utc) - timedelta(days=days)

    total_open = db.scalar(
        select(func.count()).select_from(RequestModel).where(RequestModel.status.notin_(["closed", "rejected", "draft"]))
    )
    total_closed = db.scalar(
        select(func.count()).select_from(RequestModel).where(RequestModel.closed_at >= since)
    )
    overdue = db.scalar(
        select(func.count()).select_from(RequestModel).where(RequestModel.overdue.is_(True), RequestModel.status.notin_(["closed", "rejected"]))
    )
    escalated = db.scalar(
        select(func.count()).select_from(RequestModel).where(RequestModel.escalated.is_(True), RequestModel.status.notin_(["closed", "rejected"]))
    )

    return {
        "period_days": days,
        "open": total_open or 0,
        "closed": total_closed or 0,
        "overdue": overdue or 0,
        "escalated": escalated or 0,
    }


@router.get("/by-department")
def by_department(request: Request, db: Session = Depends(get_db)):
    _require_management(request)

    depts = db.scalars(select(Department)).all()
    result = []
    for d in depts:
        open_count = db.scalar(
            select(func.count())
            .select_from(RequestModel)
            .where(
                RequestModel.target_department_id == d.id,
                RequestModel.status.notin_(["closed", "rejected", "draft"]),
            )
        )
        overdue_count = db.scalar(
            select(func.count())
            .select_from(RequestModel)
            .where(
                RequestModel.target_department_id == d.id,
                RequestModel.overdue.is_(True),
                RequestModel.status.notin_(["closed", "rejected"]),
            )
        )
        result.append(
            {
                "department": d.name,
                "code": d.code,
                "open": open_count or 0,
                "overdue": overdue_count or 0,
                "overdue_pct": round((overdue_count or 0) / max(open_count or 1, 1) * 100, 1),
            }
        )
    return result


@router.get("/overdue-list")
def overdue_list(request: Request, db: Session = Depends(get_db)):
    _require_management(request)

    rows = db.scalars(
        select(RequestModel).where(RequestModel.overdue.is_(True), RequestModel.status.notin_(["closed", "rejected"]))
    ).all()
    return [
        {
            "number": r.number,
            "title": r.title,
            "status": r.status,
            "due_at": r.due_at.isoformat() if r.due_at else None,
            "escalated": r.escalated,
        }
        for r in rows
    ]


@router.get("/bottlenecks")
def bottlenecks(request: Request, db: Session = Depends(get_db)):
    _require_management(request)

    statuses = ["submitted", "accepted", "assigned", "in_progress", "review", "completed"]
    result = []
    for st in statuses:
        count = db.scalar(select(func.count()).select_from(RequestModel).where(RequestModel.status == st))
        result.append({"status": st, "count": count or 0})
    result.sort(key=lambda x: x["count"], reverse=True)
    return result[:5]


@router.get("/assignee-load")
def assignee_load(request: Request, db: Session = Depends(get_db)):
    _require_management(request)

    rows = db.scalars(
        select(RequestModel).where(
            RequestModel.assignee_id.isnot(None),
            RequestModel.status.in_(["assigned", "in_progress", "review", "revision"]),
        )
    ).all()
    load: dict[str, dict] = {}
    for r in rows:
        key = str(r.assignee_id)
        if key not in load:
            u = db.get(User, r.assignee_id)
            load[key] = {"assignee_id": key, "name": u.display_name if u else key, "count": 0}
        load[key]["count"] += 1
    return sorted(load.values(), key=lambda x: x["count"], reverse=True)
