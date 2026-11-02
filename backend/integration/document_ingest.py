"""Фоновая отправка файлов CRM в базу знаний AI.

Загрузка в CRM не ждёт ответ. Если AI недоступен, файл остаётся в заявке,
а повторная попытка будет при следующем запуске службы.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import ROOT_DIR, get_settings
from backend.models.orm import (
    AckFile,
    AckSheet,
    DrawingPdf,
    DrawingRequest,
    DrRequest,
    MrRequest,
    NcrAttachment,
    NcrReport,
    OtkDatasheetFile,
    OtkDatasheetProject,
    PartnerContract,
    PrPayment,
    PrPaymentAttachment,
    PurchaseRequisition,
    RedLineRequest,
    Request,
    RequestAttachment,
    RequestStage,
    RequestStageAttachment,
    ReworkAttachment,
    ReworkRequest,
    DrAttachment,
)

logger = logging.getLogger(__name__)

INGEST_SUFFIXES = {".pdf", ".doc", ".docx", ".docm"}
_MAX_BYTES = 80 * 1024 * 1024
_LEDGER = ROOT_DIR / "data" / "ai_document_index.json"
_LOCK = threading.Lock()
_QUEUE: deque["Job"] = deque()
_WAKE = threading.Event()
_WORKER: threading.Thread | None = None
_STOP = False
_ENDPOINT_MISSING = False


@dataclass
class Job:
    op: str
    attachment_id: str
    path: str = ""
    filename: str = ""
    request_number: str = ""


def ingestible(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in INGEST_SUFFIXES


def schedule_ingest(attachment_id: Any, path: Path | str, filename: str, request_number: str) -> None:
    """Поставить файл в очередь. Не бросает исключений и не блокирует сохранение."""
    try:
        name = (filename or Path(str(path)).name or "file")[:240]
        if not ingestible(name):
            return
        file_path = Path(path)
        if not file_path.is_file():
            return
        _enqueue(Job("put", str(attachment_id), str(file_path), name, (request_number or "")[:128]))
    except Exception:
        logger.exception("ai_document_schedule_failed")


def schedule_delete(attachment_id: Any) -> None:
    try:
        if not attachment_id:
            return
        _enqueue(Job("delete", str(attachment_id)))
    except Exception:
        logger.exception("ai_document_schedule_delete_failed")


def start_existing_backfill() -> None:
    """Один фоновый проход по файлам, которые уже лежат в CRM."""
    settings = get_settings()
    if settings.wiretech_environment == "test":
        return
    if not (settings.wiretech_ai_url or "").strip():
        return
    if settings.wiretech_integration_secret in {"", "change-me-shared-secret"}:
        logger.info("ai_document_backfill_skipped", extra={"event": "ai.ingest.skip"})
        return
    threading.Thread(target=_enqueue_existing, name="ai-doc-backfill", daemon=True).start()


def _enqueue(job: Job) -> None:
    with _LOCK:
        _QUEUE.append(job)
        _ensure_worker_locked()
    _WAKE.set()


def _ensure_worker_locked() -> None:
    global _WORKER
    if _WORKER and _WORKER.is_alive():
        return
    _WORKER = threading.Thread(target=_worker, name="ai-doc-ingest", daemon=True)
    _WORKER.start()


def _worker() -> None:
    while not _STOP:
        job = _pop()
        if job is None:
            _WAKE.wait(timeout=2)
            _WAKE.clear()
            continue
        try:
            if job.op == "delete":
                _delete(job)
            else:
                _upload(job)
        except Exception:
            logger.exception("ai_document_job_failed", extra={"event": "ai.ingest.error", "attachment_id": job.attachment_id})


def _pop() -> Job | None:
    with _LOCK:
        if not _QUEUE:
            return None
        return _QUEUE.popleft()


def _headers() -> dict[str, str]:
    return {"X-WireTech-Secret": get_settings().wiretech_integration_secret}


def _base() -> str:
    return get_settings().wiretech_ai_url.rstrip("/")


def _upload(job: Job) -> None:
    global _ENDPOINT_MISSING
    if _ENDPOINT_MISSING:
        return
    path = Path(job.path)
    if not path.is_file():
        _remember(job.attachment_id)
        return
    if path.stat().st_size > _MAX_BYTES:
        logger.warning("ai_document_too_large", extra={"event": "ai.ingest.skip", "attachment_id": job.attachment_id})
        _remember(job.attachment_id)
        return
    mime = mimetypes.guess_type(job.filename)[0] or "application/octet-stream"
    url = f"{_base()}/api/integration/documents"
    data = {
        "attachment_id": job.attachment_id,
        "request_number": job.request_number,
        "filename": job.filename,
    }
    try:
        with path.open("rb") as handle:
            with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
                response = client.post(
                    url,
                    headers=_headers(),
                    data=data,
                    files={"file": (job.filename, handle, mime)},
                )
    except Exception as exc:
        logger.warning(
            "ai_document_unreachable",
            extra={"event": "ai.ingest.down", "attachment_id": job.attachment_id, "error": str(exc)[:200]},
        )
        return
    if response.status_code in {401, 403, 404}:
        _ENDPOINT_MISSING = True
        logger.error(
            "ai_document_blocked",
            extra={
                "event": "ai.ingest.missing",
                "attachment_id": job.attachment_id,
                "status": response.status_code,
            },
        )
        return
    if response.status_code in {200, 201, 202, 409}:
        _remember(job.attachment_id)
        logger.info(
            "ai_document_sent",
            extra={"event": "ai.ingest.ok", "attachment_id": job.attachment_id, "number": job.request_number},
        )
        return
    logger.warning(
        "ai_document_rejected",
        extra={
            "event": "ai.ingest.reject",
            "attachment_id": job.attachment_id,
            "status": response.status_code,
        },
    )


def _delete(job: Job) -> None:
    url = f"{_base()}/api/integration/documents/{job.attachment_id}"
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = client.delete(url, headers=_headers())
    except Exception as exc:
        logger.warning(
            "ai_document_delete_unreachable",
            extra={"event": "ai.ingest.delete_down", "attachment_id": job.attachment_id, "error": str(exc)[:200]},
        )
        return
    if response.status_code in {200, 202, 204, 404}:
        _forget(job.attachment_id)
        return
    logger.warning(
        "ai_document_delete_rejected",
        extra={"event": "ai.ingest.delete_reject", "attachment_id": job.attachment_id, "status": response.status_code},
    )


def _remember(attachment_id: str) -> None:
    sent = _load_ledger()
    sent.add(attachment_id)
    _save_ledger(sent)


def _forget(attachment_id: str) -> None:
    sent = _load_ledger()
    sent.discard(attachment_id)
    _save_ledger(sent)


def _load_ledger() -> set[str]:
    try:
        raw = json.loads(_LEDGER.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    items = raw.get("ids") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return set()
    return {str(item) for item in items}


def _save_ledger(ids: set[str]) -> None:
    _LEDGER.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"ids": sorted(ids)}, ensure_ascii=False)
    tmp = _LEDGER.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(_LEDGER)


def _enqueue_existing() -> None:
    from backend.db import SessionLocal

    db = SessionLocal()
    try:
        rows = collect_existing(db)
    except Exception:
        logger.exception("ai_document_backfill_list_failed", extra={"event": "ai.ingest.list_error"})
        return
    finally:
        db.close()
    known = _load_ledger()
    queued = 0
    for attachment_id, path, filename, number in rows:
        if attachment_id in known:
            continue
        if not path.is_file():
            continue
        schedule_ingest(attachment_id, path, filename, number)
        queued += 1
    logger.info("ai_document_backfill_queued", extra={"event": "ai.ingest.backfill", "queued": queued, "known": len(known)})


def collect_existing(db: Session) -> list[tuple[str, Path, str, str]]:
    """Все уже сохранённые PDF/DOC/DOCX: заявки, чертежи, договоры, сканы."""
    settings = get_settings()
    found: list[tuple[str, Path, str, str]] = []

    def add(attachment_id: Any, path: Path, filename: str, number: str) -> None:
        name = filename or path.name
        if not ingestible(name) and not ingestible(path.name):
            return
        found.append((str(attachment_id), path, name, number or ""))

    for att, number in db.execute(
        select(RequestAttachment, Request.number).join(Request, RequestAttachment.request_id == Request.id)
    ):
        add(att.id, settings.attachments_path / att.stored_path, att.filename, number)

    for att, number in db.execute(
        select(RequestStageAttachment, Request.number)
        .join(RequestStage, RequestStageAttachment.stage_id == RequestStage.id)
        .join(Request, RequestStage.request_id == Request.id)
    ):
        add(att.id, settings.attachments_path / att.stored_path, att.filename, number)

    seen_drawings: set[str] = set()
    for pdf, number in db.execute(
        select(DrawingPdf, DrawingRequest.number).join(DrawingRequest, DrawingPdf.drawing_id == DrawingRequest.id)
    ):
        path = ROOT_DIR / pdf.path
        add(pdf.id, path, pdf.original_name, number)
        seen_drawings.add(str(path).lower())
    for row in db.scalars(select(DrawingRequest).where(DrawingRequest.pdf_path.is_not(None))):
        if not row.pdf_path:
            continue
        path = ROOT_DIR / row.pdf_path
        if str(path).lower() in seen_drawings:
            continue
        add(row.id, path, row.pdf_name or path.name, row.number)

    for row in db.scalars(select(RedLineRequest).where(RedLineRequest.pdf_path.is_not(None))):
        if row.pdf_path:
            path = ROOT_DIR / row.pdf_path
            add(row.id, path, row.pdf_name or path.name, row.number)

    for stored, number in db.execute(
        select(AckFile, AckSheet.number).join(AckSheet, AckFile.sheet_id == AckSheet.id)
    ):
        add(stored.id, ROOT_DIR / stored.path, stored.original_name, number)

    for stored, project_name in db.execute(
        select(OtkDatasheetFile, OtkDatasheetProject.name).join(
            OtkDatasheetProject, OtkDatasheetFile.project_id == OtkDatasheetProject.id
        )
    ):
        add(stored.id, ROOT_DIR / stored.path, stored.original_name, project_name)

    for row in db.scalars(select(MrRequest).where(MrRequest.om_scan_path.is_not(None))):
        if row.om_scan_path:
            path = ROOT_DIR / row.om_scan_path
            add(row.id, path, row.om_scan_name or path.name, row.number)
    for row in db.scalars(select(DrRequest).where(DrRequest.td_scan_path.is_not(None))):
        if row.td_scan_path:
            path = ROOT_DIR / row.td_scan_path
            add(row.id, path, row.td_scan_name or path.name, row.number)
    for row in db.scalars(select(ReworkRequest).where(ReworkRequest.td_scan_path.is_not(None))):
        if row.td_scan_path:
            path = ROOT_DIR / row.td_scan_path
            add(row.id, path, row.td_scan_name or path.name, row.number)

    for att, number in db.execute(
        select(NcrAttachment, NcrReport.display_number).join(NcrReport, NcrAttachment.ncr_id == NcrReport.id)
    ):
        add(att.id, ROOT_DIR / att.path, att.original_name, number)
    for att, number in db.execute(
        select(DrAttachment, DrRequest.number).join(DrRequest, DrAttachment.dr_id == DrRequest.id)
    ):
        add(att.id, ROOT_DIR / att.path, att.original_name, number)
    for att, number in db.execute(
        select(ReworkAttachment, ReworkRequest.number).join(ReworkRequest, ReworkAttachment.rework_id == ReworkRequest.id)
    ):
        add(att.id, ROOT_DIR / att.path, att.original_name, number)

    for att, number in db.execute(
        select(PrPaymentAttachment, PurchaseRequisition.number)
        .join(PrPayment, PrPaymentAttachment.payment_id == PrPayment.id)
        .join(PurchaseRequisition, PrPayment.requisition_id == PurchaseRequisition.id)
    ):
        add(att.id, ROOT_DIR / att.path, att.name, number)

    for row in db.scalars(select(PartnerContract).where(PartnerContract.file_path.is_not(None))):
        if row.file_path:
            path = ROOT_DIR / row.file_path
            add(row.id, path, row.file_name or path.name, row.number)

    return found
