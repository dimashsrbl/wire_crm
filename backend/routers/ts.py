from __future__ import annotations

import mimetypes
import uuid

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import ts_service as ts
from backend.upload_security import safe_filename

router = APIRouter(prefix="/api/ts", tags=["ts"])


@router.get("/meta")
def ts_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.meta(db, user)


@router.get("")
def list_ts(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.list_ts(db, user)


@router.post("")
def create_ts(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.create_ts(db, user, body or {})


@router.get("/{ts_id}")
def get_ts(ts_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.get_ts(db, user, ts_id)


@router.post("/{ts_id}/accept")
def accept_ts(ts_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.accept_ts(db, user, ts_id)


@router.post("/{ts_id}/start")
def start_ts(ts_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.start_ts(db, user, ts_id, body or {})


@router.post("/{ts_id}/close")
def close_ts(ts_id: uuid.UUID, request: Request, body: dict | None = None, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.close_ts(db, user, ts_id, body or {})


@router.post("/{ts_id}/photos")
async def upload_ts_photos(
    ts_id: uuid.UUID,
    request: Request,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ts.add_photos(db, user, ts_id, files)


@router.get("/{ts_id}/photos/{photo_id}")
def get_ts_photo(ts_id: uuid.UUID, photo_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    path, name = ts.photo_path(db, user, ts_id, photo_id)
    mime, _ = mimetypes.guess_type(name)
    return FileResponse(path, media_type=mime or "image/jpeg", filename=safe_filename(name))


@router.delete("/{ts_id}/photos/{photo_id}")
def delete_ts_photo(ts_id: uuid.UUID, photo_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ts.delete_photo(db, user, ts_id, photo_id)
