from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import (
    PersonalTaskCategoryCreate,
    PersonalTaskCategoryUpdate,
    PersonalTaskCreate,
    PersonalTaskReorder,
    PersonalTaskUpdate,
)
from backend.services import planner_service as ps

router = APIRouter(prefix="/api/planner", tags=["planner"])


@router.get("/summary")
def planner_summary(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.planner_summary(db, uuid.UUID(user["id"]))


@router.get("/categories")
def list_categories(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_categories(db, uuid.UUID(user["id"]))


@router.post("/categories")
def create_category(body: PersonalTaskCategoryCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.create_category(
        db,
        uuid.UUID(user["id"]),
        name=body.name,
        color=body.color,
        sort_order=body.sort_order,
    )


@router.patch("/categories/{category_id}")
def update_category(
    category_id: uuid.UUID,
    body: PersonalTaskCategoryUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_category(db, uuid.UUID(user["id"]), category_id, body.model_dump(exclude_unset=True))


@router.delete("/categories/{category_id}")
def delete_category(category_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    ps.delete_category(db, uuid.UUID(user["id"]), category_id)
    return {"ok": True}


@router.get("/shared-owners")
def list_shared_owners(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_shared_owners(db, uuid.UUID(user["id"]))


@router.get("")
def list_tasks(
    request: Request,
    db: Session = Depends(get_db),
    scope: str = Query(default="mine"),
    owner_id: uuid.UUID | None = None,
    view: str = Query(default="all"),
    kind: str | None = None,
    done: bool | None = None,
    priority: str | None = Query(default=None, pattern="^(low|normal|high|urgent)$"),
    category_id: uuid.UUID | None = None,
    parent_id: uuid.UUID | None = None,
    q: str | None = None,
    due_from: datetime | None = None,
    due_to: datetime | None = None,
    include_subtasks: bool = False,
):
    user = require_user(request)
    return ps.list_tasks(
        db,
        uuid.UUID(user["id"]),
        scope=scope,
        owner_id=owner_id,
        view=view,
        kind=kind,
        done=done,
        priority=priority,
        category_id=category_id,
        parent_id=parent_id,
        q=q,
        due_from=due_from,
        due_to=due_to,
        include_subtasks=include_subtasks,
    )


@router.post("")
def create_task(body: PersonalTaskCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.create_task(db, uuid.UUID(user["id"]), body.model_dump())


@router.post("/reorder")
def reorder_tasks(body: PersonalTaskReorder, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.reorder_tasks(
        db,
        uuid.UUID(user["id"]),
        [item.model_dump() for item in body.items],
    )


@router.get("/{task_id}")
def get_task(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_task(db, uuid.UUID(user["id"]), task_id)


@router.patch("/{task_id}")
def update_task(
    task_id: uuid.UUID,
    body: PersonalTaskUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_task(db, uuid.UUID(user["id"]), task_id, body.model_dump(exclude_unset=True))


@router.post("/{task_id}/toggle")
def toggle_task(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.toggle_task(db, uuid.UUID(user["id"]), task_id)


@router.delete("/{task_id}")
def delete_task(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    ps.delete_task(db, uuid.UUID(user["id"]), task_id)
    return {"ok": True}


@router.get("/{task_id}/subtasks")
def list_subtasks(task_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.list_subtasks(db, uuid.UUID(user["id"]), task_id)


@router.post("/{task_id}/subtasks")
def create_subtask(
    task_id: uuid.UUID,
    body: PersonalTaskCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.create_subtask(db, uuid.UUID(user["id"]), task_id, body.model_dump())
