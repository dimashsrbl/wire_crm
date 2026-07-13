from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import backend.routers.planner as planner_router
from backend.db import get_db
from backend.services import planner_service as ps


def test_next_recurrence_due_modes() -> None:
    base = datetime(2026, 7, 13, 10, 0, tzinfo=timezone.utc)  # Monday
    daily = ps.next_recurrence_due(base, "daily")
    assert daily and daily > base
    weekday = ps.next_recurrence_due(base, "weekdays")
    assert weekday and weekday.weekday() < 5
    weekly = ps.next_recurrence_due(base, "weekly")
    assert weekly and (weekly - base).days == 7
    monthly = ps.next_recurrence_due(base, "monthly")
    assert monthly and monthly.month == 8


class FakeSession:
    def __init__(self):
        self.rows: dict = {}
        self.categories: dict = {}
        self.committed = False

    def get(self, model, obj_id):
        name = getattr(model, "__name__", str(model))
        if name.endswith("PersonalTaskCategory"):
            return self.categories.get(obj_id)
        return self.rows.get(obj_id)

    def scalar(self, _stmt):
        return None

    def scalars(self, _stmt):
        return SimpleNamespace(all=lambda: [], unique=lambda: SimpleNamespace(all=lambda: []))

    def add(self, row):
        if hasattr(row, "name"):
            self.categories[row.id] = row
        else:
            self.rows[row.id] = row

    def commit(self):
        self.committed = True

    def refresh(self, row):
        pass

    def delete(self, row):
        self.rows.pop(row.id, None)


def test_create_task_rejects_nested_subtask_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = uuid4()
    parent_id = uuid4()
    db = FakeSession()
    parent = SimpleNamespace(
        id=parent_id,
        user_id=user_id,
        parent_id=uuid4(),
        kind="task",
        category_id=None,
    )
    db.rows[parent_id] = parent
    monkeypatch.setattr(ps, "_get_owned_task", lambda _db, task_id, uid: parent if task_id == parent_id else (_ for _ in ()).throw(HTTPException(status_code=404)))
    with pytest.raises(HTTPException) as err:
        ps.create_task(db, user_id, {"title": "Sub", "kind": "task", "parent_id": parent_id})
    assert err.value.status_code == 400


def test_toggle_recurring_task_advances_due_date() -> None:
    user_id = uuid4()
    task_id = uuid4()
    due = datetime(2026, 7, 13, 12, 0, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=task_id,
        user_id=user_id,
        parent_id=None,
        category_id=None,
        kind="task",
        title="Repeat",
        content="",
        priority="normal",
        is_done=False,
        is_pinned=False,
        recurrence="daily",
        due_at=due,
        completed_at=None,
        reminder_at=None,
        reminder_sent_at=None,
        color="blue",
        sort_order=0,
        created_at=due,
        updated_at=None,
        category=None,
    )

    class DB:
        def get(self, _model, obj_id):
            return row if obj_id == task_id else None

        def scalars(self, _stmt):
            return SimpleNamespace(all=lambda: [])

        def commit(self):
            pass

        def refresh(self, _row):
            pass

    result = ps.toggle_task(DB(), user_id, task_id)
    assert result["is_done"] is False
    assert result["due_at"] is not None
    assert datetime.fromisoformat(result["due_at"]) > due


def test_planner_api_summary_and_categories(monkeypatch: pytest.MonkeyPatch) -> None:
    user_id = uuid4()
    monkeypatch.setattr(
        planner_router,
        "require_user",
        lambda _request: {"id": str(user_id)},
    )
    monkeypatch.setattr(planner_router.ps, "planner_summary", lambda _db, _uid: {"inbox": 2, "today": 1, "overdue": 0, "notes": 1, "done": 3})
    monkeypatch.setattr(planner_router.ps, "list_categories", lambda _db, _uid: [{"id": "c1", "name": "Работа", "color": "blue"}])
    monkeypatch.setattr(planner_router.ps, "create_category", lambda _db, _uid, **kwargs: {"id": "c2", **kwargs})

    app = FastAPI()
    app.include_router(planner_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    client = TestClient(app)

    assert client.get("/api/planner/summary").json()["inbox"] == 2
    assert client.get("/api/planner/categories").json()[0]["name"] == "Работа"
    response = client.post("/api/planner/categories", json={"name": "Дом", "color": "green"})
    assert response.status_code == 200


def test_planner_reminder_job_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend import planner_reminder_worker as worker

    user_id = uuid4()
    task_id = uuid4()
    row = SimpleNamespace(
        id=task_id,
        user_id=user_id,
        kind="task",
        title="Позвонить",
        content="",
        is_done=False,
        reminder_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        reminder_sent_at=None,
    )
    notifications: list[dict] = []

    class DB:
        def scalars(self, _stmt):
            return SimpleNamespace(all=lambda: [row] if row.reminder_sent_at is None else [])

        def commit(self):
            pass

    monkeypatch.setattr(worker, "notify", lambda _db, **kwargs: notifications.append(kwargs))
    sent = worker.process_planner_reminders(DB())
    assert sent == 1
    assert notifications[0]["ntype"] == "planner.reminder"
    row.reminder_sent_at = datetime.now(timezone.utc)
    assert worker.process_planner_reminders(DB()) == 0
