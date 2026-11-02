from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from docx import Document

from backend.services.ncr_service import export_docx


def _fake_ncr_row(**overrides):
    base = {
        "id": uuid4(),
        "display_number": "WT-NCR-26-00110",
        "project_name": "KP123",
        "product_name": "AC CTRL PCB",
        "part_number": "KZ00030940",
        "serial_number": "",
        "description": "Test description",
        "identification_remarks": "IDENT REMARK TEXT",
        "cause_remarks": "CAUSE REMARK TEXT",
        "similar_defect": "no",
        "similar_qty": None,
        "detection_stage": "Visual",
        "has_tag": "no",
        "quarantine": "no",
        "supplier_issue": "no",
        "car_number": None,
        "cause_operator": "no",
        "cause_equipment": "no",
        "cause_drawing": "no",
        "cause_supplier": "no",
        "cause_storage": "no",
        "cause_other": "no",
        "root_cause_analysis": "",
        "corrective_requirements": "",
        "disp_concession": None,
        "disp_concession_qty": None,
        "disp_concession_doc": None,
        "disp_rework": None,
        "disp_rework_qty": None,
        "disp_rework_doc": None,
        "disp_scrap": None,
        "disp_scrap_qty": None,
        "disp_scrap_doc": None,
        "disp_mfg": None,
        "disp_mfg_qty": None,
        "disp_mfg_doc": None,
        "disp_ecp": None,
        "disp_ecp_qty": None,
        "disp_ecp_doc": None,
        "actions_completed": None,
        "register_updated": None,
        "status": "tech_assign",
        "creator_id": uuid4(),
        "closer_id": uuid4(),
        "tech_assignee_id": None,
        "submitted_at": None,
        "created_at": None,
        "tech_assigned_at": None,
        "tech_submitted_at": None,
        "closed_at": None,
        "illustration_path": None,
        "attachments": [],
        "creator": SimpleNamespace(display_name="Tester", id=uuid4()),
        "closer": SimpleNamespace(display_name="Closer", id=uuid4()),
        "tech_assignee": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_export_docx_remarks_in_value_cells() -> None:
    row = _fake_ncr_row(similar_qty="180", car_number="ЗВИ-12")
    db = MagicMock()
    user = {"id": str(row.creator_id), "role": "employee"}

    with patch("backend.services.ncr_service._get", return_value=row):
        with patch("backend.services.ncr_service._can_view", return_value=True):
            content = export_docx(db, user, row.id)

    doc = Document(BytesIO(content))
    ident = doc.tables[2]
    qty_row = ident.rows[1]
    assert "Количество / Quantity" in qty_row.cells[4].text
    assert qty_row.cells[6].text.strip() == "180"
    assert "180" not in qty_row.cells[4].text
    car_row = ident.rows[5]
    assert "№ ЗВИ / CAR №" in car_row.cells[3].text
    assert car_row.cells[5].text.strip() == "ЗВИ-12"

    ident_row = ident.rows[6]
    assert "IDENT REMARK TEXT" in ident_row.cells[1].text
    assert "IDENT REMARK TEXT" not in ident_row.cells[0].text.replace("Remarks", "")

    cause_row = doc.tables[3].rows[3]
    assert "CAUSE REMARK TEXT" in cause_row.cells[2].text
    assert "CAUSE REMARK TEXT" not in cause_row.cells[0].text.replace("Remarks", "")
