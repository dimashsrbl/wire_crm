from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import ConferenceBookingCreate
from backend.services import conference_service as cs
from backend.timeutil import app_tz

router = APIRouter(prefix="/api/conference", tags=["conference"])


@router.get("/bookings")
def list_bookings(
    request: Request,
    year: int | None = Query(default=None),
    month: int | None = Query(default=None),
    db: Session = Depends(get_db),
):
    user = require_user(request)
    now = datetime.now(timezone.utc).astimezone(app_tz())
    return cs.list_month(db, user, year=year or now.year, month=month or now.month)


@router.post("/bookings")
def create_booking(body: ConferenceBookingCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return cs.create_booking(
        db,
        user,
        day=body.day,
        start_time=body.start_time,
        end_time=body.end_time,
        title=body.title,
    )


@router.delete("/bookings/{booking_id}")
def delete_booking(booking_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    cs.delete_booking(db, user, booking_id)
    return {"ok": True}
