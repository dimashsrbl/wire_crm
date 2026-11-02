from __future__ import annotations

import hmac
from typing import Any

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from backend.config import get_settings
from backend.db import SessionLocal
from backend.users import get_user_by_token, user_to_dict

PUBLIC_PATHS = {
    "/",
    "/tg",
    "/api/health/live",
    "/api/health/ready",
    "/api/auth/login",
    "/static",
    "/favicon.ico",
}
SESSION_COOKIE = "wiretech_session"
CSRF_COOKIE = "wiretech_csrf"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def is_auth_disabled() -> bool:
    return get_settings().wiretech_auth_disabled


def _is_public(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return True
    return path.startswith("/static/")


def access_token(request: Request) -> tuple[str, str | None]:
    cookie_token = request.cookies.get(SESSION_COOKIE, "").strip()
    if cookie_token:
        return cookie_token, "cookie"
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip(), "bearer"
    return "", None


def resolve_user(request: Request) -> dict[str, Any] | None:
    if is_auth_disabled():
        return {"id": "local", "login": "local", "display_name": "Локальный", "role": "admin"}

    token, _ = access_token(request)
    if not token:
        return None

    db = SessionLocal()
    try:
        user = get_user_by_token(db, token)
        if user:
            return user_to_dict(user)
    finally:
        db.close()
    return None


def require_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None) or resolve_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Требуется вход в систему")
    return user


def require_admin(request: Request) -> dict[str, Any]:
    user = require_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    return user


def require_roles(request: Request, *roles: str) -> dict[str, Any]:
    user = require_user(request)
    if user.get("role") not in roles and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    return user


def is_admin(user: dict[str, Any]) -> bool:
    return user.get("role") == "admin"


def is_management(user: dict[str, Any]) -> bool:
    return user.get("role") in {"management", "admin"}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if is_auth_disabled():
            request.state.user = {
                "id": "local",
                "login": "local",
                "display_name": "Локальный",
                "role": "admin",
            }
            return self._secure(await call_next(request), request.url.path)

        if _is_public(request.url.path):
            request.state.user = resolve_user(request)
            return self._secure(await call_next(request), request.url.path)

        token, source = access_token(request)
        user = resolve_user(request)
        if user is None and request.url.path.startswith("/api/"):
            return self._secure(Response(
                content='{"detail":"Unauthorized"}',
                status_code=401,
                media_type="application/json",
            ), request.url.path)
        request.state.user = user
        request.state.auth_token = token
        request.state.auth_source = source

        if (
            source == "cookie"
            and request.method.upper() in UNSAFE_METHODS
            and request.url.path.startswith("/api/")
        ):
            cookie_csrf = request.cookies.get(CSRF_COOKIE, "")
            header_csrf = request.headers.get("X-CSRF-Token", "")
            if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
                return self._secure(Response(
                    content='{"detail":"CSRF token missing or invalid"}',
                    status_code=403,
                    media_type="application/json",
                ), request.url.path)
        return self._secure(await call_next(request), request.url.path)

    @staticmethod
    def _secure(response: Response, path: str = "") -> Response:
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
        if path == "/tg":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; base-uri 'self'; "
                "frame-ancestors https://web.telegram.org https://*.telegram.org; "
                "object-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self' https://telegram.org; connect-src 'self'"
            )
        else:
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; base-uri 'self'; frame-ancestors 'none'; "
                "object-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; "
                "style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:"
            )
        if get_settings().is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response
