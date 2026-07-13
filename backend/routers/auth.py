from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import CSRF_COOKIE, SESSION_COOKIE, require_user
from backend.config import get_settings
from backend.db import get_db
from backend.login_security import login_key, login_limiter
from backend.schemas.api import LoginRequest
from backend.users import authenticate, create_session, delete_session, user_to_dict

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_auth_cookies(response: Response, token: str, csrf_token: str) -> None:
    settings = get_settings()
    max_age = settings.wiretech_session_hours * 3600
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.wiretech_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.wiretech_cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    key = login_key(request, body.login)
    retry_after = login_limiter.retry_after(key)
    if retry_after:
        log_audit(
            db,
            request=request,
            actor=None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=body.login,
            meta={"reason": "locked", "retry_after": retry_after},
        )
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Слишком много попыток входа. Повторите позже",
            headers={"Retry-After": str(retry_after)},
        )

    user = authenticate(db, body.login, body.password)
    if not user:
        locked_for = login_limiter.failure(key)
        log_audit(
            db,
            request=request,
            actor=None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=body.login,
            meta={"reason": "invalid_credentials", "locked_for": locked_for or None},
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    login_limiter.success(key)
    token = create_session(db, user.id)
    csrf_token = secrets.token_urlsafe(32)
    _set_auth_cookies(response, token, csrf_token)
    return {
        "token": token,  # Compatibility for temporary Bearer API clients.
        "csrf_token": csrf_token,
        "user": user_to_dict(user),
    }


@router.get("/me")
def me(request: Request, response: Response, db: Session = Depends(get_db)):
    user_dict = require_user(request)
    from backend.users import get_user_by_id

    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=401, detail="Пользователь не найден")
    if getattr(request.state, "auth_source", None) == "bearer":
        csrf_token = secrets.token_urlsafe(32)
        _set_auth_cookies(response, request.state.auth_token, csrf_token)
        response.headers["X-CSRF-Token"] = csrf_token
    return user_to_dict(user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = getattr(request.state, "auth_token", "")
    if token:
        delete_session(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}
