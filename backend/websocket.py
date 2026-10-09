from __future__ import annotations

import logging
import uuid

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from backend.auth import SESSION_COOKIE
from backend.db import SessionLocal
from backend.services import chat_service as cs
from backend.users import get_user_by_token, user_to_dict

logger = logging.getLogger("wiretech.ws")
CHAT_BODY_MAX_LENGTH = 10_000


class WsManager:
    def __init__(self) -> None:
        self.active: dict[str, list[WebSocket]] = {}

    async def connect(self, channel_id: str, ws: WebSocket) -> None:
        self.active.setdefault(channel_id, []).append(ws)

    def disconnect(self, channel_id: str, ws: WebSocket) -> None:
        if channel_id in self.active:
            self.active[channel_id] = [x for x in self.active[channel_id] if x != ws]

    async def broadcast(self, channel_id: str, message: dict) -> None:
        dead: list[WebSocket] = []
        for ws in self.active.get(channel_id, []):
            try:
                await ws.send_json(message)
            except Exception:
                logger.debug("ws_broadcast_failed", exc_info=True)
                dead.append(ws)
        for ws in dead:
            self.disconnect(channel_id, ws)


ws_manager = WsManager()


def _origin_allowed(websocket: WebSocket) -> bool:
    origin = (websocket.headers.get("origin") or "").strip()
    if not origin:
        # Native clients / same-origin upgrades without Origin are accepted.
        return True
    host = (websocket.headers.get("host") or "").split(":")[0].lower()
    try:
        from urllib.parse import urlparse

        parsed = urlparse(origin)
        return (parsed.hostname or "").lower() == host
    except Exception:
        return False


async def websocket_endpoint(websocket: WebSocket, channel_id: str) -> None:
    if not _origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    await websocket.accept()
    token = websocket.cookies.get(SESSION_COOKIE, "")
    db: Session = SessionLocal()
    user = None
    try:
        user_obj = get_user_by_token(db, token) if token else None
        user = user_to_dict(user_obj) if user_obj else None
        if not user:
            await websocket.close(code=4401)
            return
        try:
            cid = uuid.UUID(channel_id)
        except ValueError:
            await websocket.close(code=4400)
            return
        if not cs.user_can_access_channel(db, cid, uuid.UUID(user["id"]), user.get("role", "")):
            await websocket.close(code=4403)
            return
    finally:
        db.close()

    await ws_manager.connect(channel_id, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            body = (data.get("body") or "").strip()
            if not body:
                continue
            if len(body) > CHAT_BODY_MAX_LENGTH:
                await websocket.send_json(
                    {"type": "error", "detail": f"Сообщение длиннее {CHAT_BODY_MAX_LENGTH} символов"}
                )
                continue
            db = SessionLocal()
            try:
                try:
                    msg = cs.post_message(db, uuid.UUID(channel_id), uuid.UUID(user["id"]), body)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "detail": str(exc)})
                    db.rollback()
                    continue
                db.commit()
                from sqlalchemy.orm import selectinload
                from sqlalchemy import select
                from backend.models.orm import ChatMessage

                refreshed = db.scalar(
                    select(ChatMessage)
                    .where(ChatMessage.id == msg.id)
                    .options(selectinload(ChatMessage.attachments))
                ) or msg
                author = get_user_by_token(db, token)
                payload = cs.message_to_dict(refreshed, author)
                await ws_manager.broadcast(channel_id, {"type": "message", "data": payload})
            finally:
                db.close()
    except WebSocketDisconnect:
        ws_manager.disconnect(channel_id, websocket)
