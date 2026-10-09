"""Раздел «Все пользователи»: список сотрудников и переход в личный чат."""

from __future__ import annotations

import inspect
from pathlib import Path

from backend.routers import users as users_router

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
CSS = (ROOT / "frontend" / "static" / "styles.css").read_text(encoding="utf-8")


def test_nav_and_route_are_wired() -> None:
    assert '{ hash: "#people", label: "Все пользователи" }' in APP
    assert 'case "#people": return renderPeople();' in APP
    assert "async function renderPeople()" in APP


def test_page_shows_avatar_name_department_and_position() -> None:
    card = APP.split("function peopleCardHtml(u) {", 1)[1].split("\n}", 1)[0]
    assert 'userAvatarHtml(u, "xl", true, u.id)' in card  # аватарка + клик на карточку профиля
    assert "people-card-name" in card
    assert "people-card-title" in card and "u.job_title" in card
    assert "people-card-dept" in card and "u.department_name" in card


def test_message_button_opens_dm_channel() -> None:
    assert 'onclick="openDmChannel(' in APP
    assert "async function openDmChannel(user_id){" in APP
    dm = APP.split("async function openDmChannel(user_id){", 1)[1].split("\nfunction setChatStatus", 1)[0]
    assert '"/api/chats/channels/dm"' in dm
    assert 'sessionStorage.setItem("pendingChatChannel", ch.id)' in dm
    assert 'navigate("#chat")' in dm
    # старый модальный выбор сотрудника продолжает работать через ту же функцию
    assert "await openDmChannel(user_id);" in APP


def test_directory_endpoint_is_open_to_any_authorized_user() -> None:
    src = inspect.getsource(users_router.list_directory)
    assert "require_user(request)" in src
    assert "require_admin" not in src
    for field in ("display_name", "job_title", "department_name", "avatar_url"):
        assert field in src


def test_grid_styles_exist() -> None:
    assert ".people-grid {" in CSS
    assert ".people-card {" in CSS
