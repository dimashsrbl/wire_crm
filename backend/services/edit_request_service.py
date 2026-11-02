"""Запросы на редактирование документов: инициатор просит, админ одобряет — цикл согласования начинается заново."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.audit import log_audit
from backend.models.orm import DocumentEditRequest, User
from backend.services.entity_history_service import _assert_can_view
from backend.services.notification_service import notify
from backend.user_names import user_name_fields

ENTITY_TYPES = frozenset({"ncr", "dr", "mr", "dwg", "rw"})

TYPE_LABELS = {
    "ncr": "NCR",
    "dr": "ЗР КТД",
    "mr": "ПЗ",
    "dwg": "Чертёж",
    "rw": "Rework",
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
    if et == "ncr":
        from backend.services.ncr_service import _get

        row = _get(db, uuid.UUID(eid))
        return row.display_number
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
    if et == "mr":
        from backend.services.mr_service import _load_mr

        row = _load_mr(db, uuid.UUID(eid))
        return row.number
    return eid


def _entity_link(entity_type: str, entity_id: str) -> str:
    return f"#{entity_type}/{entity_id}"


def _load_entity(db: Session, entity_type: str, entity_id: str) -> Any:
    eid = uuid.UUID(entity_id)
    if entity_type == "ncr":
        from backend.services.ncr_service import _get

        return _get(db, eid)
    if entity_type == "dr":
        from backend.services.dr_service import _load_dr

        return _load_dr(db, eid)
    if entity_type == "dwg":
        from backend.services.dwg_service import _load as _load_dwg

        return _load_dwg(db, eid)
    if entity_type == "rw":
        from backend.services.rw_service import _load_rw

        return _load_rw(db, eid)
    if entity_type == "mr":
        from backend.services.mr_service import _load_mr

        return _load_mr(db, eid)
    raise HTTPException(status_code=400, detail="Неподдерживаемый тип документа")


def _entity_creator_id(row: Any) -> uuid.UUID:
    return row.creator_id


def _entity_status(row: Any, entity_type: str) -> str:
    return row.status


def _is_dr_responsible_edit_req(row: DocumentEditRequest) -> bool:
    return row.entity_type == "dr" and row.assigned_approver_id is not None


def _dict(row: DocumentEditRequest) -> dict[str, Any]:
    approver = _user_brief(row.assigned_approver) if row.assigned_approver_id else None
    return {
        "id": str(row.id),
        "entity_type": row.entity_type,
        "entity_type_label": TYPE_LABELS.get(row.entity_type, row.entity_type),
        "entity_id": row.entity_id,
        "entity_label": row.entity_label or row.entity_id,
        "entity_link": _entity_link(row.entity_type, row.entity_id),
        "comment": row.comment or "",
        "status": row.status,
        "previous_status": row.previous_status or "",
        "requester": _user_brief(row.requester),
        "assigned_approver": approver,
        "routes_to_approver": bool(row.assigned_approver_id),
        "decided_by": _user_brief(row.decided_by),
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decision_comment": row.decision_comment or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _load(db: Session, req_id: uuid.UUID) -> DocumentEditRequest:
    row = db.scalar(
        select(DocumentEditRequest)
        .where(DocumentEditRequest.id == req_id)
        .options(
            joinedload(DocumentEditRequest.requester),
            joinedload(DocumentEditRequest.decided_by),
            joinedload(DocumentEditRequest.assigned_approver),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запрос не найден")
    return row


def _admin_users(db: Session) -> list[User]:
    return list(
        db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))).all()
    )


def pending_for_entity(db: Session, entity_type: str, entity_id: str) -> DocumentEditRequest | None:
    return db.scalar(
        select(DocumentEditRequest).where(
            DocumentEditRequest.entity_type == entity_type,
            DocumentEditRequest.entity_id == entity_id,
            DocumentEditRequest.status == "pending",
        )
    )


def _pending_deletion_for_entity(db: Session, entity_type: str, entity_id: str) -> bool:
    from backend.services.deletion_request_service import pending_for_entity as pending_deletion

    return pending_deletion(db, entity_type, entity_id) is not None


def _will_restart_approval_on_edit(db: Session, user: dict[str, Any], entity_type: str, row: Any) -> bool:
    if entity_type == "dr":
        from backend.services.dr_service import dr_has_approved_steps, dr_responsible_can_request_pdf_edit

        if dr_responsible_can_request_pdf_edit(db, user, row):
            return False
        return dr_has_approved_steps(row)
    if entity_type == "mr":
        from backend.services.mr_service import mr_has_approved_steps

        return mr_has_approved_steps(row)
    return entity_type in {"dwg", "rw"}


def _can_entity_request_edit(db: Session, user: dict[str, Any], entity_type: str, row: Any) -> bool:
    uid = uuid.UUID(user["id"])
    status = _entity_status(row, entity_type)
    if status == "closed":
        return False
    if entity_type in {"dr", "mr", "dwg", "rw"} and status == "draft":
        return False
    if getattr(row, "initiator_edit_unlocked_at", None) is not None:
        return False
    if getattr(row, "responsible_edit_unlocked_at", None) is not None:
        return False
    if entity_type == "dr":
        from backend.services.dr_service import dr_responsible_can_request_pdf_edit

        if dr_responsible_can_request_pdf_edit(db, user, row):
            return True
        if _entity_creator_id(row) == uid:
            return True
        from backend.services import ncr_service as ncr_svc

        return ncr_svc.is_tech_user_id(db, uid)
    if entity_type == "mr":
        if _entity_creator_id(row) == uid or getattr(row, "assignee_id", None) == uid:
            return True
        from backend.services import ncr_service as ncr_svc

        return ncr_svc.is_tech_user_id(db, uid)
    if entity_type == "dwg":
        from backend.services.dwg_service import tech_already_approved

        if tech_already_approved(row):
            return False
    if _entity_creator_id(row) != uid:
        return False
    return True


def can_request_edit(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> bool:
    if user.get("role") == "admin":
        return False
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    try:
        _assert_can_view(db, user, et, eid)
    except HTTPException:
        return False
    if pending_for_entity(db, et, eid):
        return False
    if _pending_deletion_for_entity(db, et, eid):
        return False
    row = _load_entity(db, et, eid)
    return _can_entity_request_edit(db, user, et, row)


def _can_decide_edit_request(user: dict[str, Any], row: DocumentEditRequest) -> bool:
    if row.status != "pending":
        return False
    if user.get("role") == "admin":
        return True
    if row.assigned_approver_id and str(row.assigned_approver_id) == user.get("id"):
        return True
    return False


def edit_flags(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> dict[str, Any]:
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    pending = pending_for_entity(db, et, eid)
    will_restart = False
    routes_to_approver = False
    try:
        row = _load_entity(db, et, eid)
        will_restart = _will_restart_approval_on_edit(db, user, et, row)
        routes_to_approver = et == "dr" and dr_responsible_would_route_to_lead(db, user, row)
    except HTTPException:
        pass
    return {
        "can_request_edit": can_request_edit(db, user, et, eid),
        "pending_edit_request": bool(pending),
        "pending_edit_request_id": str(pending.id) if pending else None,
        "can_decide_edit_request": _can_decide_edit_request(user, pending) if pending else False,
        "routes_to_approver": routes_to_approver or bool(getattr(pending, "assigned_approver_id", None)),
        "will_restart_approval": will_restart,
    }


def dr_responsible_would_route_to_lead(db: Session, user: dict[str, Any], row: Any) -> bool:
    from backend.services.dr_service import dr_responsible_can_request_pdf_edit

    return dr_responsible_can_request_pdf_edit(db, user, row)


def _annotate_dwg_edit(db: Session, row: DocumentEditRequest, payload: dict[str, Any]) -> dict[str, Any]:
    if row.entity_type != "dwg" or row.status != "pending":
        return payload
    try:
        entity = _load_entity(db, "dwg", row.entity_id)
    except HTTPException:
        return payload
    from backend.services.dwg_service import edit_apply_block_reason

    reason = edit_apply_block_reason(entity)
    if reason:
        payload["apply_blocked_reason"] = reason
    return payload


def list_for_entity(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> list[dict[str, Any]]:
    et = _normalize_entity_type(entity_type)
    eid = _normalize_entity_id(entity_id)
    _assert_can_view(db, user, et, eid)
    rows = db.scalars(
        select(DocumentEditRequest)
        .where(
            DocumentEditRequest.entity_type == et,
            DocumentEditRequest.entity_id == eid,
        )
        .options(
            joinedload(DocumentEditRequest.requester),
            joinedload(DocumentEditRequest.decided_by),
            joinedload(DocumentEditRequest.assigned_approver),
        )
        .order_by(DocumentEditRequest.created_at.desc())
    ).all()
    return [_dict(r) for r in rows]


def list_admin(db: Session, user: dict[str, Any], status: str | None = "pending") -> list[dict[str, Any]]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    q = select(DocumentEditRequest).options(
        joinedload(DocumentEditRequest.requester),
        joinedload(DocumentEditRequest.decided_by),
        joinedload(DocumentEditRequest.assigned_approver),
    ).where(DocumentEditRequest.assigned_approver_id.is_(None))
    if status and status != "all":
        q = q.where(DocumentEditRequest.status == status)
    q = q.order_by(DocumentEditRequest.created_at.desc())
    return [_dict(r) for r in db.scalars(q).all()]


def _notify_assigned_approver(
    db: Session,
    *,
    approver_id: uuid.UUID,
    label: str,
    type_label: str,
    who: str,
    req_id: uuid.UUID,
    entity_type: str,
    entity_id: str,
) -> None:
    notify(
        db,
        user_id=approver_id,
        ntype="edit_request",
        title=f"{type_label} {label}: запрос на редактирование PDF",
        body=f"{who} просит разрешить дополнить PDF до вашего согласования.",
        entity_type=entity_type,
        entity_id=entity_id,
    )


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
            ntype="edit_request",
            title=f"{type_label} {label}: запрос на редактирование",
            body=(
                "Запрос на редактирование ожидает решения в разделе «Редактирование»."
                if is_self
                else f"{who} просит разрешить редактирование {type_label} {label}."
            ),
            entity_type="edit_request",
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
        raise HTTPException(status_code=400, detail="Администратор редактирует документ напрямую")
    row_entity = _load_entity(db, et, eid)
    if et == "dwg":
        from backend.services.dwg_service import DWG_EDIT_AFTER_TECH, tech_already_approved

        if tech_already_approved(row_entity):
            raise HTTPException(status_code=400, detail=DWG_EDIT_AFTER_TECH)
    if not _can_entity_request_edit(db, user, et, row_entity):
        raise HTTPException(status_code=400, detail="Запрос на редактирование недоступен для этого документа")
    if pending_for_entity(db, et, eid):
        raise HTTPException(status_code=400, detail="По этому документу уже есть запрос на редактирование")
    if _pending_deletion_for_entity(db, et, eid):
        raise HTTPException(status_code=400, detail="По документу уже есть запрос на удаление")
    label = _entity_label(db, et, eid)
    assigned_approver_id = None
    if et == "dr":
        from backend.services.dr_service import dr_lead_reviewer_for_row, dr_responsible_can_request_pdf_edit

        if dr_responsible_can_request_pdf_edit(db, user, row_entity):
            assigned_approver_id = dr_lead_reviewer_for_row(db, row_entity).id
    row = DocumentEditRequest(
        entity_type=et,
        entity_id=eid,
        entity_label=label[:256],
        requester_id=uuid.UUID(user["id"]),
        assigned_approver_id=assigned_approver_id,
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
            action="edit_request.created",
            entity_type=et,
            entity_id=eid,
            after={"label": label, "request_id": str(row.id)},
        )
    who = user.get("display_name") or user.get("login") or ""
    type_label = TYPE_LABELS.get(et, et)
    if assigned_approver_id:
        _notify_assigned_approver(
            db,
            approver_id=assigned_approver_id,
            label=label,
            type_label=type_label,
            who=who,
            req_id=row.id,
            entity_type=et,
            entity_id=eid,
        )
    else:
        _notify_admins(
            db,
            user,
            label=label,
            type_label=type_label,
            who=who,
            req_id=row.id,
        )
    db.commit()
    return _dict(_load(db, row.id))


def _execute_edit_unlock(
    db: Session,
    row: DocumentEditRequest,
    *,
    decision_comment: str | None,
) -> None:
    entity = _load_entity(db, row.entity_type, row.entity_id)
    row.previous_status = _entity_status(entity, row.entity_type)
    msg = (decision_comment or "").strip() or "Редактирование одобрено администратором"

    if row.entity_type == "ncr":
        entity.initiator_edit_unlocked_at = _now()
        entity.updated_at = _now()
        return

    if row.entity_type == "dr":
        from backend.services.dr_service import (
            dr_has_approved_steps,
            dr_reset_for_reapproval,
            dr_unlock_responsible_pdf_edit,
        )

        if _is_dr_responsible_edit_req(row):
            dr_unlock_responsible_pdf_edit(db, entity, revision_comment=msg)
            return
        if dr_has_approved_steps(entity):
            dr_reset_for_reapproval(db, entity, revision_comment=msg)
        else:
            entity.initiator_edit_unlocked_at = _now()
            entity.revision_comment = msg
            entity.updated_at = _now()
        return

    if row.entity_type == "mr":
        from backend.services.mr_service import mr_has_approved_steps, mr_reset_for_reapproval

        if mr_has_approved_steps(entity):
            mr_reset_for_reapproval(db, entity, revision_comment=msg)
        else:
            entity.initiator_edit_unlocked_at = _now()
            entity.reject_comment = msg
            entity.updated_at = _now()
        return

    entity.status = "draft"
    entity.revision_comment = msg
    entity.updated_at = _now()


def decide(
    db: Session,
    user: dict[str, Any],
    req_id: uuid.UUID,
    *,
    decision: str,
    comment: str,
    http_request: Request | None = None,
) -> dict[str, Any]:
    row = _load(db, req_id)
    if not _can_decide_edit_request(user, row):
        raise HTTPException(status_code=403, detail="Нет прав рассмотреть этот запрос")
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="Запрос уже рассмотрен")
    decision = (decision or "").strip()
    if decision not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Нужно одобрить или отклонить")
    label = row.entity_label or row.entity_id
    type_label = TYPE_LABELS.get(row.entity_type, row.entity_type)
    if decision == "approved":
        entity_before = _load_entity(db, row.entity_type, row.entity_id)
        if row.entity_type == "dwg":
            from backend.services.dwg_service import edit_apply_block_reason

            blocked = edit_apply_block_reason(entity_before)
            if blocked:
                raise HTTPException(status_code=400, detail=blocked)
        row.previous_status = _entity_status(entity_before, row.entity_type)
        if http_request is not None:
            log_audit(
                db,
                request=http_request,
                actor=user,
                action="edit_request.approved",
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                before={"label": label, "request_id": str(row.id)},
            )
        _execute_edit_unlock(db, row, decision_comment=comment)
        row.status = "approved"
    else:
        row.status = "rejected"
        if http_request is not None:
            log_audit(
                db,
                request=http_request,
                actor=user,
                action="edit_request.rejected",
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                before={"label": label, "request_id": str(row.id)},
            )
    row.decided_by_id = uuid.UUID(user["id"])
    row.decided_at = _now()
    row.decision_comment = (comment or "").strip()[:4000] or None
    ok = decision == "approved"
    if ok:
        if row.entity_type == "ncr":
            base = "Можно внести изменения в NCR и отправить его технологам заново."
        elif row.entity_type in {"dr", "mr"}:
            entity_after = _load_entity(db, row.entity_type, row.entity_id)
            type_label_doc = TYPE_LABELS.get(row.entity_type, row.entity_type)
            if _is_dr_responsible_edit_req(row):
                base = "Можно дополнить PDF и строки приложения B. Затем нажмите «Продолжить согласование»."
            elif _entity_status(entity_after, row.entity_type) == "draft":
                base = f"Можно внести изменения и отправить {type_label_doc} на согласование заново с начала."
            else:
                base = "Можно внести изменения. После сохранения нажмите «Продолжить согласование»."
        else:
            base = "Можно внести изменения и отправить документ на согласование заново."
        body = base + (f" {row.decision_comment}" if row.decision_comment else "")
    else:
        body = "Запрос отклонён." + (f" {row.decision_comment}" if row.decision_comment else "")
    notify(
        db,
        user_id=row.requester_id,
        ntype="edit_approved" if ok else "edit_rejected",
        title=f"{type_label} {label}: редактирование {'одобрено' if ok else 'отклонено'}",
        body=body,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
    )
    db.commit()
    return _dict(_load(db, row.id))
