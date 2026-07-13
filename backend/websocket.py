from __future__ import annotations

import uuid

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from backend.auth import SESSION_COOKIE
from backend.db import SessionLocal
from backend.services import chat_service as cs
from backend.users import get_user_by_token, user_to_dict


class WsManager:
    def __init__(self) -> None:
        self.active: dict[str, list[WebSocket]] = {}

    async def connect(self, channel_id: str, ws: WebSocket) -> None:
        self.active.setdefault(channel_id, []).append(ws)

    def disconnect(self, channel_id: str, ws: WebSocket) -> None:
        if channel_id in self.active:
            self.active[channel_id] = [x for x in self.active[channel_id] if x != ws]

    async def broadcast(self, channel_id: str, message: dict) -> None:
        for ws in self.active.get(channel_id, []):
            try:
                await ws.send_json(message)
            except Exception:
                pass


ws_manager = WsManager()


async def websocket_endpoint(websocket: WebSocket, channel_id: str) -> None:
    await websocket.accept()
    token = websocket.cookies.get(SESSION_COOKIE, "")
    if not token:
        token = websocket.query_params.get("token", "")  # Temporary legacy fallback.
    db: Session = SessionLocal()
    user_obj = None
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
            db = SessionLocal()
            try:
                msg = cs.post_message(db, uuid.UUID(channel_id), uuid.UUID(user["id"]), body)
                db.commit()
                author = get_user_by_token(db, token)
                payload = cs.message_to_dict(msg, author)
                await ws_manager.broadcast(channel_id, {"type": "message", "data": payload})
            finally:
                db.close()
    except WebSocketDisconnect:
        ws_manager.disconnect(channel_id, websocket)
