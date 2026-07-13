from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import ChatMessageCreate, DmCreate
from backend.services import chat_service as cs

router = APIRouter(prefix="/api/chats", tags=["chats"])


@router.get("/channels")
def list_channels(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return cs.list_user_channels(db, uuid.UUID(user["id"]))


@router.post("/channels/dm")
def create_dm(body: DmCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    ch = cs.get_or_create_dm(db, uuid.UUID(user["id"]), body.user_id)
    db.commit()
    return cs.channel_to_dict(ch, db)


@router.get("/channels/{channel_id}/messages")
def get_messages(
    channel_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    user = require_user(request)
    if not cs.user_can_access_channel(db, channel_id, uuid.UUID(user["id"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    return cs.list_messages(db, channel_id, limit=limit, offset=offset)


@router.post("/channels/{channel_id}/messages")
def post_message(channel_id: uuid.UUID, body: ChatMessageCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    uid = uuid.UUID(user["id"])
    if not cs.user_can_access_channel(db, channel_id, uid, user.get("role", "")):
        raise HTTPException(status_code=403, detail="Нет доступа к каналу")
    msg = cs.post_message(db, channel_id, uid, body.body)
    log_audit(
        db,
        request=request,
        actor=user,
        action="chat.message_sent",
        entity_type="chat",
        entity_id=str(channel_id),
        meta={"body": body.body[:100]},
    )
    db.commit()
    from backend.users import get_user_by_id

    author = get_user_by_id(db, uid)
    return cs.message_to_dict(msg, author)
