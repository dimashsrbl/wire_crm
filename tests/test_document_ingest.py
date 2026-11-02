"""Отправка файлов CRM в базу знаний AI не блокирует сохранение."""

from __future__ import annotations

from pathlib import Path

from backend.integration import document_ingest as ingest


def test_only_documents_are_sent() -> None:
    assert ingest.ingestible("чертёж.PDF") is True
    assert ingest.ingestible("договор.doc") is True
    assert ingest.ingestible("спека.docx") is True
    assert ingest.ingestible("фото.png") is False
    assert ingest.ingestible("таблица.xlsx") is False


def test_upload_posts_attachment_id_and_request_number(tmp_path: Path, monkeypatch) -> None:
    sample = tmp_path / "drawing.pdf"
    sample.write_bytes(b"%PDF-1.4 test")
    calls: dict = {}

    class _Response:
        status_code = 200
        text = "ok"

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers, data, files):
            calls["url"] = url
            calls["data"] = data
            calls["file_name"] = files["file"][0]
            calls["secret"] = headers.get("X-WireTech-Secret")
            return _Response()

    monkeypatch.setattr(ingest.httpx, "Client", _Client)
    monkeypatch.setattr(ingest, "_remember", lambda attachment_id: calls.setdefault("remembered", attachment_id))
    monkeypatch.setattr(ingest, "_base", lambda: "http://ai.local")
    monkeypatch.setattr(ingest, "_headers", lambda: {"X-WireTech-Secret": "secret"})

    ingest._upload(ingest.Job("put", "att-1", str(sample), "drawing.pdf", "DWG-2026-0001"))

    assert calls["url"] == "http://ai.local/api/integration/documents"
    assert calls["data"]["attachment_id"] == "att-1"
    assert calls["data"]["request_number"] == "DWG-2026-0001"
    assert calls["data"]["filename"] == "drawing.pdf"
    assert calls["file_name"] == "drawing.pdf"
    assert calls["remembered"] == "att-1"
    assert calls["secret"] == "secret"


def test_schedule_ignores_pictures(tmp_path: Path, monkeypatch) -> None:
    picture = tmp_path / "photo.png"
    picture.write_bytes(b"png")
    queued: list = []
    monkeypatch.setattr(ingest, "_enqueue", lambda job: queued.append(job))
    ingest.schedule_ingest("1", picture, "photo.png", "NCR-1")
    assert queued == []
