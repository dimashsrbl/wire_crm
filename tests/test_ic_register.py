from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from backend.config import ROOT_DIR
from backend.services import incoming_check_register_service as ic_reg


def test_ic_register_template_exists_and_has_rows() -> None:
    path = ROOT_DIR / "data" / "docs" / "ЖУРНАЛ РЕГИСТРАЦИИ ВХОДНОГО КОНТРОЛЯ.xlsx"
    assert path.exists(), "нужен файл журнала в data/docs"
    wb = load_workbook(path, data_only=True)
    ws = wb.active
    rows = 0
    for r in range(3, (ws.max_row or 1) + 1):
        vals = [ws.cell(r, c).value for c in range(1, 19)]
        if any(v is not None and str(v).strip() != "" for v in vals):
            rows += 1
    assert rows >= 100


def test_ic_register_columns_match_journal() -> None:
    assert "Название поставщика" in ic_reg.REGISTER_COLUMNS
    assert "№ листа передачи" in ic_reg.REGISTER_COLUMNS
    assert Path(ic_reg.REGISTER_TEMPLATE_PATH).name.endswith(".xlsx")
