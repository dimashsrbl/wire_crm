from __future__ import annotations

import io
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import openpyxl

from backend.services import ncr_register_service as reg


def _entry(**kw):
    base = dict(
        id=uuid4(),
        year_yy="26",
        number="00091",
        entry_date=None,
        product_name="",
        part_name="",
        serial_number="",
        nonconformity="",
        root_cause="",
        supplier_name="",
        disposition="",
        doc_number="",
        register_status=None,
        comment="",
        ncr_id=None,
        from_import=False,
        updated_at=None,
        ncr=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _ncr(**kw):
    base = dict(
        id=uuid4(),
        display_number="WT-NCR-26-00091",
        number_suffix="00091",
        year_yy="26",
        status="closed",
        created_at=datetime(2026, 8, 7, tzinfo=timezone.utc),
        project_name="WT/26-002",
        product_name="H15B DRIVELINE/CTIS",
        part_number="WT/AR/9152, RevA",
        serial_number="15208WT",
        description="На boot 222K152 обнаружен порез.",
        root_cause_analysis="Механическое повреждение при монтаже",
        disp_concession=None,
        disp_concession_doc=None,
        disp_rework="yes",
        disp_rework_doc="R-00035",
        disp_scrap=None,
        disp_scrap_doc=None,
        disp_mfg=None,
        disp_mfg_doc=None,
        disp_ecp=None,
        disp_ecp_doc=None,
        creator=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_register_columns_match_journal() -> None:
    """Колонки регистра без комментария."""
    assert reg.REGISTER_COLUMNS == (
        "№",
        "Дата / Date",
        "NCR",
        "Продукт",
        "Деталь / Part No",
        "Серийный номер",
        "Несоответствие",
        "Причина / Root Cause",
        "Наименование поставщика / Supplier",
        "Решение / Disposition",
        "№ документа по решению / Doc number",
        "Статус / Status",
    )
    assert [n for n, _ in reg.REGISTER_STATUSES] == [
        "Открыто",
        "Изоляция",
        "Анализ",
        "Исправление",
        "Проверка",
        "Закрыто",
        "Внешний",
        "Аннулировано",
    ]
    assert reg.DISPOSITIONS == ("REWORK", "CON", "DEV", "ECP", "MR", "SCRAP")


def test_number_normalization_matches_legacy_and_crm() -> None:
    assert reg.normalize_register_number("NCR-00001") == "00001"
    assert reg.normalize_register_number("WT-NCR-26-00091") == "00091"
    assert reg.normalize_register_number(91) == "00091"
    assert reg.normalize_register_number("") == ""
    assert reg.legacy_display_number("00091") == "NCR-00091"


def test_disposition_from_ncr_card() -> None:
    row = _ncr(disp_concession="yes", disp_concession_doc="", disp_ecp="yes", disp_ecp_doc="ECP-7")
    assert reg._crm_disposition(row) == ("CON, REWORK, ECP", "R-00035, ECP-7")
    assert reg._crm_disposition(_ncr(disp_rework=None, disp_rework_doc=None)) == ("", "")


def test_disposition_and_status_normalization() -> None:
    assert reg._normalize_disposition("rework") == "REWORK"
    assert reg._normalize_disposition("REWORK/ECP") == "REWORK, ECP"
    assert reg._normalize_disposition("что-то своё") == "ЧТО-ТО СВОЁ"
    assert reg._normalize_status("закрыто") == "Закрыто"
    assert reg._normalize_status("") is None


def test_crm_fills_row_but_keeps_journal_supplier_date_and_comment() -> None:
    """Старые данные журнала (поставщик, дата, комментарий) не затираются карточкой."""
    entry = _entry(
        entry_date=date(2026, 8, 5),
        supplier_name="КПИ",
        comment="из журнала",
        from_import=True,
    )
    row = _ncr()
    assert reg._apply_ncr_to_entry(entry, row) is True

    assert entry.ncr_id == row.id
    assert entry.entry_date == date(2026, 8, 5)  # дата журнала важнее даты создания карточки
    assert entry.supplier_name == "КПИ"
    assert entry.comment == "из журнала"
    assert entry.product_name == "WT/26-002"
    # Наименование NCR в регистре = название детали из карточки
    assert entry.part_name == "H15B DRIVELINE/CTIS"
    assert entry.serial_number == "15208WT"
    assert entry.nonconformity == "На boot 222K152 обнаружен порез."
    assert entry.root_cause == "Механическое повреждение при монтаже"
    assert entry.disposition == "REWORK"
    assert entry.doc_number == "R-00035"
    assert entry.register_status == "Закрыто"
    # Повторный проход ничего не меняет.
    assert reg._apply_ncr_to_entry(entry, row) is False


def test_crm_empty_fields_do_not_erase_journal_text() -> None:
    entry = _entry(root_cause="Ошибка оператора", nonconformity="Повреждение Boot", from_import=True)
    reg._apply_ncr_to_entry(entry, _ncr(root_cause_analysis="", description=""))
    assert entry.root_cause == "Ошибка оператора"
    assert entry.nonconformity == "Повреждение Boot"


def test_register_status_always_follows_crm_card() -> None:
    entry = _entry(register_status="Изоляция")
    reg._apply_ncr_to_entry(entry, _ncr(status="tech_work"))
    assert entry.register_status == "Анализ"
    reg._apply_ncr_to_entry(entry, _ncr(status="closed"))
    assert entry.register_status == "Закрыто"


def test_entry_dict_links_only_rows_from_system() -> None:
    legacy = reg._entry_dict(_entry(number="00001", from_import=True))
    assert legacy["display_number"] == "NCR-00001"
    assert legacy["ncr_id"] is None

    row = _ncr()
    linked = reg._entry_dict(_entry(ncr_id=row.id, ncr=row))
    assert linked["display_number"] == "WT-NCR-26-00091"
    assert linked["ncr_id"] == str(row.id)


def test_export_keeps_journal_layout() -> None:
    items = [
        {
            "row_no": 1,
            "display_number": "NCR-00001",
            "date": "2026-03-19",
            "product_name": "KP123 ARLAN",
            "part_name": "MAR1B-KZ-9123",
            "serial_number": "KP123/07703KPE",
            "nonconformity": "Повреждение Boot",
            "root_cause": "Некачественная заливка оператором",
            "supplier_name": "",
            "disposition": "REWORK",
            "doc_number": "R-00002",
            "register_status": "Закрыто",
            "comment": "",
        }
    ]
    with patch.object(reg, "list_register", return_value={"items": items}):
        blob = reg.export_register_xlsx(MagicMock(), {"id": str(uuid4()), "role": "admin"})

    wb = openpyxl.load_workbook(io.BytesIO(blob))
    ws = wb["NCR"]
    assert ws.max_column == 12
    assert [ws.cell(1, i).value for i in range(1, 13)] == list(reg.REGISTER_COLUMNS)
    assert ws.cell(1, 1).fill.start_color.rgb.endswith("B4C6E7")
    assert ws.cell(1, 1).font.bold is True
    assert ws.freeze_panes == "A2"
    assert ws.cell(2, 3).value == "NCR-00001"
    assert ws.cell(2, 2).value == "19.03.2026"
    assert "Справочник" in wb.sheetnames


def test_update_row_rejects_unknown_status() -> None:
    import pytest
    from fastapi import HTTPException

    db = MagicMock()
    db.get.return_value = _entry()
    with patch.object(reg, "require_ncr_register_edit", return_value=None):
        with pytest.raises(HTTPException) as exc:
            reg.update_register_row(db, {"id": str(uuid4()), "role": "admin"}, uuid4(), {"register_status": "Хз"})
    assert exc.value.status_code == 400
