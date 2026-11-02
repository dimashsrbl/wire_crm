from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import stock_service as stock

router = APIRouter(prefix="/api/stock", tags=["stock"])


@router.get("")
def list_stock(request: Request, q: str = "", db: Session = Depends(get_db)):
    user = require_user(request)
    return stock.list_stock(db, user, q)


@router.get("/{pile_id}")
def pile_history(pile_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return stock.pile_history(db, user, pile_id)
