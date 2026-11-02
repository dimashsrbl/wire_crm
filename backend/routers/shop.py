from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import shop_issue_service as shop

router = APIRouter(prefix="/api/shop", tags=["shop"])


@router.get("/goods")
def list_goods(request: Request, db: Session = Depends(get_db), all: int = 0):
    user = require_user(request)
    return shop.list_goods(db, user, active_only=not bool(all))


@router.post("/goods")
def create_good(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.create_good(db, user, body or {})


@router.patch("/goods/{good_id}")
def update_good(good_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.update_good(db, user, good_id, body or {})


@router.delete("/goods/{good_id}")
def hide_good(good_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.hide_good(db, user, good_id)


@router.get("/projects")
def list_projects(request: Request, db: Session = Depends(get_db), all: int = 0):
    user = require_user(request)
    return shop.list_projects(db, user, active_only=not bool(all))


@router.post("/projects")
def create_project(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.create_project(db, user, body or {})


@router.patch("/projects/{project_id}")
def update_project(project_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.update_project(db, user, project_id, body or {})


@router.delete("/projects/{project_id}")
def hide_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.hide_project(db, user, project_id)


@router.get("/workers")
def list_workers(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return {"items": shop.list_workers(db, user)}


@router.get("/issues")
def list_issues(
    request: Request,
    db: Session = Depends(get_db),
    project_id: str = "",
    worker: str = "",
    item: str = "",
    date_from: str = "",
    date_to: str = "",
):
    user = require_user(request)
    return shop.list_issues(
        db,
        user,
        project_id=project_id,
        worker=worker,
        item=item,
        date_from=date_from,
        date_to=date_to,
    )


@router.post("/issues")
def create_issue(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.create_issue(db, user, body or {})


@router.delete("/issues/{issue_id}")
def delete_issue(issue_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return shop.delete_issue(db, user, issue_id)
