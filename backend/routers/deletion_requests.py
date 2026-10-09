from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.services import deletion_request_service as drs

router = APIRouter(tags=["deletion-requests"])


class DeletionRequestCreateBody(BaseModel):
    entity_type: str
    entity_id: str
    comment: str = ""


class DeletionRequestDecideBody(BaseModel):
    decision: str
    comment: str = ""


@router.get("/api/deletion-requests/for/{entity_type}/{entity_id}")
def list_for_entity(
    entity_type: str,
    entity_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return drs.list_for_entity(db, user, entity_type, entity_id)


@router.get("/api/deletion-requests/flags/{entity_type}/{entity_id}")
def deletion_flags(
    entity_type: str,
    entity_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return drs.deletion_flags(db, user, entity_type, entity_id)


@router.post("/api/deletion-requests")
def create(body: DeletionRequestCreateBody, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return drs.create(
        db,
        user,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        comment=body.comment or "",
        http_request=request,
    )


@router.get("/api/admin/deletion-requests")
def admin_list(
    request: Request,
    db: Session = Depends(get_db),
    status: str | None = Query(default="pending"),
):
    user = require_admin(request)
    return drs.list_admin(db, user, status)


@router.post("/api/admin/deletion-requests/{req_id}/decide")
def decide(
    req_id: uuid.UUID,
    body: DeletionRequestDecideBody,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_admin(request)
    return drs.decide(
        db,
        user,
        req_id,
        decision=body.decision,
        comment=body.comment or "",
        http_request=request,
    )
