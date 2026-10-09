from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import entity_history_service as ehs

router = APIRouter(prefix="/api/entities", tags=["entity-history"])


@router.get("/{entity_type}/{entity_id}/history")
def entity_history(
    entity_type: str,
    entity_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ehs.list_entity_history(db, user, entity_type, entity_id)
