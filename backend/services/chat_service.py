from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import ChatChannel, ChatMember, ChatMessage, User
from backend.services.profile_service import avatar_url_for


def channel_to_dict(ch: ChatChannel, db: Session) -> dict[str, Any]:
    member_count = len(ch.members) if ch.members else db.scalar(
        select(ChatMember).where(ChatMember.channel_id == ch.id)
    )
    return {
        "id": str(ch.id),
        "type": ch.type,
        "name": ch.name,
        "department_id": str(ch.department_id) if ch.department_id else None,
        "request_id": str(ch.request_id) if ch.request_id else None,
        "created_at": ch.created_at.isoformat() if ch.created_at else None,
        "member_count": member_count if isinstance(member_count, int) else len(ch.members or []),
    }


def message_to_dict(msg: ChatMessage, author: User | None = None) -> dict[str, Any]:
    dept_name = author.department.name if author and author.department else None
    return {
        "id": str(msg.id),
        "channel_id": str(msg.channel_id),
        "author_id": str(msg.author_id),
        "author_name": author.display_name if author else None,
        "author_job_title": author.job_title if author and author.job_title else None,
        "author_department": dept_name,
        "author_avatar_url": avatar_url_for(author),
        "body": msg.body,
        "created_at": msg.created_at.isoformat() if msg.created_at else None,
        "edited_at": msg.edited_at.isoformat() if msg.edited_at else None,
    }


def ensure_member(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID) -> None:
    exists = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == user_id)
    )
    if not exists:
        db.add(ChatMember(channel_id=channel_id, user_id=user_id))
        db.flush()


def get_or_create_dm(db: Session, user_a: uuid.UUID, user_b: uuid.UUID) -> ChatChannel:
    channels = db.scalars(select(ChatChannel).where(ChatChannel.type == "dm")).all()
    for ch in channels:
        ids = {m.user_id for m in ch.members}
        if ids == {user_a, user_b}:
            return ch

    u1 = db.get(User, user_a)
    u2 = db.get(User, user_b)
    name = f"DM: {u1.display_name if u1 else user_a} & {u2.display_name if u2 else user_b}"
    ch = ChatChannel(type="dm", name=name)
    db.add(ch)
    db.flush()
    db.add(ChatMember(channel_id=ch.id, user_id=user_a))
    db.add(ChatMember(channel_id=ch.id, user_id=user_b))
    db.flush()
    return ch


def create_request_channel(db: Session, request_id: uuid.UUID, number: str, member_ids: list[uuid.UUID]) -> ChatChannel:
    existing = db.scalar(select(ChatChannel).where(ChatChannel.request_id == request_id))
    if existing:
        return existing
    ch = ChatChannel(type="request", name=f"Заявка {number}", request_id=request_id)
    db.add(ch)
    db.flush()
    for uid in set(member_ids):
        db.add(ChatMember(channel_id=ch.id, user_id=uid))
    db.flush()
    return ch


def list_user_channels(db: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    member_rows = db.scalars(select(ChatMember).where(ChatMember.user_id == user_id)).all()
    channel_ids = [m.channel_id for m in member_rows]
    if not channel_ids:
        return []
    channels = db.scalars(select(ChatChannel).where(ChatChannel.id.in_(channel_ids))).all()
    return [channel_to_dict(ch, db) for ch in channels]


def post_message(db: Session, channel_id: uuid.UUID, author_id: uuid.UUID, body: str) -> ChatMessage:
    msg = ChatMessage(channel_id=channel_id, author_id=author_id, body=body.strip())
    db.add(msg)
    db.flush()
    return msg


def list_messages(
    db: Session, channel_id: uuid.UUID, limit: int = 100, offset: int = 0
) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.channel_id == channel_id)
        .order_by(ChatMessage.created_at.asc())
        .offset(offset)
        .limit(limit)
    ).all()
    result = []
    for msg in rows:
        author = db.get(User, msg.author_id)
        if author and author.department_id and not author.department:
            db.refresh(author, ["department"])
        result.append(message_to_dict(msg, author))
    return result


def user_can_access_channel(db: Session, channel_id: uuid.UUID, user_id: uuid.UUID, role: str) -> bool:
    if role in {"admin", "management"}:
        ch = db.get(ChatChannel, channel_id)
        if ch and ch.type == "general":
            return True
    row = db.scalar(
        select(ChatMember).where(ChatMember.channel_id == channel_id, ChatMember.user_id == user_id)
    )
    if row:
        return True
    ch = db.get(ChatChannel, channel_id)
    if ch and ch.type in {"general", "department"}:
        if ch.type == "general":
            return True
        if ch.type == "department" and role in {"management", "admin"}:
            return True
    return False
