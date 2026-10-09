from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

from fastapi import Request

from backend.config import get_settings


@dataclass
class _AttemptState:
    failures: deque[float] = field(default_factory=deque)
    locked_until: float = 0.0


class LoginRateLimiter:
    """In-memory limiter intended for the configured single-process deployment."""

    def __init__(self, max_attempts: int, window_seconds: int, lockout_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._states: dict[str, _AttemptState] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            state = self._states.get(key)
            if not state:
                return 0
            if state.locked_until > current:
                return max(1, int(state.locked_until - current + 0.999))
            self._prune(state, current)
            if not state.failures:
                self._states.pop(key, None)
            return 0

    def failure(self, key: str, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            state = self._states.setdefault(key, _AttemptState())
            self._prune(state, current)
            state.failures.append(current)
            if len(state.failures) >= self.max_attempts:
                state.locked_until = current + self.lockout_seconds
                state.failures.clear()
                return self.lockout_seconds
            return 0

    def success(self, key: str) -> None:
        with self._lock:
            self._states.pop(key, None)

    def clear_for_login(self, login: str, now: float | None = None) -> int:
        """Снять блокировки/счётчики для логина (любой IP). Возвращает число снятых ключей."""
        needle = (login or "").strip().lower()
        if not needle:
            return 0
        current = time.monotonic() if now is None else now
        removed = 0
        with self._lock:
            for key in list(self._states.keys()):
                if key == needle or key.endswith(f":{needle}"):
                    self._states.pop(key, None)
                    removed += 1
            # подчистить просроченные, если остались
            for key, state in list(self._states.items()):
                if state.locked_until <= current:
                    self._prune(state, current)
                    if not state.failures and state.locked_until <= current:
                        self._states.pop(key, None)
        return removed

    def clear_all(self) -> int:
        with self._lock:
            n = len(self._states)
            self._states.clear()
            return n

    def snapshot(self, now: float | None = None) -> list[dict]:
        """Активные блокировки и недавние неудачи (для админки)."""
        current = time.monotonic() if now is None else now
        out: list[dict] = []
        with self._lock:
            for key, state in self._states.items():
                self._prune(state, current)
                locked_for = max(0, int(state.locked_until - current + 0.999)) if state.locked_until > current else 0
                if locked_for or state.failures:
                    ip, _, login = key.partition(":")
                    out.append({
                        "key": key,
                        "ip": ip if login else "",
                        "login": login or key,
                        "failures": len(state.failures),
                        "locked_for_seconds": locked_for,
                    })
        out.sort(key=lambda x: (-x["locked_for_seconds"], x["login"]))
        return out

    def _prune(self, state: _AttemptState, now: float) -> None:
        cutoff = now - self.window_seconds
        while state.failures and state.failures[0] <= cutoff:
            state.failures.popleft()


def login_key(request: Request, login: str) -> str:
    return f"{client_ip(request)}:{login.strip().lower()}"


def client_ip(request: Request) -> str:
    """Prefer peer address; if request came from local reverse proxy, use X-Forwarded-For."""
    peer = request.client.host if request.client else "unknown"
    if peer not in {"127.0.0.1", "::1", "unknown"}:
        return peer
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or peer


_settings = get_settings()
login_limiter = LoginRateLimiter(
    _settings.wiretech_login_max_attempts,
    _settings.wiretech_login_window_seconds,
    _settings.wiretech_login_lockout_seconds,
)
