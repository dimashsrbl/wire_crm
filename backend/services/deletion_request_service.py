"""Запросы на удаление документов: пользователь просит, админ одобряет или отклоняет."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.audit import log_audit
from backend.models.orm import DocumentDeletionRequest, User
from backend.services.entity_history_service import _assert_can_view
from backend.services.notification_service import notify
from backend.user_names import user_name_fields

ENTITY_TYPES = frozenset({"pr", "ncr", "mr", "dr", "dwg", "rw", "wh", "request"})

TYPE_LABELS = {
    "pr": "PR",
    "ncr": "NCR",
    "mr": "ПЗ",
    "dr": "ЗР КТД",
    "dwg": "Чертёж",
    "rw": "Rework",
    "wh": "Склад",
    "request": "Заявка",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "login": user.login,
    }


def _normalize_entity_type(entity_type: str) -> str:
    et = (entity_type or "").strip().lower()
    if et not in ENTITY_TYPES:
        raise HTTPException(status_code=400, detail=f"entity_type: {', '.join(sorted(ENTITY_TYPES))}")
    return et


def _normalize_entity_id(entity_id: str) -> str:
    raw = (entity_id or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Укажите документ")
    if len(raw) > 64:
        raise HTTPException(status_code=400, detail="Некорректный идентификатор")
    return raw


def _entity_label(db: Session, entity_type: str, entity_id: str) -> str:
    et = entity_type
    eid = entity_id
    if et == "pr":
        from backend.services.pr_service import _get_pr

        row = _get_pr(db, uuid.UUID(eid))
        return row.display_number or f"P-{row.number}"
    if et == "ncr":
        from backend.services.ncr_service import _get

        row = _get(db, uuid.UUID(eid))
        return row.display_number
    if et == "mr":
        from backend.services.mr_service import _load_mr

        row = _load_mr(db, uuid.UUID(eid))
        return row.number
    if et == "dr":
        from backend.services.dr_service import _load_dr

        row = _load_dr(db, uuid.UUID(eid))
        return row.number
    if et == "dwg":
        from backend.services.dwg_service import _load as _load_dwg

        row = _load_dwg(db, uuid.UUID(eid))
        return row.number
    if et == "rw":
        from backend.services.rw_service import _load_rw

        row = _load_rw(db, uuid.UUID(eid))
        return row.number
    if et == "wh":
        from backend.services.wh_service import _load

        row = _load(db, uuid.UUID(eid))
        return row.number
    if et == "request":
        from backend.services.entity_history_service import _get_request_by_ref

        row = _get_request_by_ref(db, eid)
        return row.number
    return eid


def _entity_link(entity_type: str, entity_id: str) -> str:
    if entity_type == "request":
        return f"#request/{entity_id}"
    return f"#{entity_type}/{entity_id}"


def _dict(row: DocumentDeletionRequest) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "entity_type": row.entity_type,
        "entity_type_label": TYPE_LABELS.get(row.entity_type, row.entity_type),
        "entity_id": row.entity_id,
        "entity_label": row.entity_label or row.entity_id,
        "entity_link": _entity_link(row.entity_type, row.entity_id),
        "comment": row.comment or "",
        "status": row.status,
        "requester": _user_brief(row.requester),
        "decided_by": _user_brief(row.decided_by),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decision_comment": row.decision_comment or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _load(db: Session, req_id: uuid.UUID) -> DocumentDeletionRequest:
    row = db.scalar(
        select(DocumentDeletionRequest)
        .where(DocumentDeletionRequest.id == req_id)
        .options(
            joinedload(DocumentDeletionRequest.requester),
            joinedload(DocumentDeletionRequest.decided_by),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запрос не найден")
    return row


def _admin_users(db: Session) -> list[User]:
    return list(
        db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))).all()
    )


def pending_for_entity(db: Session, entity_type: str, entity_id: str) -> DocumentDeletionRequest | None:
    return db.scalar(
        select(DocumentDeletionRequest).where(
            DocumentDeletionRequest.entity_type == entity_type,
            DocumentDeletionRequest.entity_id == entity_id,
            DocumentDeletionRequest.status == "pending",
        )
    )


def _pending_for_entity(db: Session, entity_type: str, entity_id: str) -> DocumentDeletionRequest | None:
    return pending_for_entity(db, entity_type, entity_id)


def can_request_deletion(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> bool:
    if user.get("role") == "admin":
        return False
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    try:
        _assert_can_view(db, user, et, eid)
    except HTTPException:
        return False
    if _pending_for_entity(db, et, eid):
        return False
    from backend.services.edit_request_service import pending_for_entity as pending_edit

    if pending_edit(db, et, eid):
        return False
    return True


def deletion_flags(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> dict[str, Any]:
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    pending = _pending_for_entity(db, et, eid)
    return {
        "can_request_deletion": can_request_deletion(db, user, et, eid),
        "pending_deletion_request": bool(pending),
        "pending_deletion_request_id": str(pending.id) if pending else None,
    }


def list_for_entity(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> list[dict[str, Any]]:
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    _assert_can_view(db, user, et, eid)
    rows = db.scalars(
        select(DocumentDeletionRequest)
        .where(
            DocumentDeletionRequest.entity_type == et,
            DocumentDeletionRequest.entity_id == eid,
        )
        .options(
            joinedload(DocumentDeletionRequest.requester),
            joinedload(DocumentDeletionRequest.decided_by),
        )
        .order_by(DocumentDeletionRequest.created_at.desc())
    ).all()
    return [_dict(r) for r in rows]


def list_admin(db: Session, user: dict[str, Any], status: str | None = "pending") -> list[dict[str, Any]]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    q = select(DocumentDeletionRequest).options(
        joinedload(DocumentDeletionRequest.requester),
        joinedload(DocumentDeletionRequest.decided_by),
    )
    if status and status != "all":
        q = q.where(DocumentDeletionRequest.status == status)
    q = q.order_by(DocumentDeletionRequest.created_at.desc())
    return [_dict(r) for r in db.scalars(q).all()]


def _notify_admins(
    db: Session,
    user: dict[str, Any],
    *,
    label: str,
    type_label: str,
    who: str,
    req_id: uuid.UUID,
) -> None:
    admins = _admin_users(db)
    recipients = [a for a in admins if str(a.id) != user["id"]]
    if not recipients:
        recipients = admins
    for admin in recipients:
        is_self = str(admin.id) == user["id"]
        notify(
            db,
            user_id=admin.id,
            ntype="deletion_request",
            title=f"{type_label} {label}: запрос на удаление",
            body=(
                f"Запрос на удаление ожидает решения в разделе «Удаления»."
                if is_self
                else f"{who} просит удалить {type_label} {label}."
            ),
            entity_type="deletion_request",
            entity_id=str(req_id),
        )


def create(
    db: Session,
    user: dict[str, Any],
    *,
    entity_type: str,
    entity_id: str,
    comment: str,
    http_request: Request | None = None,
) -> dict[str, Any]:
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    _assert_can_view(db, user, et, eid)
    if user.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Администратор удаляет документ напрямую")
    if _pending_for_entity(db, et, eid):
        raise HTTPException(status_code=400, detail="По этому документу уже есть запрос на удаление")
    from backend.services.edit_request_service import pending_for_entity as pending_edit

    if pending_edit(db, et, eid):
        raise HTTPException(status_code=400, detail="По документу уже есть запрос на редактирование")
    label = _entity_label(db, et, eid)
    row = DocumentDeletionRequest(
        entity_type=et,
        entity_id=eid,
        entity_label=label[:256],
        requester_id=uuid.UUID(user["id"]),
        comment=(comment or "").strip()[:4000] or None,
        status="pending",
    )
    db.add(row)
    db.flush()
    if http_request is not None:
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="deletion_request.created",
            entity_type=et,
            entity_id=eid,
            after={"label": label, "request_id": str(row.id)},
        )
    who = user.get("display_name") or user.get("login") or ""
    _notify_admins(
        db,
        user,
        label=label,
        type_label=TYPE_LABELS.get(et, et),
        who=who,
        req_id=row.id,
    )
    db.commit()
    return _dict(_load(db, row.id))


def _execute_delete(
    db: Session,
    user: dict[str, Any],
    row: DocumentDeletionRequest,
    http_request: Request | None,
) -> None:
    et = row.entity_type
    eid = row.entity_id
    if et == "pr":
        from backend.services import pr_service as prs

        prs.delete_pr(db, user, uuid.UUID(eid), http_request)
        return
    if et == "request":
        from backend.services.entity_history_service import _get_request_by_ref
        from backend.services import request_service as rs

        req = _get_request_by_ref(db, eid)
        if http_request is None:
            raise HTTPException(status_code=500, detail="Нет HTTP-запроса для аудита")
        rs.delete_request(db, user, req, http_request)
        return
    from backend.services import admin_document_service as ads

    ads.delete_document(db, user, et, uuid.UUID(eid), http_request)


def decide(
    db: Session,
    user: dict[str, Any],
    req_id: uuid.UUID,
    *,
    decision: str,
    comment: str,
    http_request: Request | None = None,
) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    row = _load(db, req_id)
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="Запрос уже рассмотрен")
    decision = (decision or "").strip()
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Нужно одобрить или отклонить")
    label = row.entity_label or row.entity_id
    type_label = TYPE_LABELS.get(row.entity_type, row.entity_type)
    if decision == "approved":
        if http_request is not None:
            log_audit(
                db,
                request=http_request,
                actor=user,
                action="deletion_request.approved",
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                before={"label": label, "request_id": str(row.id)},
            )
        _execute_delete(db, user, row, http_request)
        row.status = "approved"
    else:
        row.status = "rejected"
        if http_request is not None:
            log_audit(
                db,
                request=http_request,
                actor=user,
                action="deletion_request.rejected",
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                before={"label": label, "request_id": str(row.id)},
            )
    row.decided_by_id = uuid.UUID(user["id"])
    row.decided_at = _now()
    row.decision_comment = (comment or "").strip()[:4000] or None
    ok = decision == "approved"
    notify(
        db,
        user_id=row.requester_id,
        ntype="deletion_approved" if ok else "deletion_rejected",
        title=f"{type_label} {label}: удаление {'одобрено' if ok else 'отклонено'}",
        body=(
            f"Документ {'удалён' if ok else 'не удалён'}."
            + (f" {row.decision_comment}" if row.decision_comment else "")
        ),
        entity_type=row.entity_type,
        entity_id=row.entity_id,
    )
    db.commit()
    return _dict(_load(db, row.id))
