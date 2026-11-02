from __future__ import annotations

import asyncio
import mimetypes
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.audit import log_audit
from backend.auth import require_user
from backend.db import get_db
from backend.models.orm import ChatChannel, ChatMessage, User
from backend.schemas.api import ChatMessageCreate, DmCreate
from backend.services import chat_service as cs
from backend.upload_security import safe_filename
from backend.users import get_user_by_id
from backend.websocket import ws_manager

router = APIRouter(prefix="/api/chats", tags=["chats"])


def _schedule_broadcast(channel_id: str, event_type: str, payload: dict) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(ws_manager.broadcast(channel_id, {"type": event_type, "data": payload}))


def _message_payload(db: Session, msg: ChatMessage) -> dict:
    refreshed = db.scalar(
        select(ChatMessage)
        .where(ChatMessage.id == msg.id)
        .options(selectinload(ChatMessage.attachments))
    ) or msg
    author = get_user_by_id(db, refreshed.author_id)
    return cs.message_to_dict(refreshed, author)


@router.get("/dm-candidates")
def dm_candidates(request: Request, db: Session = Depends(get_db)):
    """Все активные пользователи для личного чата — доступно любой авторизованной роли."""
    me = require_user(request)
    my_id = str(me["id"])
    rows = db.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(joinedload(User.department))
        .order_by(User.display_name, User.login)
    ).all()
    result = []
    for u in rows:
        if str(u.id) == my_id:
            continue
        dept = u.department
        result.append(
            {
                "id": str(u.id),
                "login": u.login,
                "display_name": u.display_name,
                "job_title": u.job_title or None,
                "role": u.role,
                "department_id": str(u.department_id) if u.department_id else None,
                "department_name": dept.name if dept else None,
                "avatar_url": f"/api/profile/avatar/{u.id}" if u.avatar_path else None,
                "is_active": True,
            }
        )
    return result


@router.get("/channels")
def list_channels(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return cs.list_user_channels(db, uuid.UUID(user["id"]), role=user.get("role"))


@router.post("/channels/{channel_id}/read")
def mark_channel_read(channel_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    if not cs.user_can_access_channel(db, channel_id, uid, user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    result = cs.mark_channel_read(db, channel_id, uid, role=user.get("role"))
    db.commit()
    return result


@router.post("/channels/dm")
def create_dm(body: DmCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    me = uuid.UUID(user["id"])
    if body.user_id == me:
        raise HTTPException(status_code=400, detail="Нельзя создать личный чат с самим собой")
    target = db.get(User, body.user_id)
    if not target or not target.is_active:
        raise HTTPException(status_code=404, detail="Пользователь не найден или неактивен")
    ch = cs.get_or_create_dm(db, me, body.user_id)
    db.commit()
    return cs.channel_to_dict(ch, db, me)


# Типы сущностей с боковым чатом на карточке формы (должно совпадать с ensure_entity_channel).
ENTITY_CHAT_TYPES = frozenset({
    "request",
    "pr",
    "ncr",
    "project",
    "dwg",
    "rw",
    "mr",
    "dr",
    "ts",
    "ack",
    "redline",
    "ecp",
    "devcon",
    "ta",
})


@router.post("/entity/{entity_type}/{entity_id}")
def open_entity_chat(entity_type: str, entity_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    if entity_type not in ENTITY_CHAT_TYPES:
        raise HTTPException(status_code=404, detail="Неизвестный тип сущности")
    if not cs.user_can_access_entity_chat(db, entity_type, entity_id, user):
        raise HTTPException(status_code=403, detail="Нет доступа")
    try:
        ch = cs.ensure_entity_channel(db, entity_type, entity_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # Кто открыл карточку с правом просмотра — всегда участник чата (иначе «нет доступа» после создания канала).
    cs.ensure_member(db, ch.id, uuid.UUID(user["id"]))
    db.commit()
    return cs.channel_to_dict(ch, db, uuid.UUID(user["id"]))


@router.get("/channels/{channel_id}/messages")
def get_messages(
    channel_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    before: str | None = Query(default=None, description="ISO datetime: load history older than this"),
):
    user = require_user(request)
    if not cs.user_can_access_channel(db, channel_id, uuid.UUID(user["id"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    before_dt = None
    if before:
        raw = before.strip().replace("Z", "+00:00")
        try:
            before_dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Некорректный параметр before") from exc
    return cs.list_messages(db, channel_id, limit=limit, offset=offset, before=before_dt)


@router.post("/channels/{channel_id}/messages")
def post_message(
    channel_id: uuid.UUID,
    body: ChatMessageCreate,
    request: Request,
    db: Session = Depends(get_db),
    allow_empty: bool = Query(default=False),
):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    if not cs.user_can_access_channel(db, channel_id, uid, user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    ch = db.get(ChatChannel, channel_id)
    if ch and not cs.user_can_post_entity_channel(db, ch, user):
        raise HTTPException(status_code=403, detail="Нет права писать в этот чат")
    text = (body.body or "").strip()
    try:
        msg = cs.post_message(db, channel_id, uid, text, allow_empty=allow_empty)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    log_audit(
        db,
        request=request,
        actor=user,
        action="chat.message_sent",
        entity_type="chat",
        entity_id=str(channel_id),
        meta={"body": text[:100]},
    )
    db.commit()
    payload = _message_payload(db, msg)
    _schedule_broadcast(str(channel_id), "message", payload)
    return payload


@router.post("/channels/{channel_id}/messages/{message_id}/attachments")
async def upload_message_attachments(
    channel_id: uuid.UUID,
    message_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    files: list[UploadFile] = File(...),
):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    if not cs.user_can_access_channel(db, channel_id, uid, user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    ch = db.get(ChatChannel, channel_id)
    if ch and not cs.user_can_post_entity_channel(db, ch, user):
        raise HTTPException(status_code=403, detail="Нет права писать в этот чат")
    payload = cs.upload_message_attachments(db, user, channel_id, message_id, files)
    log_audit(
        db,
        request=request,
        actor=user,
        action="chat.attachment_uploaded",
        entity_type="chat",
        entity_id=str(channel_id),
        meta={"message_id": str(message_id), "count": len(files)},
    )
    db.commit()
    _schedule_broadcast(str(channel_id), "message_update", payload)
    return payload


@router.get("/channels/{channel_id}/messages/{message_id}/attachments/{attachment_id}")
def download_message_attachment(
    channel_id: uuid.UUID,
    message_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    if not cs.user_can_access_channel(db, channel_id, uuid.UUID(user["id"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    path, filename = cs.get_message_attachment(db, user, channel_id, message_id, attachment_id)
    mime, _ = mimetypes.guess_type(filename)
    return FileResponse(path, media_type=mime or "application/octet-stream", filename=safe_filename(filename))
