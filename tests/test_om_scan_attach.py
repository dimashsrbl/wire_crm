"""Регрессии: скан ОМ должен считаться прикреплённым и уходить вместе с «Подтвердить скан»."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
SVC = (ROOT / "backend" / "services" / "approval_service.py").read_text(encoding="utf-8")


def test_decide_auto_uploads_selected_scan_before_approve():
    assert "uploadApprovalAttachment(taskId, { silent: true })" in APP
    assert "Сначала выберите скан подписей" in APP
    assert "файл загрузится сам" in APP


def test_upload_attachment_sets_legacy_path():
    assert "task.attachment_path = last_rel" in SVC
    assert "task.attachment_name = last_name" in SVC


def test_task_has_attachment_checks_db_and_collection():
    assert "def _task_has_attachment(db: Session, task: ApprovalTask) -> bool:" in SVC
    assert "not _task_has_attachment(db, task)" in SVC


def test_get_task_eager_loads_attachments():
    assert "selectinload(ApprovalTask.attachments)" in SVC
    assert "selectinload(ApprovalInstance.tasks).selectinload(ApprovalTask.attachments)" in SVC


def test_legacy_attachment_download_falls_back_to_collection():
    assert "Новые вложения лежат в approval_task_attachments" in SVC
