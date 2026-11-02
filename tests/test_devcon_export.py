from datetime import datetime, timezone
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn

from backend.models.orm import DevconRequest, User
from backend.models.orm import NcrReport
from backend.services.devcon_service import FLAG_LABELS, STEPS, _prefill_from_ncr, _validate_submit, render_docx


def test_devcon_route_follows_the_printed_form():
    assert [step for step, _login, _title in STEPS] == [
        "tech_dir",
        "pm",
        "workshop",
        "industrial",
        "design",
        "procurement",
        "qc",
    ]


def test_devcon_word_keeps_labels_and_writes_values():
    creator = User(login="tech", password_hash="x", display_name="Дуйсенкул Серикбол", role="employee")
    signer = User(login="aliyev.a", password_hash="x", display_name="Алиев Асхат", role="employee")
    now = datetime.now(timezone.utc)
    row = DevconRequest(
        number="DEV-2026-0007",
        status="await_pm",
        creator_id=creator.id,
        project_name="Жгут 1860",
        form_rev="A",
        priority="urgent",
        drawing_no="DWG-1",
        drawing_no_2="DWG-2",
        revision="C",
        classification="class1",
        flags={"affect_safety": "no", "affect_interchange": "yes"},
        reason="фактическая длина 1855",
        part_description="жгут",
        quantity="4",
        submitted_at=now,
        tech_dir_decision="approved",
        tech_dir_signed_at=now,
    )
    row.creator = creator
    row.tech_dir_user = signer

    doc = Document(BytesIO(render_docx(row)))
    header = doc.sections[0].header.tables[0].rows[1]
    assert header.cells[2].text.strip() == "Жгут 1860"
    assert header.cells[4].text.strip() == "DEV-2026-0007"
    table = doc.tables[0]
    assert "Да/Yes" in table.rows[14].cells[2].text
    assert "Нет/No" in table.rows[14].cells[3].text
    assert "Безопасность" in table.rows[14].cells[0].text
    assert "☑" in table.rows[14].cells[3].text
    assert "Срочно" in table.rows[3].cells[2].text
    assert "№ ПНС" in table.rows[3].cells[6].text
    assert "DWG-1" in table.rows[4].cells[2].text
    assert "DWG-2" in table.rows[4].cells[2].text
    assert table.rows[4].cells[2]._tc is table.rows[5].cells[2]._tc
    assert "Номер чертежа" in table.rows[4].cells[0].text
    assert table.rows[5].cells[12].text.strip() == "C"
    assert table.rows[10].cells[0].text.strip() == "4"
    assert "Количество" in table.rows[9].cells[0].text
    assert "Технический директор" in table.rows[42].cells[0].text
    assert "Алиев" in table.rows[42].cells[2].text
    assert table.rows[42].cells[7].text.strip() == "Согласовано"
    assert list(table.rows[42].cells[9]._tc.iter(qn("a:blip")))
    assert not list(table.rows[42].cells[0]._tc.iter(qn("a:blip")))
    assert table.rows[27].cells[14].text.strip() == ""
    assert table.rows[26].cells[14].text.strip() == "☑"
    assert "Класс 1" in table.rows[26].cells[0].text


def test_ecp_prefill_copies_ncr_fields():
    from backend.models.orm import EcpRequest, NcrReport
    from backend.services.ecp_service import _prefill_from_ncr as prefill_ecp

    ncr = NcrReport(
        number_suffix="1",
        display_number="WT-NCR-26-00001",
        year_yy="26",
        project_name="Проект А",
        product_name="Жгут",
        part_number="PN-1",
        description="Длина не сходится",
    )
    row = EcpRequest(number="ECP-2026-0099", creator_id=ncr.id)
    prefill_ecp(row, ncr)
    assert row.project_name == "Проект А"
    assert row.product == "Жгут"
    assert row.component == "PN-1"
    assert row.reason == "Длина не сходится"
    assert row.proposal == "Длина не сходится"


def test_devcon_submit_allows_empty_supplier_and_contract():
    from fastapi import HTTPException

    flags = {key: "no" for key in FLAG_LABELS}
    row = DevconRequest(
        number="DEV-2026-0099",
        status="draft",
        project_name="Проект",
        part_description="деталь",
        reason="отклонение",
        priority="routine",
        classification="class1",
        flags=flags,
        supplier="",
        contract_no="",
    )
    _validate_submit(row)

    row.project_name = ""
    try:
        _validate_submit(row)
        raise AssertionError("expected missing project")
    except HTTPException as exc:
        assert "проект" in str(exc.detail)


def test_devcon_word_keeps_supplier_contract_labels_when_empty():
    creator = User(login="tech", password_hash="x", display_name="Дуйсенкул Серикбол", role="employee")
    row = DevconRequest(
        number="DEV-2026-0098",
        status="draft",
        creator_id=creator.id,
        project_name="Проект",
        form_rev="A",
        priority="routine",
        classification="class1",
        flags={key: "no" for key in FLAG_LABELS},
        reason="проверка",
        part_description="деталь",
        supplier="",
        contract_no="",
    )
    row.creator = creator
    doc = Document(BytesIO(render_docx(row)))
    table = doc.tables[0]
    assert "Контракт" in table.rows[4].cells[11].text or "Contract" in table.rows[4].cells[11].text
    assert table.rows[4].cells[12].text.strip() == ""
    assert "Supplier" in table.rows[7].cells[0].text or "Поставщик" in table.rows[7].cells[0].text
    assert table.rows[7].cells[2].text.strip() == ""


def test_devcon_prefill_copies_ncr_fields():
    ncr = NcrReport(
        number_suffix="00136",
        display_number="WT-NCR-26-00136",
        year_yy="26",
        project_name="Жгут DWC",
        product_name="Жгут основной",
        part_number="PN-77",
        serial_number="SN-100",
        description="Длина 1855 вместо 1860",
        similar_qty="12",
    )
    row = DevconRequest(number="DEV-2026-0001", creator_id=ncr.id, flags={})
    _prefill_from_ncr(row, ncr)
    assert row.project_name == "Жгут DWC"
    assert row.ncr_number == "WT-NCR-26-00136"
    assert row.part_no == "PN-77"
    assert row.part_description == "Жгут основной"
    assert row.reason == "Длина 1855 вместо 1860"
    assert row.quantity == "12"
    assert row.rework_serial == "SN-100"
