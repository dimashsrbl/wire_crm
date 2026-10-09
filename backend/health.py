from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.auth import require_user
from backend.config import ROOT_DIR, get_settings
from backend.db import engine

router = APIRouter(prefix="/api/health", tags=["health"])
_scheduler_status_lock = threading.Lock()
REQUIRED_SCHEDULER_JOBS = ("sla", "planner_reminders")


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


def _parse_finished(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        finished = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    return finished


def _job_healthy(job: dict[str, Any], *, stale_minutes: int) -> bool:
    finished = _parse_finished(job.get("last_finished_at"))
    if finished is None:
        return False
    stale = _utc_now() - finished > timedelta(minutes=stale_minutes)
    return job.get("state") == "ok" and not stale


def read_scheduler_status() -> dict[str, Any]:
    settings = get_settings()
    path = settings.scheduler_status_path
    if not path.exists():
        return {"state": "unknown", "healthy": not settings.wiretech_scheduler_enabled}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        jobs = data.get("jobs")
        stale_minutes = settings.wiretech_scheduler_stale_minutes
        if isinstance(jobs, dict) and jobs:
            job_health = {
                name: _job_healthy(payload if isinstance(payload, dict) else {}, stale_minutes=stale_minutes)
                for name, payload in jobs.items()
            }
            required = [name for name in REQUIRED_SCHEDULER_JOBS if name in jobs] or list(jobs)
            healthy = all(job_health.get(name, False) for name in required)
            data["job_health"] = job_health
            data["healthy"] = healthy
            data["stale"] = not healthy
            return data

        finished = _parse_finished(data.get("last_finished_at"))
        if finished is None:
            return {"state": "invalid", "healthy": False}
        stale = _utc_now() - finished > timedelta(minutes=stale_minutes)
        data["healthy"] = data.get("state") == "ok" and not stale
        data["stale"] = stale
        return data
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return {"state": "invalid", "healthy": False}


def write_scheduler_status(state: str, **values: Any) -> None:
    """Атомарная запись статуса. Безопасно при параллельных job'ах (SLA + planner)."""
    settings = get_settings()
    path = settings.scheduler_status_path
    path.parent.mkdir(parents=True, exist_ok=True)
    payload_extras = dict(values)
    job_name = payload_extras.pop("job", None)
    if "last_finished_at" not in payload_extras and state in {"ok", "error"}:
        payload_extras["last_finished_at"] = _utc_now().isoformat()

    with _scheduler_status_lock:
        current: dict[str, Any] = {}
        if path.exists():
            try:
                current = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass

        if job_name:
            jobs = current.setdefault("jobs", {})
            if not isinstance(jobs, dict):
                jobs = {}
                current["jobs"] = jobs
            job_payload = dict(jobs.get(job_name) or {})
            job_payload.update(payload_extras, state=state, pid=os.getpid())
            jobs[job_name] = job_payload
            current["mode"] = payload_extras.get("mode") or current.get("mode") or "scheduler"
            current["pid"] = os.getpid()
            # Aggregate for older consumers still reading top-level state.
            job_states = [str(item.get("state") or "") for item in jobs.values() if isinstance(item, dict)]
            if any(item == "error" for item in job_states):
                current["state"] = "error"
            elif any(item == "running" for item in job_states):
                current["state"] = "running"
            elif job_states and all(item == "ok" for item in job_states):
                current["state"] = "ok"
            else:
                current["state"] = state
            finished_times = [
                _parse_finished(item.get("last_finished_at"))
                for item in jobs.values()
                if isinstance(item, dict)
            ]
            finished_times = [item for item in finished_times if item is not None]
            if finished_times:
                current["last_finished_at"] = max(finished_times).isoformat()
        else:
            current.update(payload_extras, state=state, pid=os.getpid())

        body = json.dumps(current, ensure_ascii=False, indent=2)
        last_error: OSError | None = None
        for attempt in range(5):
            temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_text(body, encoding="utf-8")
                os.replace(temporary, path)
                return
            except OSError as exc:
                last_error = exc
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(0.02 * (attempt + 1))
        if last_error:
            raise last_error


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
    checks["approvals"] = {"ok": _writable(ROOT_DIR / "data" / "approvals")}
    scheduler = read_scheduler_status()
    checks["scheduler"] = {"ok": scheduler["healthy"] if settings.wiretech_scheduler_enabled else True}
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
