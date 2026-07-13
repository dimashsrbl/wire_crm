from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.orm import User
from backend.users import hash_password, verify_password

ALLOWED_AVATAR_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def avatar_url_for(user: User | None) -> str | None:
    if not user or not user.avatar_path:
        return None
    return f"/api/profile/avatar/{user.id}"


def profile_card_dict(user: User) -> dict[str, Any]:
    dept = user.department
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "job_title": user.job_title or None,
        "bio": user.bio or None,
        "role": user.role,
        "department_id": str(user.department_id) if user.department_id else None,
        "department_name": dept.name if dept else None,
        "avatar_url": avatar_url_for(user),
    }


def update_own_profile(
    db: Session,
    user: User,
    *,
    display_name: str | None = None,
    job_title: str | None = None,
    bio: str | None = None,
) -> User:
    if display_name is not None:
        name = display_name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Укажите ФИО")
        if len(name) > 128:
            raise HTTPException(status_code=400, detail="ФИО слишком длинное")
        user.display_name = name
    if job_title is not None:
        title = job_title.strip()
        user.job_title = title[:128] if title else None
    if bio is not None:
        text = bio.strip()
        user.bio = text[:2000] if text else None
    db.commit()
    db.refresh(user)
    return user


def save_avatar(db: Session, user: User, file: UploadFile) -> User:
    settings = get_settings()
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in ALLOWED_AVATAR_MIMES:
        raise HTTPException(status_code=400, detail="Допустимы изображения JPEG, PNG, WebP или GIF")

    ext_map = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    ext = ext_map.get(mime, ".img")
    max_bytes = settings.wiretech_max_avatar_mb * 1024 * 1024
    dest_dir = settings.avatars_path
    stored_name = f"{user.id.hex}{ext}"
    dest_path = dest_dir / stored_name

    if user.avatar_path:
        old = dest_dir / Path(user.avatar_path).name
        if old.exists() and old != dest_path:
            old.unlink(missing_ok=True)

    size = 0
    with dest_path.open("wb") as out:
        while chunk := file.file.read(256 * 1024):
            size += len(chunk)
            if size > max_bytes:
                dest_path.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail="Аватар слишком большой")
            out.write(chunk)

    user.avatar_path = stored_name
    db.commit()
    db.refresh(user)
    return user


def change_own_password(
    db: Session,
    user: User,
    *,
    current_password: str,
    new_password: str,
) -> User:
    if not verify_password(current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Текущий пароль неверен")
    if verify_password(new_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Новый пароль должен отличаться от текущего")
    user.password_hash = hash_password(new_password)
    db.commit()
    db.refresh(user)
    return user


def get_avatar_file_path(user: User) -> Path | None:
    if not user or not user.avatar_path:
        return None
    path = get_settings().avatars_path / user.avatar_path
    if not path.is_file():
        return None
    return path
