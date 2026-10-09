from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import (
    ApprovalAssignIn,
    ApprovalDecideIn,
    ApprovalRouteStepsUpdate,
    JobPositionUpdate,
)
from backend.services import approval_service as aps
from backend.services import pr_service as ps

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("/inbox")
def approval_inbox(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return aps.list_inbox(db, user)


@router.get("/positions")
def list_positions(request: Request, db: Session = Depends(get_db)):
    require_user(request)
    return aps.list_positions(db)


@router.patch("/positions/{position_id}")
def update_position(
    position_id: uuid.UUID,
    body: JobPositionUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return aps.update_position(db, user, position_id, body.model_dump(exclude_unset=True))


@router.get("/routes/{document_type}")
def get_route(document_type: str, request: Request, db: Session = Depends(get_db)):
    require_user(request)
    return aps.get_route(db, document_type)


@router.put("/routes/{document_type}/steps")
def update_route_steps(
    document_type: str,
    body: ApprovalRouteStepsUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return aps.update_route_steps(
        db, user, document_type, [s.model_dump(exclude_unset=True) for s in body.steps]
    )


@router.post("/tasks/{task_id}/decide")
def decide_task(
    task_id: uuid.UUID,
    body: ApprovalDecideIn,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    result = aps.decide_task(
        db,
        user,
        task_id,
        decision=body.decision,
        comment=body.comment,
        next_assignee_id=body.next_assignee_id,
        urgency_days=body.urgency_days,
        line_reviews=[r.model_dump() for r in body.line_reviews] if body.line_reviews else None,
        line_prices=[p.model_dump() for p in body.line_prices] if body.line_prices else None,
        remove_line_ids=list(body.remove_line_ids) if body.remove_line_ids else None,
    )
    inst = result.get("instance") or {}
    if inst.get("document_type") == "pr" and inst.get("document_id"):
        ps.apply_approval_document_status(
            db, uuid.UUID(inst["document_id"]), result.get("document_status") or "in_approval"
        )
    return result


@router.post("/tasks/{task_id}/assign")
def assign_task(
    task_id: uuid.UUID,
    body: ApprovalAssignIn,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return aps.assign_task(db, user, task_id, body.assignee_id)


@router.post("/tasks/{task_id}/stamp")
async def upload_stamp(
    task_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    user = require_user(request)
    return aps.upload_stamp(db, user, task_id, file)


@router.post("/tasks/{task_id}/attachment")
async def upload_attachment(
    task_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
):
    user = require_user(request)
    return aps.upload_attachment(db, user, task_id, files)


@router.delete("/tasks/{task_id}/attachments/{attachment_id}")
def delete_attachment(
    task_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return aps.delete_attachment(db, user, task_id, attachment_id)


@router.get("/tasks/{task_id}/attachments/{attachment_id}")
def get_attachment_by_id(
    task_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    path, filename = aps.get_attachment_by_id(db, user, task_id, attachment_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.get("/tasks/{task_id}/signature")
def get_signature(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path = aps.get_stamp_path(db, user, task_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=path.name)


@router.get("/tasks/{task_id}/attachment")
def get_attachment(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = aps.get_attachment_path(db, user, task_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)
