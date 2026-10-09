"""У чертежа может быть несколько PDF, старый единственный файл не теряется."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from backend.services import dwg_service as ds


def _pdf(name: str, order: int = 0):
    return SimpleNamespace(id=uuid4(), sort_order=order, path=f"data/dwg/{name}", original_name=name)


def test_payload_lists_every_pdf_and_keeps_the_first_as_primary():
    first = _pdf("a.pdf", 0)
    second = _pdf("b.pdf", 1)
    row = SimpleNamespace(id=uuid4(), pdf_path="old.pdf", pdf_name="old.pdf", pdfs=[second, first])
    names = [item["name"] for item in ds._pdfs_payload(row)]
    assert names == ["a.pdf", "b.pdf"]
    ds._sync_primary_pdf(row)
    assert row.pdf_path == first.path
    assert row.pdf_name == "a.pdf"
    assert ds._has_pdf(row) is True


def test_legacy_single_pdf_still_counts_before_it_is_copied():
    row = SimpleNamespace(id=uuid4(), pdf_path="data/dwg/legacy.pdf", pdf_name="legacy.pdf", pdfs=[])
    assert ds._has_pdf(row) is True
    assert ds._pdfs_payload(row)[0]["name"] == "legacy.pdf"
    assert ds._pdfs_payload(row)[0]["url"].endswith("/pdf")


def test_cannot_remove_the_last_pdf_after_submit(monkeypatch):
    drawing_id = uuid4()
    pdf_id = uuid4()
    item = SimpleNamespace(id=pdf_id, role=None, sort_order=0, path="data/dwg/a.pdf", original_name="a.pdf")
    row = SimpleNamespace(
        id=drawing_id,
        status="await_tech",
        pdf_path="data/dwg/a.pdf",
        pdf_name="a.pdf",
        pdfs=[item],
        approvals=[],
        updated_at=None,
    )

    class Db:
        def delete(self, _obj):
            raise AssertionError("last file must stay")

        def add(self, _obj):
            return None

        def flush(self):
            return None

        def commit(self):
            return None

    monkeypatch.setattr(ds, "_load", lambda *_a, **_k: row)
    monkeypatch.setattr(ds, "_can_view", lambda *_a, **_k: True)
    monkeypatch.setattr(ds, "_can_edit_fields", lambda *_a, **_k: True)
    with pytest.raises(HTTPException) as exc:
        ds.delete_pdf(Db(), {"id": str(uuid4())}, drawing_id, pdf_id)
    assert exc.value.status_code == 400
