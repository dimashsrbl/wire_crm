from __future__ import annotations

from typing import Any


def compose_display_name(
    first_name: str | None,
    last_name: str | None,
    *,
    fallback: str = "",
) -> str:
    first = (first_name or "").strip()
    last = (last_name or "").strip()
    if last and first:
        return f"{last} {first}"
    if last:
        return last
    if first:
        return first
    return (fallback or "").strip()


def format_short_name(
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    display_name: str | None = None,
) -> str:
    last = (last_name or "").strip()
    first = (first_name or "").strip()
    if last and first:
        return f"{last} {first[0]}."
    if last:
        return last
    parts = (display_name or "").strip().split()
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1][0]}."
    if parts:
        return parts[0]
    return ""


def user_name_fields(user: Any) -> dict[str, str | None]:
    first = getattr(user, "first_name", None) or (user.get("first_name") if isinstance(user, dict) else None)
    last = getattr(user, "last_name", None) or (user.get("last_name") if isinstance(user, dict) else None)
    display = getattr(user, "display_name", None) or (user.get("display_name") if isinstance(user, dict) else None)
    return {
        "first_name": (first or "").strip() or None,
        "last_name": (last or "").strip() or None,
        "display_name": (display or "").strip() or None,
        "short_name": format_short_name(first_name=first, last_name=last, display_name=display),
    }


def apply_user_names(
    user: Any,
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    display_name: str | None = None,
) -> None:
    if first_name is not None:
        first = first_name.strip()
        if not first:
            raise ValueError("Укажите имя")
        user.first_name = first[:64]
    if last_name is not None:
        last = last_name.strip()
        if not last:
            raise ValueError("Укажите фамилию")
        user.last_name = last[:64]
    if display_name is not None and first_name is None and last_name is None:
        name = display_name.strip()
        if not name:
            raise ValueError("Укажите ФИО")
        user.display_name = name[:128]
        return
    if first_name is not None or last_name is not None:
        user.display_name = compose_display_name(user.first_name, user.last_name, fallback=user.display_name)[:128]
        if not user.display_name:
            raise ValueError("Укажите имя и фамилию")
