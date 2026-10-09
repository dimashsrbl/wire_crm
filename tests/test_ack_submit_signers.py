"""Отправка листа ознакомления забирает отмеченных сотрудников из тела запроса."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
SVC = (ROOT / "backend" / "services" / "ack_service.py").read_text(encoding="utf-8")
ROUTER = (ROOT / "backend" / "routers" / "ack.py").read_text(encoding="utf-8")


def test_submit_persists_checked_signers_before_empty_check():
    assert "def _ensure_signers(" in SVC
    start = SVC.index("def submit_ack(")
    body = SVC[start:SVC.index("def approve_ack(")]
    assert '_ensure_signers(db, row, (body or {}).get("signers"))' in body
    assert body.index("_ensure_signers") < body.index("if not row.signers")


def test_frontend_sends_checked_people_on_submit():
    assert "function pendingAckSigners()" in APP
    assert "body: JSON.stringify({ signers: pending })" in APP
    assert "ack-person-check" in APP


def test_submit_route_forwards_body():
    assert "return acs.submit_ack(db, user, ack_id, body or {})" in ROUTER


def test_heading_is_printed_as_typed_and_legacy_number_still_composes():
    from datetime import date
    from types import SimpleNamespace

    from backend.services.ack_service import sheet_heading

    legacy = SimpleNamespace(order_number="260922-1", order_date=date(2026, 9, 22))
    assert sheet_heading(legacy) == "к приказу № 260922-1 от 22.09.2026 г."
    free = SimpleNamespace(
        order_number="к дополнительному соглашению № 5 от 23.09.2026 г.",
        order_date=None,
    )
    assert sheet_heading(free) == "к дополнительному соглашению № 5 от 23.09.2026 г."
    assert 'subtitle = sheet_heading(row) or ""' in SVC
    assert 'id="ackHeading"' in APP
    assert "ackOrderNumber" not in APP
    assert "Укажите заголовок" in SVC


def test_signer_order_can_be_saved_and_dragged():
    assert "def reorder_signers(" in SVC
    assert "by_id[sid].sort_order = index" in SVC
    assert "api(`/api/ack/${ackId}/signers/order`" in APP
    assert 'draggable="true"' in APP
    assert "function bindAckSignerDrag(ackId)" in APP
    assert '@router.put("/{ack_id}/signers/order")' in ROUTER


def test_initiator_fills_job_title_manually():
    assert 'class="input ack-person-job"' in APP
    assert 'class="input ack-signer-job"' in APP
    assert "signer_jobs: collectAckSignerJobs()" in APP
    assert "def _apply_signer_jobs(" in SVC
    assert 'if "job_title" in item:' in SVC
    assert '@router.patch("/{ack_id}/signers/{signer_id}")' in ROUTER
    assert "Укажите должность для каждого сотрудника" in APP
