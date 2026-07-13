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
from backend.models.orm import SessionToken, User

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
    return f"/api/profile/avatar/{user.id}"


def user_to_dict(user: User, include_department: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(user.id),
        "login": user.login,
        "display_name": user.display_name,
        "role": user.role,
        "department_id": str(user.department_id) if user.department_id else None,
        "is_active": user.is_active,
        "job_title": user.job_title or None,
        "bio": user.bio or None,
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


def create_session(db: Session, user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(48)
    expires = datetime.now(timezone.utc) + timedelta(hours=get_settings().wiretech_session_hours)
    db.add(SessionToken(token=token, user_id=user_id, expires_at=expires))
    db.commit()
    return token


def delete_session(db: Session, token: str) -> None:
    row = db.get(SessionToken, token)
    if row:
        db.delete(row)
        db.commit()


def revoke_user_sessions(db: Session, user_id: uuid.UUID) -> int:
    result = db.execute(delete(SessionToken).where(SessionToken.user_id == user_id))
    return result.rowcount or 0


def revoke_user_sessions_except(db: Session, user_id: uuid.UUID, keep_token: str = "") -> int:
    stmt = delete(SessionToken).where(SessionToken.user_id == user_id)
    if keep_token:
        stmt = stmt.where(SessionToken.token != keep_token)
    result = db.execute(stmt)
    return result.rowcount or 0


def cleanup_expired_sessions(db: Session) -> int:
    result = db.execute(delete(SessionToken).where(SessionToken.expires_at < datetime.now(timezone.utc)))
    db.commit()
    return result.rowcount or 0


def get_user_by_token(db: Session, token: str) -> User | None:
    if not token:
        return None
    row = db.get(SessionToken, token)
    if not row:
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


def create_user(
    db: Session,
    *,
    login: str,
    password: str,
    display_name: str | None = None,
    role: str = "employee",
    department_id: uuid.UUID | None = None,
) -> User:
    login_norm = login.strip().lower()
    if not login_norm or not password:
        raise ValueError("login и password обязательны")
    if role not in VALID_ROLES:
        raise ValueError(f"role должен быть одним из: {', '.join(sorted(VALID_ROLES))}")
    if get_user_by_login(db, login_norm):
        raise ValueError(f"Пользователь {login_norm} уже существует")

    user = User(
        login=login_norm,
        password_hash=hash_password(password),
        display_name=(display_name or login_norm).strip(),
        role=role,
        department_id=department_id,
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
