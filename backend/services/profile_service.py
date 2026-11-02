from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.orm import User
from backend.user_names import apply_user_names
from backend.upload_security import remove_file, save_validated_upload
from backend.users import hash_password, verify_password

ALLOWED_AVATAR_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
ALLOWED_AVATAR_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
# Браузеры/телефоны часто шлют алиасы или пустой/octet-stream Content-Type.
AVATAR_MIME_ALIASES = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
}
AVATAR_MAGIC_EXT = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)


def _normalize_avatar_mime(raw: str | None) -> str:
    mime = (raw or "").split(";")[0].strip().lower()
    return AVATAR_MIME_ALIASES.get(mime, mime)


def _detect_avatar_ext(header: bytes) -> str | None:
    for magic, ext in AVATAR_MAGIC_EXT:
        if header.startswith(magic):
            return ext
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp"
    return None


def avatar_url_for(user: User | None) -> str | None:
    if not user or not user.avatar_path:
        return None
    # cache-bust: имя файла меняется при каждой загрузке
    name = Path(user.avatar_path).name
    return f"/api/profile/avatar/{user.id}?v={name}"


def profile_card_dict(user: User) -> dict[str, Any]:
    from backend.users import user_to_dict

    dept = user.department
    data = user_to_dict(user, include_department=False)
    data["department_name"] = dept.name if dept else None
    return data


def _apply_name_fields(
    user: User,
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    display_name: str | None = None,
) -> None:
    try:
        apply_user_names(user, first_name=first_name, last_name=last_name, display_name=display_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def update_own_profile(
    db: Session,
    user: User,
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    display_name: str | None = None,
    job_title: str | None = None,
    bio: str | None = None,
    email: str | None = None,
    email_notifications: bool | None = None,
) -> User:
    from sqlalchemy import func, select

    from backend.services.mail_service import normalize_email

    _apply_name_fields(
        user,
        first_name=first_name,
        last_name=last_name,
        display_name=display_name,
    )
    if job_title is not None:
        title = job_title.strip()
        user.job_title = title[:128] if title else None
    if bio is not None:
        text = bio.strip()
        user.bio = text[:2000] if text else None
    if email is not None:
        email_norm = normalize_email(email) if email.strip() else None
        if email_norm:
            other = db.scalar(
                select(User).where(func.lower(User.email) == email_norm, User.id != user.id)
            )
            if other:
                raise HTTPException(status_code=400, detail="Этот email уже используется")
        user.email = email_norm
    if email_notifications is not None:
        user.email_notifications = bool(email_notifications)
    db.commit()
    db.refresh(user)
    return user


def save_avatar(db: Session, user: User, file: UploadFile) -> User:
    settings = get_settings()
    header = file.file.read(8192)
    file.file.seek(0)
    detected_ext = _detect_avatar_ext(header)
    mime = _normalize_avatar_mime(file.content_type)
    if mime not in ALLOWED_AVATAR_MIMES:
        if detected_ext and mime in {"", "application/octet-stream", "binary/octet-stream"}:
            mime = {
                ".jpg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }[detected_ext]
        elif detected_ext and mime.startswith("image/"):
            # нестандартный image/* при валидном содержимом
            mime = {
                ".jpg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }[detected_ext]
        else:
            raise HTTPException(
                status_code=400,
                detail="Допустимы изображения JPEG, PNG, WebP или GIF (не HEIC/HEIF)",
            )

    # Гарантируем расширение для валидатора вложений (телефоны иногда шлют без него).
    orig_name = Path(file.filename or "avatar").name
    orig_ext = Path(orig_name).suffix.lower()
    if orig_ext == ".jpeg":
        orig_ext = ".jpg"
    if orig_ext not in ALLOWED_AVATAR_EXTS:
        orig_ext = detected_ext or {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
            "image/gif": ".gif",
        }.get(mime, ".jpg")
        file.filename = f"avatar{orig_ext}"

    max_bytes = settings.wiretech_max_avatar_mb * 1024 * 1024
    dest_dir = settings.avatars_path
    path, _name, _mime, _size = save_validated_upload(file, dest_dir, max_bytes=max_bytes)
    if path.suffix.lower() not in ALLOWED_AVATAR_EXTS:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Допустимы изображения JPEG, PNG, WebP или GIF")

    ext = ".jpg" if path.suffix.lower() == ".jpeg" else path.suffix.lower()
    # Уникальное имя — чтобы браузер не показывал старый кэш аватара.
    stored_name = f"{user.id.hex}_{uuid.uuid4().hex[:10]}{ext}"
    final_path = dest_dir / stored_name
    if final_path.exists() and final_path != path:
        remove_file(final_path)
    path.replace(final_path)

    if user.avatar_path:
        old = dest_dir / Path(user.avatar_path).name
        if old.exists() and old != final_path:
            remove_file(old)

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
    if not user.avatar_path:
        return None
    path = get_settings().avatars_path / Path(user.avatar_path).name
    if not path.is_file():
        return None
    return path
