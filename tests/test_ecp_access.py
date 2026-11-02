from io import BytesIO
from types import SimpleNamespace
from datetime import datetime, timezone

from docx import Document
from docx.oxml.ns import qn

from backend.services import ecp_service as ecp


def test_ecp_sign_order_ends_with_technical_director() -> None:
    steps = [step for step, _login in ecp.STEP_LOGINS]
    assert steps == ["quality", "warehouse", "procurement", "pm", "tech_dir"]
    assert ecp.STEP_LOGINS[0][1] == "yesman.a"
    assert ecp.STEP_LOGINS[1][1] == "dosmukhambetov.n"
    assert ecp.STEP_LOGINS[2][1] == "kalymjan.n"
    assert ecp.STEP_LOGINS[3][1] == "alenov.n"
    assert ecp.STEP_LOGINS[4][1] == "aliyev.a"
    assert ecp.NEXT_STATUS["tech_dir"] == "approved"


def test_ecp_word_render_keeps_template() -> None:
    now = datetime.now(timezone.utc)
    row = SimpleNamespace(
        number="ECP-2026-0001",
        project_name="Тест",
        product="Изделие",
        component="Деталь",
        drawing="DWG-1",
        assembly="Узел",
        classification="class2",
        reason="Причина",
        proposal="Описание",
        creator=SimpleNamespace(display_name="Иванов Иван", first_name="Иван", last_name="Иванов"),
        submitted_at=now,
        created_at=now,
        quality_signed_at=None,
        warehouse_signed_at=None,
        procurement_signed_at=None,
        pm_signed_at=None,
        td_signed_at=None,
        warehouse_in_stock=None,
        warehouse_qty="",
        warehouse_user=None,
        quality_quarantine=None,
        quality_receiving=None,
        quality_qty="",
        quality_user=None,
        procurement_on_order=None,
        procurement_qty="",
        procurement_user=None,
        pm_development=None,
        pm_production=None,
        pm_ordering=None,
        pm_comment="",
        pm_user=None,
        td_approved=None,
        td_comment="",
        tech_dir_user=None,
    )
    blob = ecp.render_docx(row)
    assert blob[:2] == b"PK"
    doc = Document(BytesIO(blob))
    header = doc.sections[0].header.tables[0]
    assert header.rows[1].cells[4].text == "ECP-2026-0001"
    data = doc.tables[0].rows[2]
    assert data.cells[1].text.strip() == "Иванов Иван"
    signature = data.cells[2]._tc
    assert list(signature.iter(qn("a:blip")))
    assert "Иванов" not in data.cells[2].text
