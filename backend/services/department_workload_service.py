"""Нагрузка сотрудников отдела для руководителей: кто на каких задачах/формах."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from backend.access import get_head_for_department, headed_department_ids
from backend.models.orm import (
    ApprovalInstance,
    ApprovalTask,
    Department,
    DrApproval,
    DrRequest,
    DrawingApproval,
    DrawingRequest,
    MrApproval,
    MrRequest,
    NcrReport,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    Request,
    ReworkApproval,
    ReworkRequest,
    User,
    WhRequest,
)
from backend.user_names import user_name_fields

KIND_LABELS = {
    "request": "Заявка",
    "ncr": "NCR",
    "mr": "ПЗ",
    "dr": "ЗР КТД",
    "dwg": "Чертёж",
    "rw": "Rework",
    "wh": "Склад",
    "pr": "PR",
}

NCR_STATUS = {
    "tech_assign": "Назначение технолога",
    "tech_work": "У технологов",
    "otk_close": "Закрытие ОТК",
    "closed": "Закрыт",
}

MR_STATUS = {"draft": "Черновик", "approval": "На согласовании", "om_print": "Печать техдира", "closed": "Закрыто"}
DR_STATUS = {
    "draft": "Черновик",
    "await_pm": "ПМ",
    "await_tech_dir": "Техдир",
    "await_lead_designer": "Старший конструктор",
    "await_responsible": "Конструктор",
    "await_lead_review": "Ведущий",
    "await_initiator": "Технолог",
    "await_configurator": "Конфигуратор",
    "closed": "Закрыто",
}
DWG_STATUS = {
    "draft": "Черновик",
    "await_lead": "Ведущий",
    "await_tech": "Технолог",
    "await_configurator": "Конфигуратор",
    "closed": "Принято",
}
RW_STATUS = {
    "draft": "Черновик",
    "await_otk_head": "Глава ОТК",
    "await_pm": "ПМ",
    "await_tech_dir": "Техдир",
    "await_workshop": "Нач. цеха",
    "await_master": "Мастер",
    "await_qc": "ОТК",
    "closed": "Закрыто",
}
WH_STATUS = {"await_wh_head": "Ожидает склад", "issued": "Выдано"}

MR_ROLE_LABELS = {
    "project_manager": "ПМ",
    "qa_head": "ОТК",
    "workshop_head": "Нач. цеха",
}
DR_ROLE_LABELS = {
    "pm": "ПМ",
    "tech_dir": "Техдир",
    "lead_assign": "Старший конструктор",
    "lead_designer": "Старший конструктор",
    "responsible": "Конструктор",
    "lead_review": "Ведущий",
    "initiator_confirm": "Технолог",
    "initiator_close": "Технолог",
    "configurator": "Конфигуратор",
}
DWG_ROLE_LABELS = {"lead": "Ведущий", "tech": "Технолог", "configurator": "Конфигуратор"}
RW_ROLE_LABELS = {
    "otk_head": "Глава ОТК",
    "pm": "ПМ",
    "tech_dir": "Техдир",
    "workshop": "Нач. цеха",
    "master": "Мастер",
    "qc": "Инженер ОТК",
}


def can_access(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if headed_department_ids(db, uid):
        return True
    return user.get("role") == "head" and bool(user.get("department_id"))


def _require_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access(db, user):
        raise HTTPException(status_code=403, detail="Раздел доступен руководителям отделов")


def allowed_department_ids(db: Session, user: dict[str, Any]) -> list[uuid.UUID]:
    if user.get("role") in {"admin", "management"}:
        return list(db.scalars(select(Department.id).order_by(Department.name)).all())
    uid = uuid.UUID(user["id"])
    ids = set(headed_department_ids(db, uid))
    if user.get("role") == "head" and user.get("department_id"):
        ids.add(uuid.UUID(str(user["department_id"])))
    return sorted(ids, key=str)


def can_reassign_in_department(db: Session, user: dict[str, Any], department_id: uuid.UUID) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if department_id in headed_department_ids(db, uid):
        return True
    if user.get("role") == "head" and user.get("department_id"):
        return department_id == uuid.UUID(str(user["department_id"]))
    return False


def _user_row(db: Session, user_id: uuid.UUID) -> dict[str, Any]:
    u = db.get(User, user_id)
    if not u:
        return {"id": str(user_id), "display_name": "—", "short_name": "—", "job_title": ""}
    names = user_name_fields(u)
    return {
        "id": str(u.id),
        "display_name": u.display_name,
        "short_name": names["short_name"] or u.display_name,
        "job_title": u.job_title or "",
    }


def _dept_members(db: Session, department_id: uuid.UUID) -> list[User]:
    rows = list(
        db.scalars(
            select(User)
            .where(User.department_id == department_id, User.is_active.is_(True))
            .order_by(User.display_name)
        ).all()
    )
    head = get_head_for_department(db, department_id)
    if head and head.is_active and head.id not in {u.id for u in rows}:
        rows.insert(0, head)
    return rows


def _item(
    *,
    user_id: uuid.UUID,
    kind: str,
    entity_id: uuid.UUID,
    number: str,
    title: str,
    role: str,
    status: str,
    status_label: str,
    updated_at: datetime | None,
    reassign_role: str | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "user_id": str(user_id),
        "kind": kind,
        "kind_label": KIND_LABELS.get(kind, kind),
        "id": str(entity_id),
        "number": number,
        "title": title,
        "role": role,
        "status": status,
        "status_label": status_label,
        "link": f"#{kind}/{entity_id}" if kind != "request" else f"#request/{number}",
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
    if reassign_role:
        d["reassign_role"] = reassign_role
    return d


def _doc_title(row: Any) -> str:
    for attr in ("project_name", "title", "product_name", "note"):
        val = getattr(row, attr, None)
        if val and str(val).strip():
            return str(val).strip()[:512]
    num = getattr(row, "number", None) or getattr(row, "display_number", None)
    return str(num or "")


def _collect_for_members(db: Session, member_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    by_user: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    if not member_ids:
        return by_user

    def add(uid: uuid.UUID | None, payload: dict[str, Any]) -> None:
        if uid and uid in member_ids:
            by_user[uid].append(payload)

    # Заявки
    for row in db.scalars(
        select(Request).where(
            Request.assignee_id.in_(member_ids),
            Request.status.notin_(["closed", "rejected", "draft"]),
        )
    ).all():
        add(
            row.assignee_id,
            _item(
                user_id=row.assignee_id,
                kind="request",
                entity_id=row.id,
                number=row.number,
                title=row.title or row.number,
                role="Исполнитель",
                status=row.status,
                status_label=row.status,
                updated_at=row.updated_at,
                reassign_role="assignee",
            ),
        )

    # NCR
    for row in db.scalars(select(NcrReport).where(NcrReport.status != "closed")).all():
        st = NCR_STATUS.get(row.status, row.status)
        if row.tech_assignee_id and row.status in {"tech_work", "otk_close"}:
            add(
                row.tech_assignee_id,
                _item(
                    user_id=row.tech_assignee_id,
                    kind="ncr",
                    entity_id=row.id,
                    number=row.display_number,
                    title=row.product_name or row.display_number,
                    role="Технолог",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                    reassign_role="tech_assignee" if row.status == "tech_work" else None,
                ),
            )
        if row.creator_id and row.status == "tech_assign":
            add(
                row.creator_id,
                _item(
                    user_id=row.creator_id,
                    kind="ncr",
                    entity_id=row.id,
                    number=row.display_number,
                    title=row.product_name or row.display_number,
                    role="Инициатор ОТК",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                ),
            )
        if row.closer_id and row.status == "otk_close":
            add(
                row.closer_id,
                _item(
                    user_id=row.closer_id,
                    kind="ncr",
                    entity_id=row.id,
                    number=row.display_number,
                    title=row.product_name or row.display_number,
                    role="Закрытие ОТК",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                ),
            )
        if row.tech_assignee_id and row.status == "tech_assign" and row.tech_assignee_id in member_ids:
            pass  # assigned but waiting head — skip unless tech head assigns

    # ПЗ
    for row in db.scalars(
        select(MrRequest)
        .where(MrRequest.status != "closed")
        .options(selectinload(MrRequest.approvals))
    ).all():
        st = MR_STATUS.get(row.status, row.status)
        if row.assignee_id:
            add(
                row.assignee_id,
                _item(
                    user_id=row.assignee_id,
                    kind="mr",
                    entity_id=row.id,
                    number=row.number,
                    title=_doc_title(row),
                    role="Исполнитель цеха",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                    reassign_role="assignee",
                ),
            )
        for appr in row.approvals or []:
            if appr.status == "pending" and appr.user_id:
                add(
                    appr.user_id,
                    _item(
                        user_id=appr.user_id,
                        kind="mr",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=f"Согласование · {MR_ROLE_LABELS.get(appr.role, appr.role)}",
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                    ),
                )

    # ЗР КТД
    for row in db.scalars(
        select(DrRequest)
        .where(DrRequest.status != "closed")
        .options(selectinload(DrRequest.approvals))
    ).all():
        st = DR_STATUS.get(row.status, row.status)
        dr_holder_roles = {
            "await_lead_designer": (row.lead_designer_id, "Старший конструктор", "lead_designer"),
            "await_responsible": (row.responsible_designer_id, "Ответственный конструктор", "responsible_designer"),
            "await_configurator": (row.configurator_id, "Конфигуратор", "configurator"),
        }
        holder = dr_holder_roles.get(row.status)
        if holder:
            uid, role, reassign_key = holder
            if uid:
                add(
                    uid,
                    _item(
                        user_id=uid,
                        kind="dr",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=role,
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                        reassign_role=reassign_key,
                    ),
                )
        elif row.status == "await_initiator":
            for uid, role in (
                (row.lead_designer_id, "Ведущий конструктор"),
                (row.responsible_designer_id, "Ответственный конструктор"),
            ):
                if uid:
                    add(
                        uid,
                        _item(
                            user_id=uid,
                            kind="dr",
                            entity_id=row.id,
                            number=row.number,
                            title=_doc_title(row),
                            role=role,
                            status=row.status,
                            status_label=st,
                            updated_at=row.updated_at,
                        ),
                    )
        for appr in row.approvals or []:
            if appr.status == "pending" and appr.user_id:
                add(
                    appr.user_id,
                    _item(
                        user_id=appr.user_id,
                        kind="dr",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=f"Согласование · {DR_ROLE_LABELS.get(appr.role, appr.role)}",
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                    ),
                )

    # Чертежи
    for row in db.scalars(
        select(DrawingRequest)
        .where(DrawingRequest.status != "closed")
        .options(selectinload(DrawingRequest.approvals))
    ).all():
        st = DWG_STATUS.get(row.status, row.status)
        role_map = {
            row.creator_id: "Автор",
            row.lead_id: "Ведущий конструктор",
            row.tech_id: "Технолог",
            row.configurator_id: "Конфигуратор",
        }
        status_holder = {
            "draft": (row.creator_id, "creator"),
            "await_lead": (row.lead_id, "lead"),
            "await_tech": (row.tech_id, "tech"),
            "await_configurator": (row.configurator_id, "configurator"),
        }
        holder_spec = status_holder.get(row.status)
        if holder_spec:
            holder, reassign_key = holder_spec
            if holder:
                add(
                    holder,
                    _item(
                        user_id=holder,
                        kind="dwg",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=role_map.get(holder, "Ответственный"),
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                        reassign_role=reassign_key,
                    ),
                )
        for appr in row.approvals or []:
            if appr.status == "pending" and appr.user_id:
                add(
                    appr.user_id,
                    _item(
                        user_id=appr.user_id,
                        kind="dwg",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=f"Согласование · {DWG_ROLE_LABELS.get(appr.role, appr.role)}",
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                    ),
                )

    # Rework
    rw_holders = {
        "await_otk_head": ("otk_head_id", "Глава ОТК"),
        "await_pm": ("pm_id", "ПМ"),
        "await_tech_dir": ("creator_id", "Инициатор · скан техдира"),
        "await_workshop": ("workshop_id", "Нач. цеха"),
        "await_master": ("master_id", "Мастер"),
        "await_qc": ("qc_engineer_id", "Инженер ОТК"),
    }
    for row in db.scalars(
        select(ReworkRequest)
        .where(ReworkRequest.status != "closed")
        .options(selectinload(ReworkRequest.approvals))
    ).all():
        st = RW_STATUS.get(row.status, row.status)
        if row.status == "draft" and row.creator_id:
            add(
                row.creator_id,
                _item(
                    user_id=row.creator_id,
                    kind="rw",
                    entity_id=row.id,
                    number=row.number,
                    title=_doc_title(row),
                    role="Инициатор",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                ),
            )
        elif row.status in rw_holders:
            field, role = rw_holders[row.status]
            reassign_map = {"await_master": "master", "await_qc": "qc_engineer"}
            uid = getattr(row, field)
            if uid:
                add(
                    uid,
                    _item(
                        user_id=uid,
                        kind="rw",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=role,
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                        reassign_role=reassign_map.get(row.status),
                    ),
                )
        for appr in row.approvals or []:
            if appr.status == "pending" and appr.user_id:
                add(
                    appr.user_id,
                    _item(
                        user_id=appr.user_id,
                        kind="rw",
                        entity_id=row.id,
                        number=row.number,
                        title=_doc_title(row),
                        role=f"Согласование · {RW_ROLE_LABELS.get(appr.role, appr.role)}",
                        status=row.status,
                        status_label=st,
                        updated_at=row.updated_at,
                    ),
                )

    # Склад
    for row in db.scalars(select(WhRequest).where(WhRequest.status != "issued")).all():
        st = WH_STATUS.get(row.status, row.status)
        if row.creator_id and row.status == "await_wh_head":
            add(
                row.creator_id,
                _item(
                    user_id=row.creator_id,
                    kind="wh",
                    entity_id=row.id,
                    number=row.number,
                    title=row.note or row.number,
                    role="Инициатор",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                ),
            )
        if row.wh_head_id and row.status == "await_wh_head":
            add(
                row.wh_head_id,
                _item(
                    user_id=row.wh_head_id,
                    kind="wh",
                    entity_id=row.id,
                    number=row.number,
                    title=row.note or row.number,
                    role="Начальник склада",
                    status=row.status,
                    status_label=st,
                    updated_at=row.updated_at,
                    reassign_role="wh_head",
                ),
            )

    # PR — согласование и логистика
    pr_rows = {
        r.id: r
        for r in db.scalars(
            select(PurchaseRequisition).where(PurchaseRequisition.status.notin_(["draft", "closed", "rejected"]))
        ).all()
    }
    if pr_rows:
        task_rows = db.execute(
            select(ApprovalTask, ApprovalInstance.document_id)
            .join(ApprovalInstance, ApprovalTask.instance_id == ApprovalInstance.id)
            .where(
                ApprovalInstance.document_type == "pr",
                ApprovalInstance.document_id.in_(pr_rows.keys()),
                ApprovalTask.assignee_id.in_(member_ids),
                ApprovalTask.status.in_(["pending", "waiting", "needs_assignee"]),
            )
        ).all()
        for task, doc_id in task_rows:
            pr = pr_rows.get(doc_id)
            if not pr or not task.assignee_id:
                continue
            add(
                task.assignee_id,
                _item(
                    user_id=task.assignee_id,
                    kind="pr",
                    entity_id=pr.id,
                    number=pr.number,
                    title=task.title or pr.number,
                    role=f"Согласование · {task.title or task.step_key}",
                    status=pr.status,
                    status_label=pr.status,
                    updated_at=pr.updated_at,
                ),
            )
        for line in db.scalars(
            select(PurchaseRequisitionLine).where(
                PurchaseRequisitionLine.requisition_id.in_(pr_rows.keys()),
                PurchaseRequisitionLine.logistics_assignee_id.in_(member_ids),
                PurchaseRequisitionLine.logistics_status.in_(["paid", "in_transit", "cargo_pickup", "customs", "warehouse"]),
            )
        ).all():
            pr = pr_rows.get(line.requisition_id)
            if not pr or not line.logistics_assignee_id:
                continue
            add(
                line.logistics_assignee_id,
                _item(
                    user_id=line.logistics_assignee_id,
                    kind="pr",
                    entity_id=pr.id,
                    number=pr.number,
                    title=line.item_name or pr.number,
                    role="Логистика",
                    status=line.logistics_status or pr.status,
                    status_label=line.logistics_status or pr.status,
                    updated_at=pr.updated_at,
                ),
            )

    for uid in by_user:
        by_user[uid].sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return by_user


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    _require_access(db, user)
    dept_ids = allowed_department_ids(db, user)
    depts = db.scalars(select(Department).where(Department.id.in_(dept_ids)).order_by(Department.name)).all()
    return {
        "can_view_all": user.get("role") in {"admin", "management"},
        "departments": [
            {"id": str(d.id), "code": d.code, "name": d.name}
            for d in depts
        ],
    }


def workload(db: Session, user: dict[str, Any], department_id: uuid.UUID | None = None) -> dict[str, Any]:
    _require_access(db, user)
    allowed = allowed_department_ids(db, user)
    if not allowed:
        raise HTTPException(status_code=403, detail="Нет отделов для просмотра")
    if department_id is None:
        department_id = allowed[0]
    if department_id not in allowed:
        raise HTTPException(status_code=403, detail="Нет доступа к этому отделу")

    dept = db.get(Department, department_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Отдел не найден")

    members = _dept_members(db, department_id)
    member_ids = {u.id for u in members}
    by_user = _collect_for_members(db, member_ids)

    can_reassign = can_reassign_in_department(db, user, department_id)
    employees = []
    for u in members:
        items = by_user.get(u.id, [])
        if can_reassign:
            for it in items:
                if it.get("reassign_role"):
                    it["can_reassign"] = True
        employees.append(
            {
                "user": _user_row(db, u.id),
                "items": items,
                "total": len(items),
            }
        )
    employees.sort(key=lambda e: (-e["total"], e["user"]["display_name"]))

    return {
        "department": {"id": str(dept.id), "code": dept.code, "name": dept.name},
        "employees": employees,
        "total_items": sum(e["total"] for e in employees),
        "kind_labels": KIND_LABELS,
        "can_reassign": can_reassign,
    }


_REPORT_KINDS = ("request", "ncr", "mr", "dr", "dwg", "rw", "wh", "pr")


def workload_report(
    db: Session, user: dict[str, Any], department_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """Снимок текущей нагрузки: кто из отдела на каких формах. Не зависит от периода заявок."""
    _require_access(db, user)
    allowed = allowed_department_ids(db, user)
    if department_id is not None:
        if department_id not in allowed:
            raise HTTPException(status_code=403, detail="Нет доступа к этому отделу")
        dept_ids = [department_id]
    else:
        dept_ids = list(allowed)
    depts = {
        row.id: row
        for row in db.scalars(select(Department).where(Department.id.in_(dept_ids))).all()
    } if dept_ids else {}

    members: list[User] = []
    dept_of: dict[uuid.UUID, uuid.UUID] = {}
    for dept_id in dept_ids:
        for member in _dept_members(db, dept_id):
            if member.id in dept_of:
                continue
            members.append(member)
            dept_of[member.id] = dept_id

    by_user = _collect_for_members(db, set(dept_of))
    by_kind = {kind: 0 for kind in _REPORT_KINDS}
    employees: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    for member in members:
        names = user_name_fields(member)
        person = names["short_name"] or member.display_name
        dept = depts.get(dept_of.get(member.id))
        dept_name = dept.name if dept else ""
        counts = {kind: 0 for kind in _REPORT_KINDS}
        for item in by_user.get(member.id, []):
            kind = item.get("kind") or ""
            if kind in counts:
                counts[kind] += 1
                by_kind[kind] += 1
            items.append(
                {
                    "employee": person,
                    "job_title": member.job_title or "",
                    "department": dept_name,
                    "kind": kind,
                    "kind_label": item.get("kind_label") or KIND_LABELS.get(kind, kind),
                    "number": item.get("number") or "",
                    "role": item.get("role") or "",
                    "status": item.get("status_label") or item.get("status") or "",
                    "title": item.get("title") or "",
                }
            )
        employees.append(
            {
                "name": person,
                "job_title": member.job_title or "",
                "department": dept_name,
                "total": sum(counts.values()),
                **counts,
            }
        )
    employees.sort(key=lambda row: (-row["total"], row["department"], row["name"]))
    items.sort(key=lambda row: (row["department"], row["employee"], row["kind_label"], row["number"]))
    return {
        "summary": {
            "employees": len(employees),
            "assignments": sum(by_kind.values()),
            "by_kind": [
                {"kind": kind, "label": KIND_LABELS.get(kind, kind), "count": by_kind[kind]}
                for kind in _REPORT_KINDS
                if by_kind[kind]
            ],
        },
        "employees": employees,
        "items": items,
    }


def workload_report_csv(report: dict[str, Any]) -> str:
    import csv
    import io

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["Сотрудник", "Должность", "Отдел", "Форма", "Номер", "Роль", "Статус", "Тема"])
    for row in report.get("items") or []:
        writer.writerow(
            [
                row.get("employee") or "",
                row.get("job_title") or "",
                row.get("department") or "",
                row.get("kind_label") or "",
                row.get("number") or "",
                row.get("role") or "",
                row.get("status") or "",
                row.get("title") or "",
            ]
        )
    if not report.get("items"):
        writer.writerow(["Нет активных назначений"])
    return output.getvalue()
