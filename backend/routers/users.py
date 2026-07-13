from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import User
from backend.schemas.api import UserCreate, UserUpdate
from backend.users import create_user, hash_password, revoke_user_sessions, user_to_dict

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/department/{department_id}")
def list_department_users(department_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    role = user.get("role")
    if role not in {"admin", "management", "head"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    rows = db.scalars(
        select(User)
        .where(User.department_id == department_id, User.is_active.is_(True))
        .order_by(User.display_name)
    ).all()
    return [user_to_dict(u) for u in rows]


@router.get("")
def list_users(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    rows = db.scalars(select(User).order_by(User.login)).all()
    return [user_to_dict(u) for u in rows]


@router.post("")
def create_user_api(body: UserCreate, request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    user = create_user(
        db,
        login=body.login,
        password=body.password,
        display_name=body.display_name,
        role=body.role,
        department_id=body.department_id,
    )
    log_audit(
        db,
        request=request,
        actor=require_admin(request),
        action="user.created",
        entity_type="user",
        entity_id=user.login,
        after=user_to_dict(user),
    )
    db.commit()
    return user_to_dict(user)


@router.patch("/{user_id}")
def update_user(user_id: uuid.UUID, body: UserUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    before = user_to_dict(user)
    deactivating = body.is_active is False and user.is_active
    removing_admin = user.role == "admin" and body.role is not None and body.role != "admin"
    if deactivating and str(user.id) == actor.get("id"):
        raise HTTPException(status_code=400, detail="Нельзя деактивировать себя")
    if (deactivating or removing_admin) and user.role == "admin":
        admin_count = db.scalar(
            select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))
        )
        if admin_count <= 1:
            raise HTTPException(status_code=400, detail="Нельзя деактивировать последнего admin")
    if body.display_name is not None:
        user.display_name = body.display_name
    if body.role is not None:
        user.role = body.role
    if "department_id" in body.model_fields_set:
        user.department_id = body.department_id
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            revoke_user_sessions(db, user.id)
    if body.password:
        user.password_hash = hash_password(body.password)
    log_audit(
        db,
        request=request,
        actor=actor,
        action="user.updated",
        entity_type="user",
        entity_id=user.login,
        before=before,
        after=user_to_dict(user),
    )
    db.commit()
    return user_to_dict(user)


@router.delete("/{user_id}")
def delete_user(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if str(user.id) == actor.get("id"):
        raise HTTPException(status_code=400, detail="Нельзя деактивировать себя")
    if not user.is_active:
        return {"ok": True}
    admin_count = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
    if user.role == "admin" and admin_count <= 1:
        raise HTTPException(status_code=400, detail="Нельзя деактивировать последнего admin")
    login = user.login
    before = user_to_dict(user)
    user.is_active = False
    revoked_sessions = revoke_user_sessions(db, user.id)
    log_audit(
        db,
        request=request,
        actor=actor,
        action="user.deactivated",
        entity_type="user",
        entity_id=login,
        before=before,
        after=user_to_dict(user),
        meta={"revoked_sessions": revoked_sessions},
    )
    db.commit()
    return {"ok": True}
