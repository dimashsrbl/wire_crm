from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import Department, DepartmentHead, Request as RequestModel, RequestType, User
from backend.schemas.api import DepartmentCreate, DepartmentHeadUpdate, DepartmentUpdate

router = APIRouter(prefix="/api/departments", tags=["departments"])


def _department_dict(db: Session, dept: Department) -> dict:
    head_row = db.scalar(select(DepartmentHead).where(DepartmentHead.department_id == dept.id))
    head_user = db.get(User, head_row.user_id) if head_row else None
    return {
        "id": str(dept.id),
        "code": dept.code,
        "name": dept.name,
        "head_id": str(head_user.id) if head_user else None,
        "head_name": head_user.display_name if head_user else None,
    }


@router.get("")
def list_departments(request: Request, db: Session = Depends(get_db)):
    require_user(request)
    depts = db.scalars(select(Department).order_by(Department.name)).all()
    return [_department_dict(db, dept) for dept in depts]


@router.post("")
def create_department(
    body: DepartmentCreate, request: Request, db: Session = Depends(get_db)
):
    actor = require_admin(request)
    code = body.code.strip().lower()
    if db.scalar(select(Department).where(Department.code == code)):
        raise HTTPException(status_code=409, detail="Код отдела уже существует")
    dept = Department(code=code, name=body.name.strip())
    db.add(dept)
    db.flush()
    if body.head_id:
        _replace_head(db, dept, body.head_id)
    log_audit(
        db, request=request, actor=actor, action="department.created",
        entity_type="department", entity_id=code, after=_department_dict(db, dept),
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Отдел уже существует") from exc
    return _department_dict(db, dept)


@router.put("/{dept_id}")
def update_department(
    dept_id: uuid.UUID,
    body: DepartmentUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    actor = require_admin(request)
    dept = db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Отдел не найден")
    before = _department_dict(db, dept)
    if body.code is not None:
        dept.code = body.code.strip().lower()
    if body.name is not None:
        dept.name = body.name.strip()
    if "head_id" in body.model_fields_set:
        _replace_head(db, dept, body.head_id)
    log_audit(
        db, request=request, actor=actor, action="department.updated",
        entity_type="department", entity_id=dept.code, before=before,
        after=_department_dict(db, dept),
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Код отдела уже существует") from exc
    return _department_dict(db, dept)


@router.delete("/{dept_id}")
def delete_department(dept_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    dept = db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Отдел не найден")
    references = (
        db.scalar(select(func.count()).select_from(User).where(User.department_id == dept_id))
        + db.scalar(select(func.count()).select_from(RequestType).where(RequestType.target_department_id == dept_id))
        + db.scalar(select(func.count()).select_from(RequestModel).where(RequestModel.target_department_id == dept_id))
    )
    if references:
        raise HTTPException(status_code=409, detail="Нельзя удалить используемый отдел")
    before = _department_dict(db, dept)
    db.delete(dept)
    log_audit(
        db, request=request, actor=actor, action="department.deleted",
        entity_type="department", entity_id=dept.code, before=before,
    )
    db.commit()
    return {"ok": True}


def _replace_head(db: Session, dept: Department, user_id: uuid.UUID | None) -> None:
    existing = db.scalars(
        select(DepartmentHead).where(DepartmentHead.department_id == dept.id)
    ).all()
    old_user_ids = {row.user_id for row in existing}
    for row in existing:
        db.delete(row)
    if user_id is not None:
        user = db.get(User, user_id)
        if not user or not user.is_active:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        if user.department_id != dept.id:
            raise HTTPException(status_code=409, detail="Руководитель должен состоять в этом отделе")
        db.add(DepartmentHead(department_id=dept.id, user_id=user_id))
        user.role = "head"
    for old_id in old_user_ids - ({user_id} if user_id else set()):
        old = db.get(User, old_id)
        still_head = db.scalar(
            select(DepartmentHead).where(
                DepartmentHead.user_id == old_id,
                DepartmentHead.department_id != dept.id,
            )
        )
        if old and old.role == "head" and not still_head:
            old.role = "employee"


@router.patch("/{dept_id}")
def set_department_head(dept_id: uuid.UUID, body: DepartmentHeadUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    if "user_id" not in body.model_fields_set:
        raise HTTPException(status_code=422, detail="Передайте user_id или null")
    dept = db.get(Department, dept_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Отдел не найден")
    _replace_head(db, dept, body.user_id)

    log_audit(
        db,
        request=request,
        actor=actor,
        action="department.updated",
        entity_type="department",
        entity_id=dept.code,
        after={"head_id": str(body.user_id) if body.user_id else None},
    )
    db.commit()
    return {"ok": True, "head_id": str(body.user_id) if body.user_id else None}
