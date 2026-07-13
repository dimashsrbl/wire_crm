from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.access import require_request_access
from backend.auth import require_user
from backend.db import get_db
from backend.integration.ai_client import AiPlatformClient
from backend.models.orm import Request as RequestModel
from backend.schemas.api import AiAskRequest

router = APIRouter(prefix="/api/integration", tags=["integration"])


@router.get("/health")
async def integration_health():
    client = AiPlatformClient()
    return await client.health()


@router.get("/docs")
async def integration_docs(request: Request):
    require_user(request)
    client = AiPlatformClient()
    return await client.list_docs()


@router.post("/ai/ask")
async def ai_ask(body: AiAskRequest, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    context = {}
    if body.request_id:
        req = db.scalar(select(RequestModel).where(RequestModel.number == body.request_id))
        if not req:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        require_request_access(db, user, req)
        context = {
            "request_id": req.number,
            "request_title": req.title,
            "status": req.status,
        }
    client = AiPlatformClient()
    result = await client.ask(body.question, context)
    log_audit(
        db,
        request=request,
        actor=user,
        action="integration.ai_query",
        entity_type="request",
        entity_id=body.request_id or "general",
        meta={"question": body.question[:200]},
    )
    db.commit()
    return result
