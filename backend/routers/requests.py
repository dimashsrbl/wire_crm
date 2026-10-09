from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.access import require_request_access
from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import Request as RequestModel
from backend.schemas.api import (
    AssignRequest,
    ChecklistItemCreate,
    ChecklistItemUpdate,
    CommentCreate,
    DueDateUpdate,
    RejectRequest,
    RequestCreate,
    RequestStageCommentCreate,
    RequestStageCreate,
    RequestStageUpdate,
    RequestStatus,
    RequestTreeChecklistCommentCreate,
    RequestTreeChecklistItemCreate,
    RequestTreeChecklistItemUpdate,
    RequestUpdate,
    RevisionRequest,
    StageDelegateCreate,
    WatcherCreate,
)
from backend.services import request_checklist_tree_service as rcts
from backend.services import request_export_service as export_service
from backend.services import request_service as rs
from backend.upload_security import safe_filename

router = APIRouter(prefix="/api/requests", tags=["requests"])


def _get_request(db: Session, ref: str) -> RequestModel:
    req = db.scalar(select(RequestModel).where(RequestModel.number == ref))
    if not req:
        try:
            req = db.get(RequestModel, uuid.UUID(ref))
        except ValueError:
            req = None
    if not req:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return req


@router.get("")
def list_requests(
    request: Request,
    db: Session = Depends(get_db),
    status: RequestStatus | None = None,
    department_id: uuid.UUID | None = None,
    mine: bool = False,
    overdue: bool = False,
    limit: int = Query(default=200, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    user = require_user(request)
    return rs.list_requests(
        db, user, status=status, department_id=department_id, mine=mine,
        overdue=overdue, limit=limit, offset=offset,
    )


@router.get("/export.xlsx")
def export_requests_xlsx(
    request: Request,
    db: Session = Depends(get_db),
    scope: str = Query(
        default="all",
        pattern="^(all|assigned|in-progress|revision|department|to-accept|to-review|my-requests|overdue|escalated|pr)$",
    ),
    date_mode: str = Query(default="all", pattern="^(all|today|day|period)$"),
    date_field: str = Query(default="created_at", pattern="^(created_at|due_at|closed_at|updated_at)$"),
    day: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    status: RequestStatus | None = None,
    department_id: uuid.UUID | None = None,
    priority: str | None = Query(default=None, pattern="^(low|normal|high|urgent|critical)$"),
    overdue_only: bool = False,
):
    user = require_user(request)
    content = export_service.export_requests_xlsx(
        db,
        user,
        scope=scope,  # type: ignore[arg-type]
        date_mode=date_mode,  # type: ignore[arg-type]
        date_field=date_field,  # type: ignore[arg-type]
        day=day,
        from_date=from_date,
        to_date=to_date,
        status=status.value if status else None,
        department_id=department_id,
        priority=priority,
        overdue_only=overdue_only,
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="wireflow-requests-{stamp}.xlsx"'},
    )


@router.post("")
def create_request(body: RequestCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = rs.create_request(
        db,
        user,
        {
            "type_id": body.type_id,
            "title": body.title,
            "description": body.description,
            "priority": body.priority,
            "target_department_id": body.target_department_id,
            "due_at": body.due_at,
            "form_data_json": body.form_data_json,
            "linked_doc_id": body.linked_doc_id,
            "linked_doc_title": body.linked_doc_title,
            "checklist": [i.model_dump() for i in body.checklist],
            "submit": body.submit,
            "assignment_scope": body.assignment_scope,
            "assignee_id": body.assignee_id,
            "project_id": body.project_id,
            "project_task_id": body.project_task_id,
        },
        request,
    )
    return rs.request_to_dict(db, req)


@router.get("/{ref}")
def get_request(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    require_request_access(db, user, req)
    return rs.request_to_dict(db, req, user=user)


@router.patch("/{ref}")
def update_request(ref: str, body: RequestUpdate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs.update_request(db, user, req, body.model_dump(exclude_unset=True), request)
    return rs.request_to_dict(db, req)


@router.patch("/{ref}/due-at")
def update_due_at(ref: str, body: DueDateUpdate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs.update_due_date(db, user, req, body.due_at, request)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/submit")
def submit(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    to_status = "assigned" if req.assignment_scope == "person" and req.assignee_id else "submitted"
    req = rs._transition(db, user, req, to_status, request)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/accept")
def accept(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "accepted", request)
    return rs.request_to_dict(db, req, user=user)


@router.post("/{ref}/take")
def take(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs.take_request(db, user, req, request)
    return rs.request_to_dict(db, req, user=user)


@router.post("/{ref}/reject")
def reject(ref: str, body: RejectRequest, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "rejected", request, comment=body.comment)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/assign")
def assign(ref: str, body: AssignRequest, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(
        db, user, req, "assigned", request, assignee_id=body.assignee_id, due_at=body.due_at
    )
    return rs.request_to_dict(db, req)


@router.post("/{ref}/start")
def start(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "in_progress", request)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/submit-review")
def submit_review(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "review", request)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/approve")
def approve(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "completed", request)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/revision")
def revision(ref: str, body: RevisionRequest, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "revision", request, comment=body.comment)
    return rs.request_to_dict(db, req)


@router.post("/{ref}/close")
def close(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    req = rs._transition(db, user, req, "closed", request)
    return rs.request_to_dict(db, req)


@router.get("/{ref}/history")
def history(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    require_request_access(db, user, req)
    return rs.get_history(db, req)


@router.get("/{ref}/comments")
def comments(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    require_request_access(db, user, req)
    return rs.list_comments(db, req)


@router.post("/{ref}/comments")
def add_comment(ref: str, body: CommentCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    c = rs.add_comment(db, user, req, body.body, request)
    return {"id": str(c.id), "body": c.body}


@router.post("/{ref}/attachments")
async def upload_attachment(
    ref: str, request: Request, db: Session = Depends(get_db), files: list[UploadFile] = File(...)
):
    user = require_user(request)
    req = _get_request(db, ref)
    items = [rs.save_attachment(db, user, req, file, request) for file in (files or []) if file and file.filename]
    return [{"id": str(att.id), "filename": att.filename, "size": att.size} for att in items]


@router.get("/{ref}/attachments")
def list_attachments(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    return rs.list_attachments(db, user, req)


@router.get("/{ref}/attachments/{aid}/file")
def download_attachment(
    ref: str, aid: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    att, path = rs.get_attachment_path(db, user, req, aid)
    return FileResponse(path, filename=safe_filename(att.filename), media_type=att.mime)


@router.delete("/{ref}/attachments/{aid}")
def delete_attachment(ref: str, aid: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    rs.delete_attachment(db, user, req, aid, request)
    return {"ok": True}


@router.get("/{ref}/watchers")
def list_watchers(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    return rs.list_watchers(db, user, req)


@router.post("/{ref}/watchers")
def add_watcher(
    ref: str, body: WatcherCreate, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    row = rs.add_watcher(db, user, req, body.user_id, request)
    return {"id": str(row.id), "user_id": str(row.user_id)}


@router.delete("/{ref}/watchers/{user_id}")
def delete_watcher(
    ref: str, user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    rs.delete_watcher(db, user, req, user_id, request)
    return {"ok": True}


@router.get("/{ref}/checklist")
def list_checklist(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    return rs.list_checklist(db, user, req)


@router.post("/{ref}/checklist")
def create_checklist(
    ref: str, body: ChecklistItemCreate, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    row = rs.create_checklist_item(db, user, req, body.model_dump(), request)
    return {"id": str(row.id), "title": row.title, "is_done": row.is_done, "sort_order": row.sort_order}


@router.patch("/{ref}/checklist/{item_id}")
def update_checklist(
    ref: str,
    item_id: uuid.UUID,
    body: ChecklistItemUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    row = rs.update_checklist_item(
        db, user, req, item_id, body.model_dump(exclude_unset=True), request
    )
    return {"id": str(row.id), "title": row.title, "is_done": row.is_done, "sort_order": row.sort_order}


@router.delete("/{ref}/checklist/{item_id}")
def delete_checklist(
    ref: str, item_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    rs.delete_checklist_item(db, user, req, item_id, request)
    return {"ok": True}


@router.get("/{ref}/tree-checklist")
def list_tree_checklist(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.list_checklist(db, user, req)


@router.post("/{ref}/tree-checklist")
def create_tree_checklist_item(
    ref: str,
    body: RequestTreeChecklistItemCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.create_item(
        db,
        user,
        req,
        title=body.title,
        description=body.description,
        parent_id=body.parent_id,
        assignee_id=body.assignee_id,
    )


@router.patch("/{ref}/tree-checklist/{item_id}")
def update_tree_checklist_item(
    ref: str,
    item_id: uuid.UUID,
    body: RequestTreeChecklistItemUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.update_item(db, user, req, item_id, body.model_dump(exclude_unset=True))


@router.delete("/{ref}/tree-checklist/{item_id}")
def delete_tree_checklist_item(
    ref: str, item_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.delete_item(db, user, req, item_id)


@router.post("/{ref}/tree-checklist/{item_id}/comments")
def add_tree_checklist_comment(
    ref: str,
    item_id: uuid.UUID,
    body: RequestTreeChecklistCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.add_comment(db, user, req, item_id, body.body)


@router.post("/{ref}/tree-checklist/{item_id}/attachments")
async def upload_tree_checklist_attachments(
    ref: str,
    item_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.upload_attachments(db, user, req, item_id, files)


@router.get("/{ref}/tree-checklist/{item_id}/attachments/{attachment_id}")
def download_tree_checklist_attachment(
    ref: str,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    path, filename = rcts.get_attachment(db, user, req, item_id, attachment_id)
    return FileResponse(path, filename=safe_filename(filename))


@router.delete("/{ref}/tree-checklist/{item_id}/attachments/{attachment_id}")
def delete_tree_checklist_attachment(
    ref: str,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    return rcts.delete_attachment(db, user, req, item_id, attachment_id)


@router.get("/{ref}/stages")
def list_stages(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    return rs.list_stages(db, user, req)


@router.post("/{ref}/stages")
def create_stage(ref: str, body: RequestStageCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    stage = rs.create_stage(db, user, req, body.model_dump(), request)
    return rs._stage_to_dict_with_access(db, stage, req, user)


@router.patch("/{ref}/stages/{stage_id}")
def update_stage(ref: str, stage_id: uuid.UUID, body: RequestStageUpdate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    stage = rs.update_stage(db, user, req, stage_id, body.model_dump(exclude_unset=True), request)
    return rs._stage_to_dict_with_access(db, stage, req, user)


@router.delete("/{ref}/stages/{stage_id}")
def delete_stage(ref: str, stage_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    rs.delete_stage(db, user, req, stage_id, request)
    return {"ok": True}


@router.post("/{ref}/stages/{stage_id}/delegate")
def delegate_stage(
    ref: str,
    stage_id: uuid.UUID,
    body: StageDelegateCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    req = _get_request(db, ref)
    child, stage = rs.delegate_stage(db, user, req, stage_id, body.model_dump(), request)
    return {
        "delegated_request": rs.request_to_dict(db, child, user=user),
        "stage": rs._stage_to_dict_with_access(db, stage, req, user),
    }


@router.post("/{ref}/stages/{stage_id}/comments")
def add_stage_comment(ref: str, stage_id: uuid.UUID, body: RequestStageCommentCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    c = rs.add_stage_comment(db, user, req, stage_id, body.body, request)
    return {"id": str(c.id), "body": c.body}


@router.post("/{ref}/stages/{stage_id}/attachments")
async def upload_stage_attachment(
    ref: str, stage_id: uuid.UUID, request: Request, db: Session = Depends(get_db), files: list[UploadFile] = File(...)
):
    user = require_user(request)
    req = _get_request(db, ref)
    items = [
        rs.save_stage_attachment(db, user, req, stage_id, file, request)
        for file in (files or [])
        if file and file.filename
    ]
    return [{"id": str(att.id), "filename": att.filename, "size": att.size, "mime": att.mime} for att in items]


@router.get("/{ref}/stages/{stage_id}/attachments/{aid}/file")
def download_stage_attachment(ref: str, stage_id: uuid.UUID, aid: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    att, path = rs.get_stage_attachment_path(db, user, req, stage_id, aid)
    return FileResponse(path, filename=safe_filename(att.filename), media_type=att.mime)


@router.delete("/{ref}/stages/{stage_id}/attachments/{aid}")
def delete_stage_attachment(ref: str, stage_id: uuid.UUID, aid: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    req = _get_request(db, ref)
    rs.delete_stage_attachment(db, user, req, stage_id, aid, request)
    return {"ok": True}


@router.delete("/{ref}")
def delete_request(ref: str, request: Request, db: Session = Depends(get_db)):
    user = require_admin(request)
    req = _get_request(db, ref)
    rs.delete_request(db, user, req, request)
    return {"ok": True}
