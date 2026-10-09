from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from backend.services import ack_service as acs


def test_can_access_ack_any_user_with_id() -> None:
    assert acs.can_access_ack(None, {"id": str(uuid4())}) is True
    assert acs.can_access_ack(None, {"role": "employee"}) is False


def test_parse_date_formats() -> None:
    assert acs._parse_date("2026-09-07").isoformat() == "2026-09-07"
    assert acs._parse_date("07.09.2026").isoformat() == "2026-09-07"
    assert acs._parse_date("") is None


def test_ack_dict_approve_flag_for_pending_signer() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    signer = SimpleNamespace(
        id=uuid4(),
        user_id=uid,
        user=SimpleNamespace(id=uid, display_name="Алиев Асет", first_name="Асет", last_name="Алиев", job_title="ТД", login="aliev"),
        job_title="Технический директор",
        short_name="Алиев А.",
        sort_order=0,
        status="pending",
        comment=None,
        decided_at=None,
    )
    row = SimpleNamespace(
        id=uuid4(),
        number="LO-00001",
        order_number="260907-3",
        order_date=None,
        body_text="",
        order_file_path="x.pdf",
        order_file_name="prikaz.pdf",
        status="circulating",
        creator_id=uuid4(),
        creator=None,
        signers=[signer],
        submitted_at=None,
        closed_at=None,
        created_at=None,
        updated_at=None,
    )
    d = acs._ack_dict(None, user, row)
    assert d["can_approve"] is True
    assert d["my_pending"] is True
    assert d["signers"][0]["can_approve"] is True
    assert d["signers"][0]["short_name"] == "Алиев А."
    assert d["can_export_pack"] is False


def test_ack_dict_pack_export_when_closed() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = SimpleNamespace(
        id=uuid4(),
        number="LO-00002",
        order_number="260907-3",
        order_date=None,
        body_text="",
        order_file_path="x.docx",
        order_file_name="prikaz.docx",
        status="closed",
        creator_id=uid,
        creator=None,
        signers=[],
        submitted_at=None,
        closed_at=None,
        created_at=None,
        updated_at=None,
    )
    d = acs._ack_dict(None, user, row)
    assert d["can_export_pack"] is True


def test_ack_dict_pack_export_without_file() -> None:
    uid = uuid4()
    user = {"id": str(uid), "role": "employee"}
    row = SimpleNamespace(
        id=uuid4(),
        number="LO-00003",
        order_number="260907-3",
        order_date=None,
        body_text="",
        order_file_path=None,
        order_file_name=None,
        status="closed",
        creator_id=uid,
        creator=None,
        signers=[],
        submitted_at=None,
        closed_at=None,
        created_at=None,
        updated_at=None,
    )
    d = acs._ack_dict(None, user, row)
    assert d["has_order_file"] is False
    assert d["can_export_pack"] is False


def _signer(uid, step, status="pending", sort_order=0):
    return SimpleNamespace(
        id=uuid4(),
        user_id=uid,
        user=None,
        job_title="Инженер",
        short_name="Иванов И.",
        sort_order=sort_order,
        step=step,
        status=status,
        comment=None,
        decided_at=None,
    )


def test_ladder_only_current_step_can_sign() -> None:
    first = uuid4()
    second = uuid4()
    third = uuid4()
    signers = [
        _signer(first, 1, sort_order=0),
        _signer(second, 2, sort_order=1),
        _signer(uuid4(), 2, sort_order=2),
        _signer(third, 3, sort_order=3),
    ]
    row = SimpleNamespace(status="circulating", signers=signers)
    assert acs._active_step(row) == 1
    user2 = {"id": str(second), "role": "employee"}
    assert acs._pending_for_user(row, second) is None
    assert acs._signer_dict(user2, row, signers[1])["can_approve"] is False
    assert acs._signer_dict({"id": str(first), "role": "employee"}, row, signers[0])["can_approve"] is True
    signers[0].status = "approved"
    assert acs._active_step(row) == 2
    assert acs._pending_for_user(row, second) is signers[1]
    assert acs._signer_dict(user2, row, signers[2])["can_approve"] is False
    signers[1].status = "approved"
    signers[2].status = "approved"
    assert acs._active_step(row) == 3
    assert acs._pending_for_user(row, third) is signers[3]


def test_upload_appends_files_and_submit_notifies_current_step() -> None:
    svc = (Path(__file__).resolve().parents[1] / "backend" / "services" / "ack_service.py").read_text(encoding="utf-8")
    upload = svc[svc.index("def upload_order("):svc.index("def delete_order_file(")]
    assert "AckFile(" in upload
    assert "row.order_file_path = str(path" not in upload
    submit = svc[svc.index("def submit_ack("):svc.index("def _notify_step(")]
    assert "_notify_step(db, row, _active_step(row)" in submit
    assert "for s in row.signers:\n        notify(" not in submit


def test_append_document_keeps_order_then_sheet() -> None:
    from io import BytesIO

    from docx import Document

    order = Document()
    order.add_paragraph("ПРИКАЗ ТЕСТ 260907-3")
    sheet = Document()
    sheet.add_paragraph("ЛИСТ ОЗНАКОМЛЕНИЯ")
    acs._append_document(order, sheet)
    texts = [p.text for p in order.paragraphs]
    assert any("ПРИКАЗ ТЕСТ" in t for t in texts)
    assert any("ЛИСТ ОЗНАКОМЛЕНИЯ" in t for t in texts)
    buf = BytesIO()
    order.save(buf)
    assert buf.tell() > 0


def test_pack_merges_order_docx_and_signed_sheet() -> None:
    from datetime import date
    from io import BytesIO

    from docx import Document

    assert acs.TEMPLATE_PATH.exists()
    order = Document()
    order.add_paragraph("ПРИКАЗ О КОМАНДИРОВКЕ")
    signer = SimpleNamespace(
        job_title="Технический директор",
        short_name="Алиев А.",
        status="approved",
        sort_order=0,
        user=None,
    )
    row = SimpleNamespace(
        order_number="260907-3",
        order_date=date(2026, 9, 7),
        body_text="Ознакомиться с приказом.",
        signers=[signer],
    )
    acs._append_document(order, acs._build_sheet_document(row))
    texts = "\n".join(p.text for p in order.paragraphs)
    assert "ПРИКАЗ О КОМАНДИРОВКЕ" in texts
    assert "ЛИСТ ОЗНАКОМЛЕНИЯ" in texts
    assert "260907-3" in texts
    assert order.tables
    assert "Технический директор" in order.tables[-1].rows[1].cells[0].text
    buf = BytesIO()
    order.save(buf)
    merged = Document(BytesIO(buf.getvalue()))
    merged_text = "\n".join(p.text for p in merged.paragraphs)
    assert "ПРИКАЗ О КОМАНДИРОВКЕ" in merged_text
    assert "ЛИСТ ОЗНАКОМЛЕНИЯ" in merged_text
