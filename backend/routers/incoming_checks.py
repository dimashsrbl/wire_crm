from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import incoming_check_register_service as ic_reg
from backend.services import incoming_check_service as ic

router = APIRouter(prefix="/api/ic", tags=["incoming-check"])


@router.get("/register")
def ic_register_list(request: Request, db: Session = Depends(get_db), q: str | None = None):
    user = require_user(request)
    return ic_reg.list_register(db, user, q=q)


@router.patch("/register/{entry_id}")
def ic_register_update(entry_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic_reg.update_register_row(db, user, entry_id, body or {})


@router.get("/register.xlsx")
def ic_register_xlsx(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = ic_reg.export_register_xlsx(db, user)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Register-Incoming-Check.xlsx"'},
    )


@router.get("")
def list_checks(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.list_checks(db, user, q)


@router.post("")
def create_check(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.create_check(db, user, body or {})


@router.get("/{check_id}")
def get_check(check_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.get_check(db, user, check_id)


@router.get("/{check_id}/export.docx")
def export_docx(check_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    data, name = ic.export_docx(db, user, check_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.patch("/{check_id}")
def update_check(check_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.update_check(db, user, check_id, body or {})


@router.delete("/{check_id}")
def delete_check(check_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.delete_check(db, user, check_id)


@router.post("/{check_id}/submit")
def submit_check(check_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.submit_check(db, user, check_id)


@router.post("/{check_id}/sign")
def sign_check(check_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ic.sign_check(db, user, check_id)
