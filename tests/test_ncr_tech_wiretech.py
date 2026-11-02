"""Регрессия: «WireTech» в должности склада не должен давать доступ к разделу 5 NCR."""

from types import SimpleNamespace

from backend.services.ncr_service import _is_tech_user


def test_warehouse_wiretech_job_title_is_not_tech():
    user = SimpleNamespace(
        job_title="Заведующий склада WireTech",
        department=SimpleNamespace(code="warehouse", name="Склад"),
        position=SimpleNamespace(title="Начальник склада"),
    )
    assert _is_tech_user(user) is False


def test_tech_engineer_still_tech():
    user = SimpleNamespace(
        job_title="Инженер-технолог",
        department=SimpleNamespace(code="tech", name="Технологи"),
        position=SimpleNamespace(title="Инженер-технолог"),
    )
    assert _is_tech_user(user) is True


def test_tech_dept_without_job_title():
    user = SimpleNamespace(
        job_title=None,
        department=SimpleNamespace(code="tech", name="Технологи"),
        position=None,
    )
    assert _is_tech_user(user) is True
