from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.access import can_view_request, is_head_of_department
from backend.auth import require_user
from backend.db import get_db
from backend.models.orm import Request as RequestModel
from backend.services import request_service as rs

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


def _filter_visible(db: Session, user: dict, rows: list[RequestModel]) -> list[dict]:
    return [rs.request_to_dict(db, r, include_details=False) for r in rows if can_view_request(db, user, r)]


@router.get("/department")
def inbox_department(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    if not user.get("department_id"):
        return []
    dept = uuid.UUID(user["department_id"])
    rows = db.scalars(
        select(RequestModel).where(
            RequestModel.assignment_scope == "department",
            RequestModel.target_department_id == dept,
            RequestModel.status.notin_(["closed", "rejected", "draft"]),
        ).order_by(RequestModel.updated_at.desc())
    ).all()
    return _filter_visible(db, user, rows)


@router.get("/assigned")
def inbox_assigned(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    rows = db.scalars(
        select(RequestModel).where(RequestModel.assignee_id == uid, RequestModel.status.in_(["assigned", "in_progress", "revision"]))
    ).all()
    return _filter_visible(db, user, rows)


@router.get("/to-accept")
def inbox_to_accept(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    q = select(RequestModel).where(RequestModel.status == "submitted")
    if user.get("role") != "admin" and user.get("department_id"):
        dept = uuid.UUID(user["department_id"])
        if is_head_of_department(db, uid, dept) or user.get("role") == "head":
            q = q.where(RequestModel.target_department_id == dept)
        else:
            return []
    rows = db.scalars(q).all()
    return _filter_visible(db, user, rows)


@router.get("/to-review")
def inbox_to_review(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    q = select(RequestModel).where(RequestModel.status == "review")
    if user.get("role") != "admin" and user.get("department_id"):
        dept = uuid.UUID(user["department_id"])
        if is_head_of_department(db, uid, dept) or user.get("role") == "head":
            q = q.where(RequestModel.target_department_id == dept)
        else:
            return []
    rows = db.scalars(q).all()
    return _filter_visible(db, user, rows)


@router.get("/my-requests")
def inbox_my(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    rows = db.scalars(select(RequestModel).where(RequestModel.initiator_id == uid).order_by(RequestModel.updated_at.desc())).all()
    return _filter_visible(db, user, rows)


@router.get("/overdue")
def inbox_overdue(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    rows = db.scalars(select(RequestModel).where(RequestModel.overdue.is_(True), RequestModel.status.notin_(["closed", "rejected"]))).all()
    return _filter_visible(db, user, rows)


@router.get("/escalated")
def inbox_escalated(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    rows = db.scalars(
        select(RequestModel).where(RequestModel.escalated.is_(True), RequestModel.status.notin_(["closed", "rejected"]))
    ).all()
    return _filter_visible(db, user, rows)
