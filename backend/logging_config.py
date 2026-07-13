from __future__ import annotations

import json
import logging
import logging.handlers
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Request

from backend.config import get_settings

request_id_context: ContextVar[str] = ContextVar("request_id", default="-")
_configured_files: set[Path] = set()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", request_id_context.get()),
        }
        for key in ("event", "duration_ms", "user", "method", "path", "status", "error"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(component: str) -> logging.Logger:
    settings = get_settings()
    log_file = (settings.log_path / f"{component}.jsonl").resolve()
    root = logging.getLogger()
    root.setLevel(settings.wiretech_log_level)

    if log_file not in _configured_files:
        handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=settings.wiretech_log_max_bytes,
            backupCount=settings.wiretech_log_backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
        _configured_files.add(log_file)

    if not any(isinstance(handler, logging.StreamHandler) and not isinstance(
        handler, logging.handlers.RotatingFileHandler
    ) for handler in root.handlers):
        console = logging.StreamHandler()
        console.setFormatter(JsonFormatter())
        root.addHandler(console)
    return logging.getLogger(component)


def _safe_request_id(value: str | None) -> str:
    if value and 1 <= len(value) <= 128 and all(ch.isalnum() or ch in "-_." for ch in value):
        return value
    return str(uuid.uuid4())


class RequestLoggingMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.logger = logging.getLogger("wiretech.http")

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        request_id = _safe_request_id(request.headers.get("X-Request-ID"))
        token = request_id_context.set(request_id)
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status = 500

        async def send_with_headers(message: dict[str, Any]) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            self.logger.exception(
                "request_error",
                extra=self._extra(scope, request, request_id, status, started, "request.error"),
            )
            raise
        else:
            self.logger.info(
                "request_finished",
                extra=self._extra(scope, request, request_id, status, started, "request.finish"),
            )
        finally:
            request_id_context.reset(token)

    @staticmethod
    def _extra(
        scope: dict[str, Any],
        request: Request,
        request_id: str,
        status: int,
        started: float,
        event: str,
    ) -> dict[str, Any]:
        user = scope.get("state", {}).get("user")
        user_name = user.get("login") or user.get("id") if isinstance(user, dict) else None
        return {
            "request_id": request_id,
            "event": event,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "user": user_name or "anonymous",
            "method": request.method,
            "path": request.url.path,
            "status": status,
        }
