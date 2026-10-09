from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.services import pr_change_request_service as crs
from backend.upload_security import safe_filename

router = APIRouter(tags=["pr-change-requests"])


class PrChangeDecideBody(BaseModel):
    decision: str
    comment: str = ""


@router.get("/api/pr/{pr_id}/change-request-options")
def options(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return crs.list_options(db, user, pr_id)


@router.get("/api/pr/{pr_id}/change-requests")
def list_pr(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return crs.list_for_pr(db, user, pr_id)


@router.post("/api/pr/{pr_id}/change-requests")
async def create(
    pr_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    change_type: str = Form(...),
    target_id: str = Form(""),
    to_value: str = Form(""),
    comment: str = Form(""),
    file: UploadFile | None = File(None),
):
    user = require_user(request)
    tid = None
    raw = (target_id or "").strip()
    if raw:
        try:
            tid = uuid.UUID(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный объект изменения") from exc
    return crs.create(
        db,
        user,
        pr_id,
        change_type=change_type,
        target_id=tid,
        to_value=to_value,
        comment=comment,
        file=file,
    )


@router.get("/api/pr/change-requests/{cr_id}/file")
def download_file(cr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, name = crs.proposed_file_path(db, user, cr_id)
    return FileResponse(path, filename=safe_filename(name))


@router.get("/api/admin/pr-change-requests")
def admin_list(
    request: Request,
    db: Session = Depends(get_db),
    status: str | None = Query(default="pending"),
):
    user = require_admin(request)
    return crs.list_admin(db, user, status)


@router.post("/api/admin/pr-change-requests/{cr_id}/decide")
def decide(
    cr_id: uuid.UUID,
    body: PrChangeDecideBody,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_admin(request)
    return crs.decide(
        db,
        user,
        cr_id,
        decision=body.decision,
        comment=body.comment or "",
    )
