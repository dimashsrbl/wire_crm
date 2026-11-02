from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4
import zipfile

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.datastructures import Headers

import backend.routers.notifications as notifications_router
import backend.upload_security as upload_security
from backend.db import get_db
from backend.dynamic_forms import validate_form_data, validate_form_schema
from backend.routers.requests import router as requests_router
from backend.schemas.api import (
    ChatMessageCreate,
    RequestCreate,
    RequestStageUpdate,
    SlaRuleCreate,
    UserCreate,
)
from backend.services.sla_service import find_sla_rule


def _upload(name: str, content: bytes, mime: str = "application/octet-stream") -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=name,
        headers=Headers({"content-type": mime}),
    )


@pytest.fixture
def upload_settings(tmp_path):
    return SimpleNamespace(
        wiretech_allowed_attachment_extensions="pdf,png,txt,docx",
        wiretech_antivirus_command="",
        wiretech_antivirus_timeout_seconds=10,
    )


def test_upload_validates_extension_and_signature(monkeypatch, tmp_path, upload_settings) -> None:
    monkeypatch.setattr(upload_security, "get_settings", lambda: upload_settings)
    path, name, mime, size = upload_security.save_validated_upload(
        _upload("../../report.pdf", b"%PDF-1.7\nbody"),
        tmp_path,
        max_bytes=1024,
    )
    assert path.is_file()
    assert name == "report.pdf"
    assert mime == "application/pdf"
    assert size == 13


def test_upload_accepts_pdf_with_preamble(monkeypatch, tmp_path, upload_settings) -> None:
    monkeypatch.setattr(upload_security, "get_settings", lambda: upload_settings)
    path, _name, _mime, _size = upload_security.save_validated_upload(
        _upload("scan.pdf", b"\xef\xbb\xbf\r\n%PDF-1.4\nbody"), tmp_path, max_bytes=1024
    )
    assert path.is_file()
    with pytest.raises(HTTPException) as error:
        upload_security.save_validated_upload(
            _upload("fake.pdf", b"x" * 1100 + b"%PDF-1.4"), tmp_path, max_bytes=4096
        )
    assert error.value.status_code == 415


def test_upload_rejects_disguised_and_executable_files(monkeypatch, tmp_path, upload_settings) -> None:
    monkeypatch.setattr(upload_security, "get_settings", lambda: upload_settings)
    with pytest.raises(HTTPException) as disguised:
        upload_security.save_validated_upload(
            _upload("report.pdf", b"MZ malicious"), tmp_path, max_bytes=1024
        )
    assert disguised.value.status_code == 415
    assert not list(tmp_path.iterdir())

    with pytest.raises(HTTPException) as executable:
        upload_security.save_validated_upload(
            _upload("run.exe", b"MZ"), tmp_path, max_bytes=1024
        )
    assert executable.value.status_code == 415


def test_upload_limit_removes_partial_file(monkeypatch, tmp_path, upload_settings) -> None:
    monkeypatch.setattr(upload_security, "get_settings", lambda: upload_settings)
    with pytest.raises(HTTPException) as error:
        upload_security.save_validated_upload(
            _upload("large.txt", b"x" * 100), tmp_path, max_bytes=10
        )
    assert error.value.status_code == 413
    assert not list(tmp_path.iterdir())


def test_archive_with_executable_is_rejected(monkeypatch, tmp_path, upload_settings) -> None:
    monkeypatch.setattr(upload_security, "get_settings", lambda: upload_settings)
    payload = BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("run.exe", b"MZ")
    with pytest.raises(HTTPException) as error:
        upload_security.save_validated_upload(
            _upload("documents.docx", payload.getvalue()), tmp_path, max_bytes=4096
        )
    assert error.value.status_code == 415
    assert not list(tmp_path.iterdir())


def test_dynamic_form_schema_and_values_are_strict() -> None:
    schema = validate_form_schema(
        {
            "fields": [
                {"name": "subject", "type": "text", "label": "Тема", "required": True, "max_length": 5},
                {
                    "name": "kind",
                    "type": "select",
                    "label": "Вид",
                    "options": [{"value": "a", "label": "A"}],
                },
                {"name": "approved", "type": "checkbox", "label": "Согласовано"},
                {"name": "date", "type": "date", "label": "Дата"},
            ]
        }
    )
    assert validate_form_data(
        schema, {"subject": "ok", "kind": "a", "approved": False, "date": "2026-07-13"}
    )["kind"] == "a"
    with pytest.raises(HTTPException):
        validate_form_data(schema, {"subject": "too long"})
    with pytest.raises(HTTPException):
        validate_form_data(schema, {"subject": "ok", "unknown": 1})


def test_dynamic_form_rejects_duplicate_names_and_select_without_options() -> None:
    with pytest.raises(HTTPException):
        validate_form_schema(
            {
                "fields": [
                    {"name": "same", "type": "text", "label": "One"},
                    {"name": "same", "type": "text", "label": "Two"},
                ]
            }
        )
    with pytest.raises(HTTPException):
        validate_form_schema(
            {"fields": [{"name": "choice", "type": "select", "label": "Choice"}]}
        )


def test_strict_enums_and_message_bounds() -> None:
    with pytest.raises(ValidationError):
        UserCreate(login="user", password="StrongPass123", role="superuser")
    with pytest.raises(ValidationError):
        RequestCreate(
            type_id=uuid4(),
            title="Request",
            target_department_id=uuid4(),
            priority="immediate",
        )
    RequestCreate(
        type_id=uuid4(),
        title="Request",
        target_department_id=uuid4(),
        priority="critical",
    )
    with pytest.raises(ValidationError):
        RequestStageUpdate(status="finished")
    with pytest.raises(ValidationError):
        ChatMessageCreate(body="")
    with pytest.raises(ValidationError):
        SlaRuleCreate(limit_hours=0)


def test_sla_lookup_priority() -> None:
    exact = SimpleNamespace(id=uuid4())

    class ExactDb:
        def scalar(self, _query):
            return exact

    assert find_sla_rule(ExactDb(), uuid4(), "submitted") is exact

    type_default = SimpleNamespace(id=uuid4())

    class TypeDb:
        calls = 0

        def scalar(self, _query):
            self.calls += 1
            return None if self.calls == 1 else type_default

    assert find_sla_rule(TypeDb(), uuid4(), "submitted") is type_default

    global_default = SimpleNamespace(id=uuid4())

    class GlobalDb:
        calls = 0

        def scalar(self, _query):
            self.calls += 1
            return global_default if self.calls == 3 else None

    assert find_sla_rule(GlobalDb(), uuid4(), "submitted") is global_default


def test_backend_completion_routes_are_exposed() -> None:
    paths = {route.path for route in requests_router.routes}
    assert "/api/requests/{ref}/attachments" in paths
    assert "/api/requests/{ref}/attachments/{aid}/file" in paths
    assert "/api/requests/{ref}/watchers" in paths
    assert "/api/requests/{ref}/checklist/{item_id}" in paths


def test_notifications_pagination_preserves_list_shape(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(notifications_router.router)
    app.dependency_overrides[get_db] = lambda: object()
    captured = {}
    monkeypatch.setattr(
        notifications_router,
        "require_user",
        lambda _request: {"id": str(uuid4())},
    )

    def fake_list(_db, _user_id, **kwargs):
        captured.update(kwargs)
        return [{"id": "one"}]

    monkeypatch.setattr(notifications_router, "list_notifications", fake_list)
    client = TestClient(app)
    response = client.get("/api/notifications?limit=20&offset=40")
    assert response.status_code == 200
    assert response.json() == [{"id": "one"}]
    assert captured == {"unread_only": False, "limit": 20, "offset": 40}
    assert client.get("/api/notifications?limit=201").status_code == 422
