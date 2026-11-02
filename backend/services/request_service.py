from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request as HttpRequest, UploadFile
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from backend.access import (
    can_edit_draft,
    can_view_project,
    can_view_request,
    get_head_for_department,
    is_assignee,
    is_department_head_for_request,
    is_initiator,
    require_request_access,
    user_in_department,
    validate_assignee_in_department,
    validate_request_assignee,
)
from backend.audit import log_audit
from backend.config import get_settings
from backend.dynamic_forms import validate_form_data
from backend.models.orm import (
    ChatChannel,
    Department,
    Notification,
    Request,
    RequestAttachment,
    RequestChecklistItem,
    RequestComment,
    RequestNumberSeq,
    RequestStage,
    RequestStageAttachment,
    RequestStageComment,
    RequestStatusHistory,
    RequestType,
    RequestWatcher,
    User,
)
from backend.services.chat_service import create_request_channel
from backend.services.notification_service import notify, notify_many
from backend.services.sla_service import apply_sla
from backend.sla_utils import add_business_hours
from backend.state_machine import TERMINAL_STATUSES, TRANSITIONS, can_transition, check_role_permission
from backend.upload_security import remove_file, save_validated_upload


def _now() -> datetime:
    return datetime.now(timezone.utc)


def next_request_number(db: Session) -> str:
    year = datetime.now().year
    for _ in range(5):
        seq = db.scalar(select(RequestNumberSeq).where(RequestNumberSeq.year == year).with_for_update())
        if seq is None:
            try:
                with db.begin_nested():
                    db.add(RequestNumberSeq(year=year, last_number=0))
                    db.flush()
            except Exception:
                continue
            continue
        seq.last_number += 1
        db.flush()
        return f"WT-{year}-{seq.last_number:04d}"
    raise HTTPException(status_code=500, detail="Не удалось выделить номер заявки")


ACTION_FOR_TRANSITION: dict[tuple[str, str], str] = {
    ("draft", "submitted"): "submit",
    ("draft", "assigned"): "submit",
    ("submitted", "accepted"): "accept",
    ("submitted", "rejected"): "reject",
    ("submitted", "assigned"): "assign",
    ("accepted", "assigned"): "assign",
    ("accepted", "rejected"): "reject",
    ("assigned", "in_progress"): "start",
    ("assigned", "rejected"): "reject",
    ("in_progress", "review"): "submit-review",
    ("in_progress", "rejected"): "reject",
    ("review", "completed"): "approve",
    ("review", "revision"): "revision",
    ("review", "rejected"): "reject",
    ("revision", "in_progress"): "start",
    ("completed", "closed"): "close",
}


def _permission_flags(db: Session, user: dict[str, Any], req: Request) -> dict[str, bool]:
    scope = getattr(req, "assignment_scope", "department") or "department"
    is_head = is_department_head_for_request(db, user, req)
    role = user.get("role")
    in_dept = user_in_department(user, req.target_department_id)
    return {
        "is_initiator": is_initiator(user, req),
        "is_assignee": is_assignee(user, req),
        "is_head": is_head,
        "is_management": role in {"management", "admin"},
        "is_admin": role == "admin",
        "is_department_member": (
            scope == "department"
            and in_dept
            and not is_head
            and role not in {"admin", "management", "head"}
        ),
    }


def get_allowed_actions(db: Session, user: dict[str, Any], req: Request) -> list[str]:
    if not can_view_request(db, user, req):
        return []
    flags = _permission_flags(db, user, req)
    actions: list[str] = []
    for to_status in TRANSITIONS.get(req.status, []):
        if not check_role_permission(req.status, to_status, **flags):
            continue
        action = ACTION_FOR_TRANSITION.get((req.status, to_status))
        if action and action not in actions:
            actions.append(action)
    return actions


def request_to_dict(
    db: Session, req: Request, include_details: bool = True, user: dict[str, Any] | None = None
) -> dict[str, Any]:
    rt = db.get(RequestType, req.type_id)
    initiator = db.get(User, req.initiator_id)
    assignee = db.get(User, req.assignee_id) if req.assignee_id else None
    head = db.get(User, req.head_id) if req.head_id else None
    dept = db.get(Department, req.target_department_id)

    data: dict[str, Any] = {
        "id": str(req.id),
        "number": req.number,
        "type_id": str(req.type_id),
        "type_name": rt.name if rt else None,
        "type_code": rt.code if rt else None,
        "title": req.title,
        "description": req.description,
        "status": req.status,
        "priority": req.priority,
        "initiator_id": str(req.initiator_id),
        "initiator_name": initiator.display_name if initiator else None,
        "target_department_id": str(req.target_department_id),
        "target_department_name": dept.name if dept else None,
        "assignment_scope": req.assignment_scope or "department",
        "head_id": str(req.head_id) if req.head_id else None,
        "head_name": head.display_name if head else None,
        "assignee_id": str(req.assignee_id) if req.assignee_id else None,
        "assignee_name": assignee.display_name if assignee else None,
        "due_at": req.due_at.isoformat() if req.due_at else None,
        "sla_deadline_at": req.sla_deadline_at.isoformat() if req.sla_deadline_at else None,
        "sla_started_at": req.sla_started_at.isoformat() if req.sla_started_at else None,
        "overdue": req.overdue,
        "escalated": req.escalated,
        "form_data_json": req.form_data_json or {},
        "form_schema_snapshot_json": req.form_schema_snapshot_json or {},
        "form_schema_version": req.form_schema_version,
        "linked_doc_id": req.linked_doc_id,
        "linked_doc_title": req.linked_doc_title,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        "closed_at": req.closed_at.isoformat() if req.closed_at else None,
    }

    if req.parent_request_id:
        parent = db.get(Request, req.parent_request_id)
        parent_stage = db.get(RequestStage, req.parent_stage_id) if req.parent_stage_id else None
        if parent:
            data["parent_request"] = {
                "id": str(parent.id),
                "number": parent.number,
                "title": parent.title,
                "stage_id": str(req.parent_stage_id) if req.parent_stage_id else None,
                "stage_title": parent_stage.title if parent_stage else None,
            }

    if include_details:
        data["checklist"] = [
            {"id": str(c.id), "title": c.title, "is_done": c.is_done, "sort_order": c.sort_order}
            for c in sorted(req.checklist or [], key=lambda x: x.sort_order)
        ]
        data["watchers"] = [str(w.user_id) for w in req.watchers or []]
        data["comments_count"] = len(req.comments or [])
        data["attachments_count"] = len(req.attachments or [])

    if user is not None:
        data["allowed_actions"] = get_allowed_actions(db, user, req)
        data["can_delete"] = user.get("role") == "admin"

    return data


def _add_status_history(
    db: Session,
    req: Request,
    actor_id: uuid.UUID,
    from_status: str | None,
    to_status: str,
    comment: str | None = None,
) -> None:
    db.add(
        RequestStatusHistory(
            request_id=req.id,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor_id,
            comment=comment,
        )
    )


def _system_comment(db: Session, req: Request, author_id: uuid.UUID, body: str) -> None:
    db.add(RequestComment(request_id=req.id, author_id=author_id, body=body, is_system=True))


def _ensure_watchers(db: Session, req: Request) -> None:
    ids = {req.initiator_id}
    if req.head_id:
        ids.add(req.head_id)
    if req.assignee_id:
        ids.add(req.assignee_id)
    existing = {w.user_id for w in req.watchers or []}
    for uid in ids - existing:
        db.add(RequestWatcher(request_id=req.id, user_id=uid))


def create_request(
    db: Session, user: dict[str, Any], data: dict[str, Any], http_request: HttpRequest
) -> Request:
    rt = db.get(RequestType, data["type_id"])
    if not rt or not rt.is_active:
        raise HTTPException(status_code=400, detail="Неизвестный тип заявки")

    initiator_id = uuid.UUID(user["id"])
    due_at = data.get("due_at")

    status = "submitted" if data.get("submit") else "draft"
    assignment_scope = data.get("assignment_scope", "department")
    if assignment_scope not in {"department", "person"}:
        raise HTTPException(status_code=400, detail="assignment_scope: department или person")

    assignee_id = data.get("assignee_id")
    if assignment_scope == "person":
        if data.get("submit") and not assignee_id:
            raise HTTPException(status_code=400, detail="Укажите исполнителя")
        if assignee_id:
            validate_request_assignee(db, assignee_id, data["target_department_id"], type_id=data["type_id"])
    else:
        assignee_id = None

    if data.get("submit") and assignment_scope == "person" and assignee_id:
        status = "assigned"

    number = next_request_number(db) if status in {"submitted", "assigned"} else f"DRAFT-{uuid.uuid4().hex[:8]}"

    head = get_head_for_department(db, data["target_department_id"])

    project_id = data.get("project_id")
    project_task_id = data.get("project_task_id")
    if project_id:
        from backend.models.orm import Project

        project = db.get(Project, project_id)
        if not project:
            raise HTTPException(status_code=400, detail="Проект не найден")
        if not can_view_project(db, user, project):
            raise HTTPException(status_code=403, detail="Нет доступа к проекту")

    req = Request(
        number=number,
        type_id=data["type_id"],
        title=data["title"].strip(),
        description=data.get("description", ""),
        status=status,
        priority=data.get("priority", "normal"),
        initiator_id=initiator_id,
        target_department_id=data["target_department_id"],
        assignment_scope=assignment_scope,
        assignee_id=assignee_id,
        head_id=head.id if head else None,
        due_at=due_at,
        form_data_json=validate_form_data(rt.form_schema_json, data.get("form_data_json")),
        form_schema_snapshot_json=rt.form_schema_json or {"fields": []},
        form_schema_version=rt.schema_version,
        linked_doc_id=data.get("linked_doc_id"),
        linked_doc_title=data.get("linked_doc_title"),
        project_id=project_id,
        project_task_id=project_task_id,
    )
    db.add(req)
    db.flush()
    if status != "draft":
        apply_sla(db, req, status=status, started_at=_now())

    for i, item in enumerate(data.get("checklist") or []):
        db.add(RequestChecklistItem(request_id=req.id, title=item["title"], is_done=item.get("is_done", False), sort_order=i))

    _ensure_watchers(db, req)

    if status == "submitted":
        if not req.number.startswith("WT-"):
            req.number = next_request_number(db)
        _on_submit(db, req, initiator_id)
    elif status == "assigned" and assignment_scope == "person":
        if not req.number.startswith("WT-"):
            req.number = next_request_number(db)
        _on_direct_assign(db, req, initiator_id)

    if project_id:
        from backend.models.orm import ProjectActivity

        db.add(
            ProjectActivity(
                project_id=project_id,
                actor_id=initiator_id,
                event_type="project.request_linked",
                message=f"Создана заявка {req.number}: {req.title}",
                meta_json={"request_number": req.number, "request_id": str(req.id)},
            )
        )

    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.created",
        entity_type="request",
        entity_id=req.number,
        after={"status": req.status, "title": req.title},
    )
    db.commit()
    db.refresh(req)
    return req


def _notify_department(db: Session, req: Request, *, ntype: str, title: str, body: str) -> None:
    users = db.scalars(
        select(User).where(User.department_id == req.target_department_id, User.is_active.is_(True))
    ).all()
    notify_many(
        db,
        [u.id for u in users if u.id not in {req.initiator_id, req.assignee_id}],
        ntype=ntype,
        title=title,
        body=body,
        entity_type="request",
        entity_id=req.number,
    )


def _on_direct_assign(db: Session, req: Request, actor_id: uuid.UUID) -> None:
    _add_status_history(db, req, actor_id, "draft", "assigned", "Назначено конкретному исполнителю")
    _system_comment(db, req, actor_id, "Заявка назначена конкретному исполнителю")
    member_ids = [req.initiator_id]
    if req.head_id:
        member_ids.append(req.head_id)
    if req.assignee_id:
        member_ids.append(req.assignee_id)
    create_request_channel(db, req.id, req.number, member_ids)
    if req.assignee_id:
        notify(
            db,
            user_id=req.assignee_id,
            ntype="request.assigned",
            title=f"Вам назначена {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )
    if req.head_id:
        notify(
            db,
            user_id=req.head_id,
            ntype="request.submitted_to_dept",
            title=f"Новая заявка {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )


def _on_submit(db: Session, req: Request, actor_id: uuid.UUID) -> None:
    _add_status_history(db, req, actor_id, "draft", "submitted")
    _system_comment(db, req, actor_id, "Заявка отправлена на рассмотрение")
    member_ids = [req.initiator_id]
    if req.head_id:
        member_ids.append(req.head_id)
    create_request_channel(db, req.id, req.number, member_ids)
    if req.head_id and req.assignment_scope == "department":
        notify(
            db,
            user_id=req.head_id,
            ntype="request.submitted_to_dept",
            title=f"Назначьте исполнителя: {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )
    elif req.head_id:
        notify(
            db,
            user_id=req.head_id,
            ntype="request.submitted_to_dept",
            title=f"Новая заявка {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )


def update_request(db: Session, user: dict[str, Any], req: Request, data: dict[str, Any], http_request: Request) -> Request:
    if not can_edit_draft(user, req):
        raise HTTPException(status_code=403, detail="Редактирование только в статусе draft")

    before = request_to_dict(db, req, include_details=False)
    if "assignment_scope" in data and data["assignment_scope"] is not None:
        scope = data["assignment_scope"]
        if scope not in {"department", "person"}:
            raise HTTPException(status_code=400, detail="assignment_scope: department или person")
        req.assignment_scope = scope
        if scope == "department":
            req.assignee_id = None
    if "assignee_id" in data:
        if req.assignment_scope == "person":
            if data["assignee_id"]:
                validate_request_assignee(db, data["assignee_id"], req.target_department_id, type_id=req.type_id)
                req.assignee_id = data["assignee_id"]
            else:
                req.assignee_id = None
        elif data["assignee_id"]:
            raise HTTPException(status_code=400, detail="Исполнитель задаётся только для режима person")

    if "form_data_json" in data and data["form_data_json"] is not None:
        data["form_data_json"] = validate_form_data(req.form_schema_snapshot_json, data["form_data_json"])
    for field in ("title", "description", "priority", "due_at", "form_data_json", "linked_doc_id", "linked_doc_title"):
        if field in data and data[field] is not None:
            setattr(req, field, data[field])
            if field == "due_at":
                req.sla_deadline_at = data[field]
                req.sla_warning_sent = False
    req.updated_at = _now()

    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.updated",
        entity_type="request",
        entity_id=req.number,
        before=before,
        after=request_to_dict(db, req, include_details=False),
    )
    db.commit()
    db.refresh(req)
    return req


def take_request(db: Session, user: dict[str, Any], req: Request, http_request: Request) -> Request:
    require_request_access(db, user, req)
    uid = uuid.UUID(user["id"])
    validate_assignee_in_department(db, uid, req.target_department_id)
    return _transition(db, user, req, "assigned", http_request, assignee_id=uid)


def _transition(
    db: Session,
    user: dict[str, Any],
    req: Request,
    to_status: str,
    http_request: Request,
    *,
    comment: str | None = None,
    assignee_id: uuid.UUID | None = None,
    due_at: datetime | None = None,
) -> Request:
    from_status = req.status
    if not can_transition(from_status, to_status):
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="request.invalid_transition",
            entity_type="request",
            entity_id=req.number,
            meta={"from": from_status, "to": to_status},
        )
        db.commit()
        raise HTTPException(status_code=409, detail=f"Переход {from_status} → {to_status} запрещён")

    uid = uuid.UUID(user["id"])
    flags = _permission_flags(db, user, req)
    allowed = check_role_permission(
        from_status,
        to_status,
        **flags,
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Недостаточно прав для этого действия")

    before = {"status": from_status, "assignee_id": str(req.assignee_id) if req.assignee_id else None}

    if to_status == "submitted" and req.status == "draft":
        if not req.number.startswith("WT-"):
            req.number = next_request_number(db)
        _on_submit(db, req, uid)

    if to_status == "assigned" and req.status == "draft" and req.assignee_id:
        if not req.number.startswith("WT-"):
            req.number = next_request_number(db)
        _on_direct_assign(db, req, uid)

    if to_status == "assigned" and assignee_id:
        req.assignee_id = assignee_id
        req.assignment_scope = "person"
        if due_at:
            req.due_at = due_at
            req.sla_deadline_at = due_at
            req.sla_warning_sent = False
            if due_at > _now():
                req.overdue = False
        notify(
            db,
            user_id=assignee_id,
            ntype="request.assigned",
            title=f"Вам назначена {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )
        db.add(RequestWatcher(request_id=req.id, user_id=assignee_id))

    if to_status == "review":
        if req.head_id:
            notify(
                db,
                user_id=req.head_id,
                ntype="request.review_needed",
                title=f"На проверке {req.number}",
                body=req.title,
                entity_type="request",
                entity_id=req.number,
            )

    if to_status == "completed" and req.initiator_id:
        notify(
            db,
            user_id=req.initiator_id,
            ntype="request.completed",
            title=f"Выполнено: {req.number}",
            body="Подтвердите закрытие заявки",
            entity_type="request",
            entity_id=req.number,
        )

    if to_status == "closed":
        req.closed_at = _now()

    if to_status in {"closed", "completed", "rejected"} and req.parent_stage_id:
        _sync_parent_stage_from_delegation(db, req, to_status, uid)

    if to_status in TERMINAL_STATUSES and comment:
        _system_comment(db, req, uid, comment)

    changed_at = _now()
    req.status = to_status
    req.updated_at = changed_at
    if from_status == "submitted" and req.first_responded_at is None:
        req.first_responded_at = changed_at
    if to_status not in TERMINAL_STATUSES and to_status != "completed":
        apply_sla(db, req, status=to_status, started_at=changed_at)
    _add_status_history(db, req, uid, from_status, to_status, comment)
    _system_comment(db, req, uid, f"Статус: {from_status} → {to_status}" + (f". {comment}" if comment else ""))

    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.status_changed",
        entity_type="request",
        entity_id=req.number,
        before=before,
        after={"status": to_status, "assignee_id": str(req.assignee_id) if req.assignee_id else None},
        meta={"comment": comment} if comment else None,
    )
    db.commit()
    db.refresh(req)
    return req


def update_due_date(
    db: Session,
    user: dict[str, Any],
    req: Request,
    due_at: datetime,
    http_request: Request,
) -> Request:
    require_request_access(db, user, req)
    role = user.get("role")
    uid = uuid.UUID(user["id"])
    is_head = is_department_head_for_request(db, user, req)
    if role not in {"admin", "management"} and not is_head and req.initiator_id != uid:
        raise HTTPException(status_code=403, detail="Недостаточно прав для изменения срока")
    if req.status in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Нельзя менять срок закрытой или отклонённой заявки")

    before = {"due_at": req.due_at.isoformat() if req.due_at else None}
    req.due_at = due_at
    req.sla_deadline_at = due_at
    req.sla_warning_sent = False
    if due_at > _now():
        req.overdue = False
    req.updated_at = _now()

    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.updated",
        entity_type="request",
        entity_id=req.number,
        before=before,
        after={"due_at": due_at.isoformat()},
        meta={"field": "due_at"},
    )
    db.commit()
    db.refresh(req)
    return req


def add_comment(db: Session, user: dict[str, Any], req: Request, body: str, http_request: Request) -> RequestComment:
    require_request_access(db, user, req)
    c = RequestComment(request_id=req.id, author_id=uuid.UUID(user["id"]), body=body.strip())
    db.add(c)
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.commented",
        entity_type="request",
        entity_id=req.number,
        meta={"body": body[:200]},
    )
    db.commit()
    db.refresh(c)
    return c


def list_comments(db: Session, req: Request) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(RequestComment).where(RequestComment.request_id == req.id).order_by(RequestComment.created_at.asc())
    ).all()
    result = []
    for c in rows:
        author = db.get(User, c.author_id)
        result.append(
            {
                "id": str(c.id),
                "author_id": str(c.author_id),
                "author_name": author.display_name if author else None,
                "body": c.body,
                "is_system": c.is_system,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
        )
    return result


def save_attachment(
    db: Session,
    user: dict[str, Any],
    req: Request,
    file: UploadFile,
    http_request: Request,
) -> RequestAttachment:
    require_request_access(db, user, req)
    if req.status in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Нельзя добавлять вложения в завершённую заявку")
    settings = get_settings()
    max_bytes = settings.wiretech_max_attachment_mb * 1024 * 1024
    quota_bytes = settings.wiretech_request_attachment_quota_mb * 1024 * 1024
    _lock_request_for_upload(db, req.id)
    used = _request_attachment_bytes(db, req.id)
    if used >= quota_bytes:
        raise HTTPException(status_code=413, detail="Квота вложений заявки исчерпана")
    dest_dir = settings.attachments_path / str(req.id)
    dest_path, safe_name, mime, size = save_validated_upload(
        file, dest_dir, max_bytes=min(max_bytes, quota_bytes - used)
    )

    att = RequestAttachment(
        request_id=req.id,
        filename=safe_name,
        stored_path=f"{req.id}/{dest_path.name}",
        mime=mime,
        size=size,
        uploaded_by=uuid.UUID(user["id"]),
    )
    try:
        db.add(att)
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="attachment.uploaded",
            entity_type="request",
            entity_id=req.number,
            meta={"filename": safe_name, "size": size, "mime": mime},
        )
        db.commit()
        db.refresh(att)
    except Exception:
        db.rollback()
        remove_file(dest_path)
        raise
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(att.id, dest_path, safe_name, req.number)
    return att


def _request_attachment_bytes(db: Session, request_id: uuid.UUID) -> int:
    direct = db.scalar(
        select(func.coalesce(func.sum(RequestAttachment.size), 0)).where(
            RequestAttachment.request_id == request_id
        )
    ) or 0
    staged = db.scalar(
        select(func.coalesce(func.sum(RequestStageAttachment.size), 0))
        .join(RequestStage, RequestStageAttachment.stage_id == RequestStage.id)
        .where(RequestStage.request_id == request_id)
    ) or 0
    return int(direct) + int(staged)


def _lock_request_for_upload(db: Session, request_id: uuid.UUID) -> None:
    db.scalar(select(Request.id).where(Request.id == request_id).with_for_update())


def attachment_to_dict(db: Session, att: RequestAttachment) -> dict[str, Any]:
    uploader = db.get(User, att.uploaded_by)
    return {
        "id": str(att.id),
        "filename": att.filename,
        "mime": att.mime,
        "size": att.size,
        "uploaded_by": str(att.uploaded_by),
        "uploaded_by_name": uploader.display_name if uploader else None,
        "created_at": att.created_at.isoformat() if att.created_at else None,
    }


def list_attachments(db: Session, user: dict[str, Any], req: Request) -> list[dict[str, Any]]:
    require_request_access(db, user, req)
    rows = db.scalars(
        select(RequestAttachment)
        .where(RequestAttachment.request_id == req.id)
        .order_by(RequestAttachment.created_at.asc())
    ).all()
    return [attachment_to_dict(db, item) for item in rows]


def get_attachment_path(
    db: Session, user: dict[str, Any], req: Request, att_id: uuid.UUID
) -> tuple[RequestAttachment, Path]:
    require_request_access(db, user, req)
    att = db.get(RequestAttachment, att_id)
    if not att or att.request_id != req.id:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    path = get_settings().attachments_path / att.stored_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден на диске")
    return att, path


def _can_delete_attachment(
    db: Session, user: dict[str, Any], req: Request, uploaded_by: uuid.UUID
) -> bool:
    uid = uuid.UUID(user["id"])
    return (
        uid == uploaded_by
        or is_assignee(user, req)
        or is_department_head_for_request(db, user, req)
        or user.get("role") in {"admin", "management"}
    )


def delete_attachment(db: Session, user: dict[str, Any], req: Request, att_id: uuid.UUID, http_request: Request) -> None:
    require_request_access(db, user, req)
    if req.status in TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail="Нельзя удалять вложения завершённой заявки")
    att = db.get(RequestAttachment, att_id)
    if not att or att.request_id != req.id:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if not _can_delete_attachment(db, user, req, att.uploaded_by):
        raise HTTPException(status_code=403, detail="Удалить файл может загрузивший или ответственный")
    path = get_settings().attachments_path / att.stored_path
    log_audit(
        db,
        request=http_request,
        actor=user,
            action="attachment.deleted",
            entity_type="request",
            entity_id=req.number,
            meta={"filename": att.filename},
    )
    attachment_id = att.id
    db.delete(att)
    db.commit()
    remove_file(path)
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(attachment_id)


STAGE_STATUSES = {"pending", "active", "waiting", "done"}


ACTIVE_REQUEST_STATUSES = frozenset({"submitted", "accepted", "assigned", "in_progress", "review", "revision"})


def _delegation_is_active(db: Session, stage: RequestStage) -> bool:
    if not stage.delegated_request_id:
        return False
    child = db.get(Request, stage.delegated_request_id)
    if not child:
        return False
    return child.status in ACTIVE_REQUEST_STATUSES


def can_delegate_stage(db: Session, user: dict[str, Any], req: Request, stage: RequestStage) -> bool:
    if not can_edit_stages(db, user, req):
        return False
    if stage.status == "done":
        return False
    if _delegation_is_active(db, stage):
        return False
    flags = _permission_flags(db, user, req)
    return bool(flags["is_assignee"] or flags["is_head"] or flags["is_initiator"] or flags["is_management"])


def _stage_delegation_info(db: Session, stage: RequestStage) -> dict[str, Any] | None:
    if not stage.delegated_request_id:
        return None
    child = db.get(Request, stage.delegated_request_id)
    if not child:
        return None
    dept = db.get(Department, child.target_department_id)
    assignee = db.get(User, child.assignee_id) if child.assignee_id else None
    return {
        "request_id": str(child.id),
        "number": child.number,
        "title": child.title,
        "status": child.status,
        "department_name": dept.name if dept else None,
        "assignee_name": assignee.display_name if assignee else None,
        "is_active": child.status in ACTIVE_REQUEST_STATUSES,
    }


def _release_stage_delegation(
    db: Session, stage: RequestStage, parent: Request, actor_id: uuid.UUID
) -> None:
    if not stage.delegated_request_id:
        return
    child = db.get(Request, stage.delegated_request_id)
    if not child:
        return
    if child.status in ACTIVE_REQUEST_STATUSES:
        from_status = child.status
        child.status = "rejected"
        child.updated_at = _now()
        _add_status_history(
            db, child, actor_id, from_status, "rejected", "Делегирование отменено — этап удалён"
        )
        _system_comment(
            db,
            child,
            actor_id,
            f"Делегирование отменено: этап «{stage.title}» удалён из заявки {parent.number}",
        )
    child.parent_request_id = None
    child.parent_stage_id = None


def _sync_parent_stage_from_delegation(
    db: Session, child: Request, to_status: str, actor_id: uuid.UUID
) -> None:
    if not child.parent_stage_id:
        return
    stage = db.get(RequestStage, child.parent_stage_id)
    if not stage or stage.delegated_request_id != child.id:
        return
    parent = db.get(Request, child.parent_request_id) if child.parent_request_id else None
    if not parent:
        return

    if to_status in {"closed", "completed"}:
        stage.status = "done"
        stage.completed_at = _now()
        stage.updated_at = _now()
        _system_comment(
            db,
            parent,
            actor_id,
            f"Делегированная заявка {child.number} выполнена — этап «{stage.title}» завершён",
        )
        if parent.assignee_id:
            notify(
                db,
                user_id=parent.assignee_id,
                ntype="request.delegation_done",
                title=f"Этап выполнен: {parent.number}",
                body=f"«{stage.title}» — {child.number} закрыта",
                entity_type="request",
                entity_id=parent.number,
            )
    elif to_status == "rejected":
        stage.status = "active"
        stage.completed_at = None
        stage.updated_at = _now()
        _system_comment(
            db,
            parent,
            actor_id,
            f"Делегированная заявка {child.number} отклонена — этап «{stage.title}» возвращён в работу",
        )
        targets = {parent.assignee_id, parent.initiator_id} - {None}
        for uid in targets:
            notify(
                db,
                user_id=uid,
                ntype="request.delegation_rejected",
                title=f"Делегирование отклонено: {parent.number}",
                body=f"«{stage.title}» — {child.number}",
                entity_type="request",
                entity_id=parent.number,
            )


def can_edit_stages(db: Session, user: dict[str, Any], req: Request) -> bool:
    if req.status in TERMINAL_STATUSES:
        return False
    return can_view_request(db, user, req)


def _get_stage(db: Session, req: Request, stage_id: uuid.UUID) -> RequestStage:
    stage = db.get(RequestStage, stage_id)
    if not stage or stage.request_id != req.id:
        raise HTTPException(status_code=404, detail="Этап не найден")
    return stage


def _stage_to_dict(db: Session, stage: RequestStage) -> dict[str, Any]:
    author = db.get(User, stage.created_by)
    comments = []
    for c in stage.comments or []:
        a = db.get(User, c.author_id)
        comments.append(
            {
                "id": str(c.id),
                "author_id": str(c.author_id),
                "author_name": a.display_name if a else None,
                "body": c.body,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
        )
    attachments = []
    for att in stage.attachments or []:
        u = db.get(User, att.uploaded_by)
        attachments.append(
            {
                "id": str(att.id),
                "filename": att.filename,
                "mime": att.mime,
                "size": att.size,
                "uploaded_by_name": u.display_name if u else None,
                "created_at": att.created_at.isoformat() if att.created_at else None,
                "is_image": (att.mime or "").startswith("image/"),
            }
        )
    return {
        "id": str(stage.id),
        "title": stage.title,
        "description": stage.description or "",
        "status": stage.status,
        "sort_order": stage.sort_order,
        "created_by": str(stage.created_by),
        "created_by_name": author.display_name if author else None,
        "completed_at": stage.completed_at.isoformat() if stage.completed_at else None,
        "created_at": stage.created_at.isoformat() if stage.created_at else None,
        "updated_at": stage.updated_at.isoformat() if stage.updated_at else None,
        "comments": comments,
        "attachments": attachments,
        "delegation": _stage_delegation_info(db, stage),
        "can_delegate": False,
    }


def _stage_to_dict_with_access(db: Session, stage: RequestStage, req: Request, user: dict[str, Any]) -> dict[str, Any]:
    data = _stage_to_dict(db, stage)
    data["can_delegate"] = can_delegate_stage(db, user, req, stage)
    return data


def list_stages(db: Session, user: dict[str, Any], req: Request) -> list[dict[str, Any]]:
    require_request_access(db, user, req)
    rows = db.scalars(
        select(RequestStage).where(RequestStage.request_id == req.id).order_by(RequestStage.sort_order.asc(), RequestStage.created_at.asc())
    ).all()
    return [_stage_to_dict_with_access(db, s, req, user) for s in rows]


def create_stage(db: Session, user: dict[str, Any], req: Request, data: dict[str, Any], http_request: Request) -> RequestStage:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя добавлять этапы в закрытой заявке")
    title = (data.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название этапа")
    max_order = db.scalar(select(func.max(RequestStage.sort_order)).where(RequestStage.request_id == req.id)) or 0
    stage = RequestStage(
        request_id=req.id,
        title=title,
        description=(data.get("description") or "").strip(),
        status="pending",
        sort_order=max_order + 1,
        created_by=uuid.UUID(user["id"]),
    )
    db.add(stage)
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_created",
        entity_type="request",
        entity_id=req.number,
        meta={"stage_title": title},
    )
    db.commit()
    db.refresh(stage)
    return stage


def update_stage(
    db: Session, user: dict[str, Any], req: Request, stage_id: uuid.UUID, data: dict[str, Any], http_request: Request
) -> RequestStage:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя изменять этапы в закрытой заявке")
    stage = _get_stage(db, req, stage_id)
    if "title" in data and data["title"] is not None:
        title = data["title"].strip()
        if not title:
            raise HTTPException(status_code=400, detail="Название не может быть пустым")
        stage.title = title
    if "description" in data and data["description"] is not None:
        stage.description = data["description"].strip()
    if "sort_order" in data and data["sort_order"] is not None:
        stage.sort_order = data["sort_order"]
    if "status" in data and data["status"] is not None:
        status = data["status"]
        if status not in STAGE_STATUSES:
            raise HTTPException(status_code=400, detail="status: pending, active, waiting или done")
        if status == "done" and _delegation_is_active(db, stage):
            raise HTTPException(status_code=409, detail="Нельзя завершить этап, пока делегированная заявка активна")
        stage.status = status
        stage.completed_at = _now() if status == "done" else None
    stage.updated_at = _now()
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_updated",
        entity_type="request",
        entity_id=req.number,
        meta={"stage_id": str(stage.id), "status": stage.status},
    )
    db.commit()
    db.refresh(stage)
    return stage


def delete_stage(db: Session, user: dict[str, Any], req: Request, stage_id: uuid.UUID, http_request: Request) -> None:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя удалять этапы в закрытой заявке")
    stage = _get_stage(db, req, stage_id)
    if stage.delegated_request_id:
        _release_stage_delegation(db, stage, req, uuid.UUID(user["id"]))
    settings = get_settings()
    for att in stage.attachments or []:
        path = settings.attachments_path / att.stored_path
        if path.exists():
            path.unlink(missing_ok=True)
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_deleted",
        entity_type="request",
        entity_id=req.number,
        meta={"stage_title": stage.title},
    )
    db.delete(stage)
    db.commit()


def delegate_stage(
    db: Session,
    user: dict[str, Any],
    req: Request,
    stage_id: uuid.UUID,
    data: dict[str, Any],
    http_request: Request,
) -> tuple[Request, RequestStage]:
    require_request_access(db, user, req)
    stage = _get_stage(db, req, stage_id)
    if not can_delegate_stage(db, user, req, stage):
        raise HTTPException(status_code=403, detail="Нельзя делегировать этот этап")

    title = (data.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название задачи")
    if len(title) > 512:
        raise HTTPException(status_code=400, detail="Название слишком длинное")

    assignment_scope = data.get("assignment_scope", "department")
    if assignment_scope not in {"department", "person"}:
        raise HTTPException(status_code=400, detail="assignment_scope: department или person")

    target_department_id = data["target_department_id"]
    assignee_id = data.get("assignee_id")
    if assignment_scope == "person":
        if not assignee_id:
            raise HTTPException(status_code=400, detail="Укажите исполнителя")
        validate_request_assignee(db, assignee_id, target_department_id, type_id=type_id)
    else:
        assignee_id = None

    type_id = data.get("type_id") or req.type_id
    rt = db.get(RequestType, type_id)
    if not rt or not rt.is_active:
        raise HTTPException(status_code=400, detail="Неизвестный тип заявки")

    initiator_id = uuid.UUID(user["id"])
    due_at = data.get("due_at")
    if due_at is None and rt.default_sla_hours:
        due_at = add_business_hours(_now(), float(rt.default_sla_hours))

    status = "assigned" if assignment_scope == "person" and assignee_id else "submitted"
    number = next_request_number(db)
    head = get_head_for_department(db, target_department_id)

    parent_context = (
        f"Делегировано из заявки {req.number}, этап «{stage.title}».\n\n"
        f"{(data.get('description') or stage.description or '').strip()}"
    ).strip()

    child = Request(
        number=number,
        type_id=type_id,
        title=title,
        description=parent_context,
        status=status,
        priority=req.priority,
        initiator_id=initiator_id,
        target_department_id=target_department_id,
        assignment_scope=assignment_scope,
        assignee_id=assignee_id,
        head_id=head.id if head else None,
        due_at=due_at,
        form_schema_snapshot_json=rt.form_schema_json or {"fields": []},
        form_schema_version=rt.schema_version,
        parent_request_id=req.id,
        parent_stage_id=stage.id,
    )
    db.add(child)
    db.flush()
    apply_sla(db, child, status=status, started_at=_now())

    _ensure_watchers(db, child)
    if req.assignee_id and req.assignee_id != initiator_id:
        existing = {w.user_id for w in child.watchers or []}
        if req.assignee_id not in existing:
            db.add(RequestWatcher(request_id=child.id, user_id=req.assignee_id))

    if status == "submitted":
        _add_status_history(db, child, initiator_id, None, "submitted", "Делегированная задача")
        _system_comment(db, child, initiator_id, f"Делегировано из {req.number}, этап «{stage.title}»")
        member_ids = [child.initiator_id]
        if child.head_id:
            member_ids.append(child.head_id)
        create_request_channel(db, child.id, child.number, member_ids)
        if child.head_id:
            notify(
                db,
                user_id=child.head_id,
                ntype="request.submitted_to_dept",
                title=(
                    f"Назначьте исполнителя: {child.number}"
                    if assignment_scope == "department"
                    else f"Делегированная задача {child.number}"
                ),
                body=title,
                entity_type="request",
                entity_id=child.number,
            )
    else:
        _add_status_history(db, child, initiator_id, None, "assigned", "Делегированная задача")
        _system_comment(db, child, initiator_id, f"Делегировано из {req.number}, этап «{stage.title}»")
        member_ids = [child.initiator_id]
        if child.head_id:
            member_ids.append(child.head_id)
        if child.assignee_id:
            member_ids.append(child.assignee_id)
        create_request_channel(db, child.id, child.number, member_ids)
        if child.assignee_id:
            notify(
                db,
                user_id=child.assignee_id,
                ntype="request.assigned",
                title=f"Делегированная задача {child.number}",
                body=title,
                entity_type="request",
                entity_id=child.number,
            )

    stage.delegated_request_id = child.id
    stage.status = "waiting"
    stage.updated_at = _now()

    dept = db.get(Department, target_department_id)
    dept_name = dept.name if dept else "отдел"
    _system_comment(
        db,
        req,
        initiator_id,
        f"Этап «{stage.title}» делегирован: создана заявка {child.number} ({dept_name})",
    )

    if req.assignee_id and req.assignee_id != initiator_id:
        notify(
            db,
            user_id=req.assignee_id,
            ntype="request.delegation_created",
            title=f"Делегирование: {req.number}",
            body=f"«{stage.title}» → {child.number}",
            entity_type="request",
            entity_id=req.number,
        )

    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_delegated",
        entity_type="request",
        entity_id=req.number,
        meta={"stage_id": str(stage.id), "child_number": child.number},
    )
    db.commit()
    db.refresh(child)
    db.refresh(stage)
    return child, stage


def add_stage_comment(
    db: Session, user: dict[str, Any], req: Request, stage_id: uuid.UUID, body: str, http_request: Request
) -> RequestStageComment:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя комментировать этапы в закрытой заявке")
    stage = _get_stage(db, req, stage_id)
    text = body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Комментарий не может быть пустым")
    comment = RequestStageComment(stage_id=stage.id, author_id=uuid.UUID(user["id"]), body=text)
    db.add(comment)
    stage.updated_at = _now()
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_commented",
        entity_type="request",
        entity_id=req.number,
        meta={"stage_id": str(stage.id)},
    )
    db.commit()
    db.refresh(comment)
    return comment


def save_stage_attachment(
    db: Session,
    user: dict[str, Any],
    req: Request,
    stage_id: uuid.UUID,
    file: UploadFile,
    http_request: Request,
) -> RequestStageAttachment:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя прикреплять файлы в закрытой заявке")
    stage = _get_stage(db, req, stage_id)
    settings = get_settings()
    max_bytes = settings.wiretech_max_attachment_mb * 1024 * 1024
    quota_bytes = settings.wiretech_request_attachment_quota_mb * 1024 * 1024
    _lock_request_for_upload(db, req.id)
    used = _request_attachment_bytes(db, req.id)
    if used >= quota_bytes:
        raise HTTPException(status_code=413, detail="Квота вложений заявки исчерпана")
    dest_dir = settings.attachments_path / str(req.id) / "stages" / str(stage.id)
    dest_path, safe_name, mime, size = save_validated_upload(
        file, dest_dir, max_bytes=min(max_bytes, quota_bytes - used)
    )

    att = RequestStageAttachment(
        stage_id=stage.id,
        filename=safe_name,
        stored_path=f"{req.id}/stages/{stage.id}/{dest_path.name}",
        mime=mime,
        size=size,
        uploaded_by=uuid.UUID(user["id"]),
    )
    try:
        db.add(att)
        stage.updated_at = _now()
        log_audit(
            db,
            request=http_request,
            actor=user,
            action="request.stage_attachment_uploaded",
            entity_type="request",
            entity_id=req.number,
            meta={"stage_id": str(stage.id), "filename": safe_name, "size": size, "mime": mime},
        )
        db.commit()
        db.refresh(att)
    except Exception:
        db.rollback()
        remove_file(dest_path)
        raise
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(att.id, dest_path, safe_name, req.number)
    return att


def get_stage_attachment_path(db: Session, user: dict[str, Any], req: Request, stage_id: uuid.UUID, att_id: uuid.UUID) -> tuple[RequestStageAttachment, Path]:
    require_request_access(db, user, req)
    stage = _get_stage(db, req, stage_id)
    att = db.get(RequestStageAttachment, att_id)
    if not att or att.stage_id != stage.id:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    path = get_settings().attachments_path / att.stored_path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден на диске")
    return att, path


def delete_stage_attachment(
    db: Session, user: dict[str, Any], req: Request, stage_id: uuid.UUID, att_id: uuid.UUID, http_request: Request
) -> None:
    require_request_access(db, user, req)
    if not can_edit_stages(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя удалять вложения в закрытой заявке")
    stage = _get_stage(db, req, stage_id)
    att = db.get(RequestStageAttachment, att_id)
    if not att or att.stage_id != stage.id:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    if not _can_delete_attachment(db, user, req, att.uploaded_by):
        raise HTTPException(status_code=403, detail="Удалить файл может загрузивший или ответственный")
    path = get_settings().attachments_path / att.stored_path
    attachment_id = att.id
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.stage_attachment_deleted",
        entity_type="request",
        entity_id=req.number,
        meta={"filename": att.filename},
    )
    db.delete(att)
    db.commit()
    remove_file(path)
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(attachment_id)


def _can_manage_request_content(db: Session, user: dict[str, Any], req: Request) -> bool:
    return bool(
        is_initiator(user, req)
        or is_assignee(user, req)
        or is_department_head_for_request(db, user, req)
        or user.get("role") in {"admin", "management"}
    )


def list_watchers(db: Session, user: dict[str, Any], req: Request) -> list[dict[str, Any]]:
    require_request_access(db, user, req)
    rows = db.scalars(
        select(RequestWatcher).where(RequestWatcher.request_id == req.id)
    ).all()
    result = []
    for row in rows:
        watcher = db.get(User, row.user_id)
        result.append(
            {
                "id": str(row.id),
                "user_id": str(row.user_id),
                "display_name": watcher.display_name if watcher else None,
            }
        )
    return result


def add_watcher(
    db: Session,
    user: dict[str, Any],
    req: Request,
    watcher_id: uuid.UUID,
    http_request: Request,
) -> RequestWatcher:
    require_request_access(db, user, req)
    uid = uuid.UUID(user["id"])
    if watcher_id != uid and not _can_manage_request_content(db, user, req):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления наблюдателя")
    watcher = db.get(User, watcher_id)
    if not watcher or not watcher.is_active:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    existing = db.scalar(
        select(RequestWatcher).where(
            RequestWatcher.request_id == req.id,
            RequestWatcher.user_id == watcher_id,
        )
    )
    if existing:
        return existing
    row = RequestWatcher(request_id=req.id, user_id=watcher_id)
    db.add(row)
    if watcher_id != uid:
        notify(
            db,
            user_id=watcher_id,
            ntype="request.watcher_added",
            title=f"Вы добавлены в наблюдатели {req.number}",
            body=req.title,
            entity_type="request",
            entity_id=req.number,
        )
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.watcher_added",
        entity_type="request",
        entity_id=req.number,
        meta={"user_id": str(watcher_id)},
    )
    db.commit()
    db.refresh(row)
    return row


def delete_watcher(
    db: Session,
    user: dict[str, Any],
    req: Request,
    watcher_id: uuid.UUID,
    http_request: Request,
) -> None:
    require_request_access(db, user, req)
    uid = uuid.UUID(user["id"])
    if watcher_id != uid and not _can_manage_request_content(db, user, req):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления наблюдателя")
    row = db.scalar(
        select(RequestWatcher).where(
            RequestWatcher.request_id == req.id,
            RequestWatcher.user_id == watcher_id,
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Наблюдатель не найден")
    db.delete(row)
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.watcher_deleted",
        entity_type="request",
        entity_id=req.number,
        meta={"user_id": str(watcher_id)},
    )
    db.commit()


def list_checklist(db: Session, user: dict[str, Any], req: Request) -> list[dict[str, Any]]:
    require_request_access(db, user, req)
    rows = db.scalars(
        select(RequestChecklistItem)
        .where(RequestChecklistItem.request_id == req.id)
        .order_by(RequestChecklistItem.sort_order, RequestChecklistItem.id)
    ).all()
    return [
        {"id": str(row.id), "title": row.title, "is_done": row.is_done, "sort_order": row.sort_order}
        for row in rows
    ]


def create_checklist_item(
    db: Session,
    user: dict[str, Any],
    req: Request,
    data: dict[str, Any],
    http_request: Request,
) -> RequestChecklistItem:
    require_request_access(db, user, req)
    if req.status in TERMINAL_STATUSES or not _can_manage_request_content(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя изменять чек-лист")
    sort_order = data.get("sort_order")
    if sort_order is None:
        sort_order = (db.scalar(
            select(func.max(RequestChecklistItem.sort_order)).where(
                RequestChecklistItem.request_id == req.id
            )
        ) or 0) + 1
    row = RequestChecklistItem(
        request_id=req.id,
        title=data["title"].strip(),
        sort_order=sort_order,
    )
    db.add(row)
    log_audit(
        db, request=http_request, actor=user, action="request.checklist_created",
        entity_type="request", entity_id=req.number, meta={"title": row.title},
    )
    db.commit()
    db.refresh(row)
    return row


def update_checklist_item(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    data: dict[str, Any],
    http_request: Request,
) -> RequestChecklistItem:
    require_request_access(db, user, req)
    if req.status in TERMINAL_STATUSES or not _can_manage_request_content(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя изменять чек-лист")
    row = db.get(RequestChecklistItem, item_id)
    if not row or row.request_id != req.id:
        raise HTTPException(status_code=404, detail="Пункт не найден")
    for field in ("title", "is_done", "sort_order"):
        if field in data and data[field] is not None:
            setattr(row, field, data[field].strip() if field == "title" else data[field])
    log_audit(
        db, request=http_request, actor=user, action="request.checklist_updated",
        entity_type="request", entity_id=req.number,
        meta={"item_id": str(row.id), "is_done": row.is_done},
    )
    db.commit()
    db.refresh(row)
    return row


def delete_checklist_item(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    http_request: Request,
) -> None:
    require_request_access(db, user, req)
    if req.status in TERMINAL_STATUSES or not _can_manage_request_content(db, user, req):
        raise HTTPException(status_code=403, detail="Нельзя изменять чек-лист")
    row = db.get(RequestChecklistItem, item_id)
    if not row or row.request_id != req.id:
        raise HTTPException(status_code=404, detail="Пункт не найден")
    db.delete(row)
    log_audit(
        db, request=http_request, actor=user, action="request.checklist_deleted",
        entity_type="request", entity_id=req.number, meta={"item_id": str(item_id)},
    )
    db.commit()


def _purge_request_files(db: Session, req: Request, base: Path) -> None:
    for att in list(req.attachments or []):
        remove_file(base / att.stored_path)
    for stage in list(req.stages or []):
        for att in list(stage.attachments or []):
            remove_file(base / att.stored_path)
    req_dir = base / str(req.id)
    if req_dir.exists():
        shutil.rmtree(req_dir, ignore_errors=True)


def _purge_request_tree(db: Session, req: Request, settings) -> None:
    children = db.scalars(select(Request).where(Request.parent_request_id == req.id)).all()
    for child in children:
        _purge_request_tree(db, child, settings)

    for stage in db.scalars(select(RequestStage).where(RequestStage.delegated_request_id == req.id)).all():
        stage.delegated_request_id = None
        if stage.status == "waiting":
            stage.status = "pending"
        stage.updated_at = _now()

    _purge_request_files(db, req, settings.attachments_path)

    for channel in db.scalars(select(ChatChannel).where(ChatChannel.request_id == req.id)).all():
        db.delete(channel)

    db.execute(
        delete(Notification).where(
            Notification.entity_type == "request",
            Notification.entity_id == req.number,
        )
    )
    db.delete(req)


def delete_request(db: Session, user: dict[str, Any], req: Request, http_request: HttpRequest) -> None:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Удалять заявки может только администратор")

    settings = get_settings()
    before = request_to_dict(db, req, include_details=False)
    number = req.number
    log_audit(
        db,
        request=http_request,
        actor=user,
        action="request.deleted",
        entity_type="request",
        entity_id=number,
        before=before,
        meta={"title": before.get("title")},
    )
    _purge_request_tree(db, req, settings)
    db.commit()


def get_history(db: Session, req: Request) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(RequestStatusHistory)
        .where(RequestStatusHistory.request_id == req.id)
        .order_by(RequestStatusHistory.created_at.asc())
    ).all()
    result = []
    for h in rows:
        actor = db.get(User, h.actor_id)
        result.append(
            {
                "from_status": h.from_status,
                "to_status": h.to_status,
                "actor_name": actor.display_name if actor else None,
                "comment": h.comment,
                "created_at": h.created_at.isoformat() if h.created_at else None,
            }
        )
    return result


def list_requests(
    db: Session,
    user: dict[str, Any],
    *,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
    mine: bool = False,
    overdue: bool = False,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    from backend.access import apply_request_visibility

    q = select(Request).order_by(Request.updated_at.desc())
    uid = uuid.UUID(user["id"])

    if mine:
        q = q.where(Request.initiator_id == uid)
    else:
        q = apply_request_visibility(q, user)

    if status:
        q = q.where(Request.status == status)
    if department_id:
        q = q.where(Request.target_department_id == department_id)
    if overdue:
        q = q.where(Request.overdue.is_(True))

    rows = db.scalars(q.offset(offset).limit(limit)).all()
    return [request_to_dict(db, r, include_details=False, user=user) for r in rows if can_view_request(db, user, r)]
