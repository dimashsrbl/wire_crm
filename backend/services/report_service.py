from __future__ import annotations

import csv
import io
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth import is_management
from backend.models.orm import Department, Request, RequestType, User


def require_report_access(user: dict[str, Any]) -> None:
    if not is_management(user):
        raise HTTPException(status_code=403, detail="Отчёты доступны руководству и администратору")


def resolve_period(
    from_date: datetime | None, to_date: datetime | None, period_days: int
) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    end = to_date or now
    start = from_date or end - timedelta(days=period_days)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    if start >= end:
        raise HTTPException(status_code=422, detail="Начало периода должно быть раньше окончания")
    if end - start > timedelta(days=730):
        raise HTTPException(status_code=422, detail="Период отчёта не может превышать 730 дней")
    return start, end


def _pct(part: int, total: int) -> float | None:
    return round(part * 100 / total, 1) if total else None


def _safe_csv_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def build_report(
    db: Session,
    user: dict[str, Any],
    *,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    period_days: int = 30,
    department_id: uuid.UUID | None = None,
    request_type_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    require_report_access(user)
    start, end = resolve_period(from_date, to_date, period_days)
    query = select(Request).where(Request.created_at >= start, Request.created_at < end)
    if department_id:
        query = query.where(Request.target_department_id == department_id)
    if request_type_id:
        query = query.where(Request.type_id == request_type_id)
    requests = list(db.scalars(query).all())

    departments = {row.id: row for row in db.scalars(select(Department)).all()}
    request_types = {row.id: row for row in db.scalars(select(RequestType)).all()}
    users = {row.id: row for row in db.scalars(select(User)).all()}

    def grouped_rows(key_name: str) -> list[dict[str, Any]]:
        groups: dict[uuid.UUID, list[Request]] = defaultdict(list)
        for item in requests:
            groups[getattr(item, key_name)].append(item)
        result = []
        for key, rows in groups.items():
            entity = departments.get(key) if key_name == "target_department_id" else request_types.get(key)
            closed = [r for r in rows if r.closed_at]
            on_time = [r for r in closed if not r.due_at or r.closed_at <= r.due_at]
            resolution = [
                (r.closed_at - r.created_at).total_seconds() / 3600
                for r in closed
                if r.created_at and r.closed_at
            ]
            result.append(
                {
                    "id": str(key),
                    "name": entity.name if entity else "Удалено",
                    "total": len(rows),
                    "closed": len(closed),
                    "overdue": sum(bool(r.overdue) for r in rows),
                    "escalated": sum(bool(r.escalated) for r in rows),
                    "sla_met_pct": _pct(len(on_time), len(closed)),
                    "avg_resolution_hours": round(sum(resolution) / len(resolution), 1)
                    if resolution
                    else None,
                }
            )
        return sorted(result, key=lambda row: (-row["total"], row["name"]))

    workload_groups: dict[uuid.UUID | None, list[Request]] = defaultdict(list)
    for item in requests:
        workload_groups[item.assignee_id].append(item)
    workload = []
    for assignee_id, rows in workload_groups.items():
        employee = users.get(assignee_id)
        active = [r for r in rows if r.status not in {"closed", "completed", "rejected", "draft"}]
        completed = [r for r in rows if r.closed_at]
        on_time = [r for r in completed if not r.due_at or r.closed_at <= r.due_at]
        resolution = [
            (r.closed_at - r.created_at).total_seconds() / 3600
            for r in completed
            if r.created_at and r.closed_at
        ]
        workload.append(
            {
                "id": str(assignee_id) if assignee_id else None,
                "name": employee.display_name if employee else "Не назначено",
                "department": departments.get(employee.department_id).name
                if employee and employee.department_id in departments
                else None,
                "total": len(rows),
                "active": len(active),
                "closed": sum(r.status in {"completed", "closed"} for r in rows),
                "overdue": sum(bool(r.overdue) for r in rows),
                "escalated": sum(bool(r.escalated) for r in rows),
                "sla_met_pct": _pct(len(on_time), len(completed)),
                "avg_resolution_hours": round(sum(resolution) / len(resolution), 1)
                if resolution
                else None,
            }
        )
    workload.sort(key=lambda row: (-row["active"], -row["total"], row["name"]))

    duration = end - start
    previous_start = start - duration
    previous_query = select(Request).where(Request.created_at >= previous_start, Request.created_at < start)
    if department_id:
        previous_query = previous_query.where(Request.target_department_id == department_id)
    if request_type_id:
        previous_query = previous_query.where(Request.type_id == request_type_id)
    previous = list(db.scalars(previous_query).all())

    def totals(rows: list[Request]) -> dict[str, int]:
        return {
            "created": len(rows),
            "closed": sum(r.status in {"completed", "closed"} for r in rows),
            "overdue": sum(bool(r.overdue) for r in rows),
            "escalated": sum(bool(r.escalated) for r in rows),
        }

    current_totals = totals(requests)
    previous_totals = totals(previous)
    comparison = {
        key: {
            "current": current_totals[key],
            "previous": previous_totals[key],
            "change": current_totals[key] - previous_totals[key],
            "change_pct": round(
                (current_totals[key] - previous_totals[key]) * 100 / previous_totals[key], 1
            )
            if previous_totals[key]
            else None,
        }
        for key in current_totals
    }
    closed = [r for r in requests if r.closed_at]
    return {
        "period": {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "previous_from": previous_start.isoformat(),
            "previous_to": start.isoformat(),
        },
        "filters": {
            "department_id": str(department_id) if department_id else None,
            "request_type_id": str(request_type_id) if request_type_id else None,
        },
        "summary": {
            **current_totals,
            "sla_met_pct": _pct(
                sum(not r.due_at or r.closed_at <= r.due_at for r in closed), len(closed)
            ),
        },
        "sla_by_department": grouped_rows("target_department_id"),
        "sla_by_type": grouped_rows("type_id"),
        "workload": workload,
        "comparison": comparison,
    }


def report_csv(report: dict[str, Any], section: str) -> str:
    sections = {
        "departments": report["sla_by_department"],
        "types": report["sla_by_type"],
        "workload": report["workload"],
    }
    if section == "comparison":
        rows = [
            {"metric": key, **value}
            for key, value in report["comparison"].items()
        ]
    else:
        rows = sections.get(section)
    if rows is None:
        raise HTTPException(status_code=422, detail="Неизвестный раздел отчёта")
    output = io.StringIO()
    output.write("\ufeff")
    if not rows:
        output.write("no_data\r\n")
        return output.getvalue()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]))
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _safe_csv_cell(value) for key, value in row.items()})
    return output.getvalue()
