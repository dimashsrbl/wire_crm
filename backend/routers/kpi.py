from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.auth import require_user
from backend.services import kpi_service as kpi

router = APIRouter(prefix="/api/kpi", tags=["kpi"])


@router.get("/summary")
def kpi_summary(request: Request, db: Session = Depends(get_db), period_days: int = 30):
    user = require_user(request)
    return kpi.get_kpi_summary(db, user, period_days=period_days)


@router.get("/employees")
def kpi_employees(
    request: Request,
    db: Session = Depends(get_db),
    department_id: uuid.UUID | None = None,
    period_days: int = 30,
):
    user = require_user(request)
    return kpi.list_employee_kpi(db, user, department_id=department_id, period_days=period_days)


@router.get("/employees/{user_id}")
def kpi_employee_detail(
    user_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    period_days: int = 30,
):
    user = require_user(request)
    return kpi.get_employee_kpi(db, user, user_id, period_days=period_days)


@router.get("/employees/{user_id}/requests")
def kpi_employee_requests(
    user_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    filter: str = "all",
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
):
    user = require_user(request)
    return kpi.list_employee_requests(
        db, user, user_id, filter=filter, q=q, limit=limit, offset=offset
    )
