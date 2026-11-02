"""Разбор ответа FaceID для журнала склада и правка выдачи."""

from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from backend.services import wh_service as ws
from backend.services.face_gateway import user_id_from_identify


def test_identify_uses_external_id():
    uid = "08a394d9-464b-4612-af9c-619dbf00d05a"
    assert user_id_from_identify({"match": True, "external_id": uid, "person_id": f"crm-user-{uid}"}) == uid


def test_identify_falls_back_to_person_id():
    uid = "08a394d9-464b-4612-af9c-619dbf00d05a"
    assert user_id_from_identify({"match": True, "person_id": f"crm-user-{uid}"}) == uid


def test_identify_without_match_is_empty():
    assert user_id_from_identify({"match": False, "person_id": "crm-user-08a394d9-464b-4612-af9c-619dbf00d05a"}) == ""


def _issue_row(**extra):
    data = {
        "item_name": "Болт",
        "qty": "1",
        "unit": "шт",
        "comment": "",
        "expect_return": False,
        "returned_at": None,
        "deleted_at": None,
        "issuer_id": uuid4(),
        "recipient_name": "Сарбалин Д.",
    }
    data.update(extra)
    return SimpleNamespace(**data)


def test_issue_edit_updates_line_and_keeps_recipient():
    issuer = SimpleNamespace(id=uuid4())
    row = _issue_row()
    ws._apply_issue_edit(
        row,
        {"item_name": "Гайка", "qty": "4", "unit": "шт", "comment": "срочно", "expect_return": True},
        issuer,
    )
    assert row.item_name == "Гайка"
    assert row.qty == "4"
    assert row.comment == "срочно"
    assert row.expect_return is True
    assert row.issuer_id == issuer.id
    assert row.recipient_name == "Сарбалин Д."


def test_deleted_issue_cannot_be_edited():
    row = _issue_row(deleted_at=datetime.now())
    try:
        ws._apply_issue_edit(
            row,
            {"item_name": "Гайка", "qty": "2", "unit": "", "comment": "", "expect_return": False},
            None,
        )
        raise AssertionError("expected HTTPException")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "удал" in exc.detail.lower()


def test_returned_issue_cannot_drop_return_flag():
    row = _issue_row(expect_return=True, returned_at=datetime.now())
    try:
        ws._apply_issue_edit(
            row,
            {"item_name": "Болт", "qty": "1", "unit": "шт", "comment": "", "expect_return": False},
            None,
        )
        raise AssertionError("expected HTTPException")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "возвращ" in exc.detail.lower()


def test_face_display_name_becomes_short_name():
    from backend.services.face_gateway import recognized_short_name

    assert recognized_short_name({"display_name": "Сарбалин Динмухаммед", "person_id": "Dimash"}) == "Сарбалин Д."
