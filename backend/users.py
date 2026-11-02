from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.user_names import compose_display_name, user_name_fields
from backend.models.orm import SessionToken, StaffPosition, User

PBKDF2_ITERATIONS = 120_000
VALID_ROLES = {"employee", "head", "management", "admin"}
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
_argon2 = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def _password_salt() -> bytes:
    return get_settings().wiretech_password_salt.encode("utf-8")


def validate_new_password(password: str) -> str:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Пароль должен содержать не менее {PASSWORD_MIN_LENGTH} символов")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Пароль должен содержать не более {PASSWORD_MAX_LENGTH} символов")
    if not any(char.isalpha() for char in password) or not any(char.isdigit() for char in password):
        raise ValueError("Пароль должен содержать буквы и цифры")
    return password


def hash_password(password: str) -> str:
    validate_new_password(password)
    return _argon2.hash(password)


def verify_password(password: str, stored: str) -> bool:
    if stored.startswith("$argon2id$"):
        try:
            return _argon2.verify(stored, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
    try:
        algo, iterations_s, digest_hex = stored.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iterations_s)
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            _password_salt(),
            iterations,
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def avatar_url_for(user: User | None) -> str | None:
    if not user or not user.avatar_path:
        return None
    from pathlib import Path

    name = Path(user.avatar_path).name
    return f"/api/profile/avatar/{user.id}?v={name}"


def user_to_dict(user: User, include_department: bool = True) -> dict[str, Any]:
    names = user_name_fields(user)
    data: dict[str, Any] = {
        "id": str(user.id),
        "login": user.login,
        "display_name": user.display_name,
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "short_name": names["short_name"],
        "role": user.role,
        "department_id": str(user.department_id) if getattr(user, "department_id", None) else None,
        "position_id": str(user.position_id) if getattr(user, "position_id", None) else None,
        "is_active": user.is_active,
        "job_title": user.job_title or None,
        "bio": user.bio or None,
        "email": getattr(user, "email", None) or None,
        "email_notifications": bool(getattr(user, "email_notifications", True)),
        "avatar_url": avatar_url_for(user),
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }
    if include_department and user.department:
        data["department"] = {"id": str(user.department.id), "code": user.department.code, "name": user.department.name}
    return data


def get_user_by_login(db: Session, login: str) -> User | None:
    return db.scalar(select(User).where(User.login == login.strip().lower(), User.is_active.is_(True)))


def get_user_by_id(db: Session, user_id: uuid.UUID | str) -> User | None:
    if isinstance(user_id, str):
        try:
            user_id = uuid.UUID(user_id)
        except ValueError:
            return None
    return db.get(User, user_id)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: Session, user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(48)
    expires = datetime.now(timezone.utc) + timedelta(hours=get_settings().wiretech_session_hours)
    db.add(SessionToken(token=hash_session_token(token), user_id=user_id, expires_at=expires))
    db.commit()
    return token


def delete_session(db: Session, token: str) -> None:
    digest = hash_session_token(token)
    row = db.get(SessionToken, digest) or db.get(SessionToken, token)
    if row:
        db.delete(row)
        db.commit()


def revoke_user_sessions(db: Session, user_id: uuid.UUID) -> int:
    result = db.execute(delete(SessionToken).where(SessionToken.user_id == user_id))
    return result.rowcount or 0


def revoke_user_sessions_except(db: Session, user_id: uuid.UUID, keep_token: str = "") -> int:
    stmt = delete(SessionToken).where(SessionToken.user_id == user_id)
    if keep_token:
        keep_values = {keep_token, hash_session_token(keep_token)}
        stmt = stmt.where(SessionToken.token.notin_(keep_values))
    result = db.execute(stmt)
    return result.rowcount or 0


def cleanup_expired_sessions(db: Session) -> int:
    result = db.execute(delete(SessionToken).where(SessionToken.expires_at < datetime.now(timezone.utc)))
    db.commit()
    return result.rowcount or 0


def get_user_by_token(db: Session, token: str) -> User | None:
    if not token:
        return None
    digest = hash_session_token(token)
    row = db.get(SessionToken, digest)
    if row is None:
        # Temporary compatibility for sessions created before hashing.
        legacy = db.get(SessionToken, token)
        if legacy is None:
            return None
        db.delete(legacy)
        db.flush()
        db.add(
            SessionToken(
                token=digest,
                user_id=legacy.user_id,
                expires_at=legacy.expires_at,
            )
        )
        db.commit()
        row = db.get(SessionToken, digest)
        if row is None:
            return None
    if row.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        db.delete(row)
        db.commit()
        return None
    user = db.get(User, row.user_id)
    if user and user.is_active:
        return user
    db.delete(row)
    db.commit()
    return None


def authenticate(db: Session, login: str, password: str) -> User | None:
    user = get_user_by_login(db, login)
    if not user or not verify_password(password, user.password_hash):
        return None
    if not user.password_hash.startswith("$argon2id$") or _argon2.check_needs_rehash(user.password_hash):
        user.password_hash = _argon2.hash(password)
        db.flush()
    return user


def resolve_position(
    db: Session,
    *,
    position_id: uuid.UUID | None,
    department_id: uuid.UUID | None,
    job_title: str | None = None,
) -> tuple[uuid.UUID | None, str | None]:
    """Validate staff position against department; return (position_id, job_title)."""
    if position_id is None:
        title = (job_title or "").strip()[:128] or None
        return None, title
    pos = db.get(StaffPosition, position_id)
    if not pos or not pos.is_active:
        raise ValueError("Должность не найдена или отключена")
    if department_id is not None and pos.department_id != department_id:
        raise ValueError("Должность не принадлежит выбранному отделу")
    return pos.id, pos.title


def create_user(
    db: Session,
    *,
    login: str,
    password: str,
    display_name: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    job_title: str | None = None,
    role: str = "employee",
    department_id: uuid.UUID | None = None,
    position_id: uuid.UUID | None = None,
    email: str | None = None,
    email_notifications: bool = True,
) -> User:
    login_norm = login.strip().lower()
    if not login_norm or not password:
        raise ValueError("login и password обязательны")
    if role not in VALID_ROLES:
        raise ValueError(f"role должен быть одним из: {', '.join(sorted(VALID_ROLES))}")
    if get_user_by_login(db, login_norm):
        raise ValueError(f"Пользователь {login_norm} уже существует")

    from backend.services.mail_service import normalize_email

    email_norm = normalize_email(email) if email is not None else None
    if email_norm:
        exists = db.scalar(
            select(User).where(func.lower(User.email) == email_norm)
        )
        if exists:
            raise ValueError(f"Email {email_norm} уже используется")

    first = (first_name or "").strip() or None
    last = (last_name or "").strip() or None
    full_name = compose_display_name(first, last, fallback=(display_name or login_norm).strip())
    resolved_position_id, title = resolve_position(
        db,
        position_id=position_id,
        department_id=department_id,
        job_title=job_title,
    )

    user = User(
        login=login_norm,
        password_hash=hash_password(password),
        display_name=full_name,
        first_name=first,
        last_name=last,
        job_title=title,
        role=role,
        department_id=department_id,
        position_id=resolved_position_id,
        email=email_norm,
        email_notifications=bool(email_notifications),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def ensure_bootstrap_admin(db: Session) -> User | None:
    count = db.scalar(select(func.count()).select_from(User)) or 0
    if count > 0:
        return None
    password = get_settings().wiretech_admin_password.strip()
    if not password:
        return None
    return create_user(
        db,
        login=get_settings().wiretech_admin_login,
        password=password,
        display_name="Администратор",
        role="admin",
    )
