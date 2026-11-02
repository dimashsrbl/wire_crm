from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import catalog_service as catalog

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("/goods")
def list_goods(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.list_goods(db, user, q)


@router.post("/goods")
def create_good(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.create_good(db, user, body or {})


@router.patch("/goods/{good_id}")
def update_good(good_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.update_good(db, user, good_id, body or {})


@router.delete("/goods/{good_id}")
def delete_good(good_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.delete_good(db, user, good_id)


@router.get("/suppliers")
def list_suppliers(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.list_suppliers(db, user, q)


@router.post("/suppliers")
def create_supplier(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.create_supplier(db, user, body or {})


@router.patch("/suppliers/{supplier_id}")
def update_supplier(supplier_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.update_supplier(db, user, supplier_id, body or {})


@router.delete("/suppliers/{supplier_id}")
def delete_supplier(supplier_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return catalog.delete_supplier(db, user, supplier_id)
