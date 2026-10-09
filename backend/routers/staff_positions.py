from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import Department, StaffPosition, User
from backend.schemas.api import StaffPositionCreate, StaffPositionUpdate

router = APIRouter(prefix="/api/staff-positions", tags=["staff-positions"])


def _position_dict(pos: StaffPosition, dept: Department | None = None) -> dict:
    department = dept or pos.department
    return {
        "id": str(pos.id),
        "department_id": str(pos.department_id),
        "department_name": department.name if department else None,
        "title": pos.title,
        "is_active": pos.is_active,
        "sort_order": pos.sort_order,
    }


@router.get("")
def list_positions(
    request: Request,
    db: Session = Depends(get_db),
    department_id: uuid.UUID | None = Query(default=None),
    active_only: bool = Query(default=True),
):
    require_user(request)
    stmt = select(StaffPosition).order_by(StaffPosition.sort_order, StaffPosition.title)
    if department_id is not None:
        stmt = stmt.where(StaffPosition.department_id == department_id)
    if active_only:
        stmt = stmt.where(StaffPosition.is_active.is_(True))
    rows = db.scalars(stmt).all()
    return [_position_dict(row) for row in rows]


@router.post("")
def create_position(body: StaffPositionCreate, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    dept = db.get(Department, body.department_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Отдел не найден")
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Название должности обязательно")
    pos = StaffPosition(
        department_id=body.department_id,
        title=title[:128],
        is_active=body.is_active,
        sort_order=body.sort_order,
    )
    db.add(pos)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такая должность в отделе уже есть") from exc
    log_audit(
        db,
        request=request,
        actor=actor,
        action="staff_position.created",
        entity_type="staff_position",
        entity_id=str(pos.id),
        after=_position_dict(pos, dept),
    )
    db.commit()
    db.refresh(pos)
    return _position_dict(pos, dept)


@router.put("/{position_id}")
def update_position(
    position_id: uuid.UUID,
    body: StaffPositionUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    actor = require_admin(request)
    pos = db.get(StaffPosition, position_id)
    if not pos:
        raise HTTPException(status_code=404, detail="Должность не найдена")
    before = _position_dict(pos)
    if body.department_id is not None:
        dept = db.get(Department, body.department_id)
        if not dept:
            raise HTTPException(status_code=404, detail="Отдел не найден")
        pos.department_id = body.department_id
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="Название должности обязательно")
        pos.title = title[:128]
    if body.is_active is not None:
        pos.is_active = body.is_active
    if body.sort_order is not None:
        pos.sort_order = body.sort_order
    # Keep denormalized job_title in sync for assigned users.
    if body.title is not None:
        users = db.scalars(select(User).where(User.position_id == pos.id)).all()
        for user in users:
            user.job_title = pos.title
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такая должность в отделе уже есть") from exc
    log_audit(
        db,
        request=request,
        actor=actor,
        action="staff_position.updated",
        entity_type="staff_position",
        entity_id=str(pos.id),
        before=before,
        after=_position_dict(pos),
    )
    db.commit()
    db.refresh(pos)
    return _position_dict(pos)


@router.delete("/{position_id}")
def delete_position(position_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    pos = db.get(StaffPosition, position_id)
    if not pos:
        raise HTTPException(status_code=404, detail="Должность не найдена")
    in_use = db.scalar(
        select(func.count()).select_from(User).where(User.position_id == pos.id, User.is_active.is_(True))
    )
    if in_use:
        raise HTTPException(
            status_code=409,
            detail=f"Должность назначена {in_use} сотрудникам — сначала смените должность у пользователей",
        )
    before = _position_dict(pos)
    # Clear FK on inactive users so cascade delete is not needed.
    for user in db.scalars(select(User).where(User.position_id == pos.id)).all():
        user.position_id = None
    db.delete(pos)
    log_audit(
        db,
        request=request,
        actor=actor,
        action="staff_position.deleted",
        entity_type="staff_position",
        entity_id=str(position_id),
        before=before,
    )
    db.commit()
    return {"ok": True}
