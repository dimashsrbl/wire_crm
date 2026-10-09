from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.services import edit_request_service as ers

router = APIRouter(tags=["edit-requests"])


class EditRequestCreateBody(BaseModel):
    entity_type: str
    entity_id: str
    comment: str = ""


class EditRequestDecideBody(BaseModel):
    decision: str
    comment: str = ""


@router.get("/api/edit-requests/for/{entity_type}/{entity_id}")
def list_for_entity(
    entity_type: str,
    entity_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ers.list_for_entity(db, user, entity_type, entity_id)


@router.get("/api/edit-requests/flags/{entity_type}/{entity_id}")
def edit_flags(
    entity_type: str,
    entity_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ers.edit_flags(db, user, entity_type, entity_id)


@router.post("/api/edit-requests")
def create(body: EditRequestCreateBody, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ers.create(
        db,
        user,
        entity_type=body.entity_type,
        entity_id=body.entity_id,
        comment=body.comment or "",
        http_request=request,
    )


@router.get("/api/admin/edit-requests")
def admin_list(
    request: Request,
    db: Session = Depends(get_db),
    status: str | None = Query(default="pending"),
):
    user = require_admin(request)
    return ers.list_admin(db, user, status)


@router.post("/api/edit-requests/{req_id}/decide")
def decide_edit_request(
    req_id: uuid.UUID,
    body: EditRequestDecideBody,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ers.decide(
        db,
        user,
        req_id,
        decision=body.decision,
        comment=body.comment or "",
        http_request=request,
    )


@router.post("/api/admin/edit-requests/{req_id}/decide")
def decide(
    req_id: uuid.UUID,
    body: EditRequestDecideBody,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_admin(request)
    return ers.decide(
        db,
        user,
        req_id,
        decision=body.decision,
        comment=body.comment or "",
        http_request=request,
    )
