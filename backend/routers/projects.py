from __future__ import annotations

import mimetypes
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import (
    PlanBlockCreate,
    PlanBlockUpdate,
    ProjectChecklistCommentCreate,
    ProjectChecklistItemCreate,
    ProjectChecklistItemUpdate,
    ProjectCommentCreate,
    ProjectCreate,
    ProjectDepartmentCreate,
    ProjectLinkedRequestCreate,
    ProjectMemberCreate,
    ProjectMemberUpdate,
    ProjectPhaseCreate,
    ProjectPhaseReorder,
    ProjectPhaseUpdate,
    ProjectTaskCreate,
    ProjectTaskMove,
    ProjectTaskUpdate,
    ProjectUpdate,
)
from backend.services import project_checklist_service as pcs
from backend.services import project_service as ps
from backend.upload_security import safe_filename

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("/summary")
def projects_summary(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.projects_summary(db, user)


@router.get("/templates")
def project_templates(request: Request):
    require_user(request)
    return ps.list_templates()


@router.get("")
def list_projects(
    request: Request,
    db: Session = Depends(get_db),
    view: str = Query(default="all"),
    q: str | None = None,
    type: str | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
):
    user = require_user(request)
    return ps.list_projects(
        db,
        user,
        view=view,
        q=q,
        type=type,
        status=status,
        department_id=department_id,
    )


@router.post("")
def create_project(body: ProjectCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.create_project(db, user, body.model_dump())


@router.get("/{project_id}")
def get_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_project_detail(db, user, project_id)


@router.patch("/{project_id}")
def update_project(
    project_id: uuid.UUID,
    body: ProjectUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_project(db, user, project_id, body.model_dump(exclude_unset=True))


@router.delete("/{project_id}")
def archive_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.archive_project(db, user, project_id)


@router.get("/{project_id}/members")
def list_members(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_members(db, user, project_id)


@router.post("/{project_id}/members")
def add_member(
    project_id: uuid.UUID,
    body: ProjectMemberCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_member(db, user, project_id, body.model_dump())


@router.patch("/{project_id}/members/{member_id}")
def update_member(
    project_id: uuid.UUID,
    member_id: uuid.UUID,
    body: ProjectMemberUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_member(db, user, project_id, member_id, body.model_dump(exclude_unset=True))


@router.delete("/{project_id}/members/{member_id}")
def remove_member(
    project_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.remove_member(db, user, project_id, member_id)


@router.get("/{project_id}/departments")
def list_departments(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_departments(db, user, project_id)


@router.post("/{project_id}/departments")
def add_department(
    project_id: uuid.UUID,
    body: ProjectDepartmentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_department(db, user, project_id, body.model_dump())


@router.delete("/{project_id}/departments/{link_id}")
def remove_department(
    project_id: uuid.UUID,
    link_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.remove_department(db, user, project_id, link_id)


@router.get("/{project_id}/phases")
def list_phases(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_phases(db, user, project_id)


@router.post("/{project_id}/phases")
def create_phase(
    project_id: uuid.UUID,
    body: ProjectPhaseCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.create_phase(db, user, project_id, body.model_dump())


@router.post("/{project_id}/phases/reorder")
def reorder_phases(
    project_id: uuid.UUID,
    body: ProjectPhaseReorder,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.reorder_phases(db, user, project_id, [item.model_dump() for item in body.items])


@router.get("/{project_id}/phases/{phase_id}")
def get_phase(project_id: uuid.UUID, phase_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_phase_detail(db, user, project_id, phase_id)


@router.patch("/{project_id}/phases/{phase_id}")
def update_phase(
    project_id: uuid.UUID,
    phase_id: uuid.UUID,
    body: ProjectPhaseUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_phase(db, user, project_id, phase_id, body.model_dump(exclude_unset=True))


@router.delete("/{project_id}/phases/{phase_id}")
def delete_phase(
    project_id: uuid.UUID,
    phase_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.delete_phase(db, user, project_id, phase_id)


@router.get("/{project_id}/tasks")
def list_tasks(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    phase_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    status: str | None = None,
):
    user = require_user(request)
    return ps.list_tasks(db, user, project_id, phase_id=phase_id, assignee_id=assignee_id, status=status)


@router.post("/{project_id}/tasks")
def create_task(
    project_id: uuid.UUID,
    body: ProjectTaskCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.create_task(db, user, project_id, body.model_dump())


@router.get("/{project_id}/tasks/{task_id}")
def get_task(project_id: uuid.UUID, task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_task_detail(db, user, project_id, task_id)


@router.patch("/{project_id}/tasks/{task_id}")
def update_task(
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    body: ProjectTaskUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_task(db, user, project_id, task_id, body.model_dump(exclude_unset=True))


@router.post("/{project_id}/tasks/{task_id}/move")
def move_task(
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    body: ProjectTaskMove,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.move_task(db, user, project_id, task_id, status=body.status, sort_order=body.sort_order)


@router.delete("/{project_id}/tasks/{task_id}")
def delete_task(
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.delete_task(db, user, project_id, task_id)


@router.get("/{project_id}/requests")
def list_project_requests(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_project_requests(db, user, project_id)


@router.post("/{project_id}/requests")
def create_project_request(
    project_id: uuid.UUID,
    body: ProjectLinkedRequestCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.create_project_request(
        db,
        user,
        project_id,
        {
            "type_id": body.type_id,
            "title": body.title,
            "description": body.description,
            "priority": body.priority,
            "target_department_id": body.target_department_id,
            "due_at": body.due_at,
            "form_data_json": body.form_data_json,
            "checklist": [i.model_dump() for i in body.checklist],
            "submit": body.submit,
            "assignment_scope": body.assignment_scope,
            "assignee_id": body.assignee_id,
            "project_task_id": body.project_task_id,
        },
        request,
    )


@router.get("/{project_id}/phases/{phase_id}/comments")
def list_phase_comments(
    project_id: uuid.UUID, phase_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return ps.list_phase_comments(db, user, project_id, phase_id)


@router.post("/{project_id}/phases/{phase_id}/comments")
def add_phase_comment(
    project_id: uuid.UUID,
    phase_id: uuid.UUID,
    body: ProjectCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_phase_comment(db, user, project_id, phase_id, body.body)


@router.get("/{project_id}/tasks/{task_id}/comments")
def list_task_comments(
    project_id: uuid.UUID, task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return ps.list_task_comments(db, user, project_id, task_id)


@router.post("/{project_id}/tasks/{task_id}/comments")
def add_task_comment(
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    body: ProjectCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_task_comment(db, user, project_id, task_id, body.body)


@router.get("/{project_id}/feed")
def get_project_feed(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    activity_limit: int = Query(default=30, ge=1, le=100),
    q: str | None = Query(default=None, max_length=200),
):
    user = require_user(request)
    return ps.get_project_feed(db, user, project_id, limit=limit, activity_limit=activity_limit, q=q)


@router.get("/{project_id}/comments")
def list_project_comments(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=200),
):
    user = require_user(request)
    return ps.list_feed_posts(db, user, project_id, limit=limit, offset=offset, q=q)


@router.post("/{project_id}/comments")
def add_comment(
    project_id: uuid.UUID,
    body: ProjectCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_comment(db, user, project_id, body.body)


@router.get("/{project_id}/comments/{comment_id}/replies")
def list_post_replies(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.list_post_replies(db, user, project_id, comment_id)


@router.get("/{project_id}/comments/{comment_id}/thread")
def get_feed_thread(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    """Полная история обсуждения поста (для модалки)."""
    user = require_user(request)
    return ps.get_feed_post(db, user, project_id, comment_id)


@router.post("/{project_id}/comments/{comment_id}/replies")
def add_post_reply(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    body: ProjectCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.add_post_reply(db, user, project_id, comment_id, body.body)


@router.post("/{project_id}/comments/{comment_id}/attachments")
async def upload_comment_attachments(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
):
    user = require_user(request)
    return ps.upload_comment_attachments(db, user, project_id, comment_id, files)


@router.get("/{project_id}/comments/{comment_id}/attachments/{attachment_id}")
def download_comment_attachment(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    path, filename = ps.get_comment_attachment(db, user, project_id, comment_id, attachment_id)
    mime, _ = mimetypes.guess_type(filename)
    return FileResponse(path, media_type=mime or "application/octet-stream", filename=safe_filename(filename))


@router.delete("/{project_id}/comments/{comment_id}/attachments/{attachment_id}")
def delete_comment_attachment(
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.delete_comment_attachment(db, user, project_id, comment_id, attachment_id)


@router.get("/{project_id}/activity")
def list_activity(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
):
    user = require_user(request)
    return ps.list_activity(db, user, project_id, limit=limit)


@router.get("/{project_id}/plan")
def list_plan(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pcs.list_plan(db, user, project_id)


@router.post("/{project_id}/plan/blocks")
def create_plan_block(
    project_id: uuid.UUID,
    body: PlanBlockCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.create_block(
        db,
        user,
        project_id,
        title=body.title,
        description=body.description,
        color=body.color,
    )


@router.patch("/{project_id}/plan/blocks/{block_id}")
def update_plan_block(
    project_id: uuid.UUID,
    block_id: uuid.UUID,
    body: PlanBlockUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.update_block(db, user, project_id, block_id, body.model_dump(exclude_unset=True))


@router.delete("/{project_id}/plan/blocks/{block_id}")
def delete_plan_block(
    project_id: uuid.UUID,
    block_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.delete_block(db, user, project_id, block_id)


@router.get("/{project_id}/checklist")
def list_checklist(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pcs.list_checklist(db, user, project_id)


@router.post("/{project_id}/checklist")
def create_checklist_item(
    project_id: uuid.UUID,
    body: ProjectChecklistItemCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.create_item(
        db,
        user,
        project_id,
        title=body.title,
        description=body.description,
        parent_id=body.parent_id,
        assignee_id=body.assignee_id,
        block_id=body.block_id,
    )


@router.patch("/{project_id}/checklist/{item_id}")
def update_checklist_item(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    body: ProjectChecklistItemUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    payload = body.model_dump(exclude_unset=True)
    return pcs.update_item(db, user, project_id, item_id, payload)


@router.delete("/{project_id}/checklist/{item_id}")
def delete_checklist_item(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.delete_item(db, user, project_id, item_id)


@router.post("/{project_id}/checklist/{item_id}/comments")
def add_checklist_comment(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    body: ProjectChecklistCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.add_comment(db, user, project_id, item_id, body.body)


@router.post("/{project_id}/checklist/{item_id}/attachments")
async def upload_checklist_attachments(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
):
    user = require_user(request)
    return pcs.upload_attachments(db, user, project_id, item_id, files)


@router.get("/{project_id}/checklist/{item_id}/attachments/{attachment_id}")
def download_checklist_attachment(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    path, filename = pcs.get_attachment(db, user, project_id, item_id, attachment_id)
    mime, _ = mimetypes.guess_type(filename)
    return FileResponse(path, media_type=mime or "application/octet-stream", filename=safe_filename(filename))


@router.delete("/{project_id}/checklist/{item_id}/attachments/{attachment_id}")
def delete_checklist_attachment(
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return pcs.delete_attachment(db, user, project_id, item_id, attachment_id)

