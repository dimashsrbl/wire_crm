from __future__ import annotations

from pathlib import Path

from backend.config import ROOT_DIR
from backend.services import product_passport_service as pp


def test_passport_template_exists() -> None:
    path = ROOT_DIR / "data" / "docs" / "Паспорт изделия.docx"
    assert path.exists()


def test_stage_status_normalization() -> None:
    assert pp._norm_stage_status("пройден") == "passed"
    assert pp._norm_stage_status("Не пройден") == "failed"
    assert pp._norm_stage_status("") == ""
