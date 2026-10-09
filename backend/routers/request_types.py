from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.dynamic_forms import validate_form_schema
from backend.models.orm import Department, RequestType
from backend.schemas.api import RequestTypeCreate, RequestTypeUpdate

router = APIRouter(prefix="/api/request-types", tags=["request-types"])


def _ensure_other_type(db: Session) -> RequestType:
    other = db.scalar(select(RequestType).where(RequestType.code == "other"))
    if not other:
        other = RequestType(
            code="other",
            name="Другое",
            target_department_id=None,
            default_sla_hours=24,
            form_schema_json={"fields": []},
            is_active=True,
        )
        db.add(other)
        db.flush()
    other.name = "Другое"
    other.is_active = True
    # Отключаем только известные legacy-типы; новые, добавленные позже, не трогаем
    legacy_codes = {
        "warehouse_issue",
        "warehouse_receive",
        "production_batch",
        "otk_nonconform",
        "design_change",
        "tech_process",
        "procurement",
        "invoice",
        "project_status",
        "cross_dept",
    }
    for legacy in db.scalars(select(RequestType).where(RequestType.code.in_(legacy_codes))).all():
        legacy.is_active = False
    db.commit()
    db.refresh(other)
    return other


def _type_dict(rt: RequestType, db: Session | None = None) -> dict:
    dept_name = None
    if rt.target_department_id and db:
        dept = db.get(Department, rt.target_department_id)
        dept_name = dept.name if dept else None
    return {
        "id": str(rt.id),
        "code": rt.code,
        "name": rt.name,
        "target_department_id": str(rt.target_department_id) if rt.target_department_id else None,
        "target_department_name": dept_name,
        "form_schema_json": rt.form_schema_json or {},
        "schema_version": rt.schema_version,
        "default_sla_hours": rt.default_sla_hours,
        "is_active": rt.is_active,
    }


@router.get("")
def list_types(request: Request, db: Session = Depends(get_db)):
    require_user(request)
    other = _ensure_other_type(db)
    return [_type_dict(other, db)]


@router.get("/all")
def list_all_types(request: Request, db: Session = Depends(get_db)):
    """Админский список: только активные типы (сейчас — «Другое»; остальные можно добавить позже)."""
    require_admin(request)
    _ensure_other_type(db)
    rows = db.scalars(
        select(RequestType).where(RequestType.is_active.is_(True)).order_by(RequestType.name)
    ).all()
    return [_type_dict(r, db) for r in rows]


@router.post("")
def create_type(body: RequestTypeCreate, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    code = body.code.strip().lower().replace(" ", "_")
    if not code:
        raise HTTPException(status_code=400, detail="Укажите код типа")
    if db.scalar(select(RequestType).where(RequestType.code == code)):
        raise HTTPException(status_code=400, detail="Код уже существует")
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Укажите название")
    rt = RequestType(
        code=code,
        name=name,
        target_department_id=body.target_department_id,
        form_schema_json=validate_form_schema(body.form_schema_json),
        default_sla_hours=body.default_sla_hours,
    )
    db.add(rt)
    log_audit(
        db,
        request=request,
        actor=user,
        action="request_type.created",
        entity_type="request_type",
        entity_id=code,
        after={"name": name, "default_sla_hours": body.default_sla_hours},
    )
    db.commit()
    db.refresh(rt)
    return _type_dict(rt, db)


@router.patch("/{type_id}")
def update_type(type_id: uuid.UUID, body: RequestTypeUpdate, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    rt = db.get(RequestType, type_id)
    if not rt:
        raise HTTPException(status_code=404, detail="Тип не найден")
    before = _type_dict(rt, db)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Название не может быть пустым")
        rt.name = name
    if "target_department_id" in body.model_fields_set:
        rt.target_department_id = body.target_department_id
    if body.form_schema_json is not None:
        rt.form_schema_json = validate_form_schema(body.form_schema_json)
        rt.schema_version += 1
    if body.default_sla_hours is not None:
        if body.default_sla_hours < 1:
            raise HTTPException(status_code=400, detail="SLA должен быть не меньше 1 часа")
        rt.default_sla_hours = body.default_sla_hours
    if body.is_active is not None:
        rt.is_active = body.is_active
    log_audit(
        db,
        request=request,
        actor=user,
        action="request_type.updated",
        entity_type="request_type",
        entity_id=rt.code,
        before=before,
        after=_type_dict(rt, db),
    )
    db.commit()
    return _type_dict(rt, db)


@router.delete("/{type_id}")
def deactivate_type(type_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    rt = db.get(RequestType, type_id)
    if not rt:
        raise HTTPException(status_code=404, detail="Тип не найден")
    rt.is_active = False
    log_audit(
        db,
        request=request,
        actor=user,
        action="request_type.deactivated",
        entity_type="request_type",
        entity_id=rt.code,
    )
    db.commit()
    return {"ok": True}
