from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from backend.audit import log_audit
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import User
from backend.schemas.api import MailTestRequest, UserCreate, UserUpdate
from backend.user_names import apply_user_names
from backend.users import create_user, hash_password, resolve_position, revoke_user_sessions, user_to_dict

router = APIRouter(prefix="/api/users", tags=["users"])


def _apply_user_email(db: Session, user: User, email: str | None, *, clear_allowed: bool) -> None:
    from sqlalchemy import func, select

    from backend.services.mail_service import normalize_email

    if email is None and not clear_allowed:
        return
    email_norm = normalize_email(email) if (email or "").strip() else None
    if email_norm:
        other = db.scalar(
            select(User).where(func.lower(User.email) == email_norm, User.id != user.id)
        )
        if other:
            raise HTTPException(status_code=400, detail="Этот email уже используется")
    user.email = email_norm


@router.get("/directory")
def list_directory(request: Request, db: Session = Depends(get_db)):
    """Минимальный список активных сотрудников для DM и упоминаний — доступен всем авторизованным."""
    require_user(request)
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department))
        .order_by(User.display_name, User.login)
    ).all()
    result = []
    for u in rows:
        dept = u.department
        result.append(
            {
                "id": str(u.id),
                "login": u.login,
                "display_name": u.display_name,
                "job_title": u.job_title or None,
                "role": u.role,
                "department_id": str(u.department_id) if u.department_id else None,
                "department_name": dept.name if dept else None,
                "avatar_url": f"/api/profile/avatar/{u.id}" if u.avatar_path else None,
                "is_active": True,
            }
        )
    return result


@router.get("/department/{department_id}")
def list_department_users(department_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    from backend.access import get_head_for_department

    user = require_user(request)
    role = user.get("role")
    if role not in {"admin", "management", "head"}:
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    rows = db.scalars(
        select(User)
        .where(User.department_id == department_id, User.is_active.is_(True))
        .order_by(User.display_name)
    ).all()
    users = list(rows)
    head = get_head_for_department(db, department_id)
    if head and head.is_active and head.id not in {u.id for u in users}:
        users.insert(0, head)
    return [user_to_dict(u) for u in users]


@router.get("")
def list_users(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    rows = db.scalars(select(User).order_by(User.login)).all()
    return [user_to_dict(u) for u in rows]


@router.post("")
def create_user_api(body: UserCreate, request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    try:
        user = create_user(
            db,
            login=body.login,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
            display_name=body.display_name,
            job_title=body.job_title,
            role=body.role,
            department_id=body.department_id,
            position_id=body.position_id,
            email=body.email,
            email_notifications=body.email_notifications,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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


@router.get("/mail/status")
def mail_status(request: Request):
    """Статус SMTP для админки (без пароля)."""
    require_admin(request)
    from backend.config import get_settings
    from backend.services.mail_service import mail_enabled

    s = get_settings()
    return {
        "enabled": mail_enabled(),
        "configured": bool(s.wiretech_smtp_host and s.wiretech_mail_from),
        "host": s.wiretech_smtp_host or None,
        "port": s.wiretech_smtp_port,
        "tls": s.wiretech_smtp_tls,
        "ssl": s.wiretech_smtp_ssl,
        "from": s.wiretech_mail_from or None,
        "skip_types": s.wiretech_mail_skip_types,
        "public_base_url": s.wiretech_public_base_url or None,
    }


@router.post("/mail/test")
def mail_test(body: MailTestRequest, request: Request, db: Session = Depends(get_db)):
    """Отправить тестовое письмо с корпоративного SMTP."""
    actor = require_admin(request)
    from backend.services.mail_service import (
        is_valid_email,
        mail_enabled,
        render_notification_email,
        send_email,
    )

    if not mail_enabled():
        raise HTTPException(
            status_code=400,
            detail="Почта не настроена: задайте WIRETECH_MAIL_ENABLED=1 и SMTP в .env",
        )
    to_addr = (body.to or "").strip()
    if not to_addr:
        me = db.get(User, uuid.UUID(actor["id"]))
        to_addr = (me.email if me else "") or ""
    if not is_valid_email(to_addr):
        raise HTTPException(
            status_code=400,
            detail="Укажите корректный email получателя (to) или заполните свой email в профиле",
        )
    subject, text, html = render_notification_email(
        title="Тестовое уведомление WireFlow",
        body="Если вы видите это письмо — SMTP настроен правильно. Уведомления CRM будут дублироваться на почту сотрудников.",
        ntype="mail.test",
        entity_type="notification",
        entity_id="test",
    )
    try:
        send_email(to_addr=to_addr, subject=subject, text=text, html=html)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"SMTP ошибка: {exc}") from exc
    log_audit(
        db,
        request=request,
        actor=actor,
        action="mail.test",
        entity_type="mail",
        entity_id=to_addr,
    )
    db.commit()
    return {"ok": True, "to": to_addr}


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
    try:
        if body.first_name is not None or body.last_name is not None or body.display_name is not None:
            apply_user_names(
                user,
                first_name=body.first_name,
                last_name=body.last_name,
                display_name=body.display_name,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    old_login = user.login
    if body.login is not None and body.login != user.login:
        taken = db.scalar(
            select(User.id).where(func.lower(User.login) == body.login, User.id != user.id)
        )
        if taken:
            raise HTTPException(status_code=409, detail=f"Логин {body.login} уже занят")
        user.login = body.login
    if body.role is not None:
        user.role = body.role
    if "job_title" in body.model_fields_set and "position_id" not in body.model_fields_set:
        title = (body.job_title or "").strip()
        user.job_title = title[:128] if title else None
        user.position_id = None
    if "department_id" in body.model_fields_set:
        user.department_id = body.department_id
        # Clear position if department changed and position no longer matches.
        if user.position_id and user.department_id:
            try:
                resolve_position(
                    db,
                    position_id=user.position_id,
                    department_id=user.department_id,
                )
            except ValueError:
                user.position_id = None
                user.job_title = None
        elif user.position_id and not user.department_id:
            user.position_id = None
            user.job_title = None
    if "position_id" in body.model_fields_set:
        try:
            pos_id, title = resolve_position(
                db,
                position_id=body.position_id,
                department_id=user.department_id if "department_id" not in body.model_fields_set else body.department_id,
                job_title=body.job_title if "job_title" in body.model_fields_set else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        user.position_id = pos_id
        user.job_title = title
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            revoke_user_sessions(db, user.id)
    if body.password:
        user.password_hash = hash_password(body.password)
        # После смены пароля админом снимаем блокировку входа по этому логину.
        from backend.login_security import login_limiter

        login_limiter.clear_for_login(user.login)
    if "email" in body.model_fields_set:
        try:
            _apply_user_email(db, user, body.email, clear_allowed=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.email_notifications is not None:
        user.email_notifications = bool(body.email_notifications)
    if user.login != old_login:
        from backend.login_security import login_limiter

        login_limiter.clear_for_login(old_login)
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


_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")

# Личные строки учётки. Документы, авторы и уже поставленные подписи не трогаем.
_ACCOUNT_ROWS = (
    "DELETE FROM sessions WHERE user_id = :uid",
    "DELETE FROM notifications WHERE user_id = :uid",
    "DELETE FROM chat_members WHERE user_id = :uid",
    "DELETE FROM department_heads WHERE user_id = :uid",
    "DELETE FROM request_watchers WHERE user_id = :uid",
    "DELETE FROM project_members WHERE user_id = :uid",
    "DELETE FROM personal_task_shares WHERE user_id = :uid",
    "DELETE FROM conference_bookings WHERE user_id = :uid",
    "DELETE FROM ack_signers WHERE user_id = :uid AND status <> 'approved'",
    "DELETE FROM personal_tasks WHERE user_id = :uid",
    "DELETE FROM personal_task_categories WHERE user_id = :uid",
)


def _nullable_user_links(db: Session) -> list[tuple[str, str]]:
    rows = db.execute(
        text(
            """
            SELECT tc.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            JOIN information_schema.referential_constraints rc
              ON tc.constraint_name = rc.constraint_name
             AND tc.table_schema = rc.constraint_schema
            JOIN information_schema.constraint_column_usage ccu
              ON rc.unique_constraint_name = ccu.constraint_name
             AND rc.unique_constraint_schema = ccu.constraint_schema
            JOIN information_schema.columns c
              ON c.table_schema = tc.table_schema
             AND c.table_name = tc.table_name
             AND c.column_name = kcu.column_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema = 'public'
              AND ccu.table_name = 'users'
              AND ccu.column_name = 'id'
              AND c.is_nullable = 'YES'
            """
        )
    ).all()
    links: list[tuple[str, str]] = []
    for table_name, column_name in rows:
        if _IDENT.fullmatch(table_name) and _IDENT.fullmatch(column_name):
            links.append((table_name, column_name))
    return links


def purge_user_account(db: Session, actor: dict, user: User, request: Request | None = None) -> None:
    if str(user.id) == str(actor.get("id")):
        raise HTTPException(status_code=400, detail="Нельзя удалить свою учётку")
    if user.role == "admin":
        admin_count = db.scalar(select(func.count()).select_from(User).where(User.role == "admin"))
        if admin_count <= 1:
            raise HTTPException(status_code=400, detail="Нельзя удалить последнего администратора")
    login = user.login
    before = user_to_dict(user)
    avatar_name = user.avatar_path
    for statement in _ACCOUNT_ROWS:
        db.execute(text(statement), {"uid": user.id})
    for table_name, column_name in _nullable_user_links(db):
        db.execute(
            text(f'UPDATE "{table_name}" SET "{column_name}" = NULL WHERE "{column_name}" = :uid'),
            {"uid": user.id},
        )
    log_audit(
        db,
        request=request,
        actor=actor,
        action="user.deleted",
        entity_type="user",
        entity_id=login,
        before=before,
        after=None,
    )
    user_id = user.id
    db.expunge(user)
    db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": user_id})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Нельзя удалить: пользователь указан в документах. Отключите учётку, если нужно закрыть вход.",
        ) from None
    from backend.login_security import login_limiter

    login_limiter.clear_for_login(login)
    if avatar_name:
        from backend.config import get_settings

        path = get_settings().avatars_path / Path(avatar_name).name
        path.unlink(missing_ok=True)


@router.delete("/{user_id}/permanent")
def purge_user(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    purge_user_account(db, actor, user, request)
    return {"ok": True}
