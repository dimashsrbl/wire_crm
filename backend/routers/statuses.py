from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import status_service as svc

router = APIRouter(prefix="/api/statuses", tags=["statuses"])


@router.get("/meta")
def statuses_meta(request: Request):
    require_user(request)
    return svc.meta()


@router.get("")
def list_statuses(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return svc.list_active(db, user)


@router.post("")
def create_status(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return svc.publish(db, user, body or {})


@router.delete("/me")
def delete_my_status(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return svc.clear_mine(db, user)
