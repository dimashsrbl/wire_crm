"""Акт приёма-передачи: техник, экспорт, маршрут."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from docx import Document
from openpyxl import load_workbook

from backend.services import transfer_act_service as ta


def test_technician_job_title_detects_technician_not_technologist() -> None:
    tech = SimpleNamespace(is_active=True, job_title="Техник производства", position=None)
    tech2 = SimpleNamespace(is_active=True, job_title="Technician", position=None)
    technologist = SimpleNamespace(is_active=True, job_title="Инженер-технолог", position=None)
    both = SimpleNamespace(is_active=True, job_title="Техник-технолог", position=None)
    assert ta.is_technician_user(tech) is True
    assert ta.is_technician_user(tech2) is True
    assert ta.is_technician_user(technologist) is False
    assert ta.is_technician_user(both) is False


def test_admin_can_create_transfer_act() -> None:
    assert ta.can_create_ta(None, {"id": "x", "role": "admin"}) is True
    assert ta.can_create_ta(None, {"role": "employee"}) is False


def test_admin_can_delete_transfer_act_at_any_status() -> None:
    closed = SimpleNamespace(status="closed", creator_id=uuid4())
    assert ta.can_delete_act({"id": str(uuid4()), "role": "admin"}, closed) is True
    assert ta.can_delete_act({"id": str(uuid4()), "role": "management"}, closed) is False
    owner = uuid4()
    draft = SimpleNamespace(status="draft", creator_id=owner)
    assert ta.can_delete_act({"id": str(owner), "role": "employee"}, draft) is True
    assert ta.can_delete_act({"id": str(uuid4()), "role": "employee"}, draft) is False


def test_total_qty_sums_lines() -> None:
    row = SimpleNamespace(
        lines=[
            SimpleNamespace(qty="2"),
            SimpleNamespace(qty="3.5"),
            SimpleNamespace(qty=""),
        ]
    )
    assert ta.total_qty(row) == 5


def test_tech_can_edit_until_first_approval() -> None:
    creator_id = uuid4()
    pending = [
        SimpleNamespace(role="workshop", status="pending"),
        SimpleNamespace(role="otk", status="pending"),
        SimpleNamespace(role="warehouse", status="pending"),
    ]
    draft = SimpleNamespace(status="draft", creator_id=creator_id, approvals=[])
    awaiting = SimpleNamespace(status="await_parallel", creator_id=creator_id, approvals=pending)
    signed = SimpleNamespace(
        status="await_parallel",
        creator_id=creator_id,
        approvals=[SimpleNamespace(role="workshop", status="approved"), *pending[1:]],
    )
    closed = SimpleNamespace(status="closed", creator_id=creator_id, approvals=pending)
    user = {"id": str(creator_id), "role": "employee"}
    db = SimpleNamespace()

    assert ta._can_edit_content(db, user, draft) is True
    assert ta._can_edit_draft(db, user, draft) is True
    assert ta._can_edit_content(db, user, awaiting) is True
    assert ta._can_edit_draft(db, user, awaiting) is False  # уже на согласовании
    assert ta._can_edit_content(db, user, signed) is False
    assert ta._can_edit_content(db, user, closed) is False
    assert ta._can_edit_content(db, {"id": str(uuid4()), "role": "employee"}, awaiting) is False


def test_fill_xlsx_and_docx_from_templates(tmp_path: Path) -> None:
    creator = SimpleNamespace(
        display_name="Ж. Мүсірпша",
        first_name="Жандос",
        last_name="Мүсірпша",
        login="mussirpsha.zh",
        short_name=None,
    )
    workshop_user = SimpleNamespace(
        display_name="А. Аманкельдыев",
        first_name="Аманкельды",
        last_name="Аманкельдыев",
        login="amankeldyev.a",
    )
    otk_user = SimpleNamespace(
        display_name="М. Айтмаганов",
        first_name="Марат",
        last_name="Айтмаганов",
        login="otk.user",
    )
    wh_user = SimpleNamespace(
        display_name="Н. Досмухамбетов",
        first_name="Нурлан",
        last_name="Досмухамбетов",
        login="wh.user",
    )
    row = SimpleNamespace(
        id=uuid4(),
        number="АКТ-00001",
        form_date=date(2026, 10, 21),
        creator=creator,
        workshop_user=workshop_user,
        lines=[
            SimpleNamespace(
                sort_order=1,
                description="Harness",
                part_number="WT-1",
                comments="ok",
                qty="7",
                project="WT001",
                serial_number="01",
            ),
            SimpleNamespace(
                sort_order=2,
                description="Cable",
                part_number="WT-2",
                comments="",
                qty="3",
                project="WT001",
                serial_number="02",
            ),
        ],
        approvals=[
            SimpleNamespace(role="workshop", status="approved", user=workshop_user),
            SimpleNamespace(role="otk", status="approved", user=otk_user),
            SimpleNamespace(role="warehouse", status="approved", user=wh_user),
        ],
    )

    xlsx_path = tmp_path / "act.xlsx"
    docx_path = tmp_path / "act.docx"
    ta._fill_xlsx(row, xlsx_path)
    ta._fill_docx(row, docx_path)

    assert xlsx_path.is_file()
    wb = load_workbook(xlsx_path)
    ws = wb["Sheet1"]
    assert ws["B5"].value == "Harness"
    assert ws["E5"].value == 7
    assert ws["E6"].value == 3
    assert str(ws["H2"].value).startswith("=SUM")

    assert docx_path.is_file()
    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs if (p.text or "").strip()]
    assert any("АКТ-00001" in t for t in texts)
    assert any("Общее количество переданных деталей 10 шт." in t for t in texts)
    assert any("Аманкельдыев" in t for t in texts)
    # табы шаблона сохранены (выравнивание), а не сведены в «метка: ___ имя»
    workshop_para = next(p for p in doc.paragraphs if "Начальник цеха" in (p.text or ""))
    assert "\t" in (workshop_para.text or "")
    # подпись WireTech Mark — PNG в run (или fallback-текст)
    has_blip = any(
        "blip" in (run._element.xml or "")
        for p in doc.paragraphs
        for run in p.runs
        if "Начальник цеха" in (p.text or "") or "Заведующий складом" in (p.text or "")
        or "Инженер по качеству" in (p.text or "") or "Техник" in (p.text or "")
    )
    assert has_blip or any("Аманкельдыев" in (p.text or "") for p in doc.paragraphs)
