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

    def _prune(self, state: _AttemptState, now: float) -> None:
        cutoff = now - self.window_seconds
        while state.failures and state.failures[0] <= cutoff:
            state.failures.popleft()


def login_key(request: Request, login: str) -> str:
    client_ip = request.client.host if request.client else "unknown"
    return f"{client_ip}:{login.strip().lower()}"


_settings = get_settings()
login_limiter = LoginRateLimiter(
    _settings.wiretech_login_max_attempts,
    _settings.wiretech_login_window_seconds,
    _settings.wiretech_login_lockout_seconds,
)
