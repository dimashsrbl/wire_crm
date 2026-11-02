"""Excel (.xls/.xlsx/.xlsm) принимается в оплатах и документах."""

from backend.services import approval_service as approvals
from backend.services import chat_service as chat
from backend.services import partner_service as partners
from backend.services import pr_change_request_service as changes
from backend.services import pr_kp_service as kp
from backend.services import pr_payment_service as payments
from backend.upload_security import DOCUMENT_UPLOAD_SUFFIXES


def test_document_upload_includes_excel_variants() -> None:
    assert {".xls", ".xlsx", ".xlsm"} <= DOCUMENT_UPLOAD_SUFFIXES
    assert {".doc", ".docx", ".pdf"} <= DOCUMENT_UPLOAD_SUFFIXES


def test_payment_and_document_places_accept_excel() -> None:
    for suffixes in (
        payments.PAYMENT_SUFFIXES,
        kp.KP_SUFFIXES,
        changes.FILE_SUFFIXES,
        approvals.ATTACHMENT_SUFFIXES,
        partners.PARTNER_CONTRACT_SUFFIXES,
        chat.CHAT_ATTACHMENT_SUFFIXES,
    ):
        assert {".xls", ".xlsx", ".xlsm"} <= suffixes
