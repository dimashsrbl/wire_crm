"""Переназначение активных задач сотрудникам отдела (для руководителей)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.access import (
    is_department_head_for_request,
    validate_request_assignee,
)
from backend.models.orm import (
    DrRequest,
    DrawingRequest,
    MrRequest,
    NcrReport,
    Request,
    ReworkRequest,
    User,
    WhRequest,
)
from backend.services import department_workload_service as dws
from backend.services.ncr_service import is_tech_user_id
from backend.services.notification_service import notify
from backend.user_names import user_name_fields

ROLE_LABELS: dict[str, str] = {
    "assignee": "Исполнитель",
    "responsible_designer": "Ответственный конструктор",
    "lead_designer": "Старший конструктор",
    "creator": "Автор",
    "lead": "Ведущий конструктор",
    "tech": "Технолог",
    "configurator": "Конфигуратор",
    "tech_assignee": "Технолог",
    "master": "Мастер",
    "qc_engineer": "Инженер ОТК",
    "wh_head": "Начальник склада",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def can_reassign_in_department(db: Session, user: dict[str, Any], department_id: uuid.UUID) -> bool:
    return dws.can_reassign_in_department(db, user, department_id)


def _require_reassign_access(db: Session, user: dict[str, Any], department_id: uuid.UUID) -> None:
    dws._require_access(db, user)
    allowed = dws.allowed_department_ids(db, user)
    if department_id not in allowed:
        raise HTTPException(status_code=403, detail="Нет доступа к этому отделу")
    if not can_reassign_in_department(db, user, department_id):
        raise HTTPException(status_code=403, detail="Переназначать задачи может только руководитель отдела")


def _user_brief(u: User) -> dict[str, Any]:
    names = user_name_fields(u)
    return {
        "id": str(u.id),
        "display_name": u.display_name,
        "short_name": names["short_name"] or u.display_name,
        "job_title": u.job_title or "",
    }


def list_candidates(
    db: Session,
    user: dict[str, Any],
    department_id: uuid.UUID,
    *,
    exclude_user_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    _require_reassign_access(db, user, department_id)
    members = dws._dept_members(db, department_id)
    out = []
    for u in members:
        if exclude_user_id and u.id == exclude_user_id:
            continue
        out.append(_user_brief(u))
    return out


def _validate_member(db: Session, department_id: uuid.UUID, user_id: uuid.UUID) -> User:
    u = db.get(User, user_id)
    if not u or not u.is_active:
        raise HTTPException(status_code=400, detail="Сотрудник не найден или неактивен")
    member_ids = {m.id for m in dws._dept_members(db, department_id)}
    if u.id not in member_ids:
        raise HTTPException(status_code=400, detail="Новый исполнитель должен быть из выбранного отдела")
    return u


def _set_pending_user(row: Any, approval_role: str, user_id: uuid.UUID) -> None:
    for a in row.approvals or []:
        if a.status == "pending" and a.role == approval_role:
            a.user_id = user_id
            return


def _notify_reassign(
    db: Session,
    *,
    new_user_id: uuid.UUID,
    ntype: str,
    number: str,
    role_label: str,
    entity_id: uuid.UUID,
) -> None:
    notify(
        db,
        user_id=new_user_id,
        ntype=ntype,
        title=f"{number}: вам переназначена задача",
        body=f"Роль: {role_label}. Откройте документ в WireFlow.",
        entity_type=ntype,
        entity_id=str(entity_id),
    )


def reassign(
    db: Session,
    user: dict[str, Any],
    *,
    department_id: uuid.UUID,
    kind: str,
    entity_id: uuid.UUID,
    role_key: str,
    new_user_id: uuid.UUID,
) -> dict[str, Any]:
    _require_reassign_access(db, user, department_id)
    new_user = _validate_member(db, department_id, new_user_id)
    role_label = ROLE_LABELS.get(role_key, role_key)

    if kind == "request":
        row = db.get(Request, entity_id)
        if not row:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        if row.status in {"closed", "rejected", "draft"}:
            raise HTTPException(status_code=400, detail="Заявка уже закрыта или в черновике")
        if role_key != "assignee":
            raise HTTPException(status_code=400, detail="Некорректная роль для заявки")
        if row.assignment_scope != "person" or not row.assignee_id:
            raise HTTPException(status_code=400, detail="Заявка не назначена на конкретного исполнителя")
        if not is_department_head_for_request(db, user, row) and user.get("role") not in {"admin", "management"}:
            raise HTTPException(status_code=403, detail="Нет прав на переназначение этой заявки")
        if new_user_id == row.assignee_id:
            raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
        validate_request_assignee(db, new_user_id, row.target_department_id, type_id=row.type_id)
        old_id = row.assignee_id
        row.assignee_id = new_user_id
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="request", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "ncr":
        row = db.get(NcrReport, entity_id)
        if not row:
            raise HTTPException(status_code=404, detail="NCR не найден")
        if row.status == "closed":
            raise HTTPException(status_code=400, detail="NCR уже закрыт")
        if role_key != "tech_assignee":
            raise HTTPException(status_code=400, detail="Некорректная роль для NCR")
        if row.status not in {"tech_assign", "tech_work"}:
            raise HTTPException(status_code=400, detail="Переназначение технолога возможно только на этапе работы технологов")
        if not row.tech_assignee_id:
            raise HTTPException(status_code=400, detail="Технолог ещё не назначен")
        if new_user_id == row.tech_assignee_id:
            raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
        if not is_tech_user_id(db, new_user_id):
            raise HTTPException(status_code=400, detail="Исполнитель должен быть из отдела технологов")
        old_id = row.tech_assignee_id
        row.tech_assignee_id = new_user_id
        if row.status == "tech_assign":
            row.status = "tech_work"
            row.tech_assigned_at = _now()
        row.updated_at = _now()
        _notify_reassign(
            db,
            new_user_id=new_user_id,
            ntype="ncr",
            number=row.display_number,
            role_label=role_label,
            entity_id=row.id,
        )
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.display_number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "mr":
        row = db.get(MrRequest, entity_id)
        if not row:
            raise HTTPException(status_code=404, detail="ПЗ не найдена")
        if row.status == "closed":
            raise HTTPException(status_code=400, detail="ПЗ уже закрыта")
        if role_key != "assignee":
            raise HTTPException(status_code=400, detail="Некорректная роль для ПЗ")
        if not row.assignee_id:
            raise HTTPException(status_code=400, detail="Исполнитель не назначен")
        if new_user_id == row.assignee_id:
            raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
        old_id = row.assignee_id
        row.assignee_id = new_user_id
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="mr", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "dr":
        row = db.scalar(
            select(DrRequest).where(DrRequest.id == entity_id).options(selectinload(DrRequest.approvals))
        )
        if not row:
            raise HTTPException(status_code=404, detail="ЗР КТД не найдена")
        if row.status == "closed":
            raise HTTPException(status_code=400, detail="ЗР КТД уже закрыта")
        if role_key == "responsible_designer":
            if row.status != "await_responsible":
                raise HTTPException(status_code=400, detail="Переназначение возможно только на этапе ответственного конструктора")
            if not row.responsible_designer_id:
                raise HTTPException(status_code=400, detail="Ответственный конструктор не назначен")
            if new_user_id == row.responsible_designer_id:
                raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
            old_id = row.responsible_designer_id
            row.responsible_designer_id = new_user_id
            _set_pending_user(row, "responsible", new_user_id)
        elif role_key == "lead_designer":
            if row.status != "await_lead_designer":
                raise HTTPException(status_code=400, detail="Переназначение возможно только на этапе старшего конструктора")
            if not row.lead_designer_id:
                raise HTTPException(status_code=400, detail="Старший конструктор не назначен")
            if new_user_id == row.lead_designer_id:
                raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
            old_id = row.lead_designer_id
            row.lead_designer_id = new_user_id
            _set_pending_user(row, "lead_assign", new_user_id)
            pending_legacy = next((a for a in row.approvals if a.role == "lead_designer" and a.status == "pending"), None)
            if pending_legacy:
                pending_legacy.user_id = new_user_id
        elif role_key == "configurator":
            if row.status != "await_configurator":
                raise HTTPException(status_code=400, detail="Переназначение возможно только на этапе конфигуратора")
            if not row.configurator_id:
                raise HTTPException(status_code=400, detail="Конфигуратор не назначен")
            if new_user_id == row.configurator_id:
                raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
            old_id = row.configurator_id
            row.configurator_id = new_user_id
            _set_pending_user(row, "configurator", new_user_id)
        else:
            raise HTTPException(status_code=400, detail="Некорректная роль для ЗР КТД")
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="dr", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "dwg":
        row = db.scalar(
            select(DrawingRequest)
            .where(DrawingRequest.id == entity_id)
            .options(selectinload(DrawingRequest.approvals))
        )
        if not row:
            raise HTTPException(status_code=404, detail="Чертёж не найден")
        if row.status == "closed":
            raise HTTPException(status_code=400, detail="Чертёж уже закрыт")
        field_map = {
            "creator": ("creator_id", "draft", None),
            "lead": ("lead_id", "await_lead", "lead"),
            "tech": ("tech_id", "await_tech", "tech"),
            "configurator": ("configurator_id", "await_configurator", "configurator"),
        }
        spec = field_map.get(role_key)
        if not spec:
            raise HTTPException(status_code=400, detail="Некорректная роль для чертежа")
        field, required_status, approval_role = spec
        if row.status != required_status:
            raise HTTPException(status_code=400, detail="Переназначение недоступно на текущем этапе")
        old_id = getattr(row, field)
        if not old_id:
            raise HTTPException(status_code=400, detail="Исполнитель не назначен")
        if new_user_id == old_id:
            raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
        setattr(row, field, new_user_id)
        if approval_role:
            _set_pending_user(row, approval_role, new_user_id)
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="dwg", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "rw":
        row = db.scalar(
            select(ReworkRequest)
            .where(ReworkRequest.id == entity_id)
            .options(selectinload(ReworkRequest.approvals))
        )
        if not row:
            raise HTTPException(status_code=404, detail="Rework не найден")
        if row.status == "closed":
            raise HTTPException(status_code=400, detail="Rework уже закрыт")
        if role_key == "master":
            if row.status != "await_master":
                raise HTTPException(status_code=400, detail="Переназначение возможно только на этапе мастера")
            if not row.master_id:
                raise HTTPException(status_code=400, detail="Мастер не назначен")
            if new_user_id == row.master_id:
                raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
            old_id = row.master_id
            row.master_id = new_user_id
            _set_pending_user(row, "master", new_user_id)
        elif role_key == "qc_engineer":
            if row.status != "await_qc":
                raise HTTPException(status_code=400, detail="Переназначение возможно только на этапе инженера ОТК")
            if not row.qc_engineer_id:
                raise HTTPException(status_code=400, detail="Инженер ОТК не назначен")
            if new_user_id == row.qc_engineer_id:
                raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
            old_id = row.qc_engineer_id
            row.qc_engineer_id = new_user_id
            _set_pending_user(row, "qc", new_user_id)
        else:
            raise HTTPException(status_code=400, detail="Некорректная роль для Rework")
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="rw", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    if kind == "wh":
        row = db.get(WhRequest, entity_id)
        if not row:
            raise HTTPException(status_code=404, detail="Заявка склада не найдена")
        if row.status != "await_wh_head":
            raise HTTPException(status_code=400, detail="Переназначение недоступно на текущем этапе")
        if role_key != "wh_head":
            raise HTTPException(status_code=400, detail="Некорректная роль для склада")
        if not row.wh_head_id:
            raise HTTPException(status_code=400, detail="Начальник склада не назначен")
        if new_user_id == row.wh_head_id:
            raise HTTPException(status_code=400, detail="Укажите другого сотрудника")
        old_id = row.wh_head_id
        row.wh_head_id = new_user_id
        row.updated_at = _now()
        _notify_reassign(db, new_user_id=new_user_id, ntype="wh", number=row.number, role_label=role_label, entity_id=row.id)
        db.commit()
        return {
            "ok": True,
            "kind": kind,
            "id": str(row.id),
            "number": row.number,
            "role_key": role_key,
            "old_user_id": str(old_id),
            "new_user": _user_brief(new_user),
        }

    raise HTTPException(status_code=400, detail=f"Переназначение для типа «{kind}» не поддерживается")
