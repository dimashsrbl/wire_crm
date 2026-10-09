from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

import backend.health as health_module
from backend.config import ROOT_DIR, Settings
from backend.logging_config import RequestLoggingMiddleware


class _Connection:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, _statement):
        return 1


class _Engine:
    def connect(self):
        return _Connection()


def test_health_snapshot_checks_database_and_writable_dirs(tmp_path, monkeypatch) -> None:
    settings = SimpleNamespace(
        attachments_path=tmp_path / "attachments",
        avatars_path=tmp_path / "avatars",
        wiretech_scheduler_enabled=False,
        wiretech_app_version="9.9.9",
        scheduler_status_path=tmp_path / "scheduler.json",
    )
    monkeypatch.setattr(health_module, "get_settings", lambda: settings)
    monkeypatch.setattr(health_module, "engine", _Engine())

    payload, ready = health_module.health_snapshot(include_details=False)

    assert ready
    assert payload["version"] == "9.9.9"
    assert all(check["ok"] for check in payload["checks"].values())


def test_scheduler_heartbeat_creates_status_parent(tmp_path, monkeypatch) -> None:
    path = tmp_path / "nested" / "scheduler-status.json"
    monkeypatch.setattr(
        health_module,
        "get_settings",
        lambda: SimpleNamespace(scheduler_status_path=path, wiretech_scheduler_stale_minutes=30),
    )
    health_module.write_scheduler_status(
        "ok", job="sla", last_finished_at=datetime.now(timezone.utc).isoformat()
    )
    health_module.write_scheduler_status(
        "ok", job="planner_reminders", last_finished_at=datetime.now(timezone.utc).isoformat()
    )
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert '"sla"' in text
    assert '"planner_reminders"' in text
    status = health_module.read_scheduler_status()
    assert status["healthy"] is True


def test_request_logging_sets_request_id_and_structured_fields(caplog) -> None:
    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)

    @app.get("/probe")
    def probe(request: Request):
        request.state.user = {"login": "operator"}
        return {"ok": True}

    with caplog.at_level(logging.INFO, logger="wiretech.http"):
        response = TestClient(app).get("/probe", headers={"X-Request-ID": "test-123"})

    assert response.headers["x-request-id"] == "test-123"
    record = next(item for item in caplog.records if item.message == "request_finished")
    assert record.user == "operator"
    assert record.path == "/probe"
    assert record.status == 200
    assert record.duration_ms >= 0


def test_production_rejects_embedded_scheduler() -> None:
    with pytest.raises(ValidationError, match="EMBEDDED_SCHEDULER"):
        Settings(
            wiretech_environment="production",
            wiretech_auth_disabled=False,
            wiretech_db_bootstrap=False,
            wiretech_demo_seed_enabled=False,
            wiretech_embedded_scheduler_enabled=True,
            wiretech_cookie_secure=True,
            wiretech_password_salt="unique-password-salt",
            wiretech_integration_secret="unique-integration-secret",
        )


def test_windows_scripts_keep_passwords_out_of_arguments() -> None:
    setup = (ROOT_DIR / "scripts" / "setup_db.ps1").read_text(encoding="utf-8")
    backup = (ROOT_DIR / "scripts" / "backup.ps1").read_text(encoding="utf-8")
    restore = (ROOT_DIR / "scripts" / "restore.ps1").read_text(encoding="utf-8")

    assert "Read-Host" in setup and "-AsSecureString" in setup
    assert "Set-Content -Path $pgHba" not in setup
    assert "--no-password" in backup
    assert "--no-password" in restore
    assert "approvals.zip" in backup
    assert "ConfirmRestore" in restore
    assert "approvals.zip" in restore
