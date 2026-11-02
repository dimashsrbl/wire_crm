"""Входной контроль: строки обязательны, подписывает только начальник склада."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from docx import Document
from fastapi import HTTPException

from backend.services import incoming_check_service as ic
from backend.timeutil import app_tz


def test_strict_line_requires_the_filled_fields() -> None:
    try:
        ic._parse_lines(
            {"lines": [{"description": "Болт", "unit": "шт", "invoice_qty": "2"}]},
            strict=True,
        )
        raise AssertionError("expected HTTPException")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "факт" in exc.detail


def test_strict_line_accepts_a_complete_row() -> None:
    lines = ic._parse_lines(
        {
            "lines": [
                {
                    "description": "Болт",
                    "part_number": "A-1",
                    "unit": "шт",
                    "invoice_qty": "10",
                    "actual_qty": "10",
                    "transfer_qty": "8",
                    "hold_qty": "2",
                }
            ]
        },
        strict=True,
    )
    assert lines[0]["transfer_qty"] == "8"
    assert lines[0]["hold_qty"] == "2"


def test_header_requires_project_supplier_and_invoice() -> None:
    try:
        ic._require_header(
            {"project_name": "КПИ", "project_number": "", "supplier": "KPI", "invoice_no": "12", "remarks": ""}
        )
        raise AssertionError("expected HTTPException")
    except HTTPException as exc:
        assert "номер проекта" in exc.detail


def _person(display_name: str):
    last, first = display_name.split(" ", 1)
    return SimpleNamespace(display_name=display_name, first_name=first, last_name=last)


def _line(description: str, part: str = ""):
    return SimpleNamespace(
        description=description,
        part_number=part,
        unit="шт",
        invoice_qty="10",
        actual_qty="9",
        transfer_qty="8",
        hold_qty="1",
    )


def _docx_text(payload: bytes) -> str:
    doc = Document(BytesIO(payload))
    chunks = []
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                chunks.append(cell.text)
    return "\n".join(chunks)


def test_docx_download_keeps_data_before_signature() -> None:
    row = SimpleNamespace(
        number="IC-2026-0099",
        project_name="Автопилот",
        project_number="PR-15",
        supplier="КПИ Тест",
        invoice_no="INV-77",
        inspection_date=date(2026, 10, 27),
        remarks="без замечаний",
        warehouse_signed_at=None,
        warehouse_signer=None,
        creator=_person("Айтмаганов Максат"),
        lines=[_line("Болт М8", "A-1")],
    )
    payload = ic.render_docx_bytes(row, _person("Досмухамбетов Нуржан"))
    text = _docx_text(payload)
    assert "Автопилот" in text
    assert "PR-15" in text
    assert "КПИ Тест" in text
    assert "INV-77" in text
    assert "27.10.2026" in text
    assert "Айтмаганов Максат" in text
    assert "ФИО инспектора" in text
    assert "Болт М8" in text
    assert "A-1" in text
    assert "Досмухамбетов Нуржан" in text
    assert "КПИ\n" not in text and "10.09.2026" not in text
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        xml = archive.read("word/document.xml")
    assert b"w:drawing" not in xml


def test_docx_download_embeds_warehouse_signature() -> None:
    signed_at = datetime(2026, 10, 27, 15, 4, tzinfo=app_tz())
    lines = [_line(f"Позиция {i + 1}") for i in range(11)]
    row = SimpleNamespace(
        number="IC-2026-0100",
        project_name="Navka",
        project_number="N-2",
        supplier="Supplier",
        invoice_no="INV-2",
        inspection_date=date(2026, 10, 20),
        remarks="ок",
        warehouse_signed_at=signed_at,
        warehouse_signer=_person("Досмухамбетов Нуржан"),
        creator=_person("Айтмаганов Максат"),
        lines=lines,
    )
    payload = ic.render_docx_bytes(row, row.warehouse_signer)
    text = _docx_text(payload)
    assert "Позиция 11" in text
    assert "Позиция 1" in text
    assert "27.10.2026" in text
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        xml = archive.read("word/document.xml")
    assert b"w:drawing" in xml


def test_admin_can_delete_incoming_check_at_any_status() -> None:
    closed = SimpleNamespace(status="closed", creator_id=uuid4())
    assert ic.can_delete_check({"id": str(uuid4()), "role": "admin"}, closed) is True
    assert ic.can_delete_check({"id": str(uuid4()), "role": "management"}, closed) is False
    owner = uuid4()
    draft = SimpleNamespace(status="draft", creator_id=owner)
    assert ic.can_delete_check({"id": str(owner), "role": "employee"}, draft) is True
    assert ic.can_delete_check({"id": str(uuid4()), "role": "employee"}, SimpleNamespace(status="await_warehouse", creator_id=owner)) is False


def test_only_warehouse_head_can_sign() -> None:
    head_id = uuid4()
    other_id = uuid4()
    head = SimpleNamespace(id=head_id)
    with patch.object(ic, "_resolve_warehouse_head", return_value=head):
        assert ic.is_warehouse_signer(SimpleNamespace(), {"id": str(head_id), "role": "employee"}) is True
        assert ic.is_warehouse_signer(SimpleNamespace(), {"id": str(other_id), "role": "admin"}) is False
        assert ic.is_warehouse_signer(SimpleNamespace(), {"id": str(other_id), "role": "employee"}) is False
