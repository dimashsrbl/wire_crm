from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.audit import log_audit
from backend.auth import require_user
from backend.db import get_db
from backend.models.orm import User
from backend.schemas.api import ProfilePasswordChange, ProfileUpdate
from backend.services import profile_service as ps
from backend.users import get_user_by_id, revoke_user_sessions_except, user_to_dict

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("/me")
def my_profile(request: Request, db: Session = Depends(get_db)):
    user_dict = require_user(request)
    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return user_to_dict(user)


@router.patch("/me")
def update_my_profile(body: ProfileUpdate, request: Request, db: Session = Depends(get_db)):
    user_dict = require_user(request)
    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    user = ps.update_own_profile(
        db,
        user,
        first_name=body.first_name,
        last_name=body.last_name,
        display_name=body.display_name,
        job_title=body.job_title,
        bio=body.bio,
        email=body.email if "email" in body.model_fields_set else None,
        email_notifications=body.email_notifications if "email_notifications" in body.model_fields_set else None,
    )
    return user_to_dict(user)


@router.post("/change-password")
def change_password(body: ProfilePasswordChange, request: Request, db: Session = Depends(get_db)):
    user_dict = require_user(request)
    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    ps.change_own_password(
        db,
        user,
        current_password=body.current_password,
        new_password=body.new_password,
    )
    current_token = getattr(request.state, "auth_token", "")
    revoke_user_sessions_except(db, user.id, keep_token=current_token)
    log_audit(
        db,
        request=request,
        actor=user_dict,
        action="user.password_changed",
        entity_type="user",
        entity_id=user.login,
    )
    db.commit()
    return {"ok": True}


@router.post("/avatar")
async def upload_avatar(request: Request, db: Session = Depends(get_db), file: UploadFile = File(...)):
    user_dict = require_user(request)
    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    user = ps.save_avatar(db, user, file)
    return user_to_dict(user)


@router.get("/users/{user_id}")
def user_profile_card(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    require_user(request)
    user = db.scalar(
        select(User)
        .where(User.id == user_id, User.is_active.is_(True))
        .options(joinedload(User.department))
    )
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return ps.profile_card_dict(user)


@router.get("/avatar/{user_id}")
def user_avatar(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    require_user(request)
    user = get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Не найдено")
    path = ps.get_avatar_file_path(user)
    if not path:
        raise HTTPException(status_code=404, detail="Аватар не задан")
    media = "image/jpeg"
    if path.suffix.lower() == ".png":
        media = "image/png"
    elif path.suffix.lower() == ".webp":
        media = "image/webp"
    elif path.suffix.lower() == ".gif":
        media = "image/gif"
    return FileResponse(path, media_type=media)
