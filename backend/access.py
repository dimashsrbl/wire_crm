from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import DepartmentHead, Project, ProjectDepartment, ProjectMember, Request, RequestWatcher, User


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
        return db.scalar(select(DepartmentHead).where(DepartmentHead.user_id == uid)) is not None or user.get("role") == "admin"
    return False


def get_head_for_department(db: Session, department_id: uuid.UUID) -> User | None:
    row = db.scalar(select(DepartmentHead).where(DepartmentHead.department_id == department_id))
    if not row:
        return None
    return db.get(User, row.user_id)


def can_view_request(db: Session, user: dict[str, Any], req: Request) -> bool:
    uid = uuid.UUID(user["id"])
    role = user.get("role")

    if role in {"admin", "management"}:
        return True

    if req.initiator_id == uid or req.assignee_id == uid or req.head_id == uid:
        return True

    watcher = db.scalar(
        select(RequestWatcher).where(RequestWatcher.request_id == req.id, RequestWatcher.user_id == uid)
    )
    if watcher:
        return True

    if role == "head" and user.get("department_id"):
        if req.target_department_id == uuid.UUID(user["department_id"]):
            return True

    scope = getattr(req, "assignment_scope", "department") or "department"
    if scope == "department" and user_in_department(user, req.target_department_id):
        return True

    return False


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
    if assignee.department_id != department_id:
        raise HTTPException(status_code=400, detail="Исполнитель должен быть из выбранного отдела")
    return assignee


def get_project_member(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> ProjectMember | None:
    return db.scalar(
        select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
    )


def is_project_owner_or_manager(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    member = get_project_member(db, project_id, user_id)
    return member is not None and member.role in {"owner", "manager"}


def can_view_project(db: Session, user: dict[str, Any], project: Project) -> bool:
    uid = uuid.UUID(user["id"])
    role = user.get("role")

    if role in {"admin", "management"}:
        return True

    if get_project_member(db, project.id, uid):
        return True

    if is_head_of_department(db, uid, project.owner_department_id):
        return True

    if role == "head" and user.get("department_id"):
        user_dept = uuid.UUID(user["department_id"])
        linked = db.scalar(
            select(ProjectDepartment).where(
                ProjectDepartment.project_id == project.id,
                ProjectDepartment.department_id == user_dept,
            )
        )
        if linked:
            return True

    return False


def require_project_access(db: Session, user: dict[str, Any], project: Project) -> None:
    if not can_view_project(db, user, project):
        raise HTTPException(status_code=403, detail="Нет доступа к проекту")


def can_create_project(user: dict[str, Any], db: Session) -> bool:
    role = user.get("role")
    if role in {"admin", "management"}:
        return True
    if role == "head":
        uid = uuid.UUID(user["id"])
        return db.scalar(select(DepartmentHead).where(DepartmentHead.user_id == uid)) is not None
    return False


def can_manage_project(db: Session, user: dict[str, Any], project: Project) -> bool:
    role = user.get("role")
    if role in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if project.owner_user_id == uid:
        return True
    if is_project_owner_or_manager(db, project.id, uid):
        return True
    if is_head_of_department(db, uid, project.owner_department_id):
        return True
    return False


def can_manage_project_members(db: Session, user: dict[str, Any], project: Project) -> bool:
    return can_manage_project(db, user, project)
