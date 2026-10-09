from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import backend.routers.requests as requests_router
from backend.db import get_db
from backend.services import request_export_service as export_service


def test_resolve_export_range_modes() -> None:
    start, end = export_service.resolve_export_range(date_mode="today")
    assert start is not None and end is not None
    assert end - start == timedelta(days=1)

    day = date(2026, 7, 13)
    start, end = export_service.resolve_export_range(date_mode="day", day=day)
    assert start < end
    assert (end - start).days == 1

    start, end = export_service.resolve_export_range(
        date_mode="period", from_date=date(2026, 7, 1), to_date=date(2026, 7, 13)
    )
    assert start < end
    assert (end - start).days == 13

    assert export_service.resolve_export_range(date_mode="all") == (None, None)
    with pytest.raises(HTTPException):
        export_service.resolve_export_range(date_mode="day")
    with pytest.raises(HTTPException):
        export_service.resolve_export_range(
            date_mode="period", from_date=date(2026, 7, 13), to_date=date(2026, 7, 1)
        )


def test_build_requests_workbook_contains_rows_and_meta() -> None:
    now = datetime(2026, 7, 13, 10, 0, tzinfo=timezone.utc)
    type_id = uuid4()
    dept_id = uuid4()
    initiator_id = uuid4()
    req = SimpleNamespace(
        id=uuid4(),
        number="REQ-2026-0001",
        title="Проверка выгрузки",
        description="Описание",
        status="in_progress",
        priority="high",
        type_id=type_id,
        target_department_id=dept_id,
        assignment_scope="person",
        initiator_id=initiator_id,
        assignee_id=None,
        head_id=None,
        created_at=now,
        updated_at=now,
        due_at=now + timedelta(days=1),
        sla_deadline_at=now + timedelta(hours=8),
        closed_at=None,
        overdue=False,
        escalated=False,
        first_responded_at=None,
        parent_request_id=None,
        linked_doc_id=None,
        linked_doc_title=None,
        form_data_json={"room": "101"},
        form_schema_snapshot_json={"fields": [{"key": "room", "label": "Кабинет"}]},
        checklist=[SimpleNamespace(is_done=True), SimpleNamespace(is_done=False)],
        comments=[object()],
        attachments=[],
        watchers=[],
        stages=[SimpleNamespace(status="done"), SimpleNamespace(status="pending")],
    )

    class FakeDb:
        def scalars(self, statement):
            text = str(statement)
            if "request_types" in text or "FROM request_types" in text.lower():
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=type_id, name="Ремонт")])
            if "departments" in text:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=dept_id, name="ОТК")])
            if "users" in text:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=initiator_id, display_name="Иванов")])
            return SimpleNamespace(all=lambda: [])

    content = export_service.build_requests_workbook(FakeDb(), [req], meta={"Категория": "all"})
    wb = load_workbook(BytesIO(content))
    assert wb.sheetnames == ["Заявки", "Параметры выгрузки"]
    ws = wb["Заявки"]
    assert ws["A1"].value == "Номер"
    assert ws["A2"].value == "REQ-2026-0001"
    assert ws["B2"].value == "Проверка выгрузки"
    assert "Кабинет: 101" in str(ws.cell(row=2, column=27).value)
    assert wb["Параметры выгрузки"]["B3"].value == "1" or wb["Параметры выгрузки"]["A3"].value


def test_export_xlsx_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict = {}

    monkeypatch.setattr(
        requests_router,
        "require_user",
        lambda _request: {"id": str(uuid4()), "role": "admin", "login": "admin"},
    )

    def fake_export(_db, _user, **kwargs):
        called.update(kwargs)
        return b"PK\x03\x04fake-xlsx"

    monkeypatch.setattr(requests_router.export_service, "export_requests_xlsx", fake_export)
    app = FastAPI()
    app.include_router(requests_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    client = TestClient(app)

    response = client.get(
        "/api/requests/export.xlsx",
        params={
            "scope": "my-requests",
            "date_mode": "period",
            "date_field": "due_at",
            "from_date": "2026-07-01",
            "to_date": "2026-07-13",
            "status": "in_progress",
            "overdue_only": "true",
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "wireflow-requests-" in response.headers["content-disposition"]
    assert response.content.startswith(b"PK")
    assert called["scope"] == "my-requests"
    assert called["date_mode"] == "period"
    assert called["date_field"] == "due_at"
    assert called["status"] == "in_progress"
    assert called["overdue_only"] is True
    assert called["from_date"] == date(2026, 7, 1)
    assert called["to_date"] == date(2026, 7, 13)
