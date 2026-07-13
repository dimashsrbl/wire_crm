from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.access import can_view_request
from backend.auth import is_management
from backend.models.orm import (
    Department,
    Request,
    RequestAttachment,
    RequestComment,
    RequestStage,
    RequestStageAttachment,
    RequestStageComment,
    RequestStatusHistory,
    RequestType,
    User,
)


def _require_archive_access(user: dict[str, Any]) -> None:
    if not is_management(user):
        raise HTTPException(status_code=403, detail="Архив доступен руководству и администратору")


def list_archive_requests(
    db: Session,
    user: dict[str, Any],
    *,
    q: str | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    _require_archive_access(user)
    query = select(Request).order_by(Request.updated_at.desc())
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Request.number.ilike(like), Request.title.ilike(like)))
    if status:
        query = query.where(Request.status == status)
    if department_id:
        query = query.where(Request.target_department_id == department_id)

    count_q = select(func.count()).select_from(Request)
    if q:
        like = f"%{q.strip()}%"
        count_q = count_q.where(or_(Request.number.ilike(like), Request.title.ilike(like)))
    if status:
        count_q = count_q.where(Request.status == status)
    if department_id:
        count_q = count_q.where(Request.target_department_id == department_id)
    total = db.scalar(count_q) or 0

    rows = db.scalars(query.offset(offset).limit(min(limit, 200))).all()

    items = []
    for req in rows:
        initiator = db.get(User, req.initiator_id)
        assignee = db.get(User, req.assignee_id) if req.assignee_id else None
        dept = db.get(Department, req.target_department_id)
        rt = db.get(RequestType, req.type_id)
        comments_n = db.scalar(select(func.count()).select_from(RequestComment).where(RequestComment.request_id == req.id)) or 0
        attachments_n = db.scalar(select(func.count()).select_from(RequestAttachment).where(RequestAttachment.request_id == req.id)) or 0
        stages_n = db.scalar(select(func.count()).select_from(RequestStage).where(RequestStage.request_id == req.id)) or 0
        items.append(
            {
                "id": str(req.id),
                "number": req.number,
                "title": req.title,
                "status": req.status,
                "priority": req.priority,
                "initiator_name": initiator.display_name if initiator else None,
                "assignee_name": assignee.display_name if assignee else None,
                "department_name": dept.name if dept else None,
                "type_name": rt.name if rt else None,
                "overdue": req.overdue,
                "escalated": req.escalated,
                "created_at": req.created_at.isoformat() if req.created_at else None,
                "updated_at": req.updated_at.isoformat() if req.updated_at else None,
                "closed_at": req.closed_at.isoformat() if req.closed_at else None,
                "comments_count": comments_n,
                "attachments_count": attachments_n,
                "stages_count": stages_n,
            }
        )
    return {"total": total, "items": items}


def _event(
    *,
    at: datetime | None,
    kind: str,
    title: str,
    body: str = "",
    actor_name: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "at": at.isoformat() if at else None,
        "kind": kind,
        "title": title,
        "body": body,
        "actor_name": actor_name,
        "meta": meta or {},
    }


def get_request_timeline(db: Session, user: dict[str, Any], req: Request) -> list[dict[str, Any]]:
    _require_archive_access(user)
    if not can_view_request(db, user, req):
        raise HTTPException(status_code=403, detail="Нет доступа к заявке")

    events: list[dict[str, Any]] = []
    initiator = db.get(User, req.initiator_id)
    events.append(
        _event(
            at=req.created_at,
            kind="created",
            title="Заявка создана",
            body=req.title,
            actor_name=initiator.display_name if initiator else None,
        )
    )

    for h in db.scalars(
        select(RequestStatusHistory).where(RequestStatusHistory.request_id == req.id).order_by(RequestStatusHistory.created_at)
    ).all():
        actor = db.get(User, h.actor_id)
        label_from = h.from_status or "—"
        label_to = h.to_status
        events.append(
            _event(
                at=h.created_at,
                kind="status",
                title=f"Статус: {label_from} → {label_to}",
                body=h.comment or "",
                actor_name=actor.display_name if actor else None,
                meta={"from_status": h.from_status, "to_status": h.to_status},
            )
        )

    for c in db.scalars(
        select(RequestComment).where(RequestComment.request_id == req.id).order_by(RequestComment.created_at)
    ).all():
        author = db.get(User, c.author_id)
        events.append(
            _event(
                at=c.created_at,
                kind="comment_system" if c.is_system else "comment",
                title="Системное сообщение" if c.is_system else "Комментарий",
                body=c.body,
                actor_name=author.display_name if author else ("Система" if c.is_system else None),
            )
        )

    for att in db.scalars(
        select(RequestAttachment).where(RequestAttachment.request_id == req.id).order_by(RequestAttachment.created_at)
    ).all():
        uploader = db.get(User, att.uploaded_by)
        events.append(
            _event(
                at=att.created_at,
                kind="attachment",
                title="Файл к заявке",
                body=att.filename,
                actor_name=uploader.display_name if uploader else None,
                meta={"attachment_id": str(att.id), "mime": att.mime, "size": att.size, "is_image": att.mime.startswith("image/")},
            )
        )

    stages = db.scalars(
        select(RequestStage).where(RequestStage.request_id == req.id).order_by(RequestStage.sort_order, RequestStage.created_at)
    ).all()
    for stage in stages:
        creator = db.get(User, stage.created_by)
        events.append(
            _event(
                at=stage.created_at,
                kind="stage",
                title=f"Этап: {stage.title}",
                body=stage.description or "",
                actor_name=creator.display_name if creator else None,
                meta={"stage_id": str(stage.id), "stage_status": stage.status},
            )
        )
        if stage.delegated_request_id:
            delegated = db.get(Request, stage.delegated_request_id)
            if delegated:
                dept = db.get(Department, delegated.target_department_id)
                events.append(
                    _event(
                        at=delegated.created_at,
                        kind="stage_delegation",
                        title=f"Делегирование этапа «{stage.title}»",
                        body=f"{delegated.number} · {delegated.title} → {dept.name if dept else 'отдел'}",
                        actor_name=creator.display_name if creator else None,
                        meta={
                            "stage_id": str(stage.id),
                            "delegated_number": delegated.number,
                            "delegated_status": delegated.status,
                        },
                    )
                )
        if stage.completed_at:
            events.append(
                _event(
                    at=stage.completed_at,
                    kind="stage_done",
                    title=f"Этап завершён: {stage.title}",
                    actor_name=creator.display_name if creator else None,
                    meta={"stage_id": str(stage.id)},
                )
            )
        for sc in db.scalars(
            select(RequestStageComment).where(RequestStageComment.stage_id == stage.id).order_by(RequestStageComment.created_at)
        ).all():
            author = db.get(User, sc.author_id)
            events.append(
                _event(
                    at=sc.created_at,
                    kind="stage_comment",
                    title=f"Комментарий к этапу «{stage.title}»",
                    body=sc.body,
                    actor_name=author.display_name if author else None,
                    meta={"stage_id": str(stage.id)},
                )
            )
        for sa in db.scalars(
            select(RequestStageAttachment).where(RequestStageAttachment.stage_id == stage.id).order_by(RequestStageAttachment.created_at)
        ).all():
            uploader = db.get(User, sa.uploaded_by)
            events.append(
                _event(
                    at=sa.created_at,
                    kind="stage_attachment",
                    title=f"Файл к этапу «{stage.title}»",
                    body=sa.filename,
                    actor_name=uploader.display_name if uploader else None,
                    meta={
                        "stage_id": str(stage.id),
                        "attachment_id": str(sa.id),
                        "mime": sa.mime,
                        "size": sa.size,
                        "is_image": sa.mime.startswith("image/"),
                    },
                )
            )

    if req.closed_at:
        events.append(
            _event(
                at=req.closed_at,
                kind="closed",
                title="Заявка закрыта",
                body=req.number,
            )
        )

    events.sort(key=lambda e: e["at"] or "")
    return events


def get_activity_feed(db: Session, user: dict[str, Any], *, limit: int = 80) -> list[dict[str, Any]]:
    _require_archive_access(user)
    feed: list[dict[str, Any]] = []

    recent_requests = db.scalars(select(Request).order_by(Request.updated_at.desc()).limit(40)).all()
    req_map = {r.id: r for r in recent_requests}

    if not req_map:
        return []

    req_ids = list(req_map.keys())

    for c in db.scalars(
        select(RequestComment)
        .where(RequestComment.request_id.in_(req_ids), RequestComment.is_system.is_(False))
        .order_by(RequestComment.created_at.desc())
        .limit(limit)
    ).all():
        req = req_map.get(c.request_id)
        if not req:
            continue
        author = db.get(User, c.author_id)
        feed.append(
            {
                "at": c.created_at.isoformat() if c.created_at else None,
                "kind": "comment",
                "request_number": req.number,
                "request_title": req.title,
                "title": "Новый комментарий",
                "body": c.body[:200],
                "actor_name": author.display_name if author else None,
            }
        )

    for h in db.scalars(
        select(RequestStatusHistory).where(RequestStatusHistory.request_id.in_(req_ids)).order_by(RequestStatusHistory.created_at.desc()).limit(limit)
    ).all():
        req = req_map.get(h.request_id)
        if not req:
            continue
        actor = db.get(User, h.actor_id)
        feed.append(
            {
                "at": h.created_at.isoformat() if h.created_at else None,
                "kind": "status",
                "request_number": req.number,
                "request_title": req.title,
                "title": f"{h.from_status or '—'} → {h.to_status}",
                "body": h.comment or "",
                "actor_name": actor.display_name if actor else None,
            }
        )

    feed.sort(key=lambda e: e["at"] or "", reverse=True)
    return feed[:limit]
