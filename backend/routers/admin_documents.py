from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import admin_document_service as ads

router = APIRouter(prefix="/api/admin/documents", tags=["admin-documents"])


@router.delete("/{form_type}/{document_id}")
def delete_document(
    form_type: str,
    document_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ads.delete_document(db, user, form_type, document_id, request)
