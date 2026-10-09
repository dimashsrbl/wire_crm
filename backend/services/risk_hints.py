"""Risk hints for kanban cards (rules-based, no LLM)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


_LEVEL_RANK = {"critical": 3, "high": 2, "warn": 1}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _age_days(dt: datetime | None, now: datetime | None = None) -> float | None:
    dt = _as_utc(dt)
    if not dt:
        return None
    now = now or _now()
    return max(0.0, (now - dt).total_seconds() / 86400.0)


def _pick(candidates: list[tuple[str, str, str]]) -> dict[str, str] | None:
    if not candidates:
        return None
    level, label, reason = max(candidates, key=lambda c: _LEVEL_RANK.get(c[0], 0))
    return {"level": level, "label": label, "reason": reason}


def _parse_iso(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return _as_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def pr_risk_hint(
    *,
    status: str | None,
    phase: str | None,
    due_date: datetime | str | None = None,
    priority: int | None = None,
    urgency_days: int | None = None,
    current_stage: str | None = None,
    updated_at: datetime | str | None = None,
    approval_instance: Any | None = None,
) -> dict[str, str] | None:
    """Бейдж риска для PR: просрочка / горит срок / застрял на шаге."""
    if status in {"closed", "rejected"} or phase in {"closed", "rejected"}:
        return None

    now = _now()
    candidates: list[tuple[str, str, str]] = []
    due = _parse_iso(due_date) if not isinstance(due_date, datetime) else _as_utc(due_date)

    if due and phase in {"approval", "payment", "logistics", None} and status not in {"draft"}:
        left = (due - now).total_seconds() / 86400.0
        if left < 0:
            days = max(1, int(abs(left)))
            candidates.append(("critical", "Просрочен", f"срок прошёл {days} дн."))
        elif left <= 2:
            days = max(1, int(left) + (0 if left == int(left) else 1))
            candidates.append(("high", "Срок горит", f"осталось ≤{days} дн."))

    if status == "revision":
        candidates.append(("warn", "Доработка", "вернули инициатору"))

    if phase == "approval" and approval_instance is not None:
        pending = [
            t
            for t in (getattr(approval_instance, "tasks", None) or [])
            if getattr(t, "status", None) in {"pending", "needs_assignee"}
        ]
        for task in pending:
            age = _age_days(getattr(task, "started_at", None) or getattr(task, "created_at", None), now)
            if age is None or age < 2:
                continue
            title = (getattr(task, "title", None) or current_stage or "шаг").strip()
            days = int(age)
            level = "critical" if age >= 5 else "high"
            candidates.append((level, "Застрял", f"{title} · {days} дн."))

    if phase in {"payment", "logistics"}:
        age = _age_days(_parse_iso(updated_at), now)
        if age is not None and age >= 5:
            label = "Оплата стоит" if phase == "payment" else "Логистика стоит"
            candidates.append(("high" if age >= 8 else "warn", label, f"без движения {int(age)} дн."))

    if urgency_days == 3 and due and status == "in_approval":
        left = (due - now).total_seconds() / 86400.0
        if 0 <= left <= 3:
            candidates.append(("high", "Срочный PR", "срочность 3 дня"))

    picked = _pick(candidates)
    if picked and int(priority or 0) == 1 and picked["level"] != "critical":
        # Высший приоритет бланка — поднимаем заметность.
        if picked["level"] == "warn":
            picked["level"] = "high"
        picked["reason"] = f"приоритет 1 · {picked['reason']}"
    return picked


def ncr_risk_hint(
    *,
    status: str | None,
    created_at: datetime | str | None = None,
    tech_assigned_at: datetime | str | None = None,
    tech_submitted_at: datetime | str | None = None,
    updated_at: datetime | str | None = None,
    current_stage: str | None = None,
) -> dict[str, str] | None:
    """Бейдж риска для NCR: долгое назначение / работа / закрытие."""
    if status in {"closed"}:
        return None

    now = _now()
    candidates: list[tuple[str, str, str]] = []
    created = _parse_iso(created_at)
    assigned = _parse_iso(tech_assigned_at)
    submitted = _parse_iso(tech_submitted_at)
    updated = _parse_iso(updated_at)

    if status == "tech_assign":
        age = _age_days(created, now)
        if age is not None and age >= 1:
            level = "critical" if age >= 3 else "high" if age >= 2 else "warn"
            candidates.append((level, "Ждёт назначения", f"{int(age)} дн. без технолога"))

    if status == "tech_work":
        age = _age_days(assigned or updated or created, now)
        if age is not None and age >= 3:
            level = "critical" if age >= 7 else "high"
            candidates.append((level, "У технолога", f"в работе {int(age)} дн."))

    if status == "otk_close":
        age = _age_days(submitted or updated or created, now)
        if age is not None and age >= 2:
            level = "critical" if age >= 5 else "high"
            stage = current_stage or "закрытие ОТК"
            candidates.append((level, "Ждёт закрытия", f"{stage} · {int(age)} дн."))

    open_age = _age_days(created, now)
    if open_age is not None and open_age >= 10 and status not in {"closed"}:
        candidates.append(("warn", "Долгий NCR", f"открыт {int(open_age)} дн."))

    return _pick(candidates)
