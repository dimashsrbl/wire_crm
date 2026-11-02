"""Выдача цеха: доступ, количество и сводка для отчёта."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from backend.services import shop_issue_service as shop


def test_workshop_projects_from_the_folders() -> None:
    assert len(shop.SHOP_PROJECTS) == 16
    assert shop.SHOP_PROJECTS[0] == "WT26-001_KP133_AR_4"
    assert "WT26-006(WT26-013)" in shop.SHOP_PROJECTS
    assert shop.SHOP_PROJECTS[-1] == "WT26-017_KP152_AR_2"


def test_workshop_staff_and_admin_can_issue(monkeypatch) -> None:
    dept_id = uuid4()
    person = SimpleNamespace(is_active=True, department_id=dept_id, job_title="Мастер")

    class _Db:
        def get(self, _model, _id):
            return person

        def scalar(self, _query):
            return SimpleNamespace(id=dept_id, name="Цех", code="production")

    user = {"id": str(uuid4()), "role": "employee"}
    assert shop.is_workshop_staff(_Db(), user) is True
    assert shop.can_issue(_Db(), user) is True
    assert shop.can_view(_Db(), user) is True
    assert shop.can_issue(None, {"role": "admin"}) is True
    assert shop.can_view(None, {"role": "management"}) is True
    assert shop.can_issue(None, {"role": "management"}) is False
    monkeypatch.setattr(shop, "is_workshop_staff", lambda db, person: False)
    assert shop.can_issue(None, {"id": str(uuid4()), "role": "employee"}) is False
    assert shop.can_view(None, {"id": str(uuid4()), "role": "employee"}) is False


def test_shop_issue_takes_worker_name_from_face(monkeypatch) -> None:
    import backend.services.face_gateway as fg

    monkeypatch.setattr(shop, "_require_issue", lambda db, user: None)
    monkeypatch.setattr(shop, "_actor_id", lambda user: uuid4())
    good_id = uuid4()
    project_id = uuid4()
    good = SimpleNamespace(id=good_id, name="Маска", unit="шт", is_active=True)
    project = SimpleNamespace(id=project_id, name="WT26-008_SOVA_50", is_active=True)
    saved = {}

    class _Db:
        def get(self, model, key):
            if key == good_id:
                return good
            if key == project_id:
                return project
            return SimpleNamespace(display_name="Мастер", login="master")

        def add(self, row):
            saved["row"] = row

        def commit(self):
            return None

        def refresh(self, row):
            return None

    monkeypatch.setattr(
        fg,
        "identify_live",
        lambda *, image_base64, camera_id="crm-warehouse", client="wiretech-crm": {
            "match": True,
            "display_name": "Иванов Иван",
            "person_id": "face-1",
            "check_id": "c1",
        },
    )
    monkeypatch.setattr(fg, "recognized_short_name", lambda found: "Иванов И.")
    monkeypatch.setattr(fg, "human_reason", lambda reason: "не узнали")

    result = shop.create_issue(
        _Db(),
        {"id": str(uuid4()), "role": "admin"},
        {
            "good_id": str(good_id),
            "project_id": str(project_id),
            "qty": "2",
            "image_base64": "data:image/jpeg;base64,abc",
        },
    )
    assert result["worker_name"] == "Иванов И."
    assert saved["row"].worker_face_id == "face-1"


def test_qty_and_report_totals() -> None:
    assert shop.parse_qty("2,5") == Decimal("2.500")
    try:
        shop.parse_qty("0")
        raise AssertionError("zero qty")
    except HTTPException as exc:
        assert exc.status_code == 400
    rows = [
        SimpleNamespace(project_name="WT26-001_KP133_AR_4", item_name="Болт", qty=Decimal("2"), unit="шт"),
        SimpleNamespace(project_name="WT26-001_KP133_AR_4", item_name="Болт", qty=Decimal("3"), unit="шт"),
        SimpleNamespace(project_name="WT26-008_SOVA_50", item_name="Маска", qty=Decimal("1"), unit="шт"),
    ]
    summary = shop.summarize(rows)
    assert summary[0]["project"] == "WT26-001_KP133_AR_4"
    assert summary[0]["items"][0]["qty"] == "5"
    assert summary[1]["items"][0]["name"] == "Маска"
