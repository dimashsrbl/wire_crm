from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import AdminSignatureResetIn
from backend.services import admin_signature_service as ass
from backend.services import pr_service as ps

router = APIRouter(prefix="/api/admin/signatures", tags=["admin-signatures"])


@router.post("/reset")
def reset_signature(
    body: AdminSignatureResetIn,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    result = ass.reset_signature(
        db,
        user,
        request,
        form_type=body.form_type,
        task_id=body.task_id,
        approval_id=body.approval_id,
        comment=body.comment,
    )
    if body.form_type == "pr" and isinstance(result, dict) and "document_status" in result:
        inst = result.get("instance") or {}
        doc_id = inst.get("document_id")
        if doc_id:
            ps.apply_approval_document_status(db, uuid.UUID(str(doc_id)), result["document_status"])
    return result
