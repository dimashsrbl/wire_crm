from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from backend.models.orm import (
    DepartmentHead,
    Project,
    ProjectMember,
    Request,
    RequestWatcher,
    User,
)


def is_head_of_department(db: Session, user_id: uuid.UUID, department_id: uuid.UUID) -> bool:
    row = db.scalar(
        select(DepartmentHead).where(
            DepartmentHead.user_id == user_id,
            DepartmentHead.department_id == department_id,
        )
    )
    return row is not None


def user_in_department(user: dict[str, Any], department_id: uuid.UUID) -> bool:
    if not user.get("department_id"):
        return False
    return uuid.UUID(user["department_id"]) == department_id


def user_is_head(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"head", "admin"}:
        uid = uuid.UUID(user["id"])
        return (
            db.scalar(select(DepartmentHead).where(DepartmentHead.user_id == uid)) is not None
            or user.get("role") == "admin"
        )
    return False


def get_head_for_department(db: Session, department_id: uuid.UUID) -> User | None:
    row = db.scalar(select(DepartmentHead).where(DepartmentHead.department_id == department_id))
    if not row:
        return None
    return db.get(User, row.user_id)


def is_workshop_head_user_id(db: Session, user_id: uuid.UUID) -> bool:
    """Начальник цеха — руководитель отдела production (Цех)."""
    from backend.models.orm import Department

    prod = db.scalar(select(Department).where(Department.code == "production"))
    if not prod:
        return False
    u = db.get(User, user_id)
    if not u or not u.is_active:
        return False
    return is_head_of_department(db, user_id, prod.id)


def is_workshop_head(db: Session, user: dict[str, Any]) -> bool:
    try:
        uid = uuid.UUID(user["id"])
    except Exception:
        return False
    return is_workshop_head_user_id(db, uid)


def can_view_request(db: Session, user: dict[str, Any], req: Request) -> bool:
    """Сотрудник видит заявку только если:
    - он инициатор;
    - заявка назначена на него;
    - заявка упала в его отдел (target_department);
    - он watcher (в т.ч. после делегирования);
    - он зафиксированный head заявки.
    Admin и management видят всё.
    """
    uid = uuid.UUID(user["id"])
    role = user.get("role")

    if role in {"admin", "management"}:
        return True

    if req.initiator_id == uid or req.assignee_id == uid or req.head_id == uid:
        return True

    if user.get("department_id") and req.target_department_id == uuid.UUID(user["department_id"]):
        return True

    watcher = db.scalar(
        select(RequestWatcher).where(RequestWatcher.request_id == req.id, RequestWatcher.user_id == uid)
    )
    return watcher is not None


def request_visibility_clause(user: dict[str, Any]):
    """SQL-предикат видимости заявок. None = без ограничений (admin/management)."""
    role = user.get("role")
    if role in {"admin", "management"}:
        return None

    uid = uuid.UUID(user["id"])
    clauses = [
        Request.initiator_id == uid,
        Request.assignee_id == uid,
        Request.head_id == uid,
        Request.id.in_(select(RequestWatcher.request_id).where(RequestWatcher.user_id == uid)),
    ]
    if user.get("department_id"):
        clauses.append(Request.target_department_id == uuid.UUID(user["department_id"]))
    return or_(*clauses)


def apply_request_visibility(query: Select, user: dict[str, Any]) -> Select:
    clause = request_visibility_clause(user)
    if clause is None:
        return query
    return query.where(clause)


def require_request_access(db: Session, user: dict[str, Any], req: Request) -> None:
    if not can_view_request(db, user, req):
        raise HTTPException(status_code=403, detail="Нет доступа к заявке")


def can_edit_draft(user: dict[str, Any], req: Request) -> bool:
    return req.status == "draft" and uuid.UUID(user["id"]) == req.initiator_id


def is_initiator(user: dict[str, Any], req: Request) -> bool:
    return uuid.UUID(user["id"]) == req.initiator_id


def is_assignee(user: dict[str, Any], req: Request) -> bool:
    return req.assignee_id is not None and uuid.UUID(user["id"]) == req.assignee_id


def is_department_head_for_request(db: Session, user: dict[str, Any], req: Request) -> bool:
    if user.get("role") == "admin":
        return True
    uid = uuid.UUID(user["id"])
    return is_head_of_department(db, uid, req.target_department_id) or req.head_id == uid


def validate_assignee_in_department(db: Session, assignee_id: uuid.UUID, department_id: uuid.UUID) -> User:
    assignee = db.get(User, assignee_id)
    if not assignee or not assignee.is_active:
        raise HTTPException(status_code=400, detail="Исполнитель не найден")
    if assignee.department_id != department_id and not is_head_of_department(db, assignee_id, department_id):
        raise HTTPException(status_code=400, detail="Исполнитель должен быть из выбранного отдела")
    return assignee


def is_other_request_type(db: Session, type_id: uuid.UUID) -> bool:
    from backend.models.orm import RequestType

    rt = db.get(RequestType, type_id)
    return bool(rt and rt.code == "other")


def validate_request_assignee(
    db: Session,
    assignee_id: uuid.UUID,
    department_id: uuid.UUID,
    *,
    type_id: uuid.UUID,
) -> User:
    """Для типа «Другое» — любой активный сотрудник; иначе — только из целевого отдела."""
    if is_other_request_type(db, type_id):
        assignee = db.get(User, assignee_id)
        if not assignee or not assignee.is_active:
            raise HTTPException(status_code=400, detail="Исполнитель не найден")
        return assignee
    return validate_assignee_in_department(db, assignee_id, department_id)


def get_project_member(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> ProjectMember | None:
    return db.scalar(
        select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
    )


def is_project_owner_or_manager(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    member = get_project_member(db, project_id, user_id)
    return member is not None and member.role in {"owner", "manager"}


def headed_department_ids(db: Session, user_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.scalars(select(DepartmentHead.department_id).where(DepartmentHead.user_id == user_id)).all())


def can_view_project(db: Session, user: dict[str, Any], project: Project) -> bool:
    """Проект виден: admin/management; head отдела-владельца; участник; владелец."""
    uid = uuid.UUID(user["id"])
    role = user.get("role")

    if role in {"admin", "management"}:
        return True

    if project.owner_user_id == uid:
        return True

    headed = headed_department_ids(db, uid)
    if project.owner_department_id in headed:
        return True
    if role == "head" and user.get("department_id"):
        if project.owner_department_id == uuid.UUID(str(user["department_id"])):
            return True

    return get_project_member(db, project.id, uid) is not None


def require_project_access(db: Session, user: dict[str, Any], project: Project) -> None:
    if not can_view_project(db, user, project):
        raise HTTPException(status_code=403, detail="Нет доступа к проекту")


def can_create_project(user: dict[str, Any], db: Session) -> bool:
    """Создавать проекты могут руководство и руководители отделов."""
    role = user.get("role")
    if role in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if headed_department_ids(db, uid):
        return True
    # role=head без записи в department_heads — всё равно может создать для своего отдела
    if role == "head" and user.get("department_id"):
        return True
    return False


def can_create_project_for_department(db: Session, user: dict[str, Any], department_id: uuid.UUID) -> bool:
    role = user.get("role")
    if role in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_head_of_department(db, uid, department_id):
        return True
    if role == "head" and user.get("department_id") and uuid.UUID(str(user["department_id"])) == department_id:
        return True
    return False


def can_manage_project(db: Session, user: dict[str, Any], project: Project) -> bool:
    role = user.get("role")
    if role in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if project.owner_user_id == uid:
        return True
    return is_project_owner_or_manager(db, project.id, uid)


def can_manage_project_members(db: Session, user: dict[str, Any], project: Project) -> bool:
    return can_manage_project(db, user, project)


def can_edit_project_checklist(db: Session, user: dict[str, Any], project: Project) -> bool:
    """Структуру чек-листа правят инициатор (создатель), владелец и менеджеры."""
    if can_manage_project(db, user, project):
        return True
    uid = uuid.UUID(user["id"])
    return project.created_by == uid
