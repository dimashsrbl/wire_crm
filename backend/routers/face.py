"""FaceID: прокси enroll/verify через CRM (браузер не ходит напрямую на AI-HTTP)."""

from __future__ import annotations

import base64
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.auth import require_admin, require_user
from backend.db import get_db
from backend.models.orm import User
from backend.services import face_gateway as fg
from backend.user_names import user_name_fields

router = APIRouter(prefix="/api/face", tags=["face"])


@router.get("/meta")
def face_meta(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    health = fg.health()
    status = (
        fg.person_status(str(user["id"]))
        if health.get("enabled")
        else {"enabled": False, "enrolled": False, "samples_total": 0}
    )
    return {
        "enabled": fg.is_enabled(),
        "health_ok": bool(health.get("ok")),
        "health_detail": health.get("detail"),
        "me": status,
        "dwg_lead_requires_face": fg.is_enabled(),
    }


@router.get("/users/{user_id}/status")
def face_user_status(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    actor = require_user(request)
    if actor.get("role") != "admin" and str(actor.get("id")) != str(user_id):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not db.get(User, user_id):
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return fg.person_status(str(user_id))


@router.post("/users/{user_id}/enroll")
async def face_enroll_user(user_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    images: list[str] = []
    ctype = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in ctype:
        form = await request.form()
        for _, val in form.multi_items():
            if hasattr(val, "read"):
                raw = await val.read()
                if raw:
                    images.append(base64.b64encode(raw).decode("ascii"))
    else:
        body = await request.json()
        for item in (body or {}).get("images_base64") or []:
            if item:
                images.append(str(item))

    names = user_name_fields(target)
    display = names.get("short_name") or target.display_name or target.login
    result = fg.enroll(user_id=str(user_id), display_name=display, images_base64=images)
    status = fg.person_status(str(user_id))
    return {"ok": True, "enroll": result, "status": status}


@router.post("/verify")
def face_verify(body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    image = (body or {}).get("image_base64") or ""
    result = fg.verify_live(user_id=str(user["id"]), image_base64=str(image))
    if not result.get("match"):
        raise HTTPException(status_code=403, detail=fg.human_reason(result.get("reason")))
    return result
