from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from backend.login_security import client_ip
from backend.models.orm import AuditEvent


def log_audit(
    db: Session,
    *,
    request: Request | None,
    actor: dict[str, Any] | None,
    action: str,
    entity_type: str,
    entity_id: str,
    before: dict | None = None,
    after: dict | None = None,
    meta: dict | None = None,
) -> AuditEvent:
    actor_id = None
    actor_login = None
    actor_role = None
    if actor and actor.get("id") not in {"local", "anonymous"}:
        try:
            actor_id = uuid.UUID(actor["id"])
        except ValueError:
            actor_id = None
        actor_login = actor.get("login")
        actor_role = actor.get("role")

    ip = None
    user_agent = None
    if request is not None:
        ip = client_ip(request)
        user_agent = request.headers.get("User-Agent")

    event = AuditEvent(
        actor_id=actor_id,
        actor_login=actor_login,
        actor_role=actor_role,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_json=before,
        after_json=after,
        ip=ip,
        user_agent=user_agent,
        meta_json=meta,
    )
    db.add(event)
    db.flush()
    return event
