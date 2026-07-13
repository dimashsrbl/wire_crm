from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services.report_service import build_report, report_csv

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _report(
    request: Request,
    db: Session,
    from_date: datetime | None,
    to_date: datetime | None,
    period_days: int,
    department_id: uuid.UUID | None,
    request_type_id: uuid.UUID | None,
):
    return build_report(
        db,
        require_user(request),
        from_date=from_date,
        to_date=to_date,
        period_days=period_days,
        department_id=department_id,
        request_type_id=request_type_id,
    )


@router.get("/summary")
def summary(
    request: Request,
    db: Session = Depends(get_db),
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    period_days: int = Query(default=30, ge=1, le=730),
    department_id: uuid.UUID | None = None,
    request_type_id: uuid.UUID | None = None,
):
    return _report(
        request, db, from_date, to_date, period_days, department_id, request_type_id
    )


@router.get("/export.csv")
def export_csv(
    request: Request,
    db: Session = Depends(get_db),
    section: str = Query(default="departments", pattern="^(departments|types|workload|comparison)$"),
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    period_days: int = Query(default=30, ge=1, le=730),
    department_id: uuid.UUID | None = None,
    request_type_id: uuid.UUID | None = None,
):
    report = _report(
        request, db, from_date, to_date, period_days, department_id, request_type_id
    )
    return Response(
        content=report_csv(report, section),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="wiretech-report.csv"'},
    )
