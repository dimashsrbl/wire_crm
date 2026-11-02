from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import product_passport_service as pp

router = APIRouter(prefix="/api/pp", tags=["product-passport"])


@router.get("/register")
def pp_register_list(request: Request, db: Session = Depends(get_db), q: str | None = None):
    user = require_user(request)
    return pp.list_register(db, user, q=q)


@router.get("/register.xlsx")
def pp_register_xlsx(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = pp.export_register_xlsx(db, user)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Register-Product-Passports.xlsx"'},
    )


@router.get("")
def list_passports(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.list_passports(db, user, q)


@router.post("")
def create_passport(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.create_passport(db, user, body or {})


@router.get("/{passport_id}")
def get_passport(passport_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.get_passport(db, user, passport_id)


@router.get("/{passport_id}/export.docx")
def export_docx(passport_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    data, name = pp.export_docx(db, user, passport_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.patch("/{passport_id}")
def update_passport(passport_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.update_passport(db, user, passport_id, body or {})


@router.delete("/{passport_id}")
def delete_passport(passport_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.delete_passport(db, user, passport_id)


@router.post("/{passport_id}/sign")
def sign_passport(passport_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return pp.sign_passport(db, user, passport_id)
