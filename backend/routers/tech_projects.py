"""Tech project names catalog (for technologists)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import tech_projects_service as tps

router = APIRouter(prefix="/api/tech-projects", tags=["tech-projects"])


@router.get("")
def list_projects(request: Request, db: Session = Depends(get_db), all: int = 0):
    user = require_user(request)
    return tps.list_projects(db, user, active_only=not bool(all))


@router.post("")
def create_project(request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return tps.create_project(db, user, body or {})


@router.patch("/{project_id}")
def update_project(project_id: uuid.UUID, request: Request, body: dict, db: Session = Depends(get_db)):
    user = require_user(request)
    return tps.update_project(db, user, project_id, body or {})


@router.delete("/{project_id}")
def delete_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return tps.delete_project(db, user, project_id)
