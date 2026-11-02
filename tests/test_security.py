from __future__ import annotations

import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

import backend.auth as auth_module
import backend.routers.profile as profile_router
import backend.routers.users as users_router
import backend.users as users_module
from backend.auth import AuthMiddleware
from backend.config import Settings
from backend.db import get_db
from backend.login_security import LoginRateLimiter
from backend.services import profile_service as profile_service_module
from backend.users import hash_password
from backend.schemas.api import LoginRequest, UserCreate, UserUpdate
from backend.users import PBKDF2_ITERATIONS, hash_password, verify_password


def test_argon2id_hashes_new_passwords() -> None:
    stored = hash_password("StrongPass123")
    assert stored.startswith("$argon2id$")
    assert verify_password("StrongPass123", stored)
    assert not verify_password("wrong-password", stored)


def test_legacy_pbkdf2_is_still_verified() -> None:
    settings = Settings()
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        b"LegacyPass123",
        settings.wiretech_password_salt.encode(),
        PBKDF2_ITERATIONS,
    )
    stored = f"pbkdf2_sha256${PBKDF2_ITERATIONS}${digest.hex()}"
    assert verify_password("LegacyPass123", stored)


def test_login_transparently_upgrades_legacy_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        b"LegacyPass123",
        settings.wiretech_password_salt.encode(),
        PBKDF2_ITERATIONS,
    )
    user = SimpleNamespace(password_hash=f"pbkdf2_sha256${PBKDF2_ITERATIONS}${digest.hex()}")

    class FakeSession:
        flushed = False

        def flush(self) -> None:
            self.flushed = True

    db = FakeSession()
    monkeypatch.setattr(users_module, "get_user_by_login", lambda _db, _login: user)
    assert users_module.authenticate(db, "legacy", "LegacyPass123") is user
    assert user.password_hash.startswith("$argon2id$")
    assert db.flushed


def test_login_and_new_password_validation() -> None:
    assert LoginRequest(login="  ADMIN ", password="old").login == "admin"
    with pytest.raises(ValidationError):
        LoginRequest(login=" ", password="old")
    with pytest.raises(ValidationError):
        UserCreate(login="user", password="onlyletters")


def test_production_rejects_auth_disabled() -> None:
    with pytest.raises(ValidationError, match="AUTH_DISABLED"):
        Settings(
            wiretech_environment="production",
            wiretech_auth_disabled=True,
            wiretech_db_bootstrap=False,
            wiretech_demo_seed_enabled=False,
            wiretech_cookie_secure=True,
            wiretech_password_salt="a-unique-legacy-salt",
            wiretech_integration_secret="a-unique-integration-secret",
        )


def test_login_rate_limiter_locks_and_resets() -> None:
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=10, lockout_seconds=30)
    assert limiter.failure("client", now=1) == 0
    assert limiter.failure("client", now=2) == 30
    assert limiter.retry_after("client", now=3) == 29
    limiter.success("client")
    assert limiter.retry_after("client", now=3) == 0


def test_login_rate_limiter_clear_for_login() -> None:
    limiter = LoginRateLimiter(max_attempts=2, window_seconds=10, lockout_seconds=30)
    limiter.failure("10.0.0.1:user.a", now=1)
    limiter.failure("10.0.0.1:user.a", now=2)
    assert limiter.retry_after("10.0.0.1:user.a", now=3) > 0
    assert limiter.clear_for_login("user.a") == 1
    assert limiter.retry_after("10.0.0.1:user.a", now=3) == 0
    limiter.failure("1.1.1.1:other", now=4)
    limiter.failure("1.1.1.1:other", now=5)
    assert limiter.clear_all() == 1


def test_cookie_auth_requires_csrf_and_adds_security_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_module, "is_auth_disabled", lambda: False)
    monkeypatch.setattr(
        auth_module,
        "resolve_user",
        lambda request: {"id": "00000000-0000-0000-0000-000000000001", "role": "admin"},
    )
    app = FastAPI()
    app.add_middleware(AuthMiddleware)

    @app.post("/api/change")
    def change():
        return {"ok": True}

    client = TestClient(app)
    client.cookies.set("wiretech_session", "session")
    blocked = client.post("/api/change")
    assert blocked.status_code == 403
    assert blocked.headers["x-frame-options"] == "DENY"

    client.cookies.set("wiretech_csrf", "csrf")
    allowed = client.post("/api/change", headers={"X-CSRF-Token": "csrf"})
    assert allowed.status_code == 200


def test_delete_user_soft_deactivates_and_revokes_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    actor_id = uuid4()
    user = SimpleNamespace(
        id=uuid4(),
        login="employee",
        password_hash="unused",
        display_name="Employee",
        role="employee",
        department_id=None,
        department=None,
        is_active=True,
        job_title=None,
        bio=None,
        avatar_path=None,
        created_at=None,
    )

    class FakeSession:
        committed = False

        def get(self, _model, _user_id):
            return user

        def scalar(self, _statement):
            return 2

        def commit(self):
            self.committed = True

    db = FakeSession()
    revoked: list[object] = []
    monkeypatch.setattr(
        users_router,
        "require_admin",
        lambda _request: {"id": str(actor_id), "login": "admin", "role": "admin"},
    )
    monkeypatch.setattr(users_router, "revoke_user_sessions", lambda _db, user_id: revoked.append(user_id) or 1)
    monkeypatch.setattr(users_router, "log_audit", lambda *_args, **_kwargs: None)
    request = Request({"type": "http", "method": "DELETE", "path": "/", "headers": []})

    assert users_router.delete_user(user.id, request, db) == {"ok": True}
    assert user.is_active is False
    assert revoked == [user.id]
    assert db.committed


def test_user_update_login_is_normalized_and_validated() -> None:
    assert UserUpdate(login="  Taubatyrova.B ").login == "taubatyrova.b"
    assert UserUpdate().login is None
    for bad in ("", "иванов.и", "a b", ".lead", "x" * 65):
        with pytest.raises(ValidationError):
            UserUpdate(login=bad)


def test_purge_user_rejects_self_and_last_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    actor_id = uuid4()
    user = SimpleNamespace(id=actor_id, role="admin", login="admin")

    class FakeSession:
        def get(self, _model, _user_id):
            return user

        def scalar(self, _statement):
            return 1

    monkeypatch.setattr(
        users_router,
        "require_admin",
        lambda _request: {"id": str(actor_id), "login": "admin", "role": "admin"},
    )
    request = Request({"type": "http", "method": "DELETE", "path": "/", "headers": []})
    with pytest.raises(HTTPException) as own:
        users_router.purge_user(actor_id, request, FakeSession())
    assert own.value.status_code == 400

    other = SimpleNamespace(id=uuid4(), role="admin", login="other")

    class OtherSession(FakeSession):
        def get(self, _model, _user_id):
            return other

    with pytest.raises(HTTPException) as last:
        users_router.purge_user(other.id, request, OtherSession())
    assert last.value.status_code == 400


def test_change_own_password_validates_current_and_new() -> None:
    user = SimpleNamespace(password_hash=hash_password("OldPass123"))
    db = SimpleNamespace(commit=lambda: None, refresh=lambda _user: None)

    with pytest.raises(HTTPException) as wrong_current:
        profile_service_module.change_own_password(
            db, user, current_password="WrongPass1", new_password="NewPass123"
        )
    assert wrong_current.value.status_code == 400

    with pytest.raises(HTTPException) as same_password:
        profile_service_module.change_own_password(
            db, user, current_password="OldPass123", new_password="OldPass123"
        )
    assert same_password.value.status_code == 400

    profile_service_module.change_own_password(
        db, user, current_password="OldPass123", new_password="NewPass123"
    )
    assert users_module.verify_password("NewPass123", user.password_hash)


def test_profile_change_password_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = uuid4()
    user = SimpleNamespace(id=user_id, login="employee")
    revoked: list[tuple[object, str]] = []
    audited: list[str] = []

    class FakeSession:
        committed = False

        def commit(self) -> None:
            self.committed = True

    db = FakeSession()
    monkeypatch.setattr(
        profile_router,
        "require_user",
        lambda _request: {"id": str(user_id), "login": "employee", "role": "employee"},
    )
    monkeypatch.setattr(profile_router, "get_user_by_id", lambda _db, _user_id: user)
    monkeypatch.setattr(
        profile_router.ps,
        "change_own_password",
        lambda _db, _user, *, current_password, new_password: user,
    )
    monkeypatch.setattr(
        profile_router,
        "revoke_user_sessions_except",
        lambda _db, uid, keep_token="": revoked.append((uid, keep_token)) or 1,
    )
    monkeypatch.setattr(
        profile_router,
        "log_audit",
        lambda _db, *, request, actor, action, entity_type, entity_id: audited.append(action),
    )

    app = FastAPI()
    app.include_router(profile_router.router)
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.cookies.set("wiretech_session", "session-token")
    client.cookies.set("wiretech_csrf", "csrf")

    response = client.post(
        "/api/profile/change-password",
        headers={"X-CSRF-Token": "csrf"},
        json={"current_password": "OldPass123", "new_password": "NewPass123"},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert revoked == [(user_id, "")]
    assert audited == ["user.password_changed"]
    assert db.committed
