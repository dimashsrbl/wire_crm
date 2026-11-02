from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import otk_datasheet_service as ds

router = APIRouter(prefix="/api/otk-datasheets", tags=["otk-datasheets"])


@router.get("/meta")
def datasheets_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.meta(db, user)


@router.get("/projects")
def list_projects(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.list_projects(db, user)


@router.post("/projects")
def create_project(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.create_project(db, user, body or {})


@router.get("/projects/{project_id}")
def get_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.get_project(db, user, project_id)


@router.patch("/projects/{project_id}")
def rename_project(
    project_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)
):
    user = require_user(request)
    return ds.rename_project(db, user, project_id, body or {})


@router.delete("/projects/{project_id}")
def delete_project(project_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.delete_project(db, user, project_id)


@router.post("/projects/{project_id}/files")
async def upload_file(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    file: UploadFile = File(...),
):
    user = require_user(request)
    return ds.upload_file(db, user, project_id, file)


@router.delete("/files/{file_id}")
def delete_file(file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.delete_file(db, user, file_id)


@router.get("/files/{file_id}")
def download_file(file_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, filename = ds.file_path(db, user, file_id)
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=filename)


@router.post("/from-ack/{ack_id}")
def send_from_ack(ack_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ds.send_from_ack(db, user, ack_id, body or {})
