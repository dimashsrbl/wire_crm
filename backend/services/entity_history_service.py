"""Единая история изменений документов и заявок для UI «кто · когда · что»."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.audit import log_audit
from backend.models.orm import (
    ApprovalInstance,
    ApprovalTask,
    AuditEvent,
    DrApproval,
    DrRequest,
    DrawingApproval,
    DrawingRequest,
    MrApproval,
    MrRequest,
    NcrReport,
    PurchaseRequisition,
    RedLineApproval,
    RedLineRequest,
    Request,
    RequestStatusHistory,
    ReworkApproval,
    ReworkRequest,
    User,
    WhRequest,
    AckSheet,
    AckSigner,
    EcpRequest,
    DevconRequest,
    TransferAct,
    TransferActApproval,
)
from backend.user_names import user_name_fields

ACTION_LABELS: dict[str, str] = {
    "pr.created": "Создан PR",
    "pr.updated": "Изменён PR",
    "pr.submitted": "PR отправлен на согласование",
    "pr.deleted": "PR удалён",
    "ncr.created": "Создан NCR",
    "ncr.updated": "Изменён NCR",
    "ncr.submitted": "NCR отправлен на согласование",
    "ncr.closed": "NCR закрыт",
    "mr.created": "Создано ПЗ",
    "mr.updated": "Изменено ПЗ",
    "mr.submitted": "ПЗ отправлено на согласование",
    "mr.closed": "ПЗ закрыто",
    "dr.created": "Создан DR",
    "dr.updated": "Изменён DR",
    "dr.submitted": "DR отправлен на согласование",
    "dr.closed": "DR закрыт",
    "dwg.created": "Создан чертёж",
    "dwg.updated": "Изменён чертёж",
    "dwg.submitted": "Чертёж отправлен на согласование",
    "dwg.closed": "Чертёж принят",
    "rw.created": "Создана переделка",
    "rw.updated": "Изменена переделка",
    "rw.submitted": "Переделка отправлена на согласование",
    "rw.closed": "Переделка закрыта",
    "wh.created": "Создан запрос на склад",
    "wh.updated": "Изменён запрос на склад",
    "wh.issued": "Материалы выданы со склада",
    "ack.created": "Создан лист ознакомления",
    "ack.submitted": "Лист отправлен на ознакомление",
    "ack.signed": "Сотрудник ознакомился",
    "ack.edit": "Лист открыт на редактирование",
    "ack.closed": "Лист ознакомления закрыт",
    "request.created": "Заявка создана",
    "request.updated": "Заявка изменена",
    "request.status": "Изменён статус заявки",
}


def _name(user: User | None) -> str:
    if not user:
        return "Система"
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or user.login or "—"


def _item(
    at: datetime | None,
    actor_name: str | None,
    text: str,
    *,
    detail: str | None = None,
) -> dict[str, Any]:
    body = (detail or "").strip()
    if body:
        text = f"{text}: {body}"
    if at and at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return {
        "at": at.isoformat() if at else None,
        "actor_name": actor_name or "—",
        "text": text,
    }


def log_form_revision(
    db: Session,
    *,
    actor: dict[str, Any] | None,
    entity_type: str,
    entity_id: str,
    role: str = "",
    role_label: str = "",
    comment: str = "",
) -> AuditEvent:
    """Возврат на доработку. Журнал не стирается, когда маршрут запускают заново."""
    text = (comment or "").strip()
    label = (role_label or role or "Согласующий").strip()
    summary = f"Возврат на доработку ({label})"
    if text:
        summary = f"{summary}: {text}"
    return log_entity_event(
        db,
        actor=actor,
        entity_type=entity_type,
        entity_id=str(entity_id),
        action=f"{entity_type}.revision",
        summary=summary,
        meta={"role": role or "", "role_label": label, "comment": text},
    )


def list_form_revisions(
    db: Session,
    entity_type: str,
    entity_id: Any,
    *,
    role_labels: dict[str, str] | None = None,
    hide_comments: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Прошлые возвраты. Комментарий, который ещё стоит на текущем шаге, не дублируется."""
    events = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == entity_type,
            AuditEvent.entity_id == str(entity_id),
            AuditEvent.action == f"{entity_type}.revision",
        )
        .order_by(AuditEvent.at.asc())
    ).all()
    hidden = {c.strip() for c in (hide_comments or set()) if c and str(c).strip()}
    actor_ids = {e.actor_id for e in events if e.actor_id}
    actors: dict[uuid.UUID, User] = {}
    if actor_ids:
        for person in db.scalars(select(User).where(User.id.in_(actor_ids))).all():
            actors[person.id] = person
    labels = role_labels or {}
    items: list[dict[str, Any]] = []
    for event in events:
        meta = event.meta_json or {}
        comment = (meta.get("comment") or "").strip()
        if comment and comment in hidden:
            continue
        role = (meta.get("role") or "").strip().lower()
        # Служебные/админские возвраты не показываем в блоке «Возвраты на доработку»
        if role in {"system", "admin", "management"} or (event.actor_login or "").lower() in {
            "system",
            "local",
        }:
            continue
        if event.actor_id is None and role in {"", "system"}:
            continue
        person = actors.get(event.actor_id) if event.actor_id else None
        at = event.at
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        items.append(
            {
                "at": at.isoformat() if at else None,
                "role": meta.get("role") or "",
                "role_label": meta.get("role_label") or labels.get(meta.get("role") or "", meta.get("role") or "") or "Согласующий",
                "actor_name": _name(person) if person else "",
                "comment": comment,
            }
        )
    return items


def log_entity_event(
    db: Session,
    *,
    actor: dict[str, Any] | None,
    entity_type: str,
    entity_id: str,
    summary: str,
    action: str | None = None,
    request: Request | None = None,
    meta: dict[str, Any] | None = None,
) -> AuditEvent:
    payload = dict(meta or {})
    payload["summary"] = summary
    return log_audit(
        db,
        request=request,
        actor=actor,
        action=action or f"{entity_type}.event",
        entity_type=entity_type,
        entity_id=entity_id,
        meta=payload,
    )


def _approval_status_text(status: str, role_label: str) -> str | None:
    st = (status or "").lower()
    if st == "approved":
        return f"Согласовано ({role_label})"
    if st == "revision":
        return f"Возврат на доработку ({role_label})"
    if st == "rejected":
        return f"Отклонено ({role_label})"
    if st == "pending":
        return f"Ожидает согласования ({role_label})"
    return None


def _events_from_role_approvals(
    approvals: list[Any],
    role_labels: dict[str, str],
    *,
    submitted_at: datetime | None = None,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if submitted_at:
        events.append(_item(submitted_at, None, "Отправлено на согласование"))
    for a in sorted(approvals, key=lambda x: getattr(x, "role", "")):
        role_label = role_labels.get(getattr(a, "role", ""), getattr(a, "role", ""))
        user = getattr(a, "user", None)
        actor = _name(user)
        text = _approval_status_text(getattr(a, "status", ""), role_label)
        if not text:
            continue
        at = getattr(a, "decided_at", None) or submitted_at
        comment = getattr(a, "comment", None)
        events.append(_item(at, actor, text, detail=comment))
    return events


def _audit_events(db: Session, entity_type: str, entity_id: str) -> list[dict[str, Any]]:
    ids = {entity_id}
    try:
        uid = uuid.UUID(entity_id)
        ids.add(str(uid))
    except ValueError:
        pass
    rows = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.entity_type == entity_type, AuditEvent.entity_id.in_(ids))
        .order_by(AuditEvent.at.asc())
    ).all()
    out: list[dict[str, Any]] = []
    actor_ids = {r.actor_id for r in rows if r.actor_id}
    users: dict[uuid.UUID, User] = {}
    if actor_ids:
        for u in db.scalars(select(User).where(User.id.in_(actor_ids))).all():
            users[u.id] = u
    for row in rows:
        meta = row.meta_json or {}
        text = meta.get("summary") or ACTION_LABELS.get(row.action or "", (row.action or "Событие").replace(".", " — "))
        actor = users.get(row.actor_id) if row.actor_id else None
        out.append(
            _item(
                row.at,
                _name(actor) if actor else (row.actor_login or "—"),
                text,
                detail=(meta.get("detail") or ""),
            )
        )
    return out


def _merge_events(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str | None, str, str]] = set()
    for group in groups:
        for ev in group:
            key = (ev.get("at"), ev.get("actor_name") or "", ev.get("text") or "")
            if key in seen:
                continue
            seen.add(key)
            merged.append(ev)
    merged.sort(key=lambda x: x.get("at") or "")
    return merged


def _synthetic_pr(db: Session, pr_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.get(PurchaseRequisition, pr_id)
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан PR {row.number}")]
    inst = db.scalar(
        select(ApprovalInstance)
        .where(ApprovalInstance.document_type == "pr", ApprovalInstance.document_id == pr_id)
        .options(
            joinedload(ApprovalInstance.created_by),
            selectinload(ApprovalInstance.tasks).joinedload(ApprovalTask.assignee),
        )
        .order_by(ApprovalInstance.created_at.desc())
    )
    if inst:
        events.append(_item(inst.created_at, _name(inst.created_by), "Запущено согласование PR"))
        for t in sorted(inst.tasks, key=lambda x: (x.sort_order, x.created_at or datetime.min.replace(tzinfo=timezone.utc))):
            assignee = t.assignee
            actor = _name(assignee)
            at = t.decided_at or t.started_at or t.created_at
            decision = (t.decision or "").lower()
            if decision in {"app", "approved"}:
                events.append(_item(at, actor, f"Согласовано: {t.title}", detail=t.comment))
            elif decision in {"rej", "rejected"}:
                events.append(_item(at, actor, f"Отклонено: {t.title}", detail=t.comment))
            elif decision in {"rev", "revision"}:
                events.append(_item(at, actor, f"На доработку: {t.title}", detail=t.comment))
            elif t.status == "pending":
                events.append(_item(at or inst.created_at, actor, f"Ожидает: {t.title}"))
    if row.status == "closed":
        events.append(_item(row.updated_at, None, "PR закрыт"))
    elif row.status == "revision":
        events.append(_item(row.updated_at, None, "PR на доработке"))
    return events


def _load_doc_with_approvals(db: Session, model, doc_id: uuid.UUID, approval_attr: str):
    return db.scalars(
        select(model)
        .where(model.id == doc_id)
        .options(
            joinedload(model.creator),
            selectinload(getattr(model, approval_attr)).joinedload(
                {"mr": MrApproval, "dr": DrApproval, "drawing": DrawingApproval, "rework": ReworkApproval}[
                    approval_attr.split("_")[0] if False else approval_attr
                ].user
            ),
        )
    ).unique().first()


def _synthetic_mr(db: Session, mr_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(MrRequest)
        .where(MrRequest.id == mr_id)
        .options(joinedload(MrRequest.creator), selectinload(MrRequest.approvals).joinedload(MrApproval.user))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создано ПЗ {row.number}")]
    from backend.services.mr_service import ROLE_LABELS

    events.extend(_events_from_role_approvals(row.approvals, ROLE_LABELS, submitted_at=row.submitted_at))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "ПЗ закрыто"))
    return events


def _synthetic_dr(db: Session, dr_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(DrRequest)
        .where(DrRequest.id == dr_id)
        .options(joinedload(DrRequest.creator), selectinload(DrRequest.approvals).joinedload(DrApproval.user))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан DR {row.number}")]
    from backend.services.dr_service import ROLE_LABELS

    events.extend(_events_from_role_approvals(row.approvals, ROLE_LABELS, submitted_at=row.submitted_at))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "DR закрыт"))
    return events


def _synthetic_dwg(db: Session, dwg_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(DrawingRequest)
        .where(DrawingRequest.id == dwg_id)
        .options(joinedload(DrawingRequest.creator), selectinload(DrawingRequest.approvals).joinedload(DrawingApproval.user))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан чертёж {row.number}")]
    from backend.services.dwg_service import ROLE_LABELS

    events.extend(_events_from_role_approvals(row.approvals, ROLE_LABELS, submitted_at=row.submitted_at))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "Чертёж принят"))
    if row.revision_comment:
        events.append(_item(row.updated_at, None, "Возврат на доработку", detail=row.revision_comment))
    return events


def _synthetic_redline(db: Session, redline_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(RedLineRequest)
        .where(RedLineRequest.id == redline_id)
        .options(
            joinedload(RedLineRequest.creator),
            selectinload(RedLineRequest.approvals).joinedload(RedLineApproval.user),
        )
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан Red Line {row.number}")]
    from backend.services.redline_service import ROLE_LABELS

    events.extend(_events_from_role_approvals(row.approvals, ROLE_LABELS, submitted_at=row.submitted_at))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "Red Line принят"))
    if row.revision_comment:
        events.append(_item(row.updated_at, None, "Возврат на доработку", detail=row.revision_comment))
    return events


def _synthetic_rw(db: Session, rw_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(ReworkRequest)
        .where(ReworkRequest.id == rw_id)
        .options(joinedload(ReworkRequest.creator), selectinload(ReworkRequest.approvals).joinedload(ReworkApproval.user))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создана переделка {row.number}")]
    from backend.services.rw_service import ROLE_LABELS

    events.extend(_events_from_role_approvals(row.approvals, ROLE_LABELS, submitted_at=row.submitted_at))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "Переделка закрыта"))
    if row.revision_comment:
        events.append(_item(row.updated_at, None, "Возврат на доработку", detail=row.revision_comment))
    return events


def _synthetic_ta(db: Session, act_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(TransferAct)
        .where(TransferAct.id == act_id)
        .options(
            joinedload(TransferAct.creator),
            selectinload(TransferAct.approvals).joinedload(TransferActApproval.user),
        )
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан акт {row.number}")]
    if row.submitted_at:
        events.append(_item(row.submitted_at, _name(row.creator), "Отправлен на согласование"))
    from backend.services.transfer_act_service import ROLE_LABELS

    for a in row.approvals:
        label = ROLE_LABELS.get(a.role, a.role)
        if a.status == "claimed" and a.claimed_at:
            events.append(_item(a.claimed_at, _name(a.user), f"{label}: взято в работу"))
        if a.status == "approved" and a.decided_at:
            events.append(_item(a.decided_at, _name(a.user), f"{label}: согласовано"))
    if row.closed_at:
        events.append(_item(row.closed_at, None, "Акт закрыт"))
    if row.revision_comment:
        events.append(_item(row.updated_at, None, "Возврат на доработку", detail=row.revision_comment))
    return events


def _synthetic_ncr(db: Session, ncr_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(NcrReport)
        .where(NcrReport.id == ncr_id)
        .options(joinedload(NcrReport.creator), joinedload(NcrReport.closer))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан NCR {row.display_number}")]
    if row.tech_submitted_at:
        events.append(_item(row.tech_submitted_at, None, "Раздел технолога сдан"))
    if row.submitted_at:
        events.append(_item(row.submitted_at, None, "NCR отправлен на согласование"))
    if row.closed_at:
        events.append(_item(row.closed_at, _name(row.closer) if row.closer else None, "NCR закрыт"))
    if row.status == "revision" and row.revision_comment:
        events.append(_item(row.updated_at, None, "Возврат на доработку", detail=row.revision_comment))
    return events


def _synthetic_wh(db: Session, wh_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(WhRequest)
        .where(WhRequest.id == wh_id)
        .options(joinedload(WhRequest.creator), joinedload(WhRequest.wh_head), joinedload(WhRequest.issuer))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан запрос на склад {row.number}")]
    if row.submitted_at:
        events.append(_item(row.submitted_at, _name(row.creator), "Запрос отправлен начальнику склада"))
    if row.issued_at:
        events.append(_item(row.issued_at, _name(row.issuer), "Материалы выданы", detail=row.issue_comment))
    return events


def _synthetic_ecp(db: Session, ecp_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(EcpRequest)
        .where(EcpRequest.id == ecp_id)
        .options(
            joinedload(EcpRequest.creator),
            joinedload(EcpRequest.quality_user),
            joinedload(EcpRequest.warehouse_user),
            joinedload(EcpRequest.procurement_user),
            joinedload(EcpRequest.pm_user),
            joinedload(EcpRequest.tech_dir_user),
        )
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан ECP {row.number}")]
    if row.submitted_at:
        events.append(_item(row.submitted_at, _name(row.creator), "Отправлен на ОТК"))
    steps = (
        (row.quality_signed_at, row.quality_user, "Подписал ОТК"),
        (row.warehouse_signed_at, row.warehouse_user, "Подписал склад"),
        (row.procurement_signed_at, row.procurement_user, "Подписал закуп"),
        (row.pm_signed_at, row.pm_user, "Подписал проектный менеджер"),
        (row.td_signed_at, row.tech_dir_user, "Подписал технический директор"),
    )
    for at, person, text in steps:
        if at:
            events.append(_item(at, _name(person), text))
    if row.closed_at:
        label = "ECP утверждён" if row.status == "approved" else "ECP закрыт"
        events.append(_item(row.closed_at, None, label))
    return events


def _synthetic_devcon(db: Session, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(DevconRequest)
        .where(DevconRequest.id == doc_id)
        .options(
            joinedload(DevconRequest.creator),
            joinedload(DevconRequest.tech_dir_user),
            joinedload(DevconRequest.pm_user),
            joinedload(DevconRequest.workshop_user),
            joinedload(DevconRequest.industrial_user),
            joinedload(DevconRequest.design_user),
            joinedload(DevconRequest.procurement_user),
            joinedload(DevconRequest.qc_user),
        )
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан DEV-CON {row.number}")]
    if row.submitted_at:
        events.append(_item(row.submitted_at, _name(row.creator), "Отправлен на согласование"))
    steps = (
        (row.tech_dir_signed_at, row.tech_dir_user, row.tech_dir_decision, "Технический директор"),
        (row.pm_signed_at, row.pm_user, row.pm_decision, "Проектный менеджер"),
        (row.workshop_signed_at, row.workshop_user, row.workshop_decision, "Начальник цеха"),
        (row.industrial_signed_at, row.industrial_user, row.industrial_decision, "Инженер-технолог"),
        (row.design_signed_at, row.design_user, row.design_decision, "Инженер-конструктор"),
        (row.procurement_signed_at, row.procurement_user, row.procurement_decision, "Закуп"),
        (row.qc_signed_at, row.qc_user, row.qc_decision, "Инженер ОТК"),
    )
    for at, person, decision, title in steps:
        if at:
            verb = "согласовал" if decision == "approved" else "отклонил"
            events.append(_item(at, _name(person), f"{title} {verb}"))
    if row.closed_at:
        label = "DEV-CON утверждён" if row.status == "approved" else "DEV-CON отклонён"
        events.append(_item(row.closed_at, None, label))
    return events


def _synthetic_ack(db: Session, ack_id: uuid.UUID) -> list[dict[str, Any]]:
    row = db.scalars(
        select(AckSheet)
        .where(AckSheet.id == ack_id)
        .options(joinedload(AckSheet.creator), selectinload(AckSheet.signers).joinedload(AckSigner.user))
    ).unique().first()
    if not row:
        return []
    events = [_item(row.created_at, _name(row.creator), f"Создан лист ознакомления {row.number}")]
    if row.submitted_at:
        events.append(_item(row.submitted_at, _name(row.creator), "Отправлен на ознакомление"))
    if row.edited_at:
        events.append(
            _item(
                row.edited_at,
                _name(row.creator),
                "Открыто редактирование",
                detail=row.edit_reason or None,
            )
        )
    for s in sorted(row.signers, key=lambda x: x.sort_order):
        if s.status == "approved" and s.decided_at:
            events.append(
                _item(
                    s.decided_at,
                    s.short_name or _name(s.user),
                    f"Ознакомился · {s.job_title or ''}".strip(" ·"),
                    detail=s.comment,
                )
            )
    if row.closed_at:
        events.append(_item(row.closed_at, None, "Все ознакомились, лист закрыт"))
    return events


def _synthetic_request(db: Session, req: Request) -> list[dict[str, Any]]:
    initiator = db.get(User, req.initiator_id)
    events = [_item(req.created_at, _name(initiator), f"Создана заявка {req.number}", detail=req.title)]
    for h in db.scalars(
        select(RequestStatusHistory).where(RequestStatusHistory.request_id == req.id).order_by(RequestStatusHistory.created_at)
    ).all():
        actor = db.get(User, h.actor_id)
        label_from = h.from_status or "—"
        label_to = h.to_status or "—"
        events.append(
            _item(
                h.created_at,
                _name(actor),
                f"Статус: {label_from} → {label_to}",
                detail=h.comment,
            )
        )
    if req.closed_at:
        events.append(_item(req.closed_at, None, "Заявка закрыта"))
    return events


def _get_request_by_ref(db: Session, ref: str) -> Request:
    try:
        rid = uuid.UUID(ref)
        row = db.get(Request, rid)
        if row:
            return row
    except ValueError:
        pass
    row = db.scalar(select(Request).where(Request.number == ref))
    if not row:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return row


def _assert_can_view(db: Session, user: dict[str, Any], entity_type: str, entity_id: str) -> None:
    et = entity_type.lower().strip()
    if et == "request":
        from backend.access import can_view_request

        req = _get_request_by_ref(db, entity_id)
        if not can_view_request(db, user, req):
            raise HTTPException(status_code=403, detail="Нет доступа")
        return
    try:
        doc_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректный ID") from exc

    if et == "pr":
        from backend.services import pr_service as svc

        row = svc._get_pr(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "ncr":
        from backend.services import ncr_service as svc

        row = svc._get(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "mr":
        from backend.services import mr_service as svc

        row = svc._load_mr(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "dr":
        from backend.services import dr_service as svc

        row = svc._load_dr(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "dwg":
        from backend.services import dwg_service as svc

        row = svc._load(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "redline":
        from backend.services import redline_service as svc

        row = svc._load(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "rw":
        from backend.services import rw_service as svc

        row = svc._load_rw(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "wh":
        from backend.services import wh_service as svc

        row = svc._load(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "ack":
        from backend.services import ack_service as svc

        row = svc._load(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    elif et == "ecp":
        from backend.services import ecp_service as svc

        row = svc._get(db, doc_id)
        svc._require_view(db, user, row)
    elif et == "devcon":
        from backend.services import devcon_service as svc

        row = svc._get(db, doc_id)
        svc._require_view(db, user, row)
    elif et == "ta":
        from backend.services import transfer_act_service as svc

        row = svc._load(db, doc_id)
        if not svc._can_view(db, user, row):
            raise HTTPException(status_code=403, detail="Нет доступа")
    else:
        raise HTTPException(status_code=400, detail=f"Неизвестный тип: {entity_type}")


def list_entity_history(
    db: Session,
    user: dict[str, Any],
    entity_type: str,
    entity_id: str,
) -> list[dict[str, Any]]:
    et = entity_type.lower().strip()
    _assert_can_view(db, user, et, entity_id)

    synthetic: list[dict[str, Any]] = []
    audit_ids = {entity_id}
    if et != "request":
        try:
            audit_ids.add(str(uuid.UUID(entity_id)))
        except ValueError:
            pass
    else:
        from backend.access import can_view_request

        req = _get_request_by_ref(db, entity_id)
        synthetic = _synthetic_request(db, req)
        audit_ids.add(str(req.id))
        audit_ids.add(req.number)

    if et == "pr":
        synthetic = _synthetic_pr(db, uuid.UUID(entity_id))
    elif et == "ncr":
        synthetic = _synthetic_ncr(db, uuid.UUID(entity_id))
    elif et == "mr":
        synthetic = _synthetic_mr(db, uuid.UUID(entity_id))
    elif et == "dr":
        synthetic = _synthetic_dr(db, uuid.UUID(entity_id))
    elif et == "dwg":
        synthetic = _synthetic_dwg(db, uuid.UUID(entity_id))
    elif et == "redline":
        synthetic = _synthetic_redline(db, uuid.UUID(entity_id))
    elif et == "rw":
        synthetic = _synthetic_rw(db, uuid.UUID(entity_id))
    elif et == "wh":
        synthetic = _synthetic_wh(db, uuid.UUID(entity_id))
    elif et == "ack":
        synthetic = _synthetic_ack(db, uuid.UUID(entity_id))
    elif et == "ecp":
        synthetic = _synthetic_ecp(db, uuid.UUID(entity_id))
    elif et == "devcon":
        synthetic = _synthetic_devcon(db, uuid.UUID(entity_id))
    elif et == "ta":
        synthetic = _synthetic_ta(db, uuid.UUID(entity_id))

    audit_parts: list[dict[str, Any]] = []
    for aid in audit_ids:
        audit_parts.extend(_audit_events(db, et, aid))

    return _merge_events(synthetic, audit_parts)
