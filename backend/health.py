from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.auth import require_user
from backend.config import get_settings
from backend.db import engine

router = APIRouter(prefix="/api/health", tags=["health"])


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix=".health-", dir=path)
        os.close(fd)
        Path(probe).unlink()
        return True
    except OSError:
        return False


def read_scheduler_status() -> dict[str, Any]:
    settings = get_settings()
    path = settings.scheduler_status_path
    if not path.exists():
        return {"state": "unknown", "healthy": not settings.wiretech_scheduler_enabled}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        finished = datetime.fromisoformat(data["last_finished_at"])
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=timezone.utc)
        stale = _utc_now() - finished > timedelta(minutes=settings.wiretech_scheduler_stale_minutes)
        data["healthy"] = data.get("state") == "ok" and not stale
        data["stale"] = stale
        return data
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return {"state": "invalid", "healthy": False}


def write_scheduler_status(state: str, **values: Any) -> None:
    settings = get_settings()
    path = settings.scheduler_status_path
    path.parent.mkdir(parents=True, exist_ok=True)
    current: dict[str, Any] = {}
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    current.update(values, state=state, pid=os.getpid())
    temporary = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def health_snapshot(*, include_details: bool) -> tuple[dict[str, Any], bool]:
    settings = get_settings()
    checks: dict[str, Any] = {}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = {"ok": True}
    except Exception:
        checks["database"] = {"ok": False}

    checks["attachments"] = {"ok": _writable(settings.attachments_path)}
    checks["avatars"] = {"ok": _writable(settings.avatars_path)}
    scheduler = read_scheduler_status()
    checks["scheduler"] = {"ok": scheduler["healthy"]}
    if include_details:
        checks["scheduler"]["status"] = scheduler

    ready = all(check["ok"] for check in checks.values())
    return {
        "ok": ready,
        "service": "wiretech-crm",
        "version": settings.wiretech_app_version,
        "checks": checks,
    }, ready


@router.get("/live")
def live() -> dict[str, Any]:
    settings = get_settings()
    return {"ok": True, "service": "wiretech-crm", "version": settings.wiretech_app_version}


@router.get("/ready")
def ready() -> JSONResponse:
    payload, healthy = health_snapshot(include_details=False)
    return JSONResponse(payload, status_code=200 if healthy else 503)


@router.get("")
def general(request: Request) -> JSONResponse:
    require_user(request)
    payload, healthy = health_snapshot(include_details=True)
    return JSONResponse(payload, status_code=200 if healthy else 503)
