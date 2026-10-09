from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import backend.routers.chat as chat_router
import backend.routers.audit as audit_router
import backend.routers.requests as requests_router
import backend.sla_worker as sla_worker
from backend.access import can_view_request
from backend.db import get_db
from backend.services.report_service import report_csv, require_report_access


ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")


def _request_stub():
    user_id = uuid4()
    return SimpleNamespace(
        id=uuid4(),
        number="REQ-2026-0001",
        title="Проверка",
        status="assigned",
        initiator_id=user_id,
        assignee_id=user_id,
        head_id=None,
        target_department_id=uuid4(),
        assignment_scope="person",
    )


def test_request_lifecycle_and_checklist_http_contracts(monkeypatch) -> None:
    req = _request_stub()
    actor = {"id": str(req.assignee_id), "role": "employee"}
    transitions: list[str] = []
    checklist_payloads: list[str] = []
    watcher_payloads: list[object] = []
    monkeypatch.setattr(requests_router, "require_user", lambda _request: actor)
    monkeypatch.setattr(requests_router, "_get_request", lambda _db, _ref: req)
    monkeypatch.setattr(
        requests_router.rs,
        "_transition",
        lambda _db, _user, item, status, _request, **_kwargs: transitions.append(status) or item,
    )
    monkeypatch.setattr(
        requests_router.rs,
        "request_to_dict",
        lambda _db, item, **_kwargs: {"number": item.number, "status": transitions[-1]},
    )
    monkeypatch.setattr(
        requests_router.rs,
        "create_checklist_item",
        lambda _db, _user, _req, data, _request: checklist_payloads.append(data["title"])
        or SimpleNamespace(id=uuid4(), title=data["title"], is_done=False, sort_order=0),
    )
    monkeypatch.setattr(
        requests_router.rs,
        "add_watcher",
        lambda _db, _user, _req, user_id, _request: watcher_payloads.append(user_id)
        or SimpleNamespace(id=uuid4(), user_id=user_id),
    )
    app = FastAPI()
    app.include_router(requests_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    client = TestClient(app)

    assert client.post(f"/api/requests/{req.number}/start").status_code == 200
    assert transitions == ["in_progress"]
    response = client.post(
        f"/api/requests/{req.number}/checklist", json={"title": "Проверить результат"}
    )
    assert response.status_code == 200
    assert checklist_payloads == ["Проверить результат"]
    assert client.post(f"/api/requests/{req.number}/checklist", json={"title": ""}).status_code == 422
    watcher_id = uuid4()
    response = client.post(
        f"/api/requests/{req.number}/watchers", json={"user_id": str(watcher_id)}
    )
    assert response.status_code == 200
    assert watcher_payloads == [watcher_id]


def test_admin_can_delete_request_http_contract(monkeypatch) -> None:
    req = _request_stub()
    deleted: list[str] = []
    monkeypatch.setattr(requests_router, "require_admin", lambda _request: {"id": str(uuid4()), "role": "admin"})
    monkeypatch.setattr(requests_router, "_get_request", lambda _db, _ref: req)
    monkeypatch.setattr(
        requests_router.rs,
        "delete_request",
        lambda _db, _user, item, _request: deleted.append(item.number),
    )
    app = FastAPI()
    app.include_router(requests_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    client = TestClient(app)

    assert client.delete(f"/api/requests/{req.number}").status_code == 200
    assert deleted == [req.number]


def test_attachment_acl_covers_participants_watcher_and_outsider() -> None:
    initiator, assignee, watcher, outsider = uuid4(), uuid4(), uuid4(), uuid4()
    department = uuid4()
    req = SimpleNamespace(
        id=uuid4(),
        initiator_id=initiator,
        assignee_id=assignee,
        head_id=None,
        target_department_id=department,
        assignment_scope="person",
    )

    class Db:
        def scalar(self, _query):
            return SimpleNamespace(user_id=watcher) if self.current == watcher else None

    db = Db()
    for user_id in (initiator, assignee, watcher):
        db.current = user_id
        assert can_view_request(db, {"id": str(user_id), "role": "employee"}, req)
    # Сотрудник целевого отдела видит заявку даже при assignment_scope=person
    db.current = outsider
    assert can_view_request(
        db,
        {"id": str(outsider), "role": "employee", "department_id": str(department)},
        req,
    )
    # Чужой отдел — нет доступа
    assert not can_view_request(
        db,
        {"id": str(outsider), "role": "employee", "department_id": str(uuid4())},
        req,
    )
    assert not can_view_request(db, {"id": str(outsider), "role": "employee"}, req)


def test_chat_http_pagination_and_acl(monkeypatch) -> None:
    user_id, channel_id = uuid4(), uuid4()
    captured = {}
    monkeypatch.setattr(
        chat_router, "require_user", lambda _request: {"id": str(user_id), "role": "employee"}
    )
    monkeypatch.setattr(chat_router.cs, "user_can_access_channel", lambda *_args: True)

    def fake_messages(_db, _channel_id, **kwargs):
        captured.update(kwargs)
        return [{"id": "message"}]

    monkeypatch.setattr(chat_router.cs, "list_messages", fake_messages)
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    client = TestClient(app)
    response = client.get(f"/api/chats/channels/{channel_id}/messages?limit=50&offset=100")
    assert response.status_code == 200
    assert response.json() == [{"id": "message"}]
    assert captured == {"limit": 50, "offset": 100}
    assert client.get(f"/api/chats/channels/{channel_id}/messages?limit=201").status_code == 422


def test_sla_notifications_are_idempotent(monkeypatch) -> None:
    now = datetime.now(timezone.utc)
    req = SimpleNamespace(
        id=uuid4(),
        number="REQ-1",
        title="Просрочено",
        type_id=uuid4(),
        status="in_progress",
        head_id=uuid4(),
        assignee_id=uuid4(),
        sla_rule_id=None,
        sla_deadline_at=now - timedelta(hours=10),
        due_at=None,
        created_at=now - timedelta(hours=30),
        sla_started_at=now - timedelta(hours=30),
        sla_warning_sent=False,
        overdue=False,
        escalated=False,
        sla_escalated_at=None,
        first_responded_at=None,
        first_response_escalated=False,
    )
    manager = SimpleNamespace(id=uuid4())

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def all(self):
            return self.rows

    class Db:
        def get(self, *_args):
            return None

        def scalar(self, _query):
            return None

        def scalars(self, query):
            # Prefer returning managers for user lookups, requests for request lookups.
            query_text = str(query)
            if "users" in query_text.lower() or "User" in query_text:
                return Result([manager])
            return Result([req])

        def commit(self):
            return None

    notifications = []
    monkeypatch.setattr(sla_worker, "_now", lambda: now)
    monkeypatch.setattr(
        sla_worker,
        "business_hours_between",
        lambda start, end: max((end - start).total_seconds() / 3600, 0),
    )
    monkeypatch.setattr(sla_worker, "notify", lambda *_args, **kwargs: notifications.append(kwargs))
    monkeypatch.setattr(sla_worker, "log_audit", lambda *_args, **_kwargs: None)
    db = Db()
    sla_worker.check_sla(db)
    first_count = len(notifications)
    sla_worker.check_sla(db)
    assert req.overdue and req.escalated
    assert first_count == 2
    assert len(notifications) == first_count


def test_reports_rbac_and_csv_formula_safety() -> None:
    with pytest.raises(HTTPException) as denied:
        require_report_access({"role": "employee"})
    assert denied.value.status_code == 403
    require_report_access({"role": "management"})
    content = report_csv(
        {
            "sla_by_department": [{"name": "=CMD()", "total": 1}],
            "sla_by_type": [],
            "workload": [],
            "comparison": {},
        },
        "departments",
    )
    assert "'=CMD()" in content


def test_audit_filters_validate_range_and_build_all_predicates() -> None:
    start = datetime(2026, 7, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 13, tzinfo=timezone.utc)
    query = audit_router._audit_query(
        from_date=start,
        to_date=end,
        actor="admin",
        action="request.updated",
        entity_id="REQ-1",
    )
    sql = str(query)
    assert "audit_events.at >=" in sql and "audit_events.at <=" in sql
    assert "audit_events.actor_login =" in sql
    assert "audit_events.action =" in sql
    assert "audit_events.entity_id =" in sql
    with pytest.raises(HTTPException) as invalid:
        audit_router._audit_query(
            from_date=end, to_date=start, actor=None, action=None, entity_id=None
        )
    assert invalid.value.status_code == 422


def test_browser_like_role_routes_and_report_contracts() -> None:
    assert '{ hash: "#reports", label: "Отчёты", roles: ["management", "admin"] }' in APP_JS
    assert 'case "#reports": return renderReports()' in APP_JS
    assert "/api/reports/summary" in APP_JS
    assert "/api/reports/export.csv" in APP_JS
    assert 'credentials: "same-origin"' in APP_JS
    assert "URL.revokeObjectURL(url)" in APP_JS
    assert 'method:id?"PATCH":"POST"' in APP_JS
    assert "#reports" not in APP_JS.split('const admin = role === "admin" ? [', 1)[1].split("] : []", 1)[0]


def test_browser_like_http_shell_static_and_protected_api() -> None:
    from backend.main import app

    client = TestClient(app)
    page = client.get("/")
    script = client.get("/static/app.js")
    protected = client.get("/api/reports/summary")
    assert page.status_code == 200
    assert '<html lang="ru">' in page.text
    assert script.status_code == 200 and "renderReports" in script.text
    assert protected.status_code == 401
