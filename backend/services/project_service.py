from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import (
    can_create_project,
    can_create_project_for_department,
    can_edit_project_checklist,
    can_manage_project,
    can_manage_project_members,
    can_view_project,
    get_project_member,
    headed_department_ids,
    is_head_of_department,
    is_project_owner_or_manager,
    require_project_access,
)
from backend.config import ROOT_DIR
from backend.models.orm import (
    Department,
    DepartmentHead,
    Project,
    ProjectActivity,
    ProjectCommentAttachment,
    ProjectDepartment,
    ProjectMember,
    ProjectNumberSeq,
    ProjectPhase,
    ProjectStatusHistory,
    ProjectTask,
    Request,
    User,
)
from backend.project_state_machine import TERMINAL_STATUSES, TRANSITIONS, check_status_permission
from backend.services import notification_service as ns
from backend.upload_security import remove_file, save_validated_upload

ALLOWED_TYPES = {"department", "cross_department", "company", "product"}
ALLOWED_VISIBILITY = {"department", "cross_department", "company"}
ALLOWED_STATUSES = {"draft", "planning", "active", "on_hold", "completed", "cancelled", "archived"}
ALLOWED_PRIORITIES = {"low", "normal", "high", "critical"}
ALLOWED_MEMBER_ROLES = {"owner", "manager", "member", "viewer"}
ALLOWED_DEPT_ROLES = {"owner", "contributor", "observer"}
ALLOWED_PHASE_STATUSES = {"planned", "active", "done", "blocked"}
ALLOWED_TASK_STATUSES = {"backlog", "todo", "in_progress", "review", "done", "cancelled"}
ALLOWED_COLORS = {"blue", "green", "amber", "rose", "slate"}

FEED_REPLY_PREVIEW = 2
FEED_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
FEED_ATTACHMENT_DIR = ROOT_DIR / "data" / "project_comments"
FEED_ATTACHMENT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".csv", ".zip"}
FEED_ATTACHMENT_MAX_FILES = 10

PROJECT_TEMPLATES = [
    {
        "code": "product_launch",
        "name": "Запуск изделия",
        "description": "Типовой проект запуска нового изделия в производство",
        "type": "product",
        "phases": [
            {"name": "Планирование", "weight": 1},
            {"name": "Конструкторская проработка", "weight": 2},
            {"name": "Закуп комплектующих", "weight": 2},
            {"name": "Производство и ОТК", "weight": 3},
            {"name": "Ввод в эксплуатацию", "weight": 1},
        ],
    },
    {
        "code": "shop_upgrade",
        "name": "Модернизация цеха",
        "description": "Проект улучшения производственной линии",
        "type": "cross_department",
        "phases": [
            {"name": "Аудит текущего состояния", "weight": 1},
            {"name": "Проектирование изменений", "weight": 2},
            {"name": "Закуп и монтаж", "weight": 2},
            {"name": "Пусконаладка", "weight": 2},
        ],
    },
    {
        "code": "department_audit",
        "name": "Аудит отдела",
        "description": "Внутриотдельный проект проверки процессов",
        "type": "department",
        "phases": [
            {"name": "Сбор данных", "weight": 1},
            {"name": "Анализ", "weight": 1},
            {"name": "План улучшений", "weight": 1},
            {"name": "Внедрение", "weight": 2},
        ],
    },
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def next_project_code(db: Session) -> str:
    year = datetime.now().year
    for _ in range(5):
        seq = db.scalar(select(ProjectNumberSeq).where(ProjectNumberSeq.year == year).with_for_update())
        if seq is None:
            try:
                with db.begin_nested():
                    db.add(ProjectNumberSeq(year=year, last_number=0))
                    db.flush()
            except Exception:
                continue
            continue
        seq.last_number += 1
        db.flush()
        return f"PRJ-{year}-{seq.last_number:04d}"
    raise HTTPException(status_code=500, detail="Не удалось выделить код проекта")


def _log_activity(
    db: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    event_type: str,
    message: str,
    meta: dict | None = None,
) -> None:
    db.add(
        ProjectActivity(
            project_id=project_id,
            actor_id=actor_id,
            event_type=event_type,
            message=message,
            meta_json=meta,
        )
    )


def _notify_project_members(
    db: Session,
    project: Project,
    *,
    exclude_user_id: uuid.UUID | None,
    ntype: str,
    title: str,
    body: str = "",
) -> None:
    """Уведомить всех участников проекта, кроме автора действия."""
    member_ids = [
        m.user_id
        for m in db.scalars(select(ProjectMember).where(ProjectMember.project_id == project.id)).all()
        if exclude_user_id is None or m.user_id != exclude_user_id
    ]
    if not member_ids:
        return
    ns.notify_many(
        db,
        member_ids,
        ntype=ntype[:64],
        title=(title or "")[:256],
        body=(body or "")[:2000],
        entity_type="project",
        entity_id=str(project.id),
    )


def _actor_label(user: dict[str, Any]) -> str:
    return (user.get("display_name") or user.get("login") or "Участник").strip()


def _recalc_progress(db: Session, project: Project) -> None:
    phases = db.scalars(select(ProjectPhase).where(ProjectPhase.project_id == project.id)).all()
    if phases:
        total_weight = sum(max(p.weight, 1) for p in phases)
        done_weight = sum(max(p.weight, 1) for p in phases if p.status == "done")
        project.progress_percent = int(round(done_weight / total_weight * 100)) if total_weight else 0
        return
    tasks = db.scalars(
        select(ProjectTask).where(
            ProjectTask.project_id == project.id,
            ProjectTask.status != "cancelled",
        )
    ).all()
    if not tasks:
        project.progress_percent = 0
        return
    done = sum(1 for t in tasks if t.status == "done")
    project.progress_percent = int(round(done / len(tasks) * 100))


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "login": user.login,
        "department_id": str(user.department_id) if user.department_id else None,
    }


def _dept_brief(dept: Department | None) -> dict[str, Any] | None:
    if not dept:
        return None
    return {"id": str(dept.id), "code": dept.code, "name": dept.name}


def project_to_dict(
    project: Project,
    *,
    member_count: int = 0,
    task_count: int = 0,
    overdue: bool = False,
    departments: list[dict] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "code": project.code,
        "name": project.name,
        "description": project.description or "",
        "type": project.type,
        "visibility": project.visibility,
        "status": project.status,
        "priority": project.priority,
        "owner_department_id": str(project.owner_department_id),
        "owner_department": _dept_brief(getattr(project, "owner_department", None)),
        "owner_user_id": str(project.owner_user_id),
        "owner_user": _user_brief(getattr(project, "owner_user", None)),
        "product_code": project.product_code,
        "start_at": project.start_at.isoformat() if project.start_at else None,
        "due_at": project.due_at.isoformat() if project.due_at else None,
        "completed_at": project.completed_at.isoformat() if project.completed_at else None,
        "archived_at": project.archived_at.isoformat() if project.archived_at else None,
        "progress_percent": project.progress_percent,
        "color": project.color,
        "icon": project.icon,
        "settings": project.settings or {},
        "member_count": member_count,
        "task_count": task_count,
        "overdue": overdue,
        "departments": departments or [],
        "created_by": str(project.created_by),
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
    }


def member_to_dict(row: ProjectMember) -> dict[str, Any]:
    user = getattr(row, "user", None)
    return {
        "id": str(row.id),
        "user_id": str(row.user_id),
        "user": _user_brief(user),
        "role": row.role,
        "department_id": str(row.department_id) if row.department_id else None,
        "workload_percent": row.workload_percent,
        "joined_at": row.joined_at.isoformat() if row.joined_at else None,
    }


def department_link_to_dict(row: ProjectDepartment) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "department_id": str(row.department_id),
        "department": _dept_brief(getattr(row, "department", None)),
        "role": row.role,
        "coordinator_user_id": str(row.coordinator_user_id) if row.coordinator_user_id else None,
        "coordinator": _user_brief(getattr(row, "coordinator", None)),
    }


def phase_to_dict(row: ProjectPhase, *, task_count: int = 0, comment_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "parent_phase_id": str(row.parent_phase_id) if row.parent_phase_id else None,
        "name": row.name,
        "description": row.description or "",
        "status": row.status,
        "sort_order": row.sort_order,
        "weight": row.weight,
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "due_at": row.due_at.isoformat() if row.due_at else None,
        "owner_user_id": str(row.owner_user_id) if row.owner_user_id else None,
        "owner_user": _user_brief(getattr(row, "owner_user", None)),
        "blocked_reason": row.blocked_reason,
        "task_count": task_count,
        "comment_count": comment_count,
    }


def task_to_dict(row: ProjectTask) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "phase_id": str(row.phase_id) if row.phase_id else None,
        "parent_task_id": str(row.parent_task_id) if row.parent_task_id else None,
        "title": row.title,
        "description": row.description or "",
        "status": row.status,
        "priority": row.priority,
        "assignee_id": str(row.assignee_id) if row.assignee_id else None,
        "assignee": _user_brief(getattr(row, "assignee", None)),
        "reporter_id": str(row.reporter_id) if row.reporter_id else None,
        "reporter": _user_brief(getattr(row, "reporter", None)),
        "start_at": row.start_at.isoformat() if row.start_at else None,
        "due_at": row.due_at.isoformat() if row.due_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "sort_order": row.sort_order,
        "checklist": row.checklist or [],
        "linked_request_id": str(row.linked_request_id) if row.linked_request_id else None,
        "blocked_reason": row.blocked_reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _get_project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(
        Project,
        project_id,
        options=[
            joinedload(Project.owner_department),
            joinedload(Project.owner_user),
        ],
    )
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")
    return project


def _visible_project_ids(db: Session, user: dict[str, Any]) -> set[uuid.UUID] | None:
    """None = все проекты (admin/management). Иначе — свои, отдел head'а или где в команде."""
    role = user.get("role")
    if role in {"admin", "management"}:
        return None
    uid = uuid.UUID(user["id"])
    ids: set[uuid.UUID] = set()

    member_rows = db.scalars(select(ProjectMember.project_id).where(ProjectMember.user_id == uid)).all()
    ids.update(member_rows)

    owned = db.scalars(select(Project.id).where(Project.owner_user_id == uid)).all()
    ids.update(owned)

    headed = headed_department_ids(db, uid)
    if role == "head" and user.get("department_id"):
        headed.add(uuid.UUID(str(user["department_id"])))
    if headed:
        ids.update(db.scalars(select(Project.id).where(Project.owner_department_id.in_(headed))).all())
        ids.update(
            db.scalars(
                select(ProjectDepartment.project_id).where(ProjectDepartment.department_id.in_(headed))
            ).all()
        )

    return ids


def _apply_view_filters(stmt, view: str, user: dict[str, Any], now: datetime):
    uid = uuid.UUID(user["id"])
    if view == "my":
        stmt = stmt.where(
            Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == uid))
        )
    elif view == "department":
        if user.get("department_id"):
            dept_id = uuid.UUID(user["department_id"])
            stmt = stmt.where(
                or_(
                    Project.owner_department_id == dept_id,
                    Project.id.in_(
                        select(ProjectDepartment.project_id).where(ProjectDepartment.department_id == dept_id)
                    ),
                )
            )
    elif view == "active":
        stmt = stmt.where(Project.status.in_(["draft", "planning", "active", "on_hold"]))
    elif view == "overdue":
        stmt = stmt.where(
            Project.due_at.is_not(None),
            Project.due_at < now,
            Project.status.notin_(list(TERMINAL_STATUSES | {"completed"})),
        )
    elif view == "archived":
        stmt = stmt.where(Project.status.in_(["archived", "cancelled"]))
    return stmt


def list_projects(
    db: Session,
    user: dict[str, Any],
    *,
    view: str = "all",
    q: str | None = None,
    type: str | None = None,
    status: str | None = None,
    department_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    now = _now()
    visible = _visible_project_ids(db, user)
    stmt = select(Project).options(
        joinedload(Project.owner_department),
        joinedload(Project.owner_user),
    )
    if visible is not None:
        if not visible:
            return []
        stmt = stmt.where(Project.id.in_(visible))
    stmt = _apply_view_filters(stmt, view, user, now)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Project.name.ilike(like), Project.code.ilike(like), Project.description.ilike(like)))
    if type and type in ALLOWED_TYPES:
        stmt = stmt.where(Project.type == type)
    if status and status in ALLOWED_STATUSES:
        stmt = stmt.where(Project.status == status)
    if department_id:
        stmt = stmt.where(
            or_(
                Project.owner_department_id == department_id,
                Project.id.in_(
                    select(ProjectDepartment.project_id).where(ProjectDepartment.department_id == department_id)
                ),
            )
        )
    stmt = stmt.order_by(Project.updated_at.desc())
    projects = db.scalars(stmt).unique().all()
    if not projects:
        return []

    project_ids = [p.id for p in projects]
    member_counts = dict(
        db.execute(
            select(ProjectMember.project_id, func.count())
            .where(ProjectMember.project_id.in_(project_ids))
            .group_by(ProjectMember.project_id)
        ).all()
    )
    task_counts = dict(
        db.execute(
            select(ProjectTask.project_id, func.count())
            .where(ProjectTask.project_id.in_(project_ids), ProjectTask.status != "cancelled")
            .group_by(ProjectTask.project_id)
        ).all()
    )
    dept_rows = db.scalars(
        select(ProjectDepartment)
        .where(ProjectDepartment.project_id.in_(project_ids))
        .options(joinedload(ProjectDepartment.department))
    ).all()
    dept_map: dict[uuid.UUID, list[dict]] = {}
    for row in dept_rows:
        dept_map.setdefault(row.project_id, []).append(department_link_to_dict(row))

    result = []
    for project in projects:
        overdue = bool(
            project.due_at
            and project.due_at < now
            and project.status not in TERMINAL_STATUSES | {"completed"}
        )
        result.append(
            project_to_dict(
                project,
                member_count=member_counts.get(project.id, 0),
                task_count=task_counts.get(project.id, 0),
                overdue=overdue,
                departments=dept_map.get(project.id, []),
            )
        )
    return result


def projects_summary(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    all_items = list_projects(db, user, view="all")
    my_items = list_projects(db, user, view="my")
    dept_items = list_projects(db, user, view="department")
    now = _now()
    return {
        "all": len(all_items),
        "my": len(my_items),
        "department": len(dept_items),
        "active": len([p for p in all_items if p["status"] in {"draft", "planning", "active", "on_hold"}]),
        "overdue": len(
            [
                p
                for p in all_items
                if p.get("due_at")
                and datetime.fromisoformat(p["due_at"]) < now
                and p["status"] not in TERMINAL_STATUSES | {"completed"}
            ]
        ),
        "archived": len([p for p in all_items if p["status"] in {"archived", "cancelled"}]),
        "can_create": can_create_project(user, db),
    }


def list_templates() -> list[dict[str, Any]]:
    return PROJECT_TEMPLATES


def get_project_detail(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    member_count = db.scalar(
        select(func.count()).select_from(ProjectMember).where(ProjectMember.project_id == project.id)
    ) or 0
    task_count = db.scalar(
        select(func.count())
        .select_from(ProjectTask)
        .where(ProjectTask.project_id == project.id, ProjectTask.status != "cancelled")
    ) or 0
    now = _now()
    overdue = bool(
        project.due_at and project.due_at < now and project.status not in TERMINAL_STATUSES | {"completed"}
    )
    dept_rows = db.scalars(
        select(ProjectDepartment)
        .where(ProjectDepartment.project_id == project.id)
        .options(joinedload(ProjectDepartment.department), joinedload(ProjectDepartment.coordinator))
    ).all()
    data = project_to_dict(
        project,
        member_count=member_count,
        task_count=task_count,
        overdue=overdue,
        departments=[department_link_to_dict(r) for r in dept_rows],
    )
    uid = uuid.UUID(user["id"])
    member = get_project_member(db, project.id, uid)
    data["my_role"] = member.role if member else None
    data["can_manage"] = can_manage_project(db, user, project)
    data["can_manage_members"] = can_manage_project_members(db, user, project)
    data["can_edit_checklist"] = can_edit_project_checklist(db, user, project)
    uid = uuid.UUID(user["id"])
    is_owner = project.owner_user_id == uid or bool(member and member.role == "owner")
    is_manager = bool(member and member.role == "manager")
    is_owner_department_head = is_head_of_department(db, uid, project.owner_department_id)
    is_management = user.get("role") in {"management", "admin"}
    allowed_statuses = []
    for candidate in TRANSITIONS.get(project.status, []):
        if check_status_permission(
            project.status,
            candidate,
            is_project_owner=is_owner,
            is_project_manager=is_manager,
            is_owner_department_head=is_owner_department_head,
            is_management=is_management,
        ):
            allowed_statuses.append(candidate)
    data["available_statuses"] = allowed_statuses
    data["progress_mode"] = "phases" if db.scalar(
        select(func.count()).select_from(ProjectPhase).where(ProjectPhase.project_id == project.id)
    ) else "tasks"
    return data


def create_project(db: Session, user: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    if not can_create_project(user, db):
        raise HTTPException(status_code=403, detail="Недостаточно прав для создания проекта")

    uid = uuid.UUID(user["id"])
    ptype = payload.get("type", "department")
    if ptype not in ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="Некорректный тип проекта")

    role = user.get("role")
    if ptype == "company" and role not in {"management", "admin"}:
        raise HTTPException(status_code=403, detail="Компанийные проекты создаёт только руководство")

    owner_department_id = payload.get("owner_department_id")
    if owner_department_id:
        owner_department_id = uuid.UUID(str(owner_department_id))
    elif user.get("department_id"):
        owner_department_id = uuid.UUID(user["department_id"])
    else:
        raise HTTPException(status_code=400, detail="Укажите отдел-владелец")

    if not can_create_project_for_department(db, user, owner_department_id):
        raise HTTPException(status_code=403, detail="Можно создавать проекты только для своего отдела")

    owner_user_id = payload.get("owner_user_id")
    owner_user_id = uuid.UUID(str(owner_user_id)) if owner_user_id else uid

    visibility = payload.get("visibility") or ("cross_department" if ptype == "cross_department" else "department")
    if visibility not in ALLOWED_VISIBILITY:
        raise HTTPException(status_code=400, detail="Некорректная видимость")

    priority = payload.get("priority", "normal")
    if priority not in ALLOWED_PRIORITIES:
        raise HTTPException(status_code=400, detail="Некорректный приоритет")

    color = payload.get("color", "blue")
    if color not in ALLOWED_COLORS:
        color = "blue"

    project = Project(
        code=next_project_code(db),
        name=payload["name"].strip(),
        description=(payload.get("description") or "").strip(),
        type=ptype,
        visibility=visibility,
        status="draft",
        priority=priority,
        owner_department_id=owner_department_id,
        owner_user_id=owner_user_id,
        product_code=payload.get("product_code"),
        start_at=payload.get("start_at"),
        due_at=payload.get("due_at"),
        color=color,
        icon=payload.get("icon"),
        settings=payload.get("settings") or {},
        created_by=uid,
    )
    db.add(project)
    db.flush()

    db.add(
        ProjectDepartment(
            project_id=project.id,
            department_id=owner_department_id,
            role="owner",
            coordinator_user_id=owner_user_id,
        )
    )
    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=owner_user_id,
            role="owner",
            department_id=owner_department_id,
        )
    )
    if uid != owner_user_id:
        db.add(
            ProjectMember(
                project_id=project.id,
                user_id=uid,
                role="manager",
                department_id=uuid.UUID(user["department_id"]) if user.get("department_id") else None,
            )
        )

    template_code = payload.get("template_code")
    if template_code:
        template = next((t for t in PROJECT_TEMPLATES if t["code"] == template_code), None)
        if template:
            for idx, phase in enumerate(template.get("phases", [])):
                db.add(
                    ProjectPhase(
                        project_id=project.id,
                        name=phase["name"],
                        weight=phase.get("weight", 1),
                        sort_order=idx,
                    )
                )

    _log_activity(db, project.id, uid, "project.created", f"Создан проект «{project.name}»")
    db.commit()
    db.refresh(project)
    return get_project_detail(db, user, project.id)


def update_project(db: Session, user: dict[str, Any], project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав для редактирования проекта")

    uid = uuid.UUID(user["id"])
    if "name" in payload and payload["name"]:
        project.name = payload["name"].strip()
    if "description" in payload:
        project.description = (payload["description"] or "").strip()
    if "priority" in payload and payload["priority"] in ALLOWED_PRIORITIES:
        project.priority = payload["priority"]
    if "product_code" in payload:
        project.product_code = payload["product_code"]
    if "start_at" in payload:
        project.start_at = payload["start_at"]
    if "due_at" in payload:
        project.due_at = payload["due_at"]
    if "color" in payload and payload["color"] in ALLOWED_COLORS:
        project.color = payload["color"]
    if "icon" in payload:
        project.icon = payload["icon"]
    if "progress_percent" in payload and payload["progress_percent"] is not None:
        project.progress_percent = max(0, min(100, int(payload["progress_percent"])))

    if "status" in payload and payload["status"]:
        new_status = payload["status"]
        if new_status not in ALLOWED_STATUSES:
            raise HTTPException(status_code=400, detail="Некорректный статус")
        _transition_status(db, user, project, new_status, payload.get("status_comment"))

    _recalc_progress(db, project)
    _log_activity(db, project.id, uid, "project.updated", f"Обновлён проект «{project.name}»")
    # Статус уже уведомил в _transition_status — для остальных правок шлём всем.
    non_status = {
        k: v
        for k, v in (payload or {}).items()
        if k not in {"status", "status_comment"} and v is not None
    }
    if non_status:
        who = _actor_label(user)
        bits = []
        if "name" in non_status:
            bits.append("название")
        if "description" in non_status:
            bits.append("описание")
        if "priority" in non_status:
            bits.append("приоритет")
        if "due_at" in non_status or "start_at" in non_status:
            bits.append("сроки")
        if "progress_percent" in non_status:
            bits.append("прогресс")
        what = ", ".join(bits) if bits else "параметры"
        _notify_project_members(
            db,
            project,
            exclude_user_id=uid,
            ntype="project.updated",
            title=f"Проект {project.code}: обновлён",
            body=f"{who} изменил(а) {what} в «{project.name}»",
        )
    db.commit()
    return get_project_detail(db, user, project.id)


def _transition_status(
    db: Session,
    user: dict[str, Any],
    project: Project,
    new_status: str,
    comment: str | None = None,
) -> None:
    if new_status == project.status:
        return
    uid = uuid.UUID(user["id"])
    member = get_project_member(db, project.id, uid)
    allowed = check_status_permission(
        project.status,
        new_status,
        is_project_owner=project.owner_user_id == uid or (member and member.role == "owner"),
        is_project_manager=bool(member and member.role == "manager"),
        is_owner_department_head=is_head_of_department(db, uid, project.owner_department_id),
        is_management=user.get("role") in {"management", "admin"},
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="Недостаточно прав для смены статуса")

    old_status = project.status
    project.status = new_status
    if new_status == "completed":
        project.completed_at = _now()
    if new_status == "archived":
        project.archived_at = _now()

    db.add(
        ProjectStatusHistory(
            project_id=project.id,
            from_status=old_status,
            to_status=new_status,
            actor_id=uid,
            comment=comment,
        )
    )
    _log_activity(
        db,
        project.id,
        uid,
        "project.status_changed",
        f"Статус: {old_status} → {new_status}",
        {"from": old_status, "to": new_status},
    )
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.status_changed",
        title=f"Проект {project.code}: статус изменён",
        body=f"«{project.name}»: {old_status} → {new_status}",
    )


def archive_project(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    _transition_status(db, user, project, "archived", "Архивирование")
    db.commit()
    return {"ok": True}


def list_members(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = db.scalars(
        select(ProjectMember)
        .where(ProjectMember.project_id == project.id)
        .options(joinedload(ProjectMember.user))
        .order_by(ProjectMember.joined_at)
    ).all()
    return [member_to_dict(r) for r in rows]


def add_member(db: Session, user: dict[str, Any], project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project_members(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    user_id = uuid.UUID(str(payload["user_id"]))
    role = payload.get("role", "member")
    if role not in ALLOWED_MEMBER_ROLES:
        raise HTTPException(status_code=400, detail="Некорректная роль участника")

    target = db.get(User, user_id)
    if not target or not target.is_active:
        raise HTTPException(status_code=400, detail="Пользователь не найден")

    existing = get_project_member(db, project.id, user_id)
    if existing:
        raise HTTPException(status_code=400, detail="Пользователь уже в проекте")

    row = ProjectMember(
        project_id=project.id,
        user_id=user_id,
        role=role,
        department_id=target.department_id,
        workload_percent=payload.get("workload_percent"),
    )
    db.add(row)
    _log_activity(db, project.id, uuid.UUID(user["id"]), "project.member_added", f"Добавлен участник {target.display_name}")
    ns.notify(
        db,
        user_id=user_id,
        ntype="project.assigned",
        title=f"Вас добавили в проект {project.code}",
        body=project.name,
        entity_type="project",
        entity_id=str(project.id),
    )
    who = _actor_label(user)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.member_added",
        title=f"Проект {project.code}: новый участник",
        body=f"{who} добавил(а) {target.display_name}",
    )
    db.commit()
    db.refresh(row)
    return member_to_dict(row)


def update_member(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, member_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project_members(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    row = db.get(ProjectMember, member_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Участник не найден")
    if "role" in payload and payload["role"] in ALLOWED_MEMBER_ROLES:
        row.role = payload["role"]
    if "workload_percent" in payload:
        row.workload_percent = payload["workload_percent"]
    who = _actor_label(user)
    target_user = db.get(User, row.user_id)
    member_name = target_user.display_name if target_user else "участник"
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.member_updated",
        title=f"Проект {project.code}: участник обновлён",
        body=f"{who} изменил(а) данные участника {member_name}",
    )
    db.commit()
    db.refresh(row)
    return member_to_dict(row)


def remove_member(db: Session, user: dict[str, Any], project_id: uuid.UUID, member_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project_members(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    row = db.get(ProjectMember, member_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Участник не найден")
    if row.role == "owner":
        raise HTTPException(status_code=400, detail="Нельзя удалить владельца проекта")
    target_user = db.get(User, row.user_id)
    member_name = target_user.display_name if target_user else "участник"
    who = _actor_label(user)
    removed_uid = row.user_id
    db.delete(row)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.member_removed",
        title=f"Проект {project.code}: участник удалён",
        body=f"{who} удалил(а) {member_name}",
    )
    # уведомить и самого удалённого
    if removed_uid != uuid.UUID(user["id"]):
        ns.notify(
            db,
            user_id=removed_uid,
            ntype="project.member_removed",
            title=f"Вас удалили из проекта {project.code}",
            body=project.name,
            entity_type="project",
            entity_id=str(project.id),
        )
    db.commit()
    return {"ok": True}


def list_departments(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = db.scalars(
        select(ProjectDepartment)
        .where(ProjectDepartment.project_id == project.id)
        .options(joinedload(ProjectDepartment.department), joinedload(ProjectDepartment.coordinator))
    ).all()
    return [department_link_to_dict(r) for r in rows]


def add_department(db: Session, user: dict[str, Any], project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    if project.type not in {"cross_department", "company", "product"}:
        raise HTTPException(status_code=400, detail="Отделы можно подключать только к межотдельным проектам")

    department_id = uuid.UUID(str(payload["department_id"]))
    role = payload.get("role", "contributor")
    if role not in ALLOWED_DEPT_ROLES or role == "owner":
        raise HTTPException(status_code=400, detail="Некорректная роль отдела")

    existing = db.scalar(
        select(ProjectDepartment).where(
            ProjectDepartment.project_id == project.id,
            ProjectDepartment.department_id == department_id,
        )
    )
    if existing:
        raise HTTPException(status_code=400, detail="Отдел уже подключён")

    coordinator_user_id = payload.get("coordinator_user_id")
    row = ProjectDepartment(
        project_id=project.id,
        department_id=department_id,
        role=role,
        coordinator_user_id=uuid.UUID(str(coordinator_user_id)) if coordinator_user_id else None,
    )
    db.add(row)
    _log_activity(
        db,
        project.id,
        uuid.UUID(user["id"]),
        "project.department_added",
        f"Подключён отдел {department_id}",
    )
    dept = db.get(Department, department_id)
    dept_name = dept.name if dept else str(department_id)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.updated",
        title=f"Проект {project.code}: подключён отдел",
        body=f"{_actor_label(user)} подключил(а) отдел «{dept_name}»",
    )
    db.commit()
    db.refresh(row)
    return department_link_to_dict(row)


def remove_department(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, link_id: uuid.UUID
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    row = db.get(ProjectDepartment, link_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Связь отдела не найдена")
    if row.role == "owner":
        raise HTTPException(status_code=400, detail="Нельзя удалить отдел-владелец")
    db.delete(row)
    db.commit()
    return {"ok": True}


def list_phases(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = db.scalars(
        select(ProjectPhase)
        .where(ProjectPhase.project_id == project.id)
        .options(joinedload(ProjectPhase.owner_user))
        .order_by(ProjectPhase.sort_order)
    ).all()
    if not rows:
        return []
    phase_ids = [r.id for r in rows]
    task_counts = dict(
        db.execute(
            select(ProjectTask.phase_id, func.count())
            .where(ProjectTask.phase_id.in_(phase_ids), ProjectTask.status != "cancelled")
            .group_by(ProjectTask.phase_id)
        ).all()
    )
    from backend.models.orm import ProjectComment

    comment_counts = dict(
        db.execute(
            select(ProjectComment.phase_id, func.count())
            .where(ProjectComment.phase_id.in_(phase_ids))
            .group_by(ProjectComment.phase_id)
        ).all()
    )
    return [
        phase_to_dict(
            r,
            task_count=task_counts.get(r.id, 0),
            comment_count=comment_counts.get(r.id, 0),
        )
        for r in rows
    ]


def create_phase(db: Session, user: dict[str, Any], project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    row = ProjectPhase(
        project_id=project.id,
        name=payload["name"].strip(),
        description=(payload.get("description") or "").strip(),
        status=payload.get("status", "planned") if payload.get("status") in ALLOWED_PHASE_STATUSES else "planned",
        sort_order=payload.get("sort_order", 0),
        weight=max(1, int(payload.get("weight", 1))),
        start_at=payload.get("start_at"),
        due_at=payload.get("due_at"),
        owner_user_id=uuid.UUID(str(payload["owner_user_id"])) if payload.get("owner_user_id") else None,
    )
    db.add(row)
    _recalc_progress(db, project)
    who = _actor_label(user)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.phase_created",
        title=f"Проект {project.code}: новый этап",
        body=f"{who} добавил(а) этап «{row.name}»",
    )
    db.commit()
    db.refresh(row)
    return phase_to_dict(row)


def update_phase(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, phase_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = db.get(ProjectPhase, phase_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Этап не найден")

    uid = uuid.UUID(user["id"])
    can_edit = can_manage_project(db, user, project) or row.owner_user_id == uid
    if not can_edit:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    for field in ("name", "description", "blocked_reason"):
        if field in payload and payload[field] is not None:
            setattr(row, field, payload[field].strip() if isinstance(payload[field], str) else payload[field])
    if "status" in payload and payload["status"] in ALLOWED_PHASE_STATUSES:
        row.status = payload["status"]
    if "sort_order" in payload:
        row.sort_order = payload["sort_order"]
    if "weight" in payload:
        row.weight = max(1, int(payload["weight"]))
    if "start_at" in payload:
        row.start_at = payload["start_at"]
    if "due_at" in payload:
        row.due_at = payload["due_at"]
    if "owner_user_id" in payload:
        row.owner_user_id = uuid.UUID(str(payload["owner_user_id"])) if payload["owner_user_id"] else None

    _recalc_progress(db, project)
    who = _actor_label(user)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.phase_updated",
        title=f"Проект {project.code}: этап обновлён",
        body=f"{who} изменил(а) этап «{row.name}»",
    )
    db.commit()
    db.refresh(row)
    return phase_to_dict(row)


def delete_phase(db: Session, user: dict[str, Any], project_id: uuid.UUID, phase_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    row = db.get(ProjectPhase, phase_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Этап не найден")
    phase_name = row.name
    for task in db.scalars(select(ProjectTask).where(ProjectTask.phase_id == row.id)).all():
        task.phase_id = None
    db.delete(row)
    _recalc_progress(db, project)
    uid = uuid.UUID(user["id"])
    _log_activity(db, project.id, uid, "project.phase_deleted", f"Удалён этап «{phase_name}»")
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.phase_deleted",
        title=f"Проект {project.code}: этап удалён",
        body=f"{_actor_label(user)} удалил(а) этап «{phase_name}»",
    )
    db.commit()
    return {"ok": True}


def reorder_phases(db: Session, user: dict[str, Any], project_id: uuid.UUID, items: list[dict]) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    for item in items:
        row = db.get(ProjectPhase, uuid.UUID(str(item["id"])))
        if row and row.project_id == project.id:
            row.sort_order = item.get("sort_order", row.sort_order)
    db.commit()
    return list_phases(db, user, project_id)


def list_tasks(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    *,
    phase_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    stmt = (
        select(ProjectTask)
        .where(ProjectTask.project_id == project.id)
        .options(
            joinedload(ProjectTask.assignee),
            joinedload(ProjectTask.reporter),
        )
        .order_by(ProjectTask.sort_order, ProjectTask.created_at)
    )
    if phase_id:
        stmt = stmt.where(ProjectTask.phase_id == phase_id)
    if assignee_id:
        stmt = stmt.where(ProjectTask.assignee_id == assignee_id)
    if status and status in ALLOWED_TASK_STATUSES:
        stmt = stmt.where(ProjectTask.status == status)
    rows = db.scalars(stmt).unique().all()
    return [task_to_dict(r) for r in rows]


def create_task(db: Session, user: dict[str, Any], project_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    uid = uuid.UUID(user["id"])
    if not (can_manage_project(db, user, project) or get_project_member(db, project.id, uid)):
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    assignee_id = payload.get("assignee_id")
    row = ProjectTask(
        project_id=project.id,
        phase_id=uuid.UUID(str(payload["phase_id"])) if payload.get("phase_id") else None,
        title=payload["title"].strip(),
        description=(payload.get("description") or "").strip(),
        status=payload.get("status", "todo") if payload.get("status") in ALLOWED_TASK_STATUSES else "todo",
        priority=payload.get("priority", "normal") if payload.get("priority") in ALLOWED_PRIORITIES else "normal",
        assignee_id=uuid.UUID(str(assignee_id)) if assignee_id else None,
        reporter_id=uid,
        start_at=payload.get("start_at"),
        due_at=payload.get("due_at"),
        sort_order=payload.get("sort_order", 0),
        checklist=payload.get("checklist") or [],
    )
    db.add(row)
    _recalc_progress(db, project)
    who = _actor_label(user)
    if row.assignee_id:
        ns.notify(
            db,
            user_id=row.assignee_id,
            ntype="project.task_assigned",
            title=f"Новая задача в проекте {project.code}",
            body=row.title,
            entity_type="project",
            entity_id=str(project.id),
        )
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.task_created",
        title=f"Проект {project.code}: новая задача",
        body=f"{who} создал(а) задачу «{row.title}»",
    )
    db.commit()
    db.refresh(row)
    return task_to_dict(row)


def update_task(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, task_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = db.get(ProjectTask, task_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    uid = uuid.UUID(user["id"])
    can_edit = can_manage_project(db, user, project) or row.assignee_id == uid or row.reporter_id == uid
    if not can_edit:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    old_assignee = row.assignee_id
    if "title" in payload and payload["title"]:
        row.title = payload["title"].strip()
    if "description" in payload:
        row.description = (payload["description"] or "").strip()
    if "status" in payload and payload["status"] in ALLOWED_TASK_STATUSES:
        row.status = payload["status"]
        if row.status == "done":
            row.completed_at = _now()
        elif row.completed_at:
            row.completed_at = None
    if "priority" in payload and payload["priority"] in ALLOWED_PRIORITIES:
        row.priority = payload["priority"]
    if "phase_id" in payload:
        row.phase_id = uuid.UUID(str(payload["phase_id"])) if payload["phase_id"] else None
    if "assignee_id" in payload:
        row.assignee_id = uuid.UUID(str(payload["assignee_id"])) if payload["assignee_id"] else None
    if "start_at" in payload:
        row.start_at = payload["start_at"]
    if "due_at" in payload:
        row.due_at = payload["due_at"]
    if "checklist" in payload:
        row.checklist = payload["checklist"] or []
    if "blocked_reason" in payload:
        row.blocked_reason = payload["blocked_reason"]

    _recalc_progress(db, project)
    if row.assignee_id and row.assignee_id != old_assignee:
        ns.notify(
            db,
            user_id=row.assignee_id,
            ntype="project.task_assigned",
            title=f"Задача в проекте {project.code}",
            body=row.title,
            entity_type="project",
            entity_id=str(project.id),
        )
    who = _actor_label(user)
    detail = row.title
    if "status" in payload:
        detail = f"«{row.title}» → {row.status}"
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.task_updated",
        title=f"Проект {project.code}: задача обновлена",
        body=f"{who} изменил(а) {detail}",
    )
    db.commit()
    db.refresh(row)
    return task_to_dict(row)


def move_task(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    task_id: uuid.UUID,
    *,
    status: str,
    sort_order: int | None = None,
) -> dict[str, Any]:
    return update_task(
        db,
        user,
        project_id,
        task_id,
        {"status": status, **({"sort_order": sort_order} if sort_order is not None else {})},
    )


def delete_task(db: Session, user: dict[str, Any], project_id: uuid.UUID, task_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    row = db.get(ProjectTask, task_id)
    if not row or row.project_id != project.id:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    title = row.title
    db.delete(row)
    _recalc_progress(db, project)
    _notify_project_members(
        db,
        project,
        exclude_user_id=uuid.UUID(user["id"]),
        ntype="project.task_deleted",
        title=f"Проект {project.code}: задача удалена",
        body=f"{_actor_label(user)} удалил(а) задачу «{title}»",
    )
    db.commit()
    return {"ok": True}


def list_project_requests(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> list[dict[str, Any]]:
    from backend.access import can_view_request

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = db.scalars(select(Request).where(Request.project_id == project.id).order_by(Request.created_at.desc())).all()
    return [
        {
            "id": str(r.id),
            "number": r.number,
            "title": r.title,
            "status": r.status,
            "priority": r.priority,
            "due_at": r.due_at.isoformat() if r.due_at else None,
            "assignee_id": str(r.assignee_id) if r.assignee_id else None,
        }
        for r in rows
        if can_view_request(db, user, r)
    ]


def list_activity(db: Session, user: dict[str, Any], project_id: uuid.UUID, limit: int = 50) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = db.scalars(
        select(ProjectActivity)
        .where(ProjectActivity.project_id == project.id)
        .options(joinedload(ProjectActivity.actor))
        .order_by(ProjectActivity.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": str(r.id),
            "event_type": r.event_type,
            "message": r.message,
            "meta_json": r.meta_json,
            "actor": _user_brief(r.actor),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def add_comment(db: Session, user: dict[str, Any], project_id: uuid.UUID, body: str) -> dict[str, Any]:
    return _add_comment(db, user, project_id, body)


def _attachment_dict(att: ProjectCommentAttachment) -> dict[str, Any]:
    return {
        "id": str(att.id),
        "name": att.name,
        "size": int(att.size or 0),
        "created_at": att.created_at.isoformat() if att.created_at else None,
    }


def comment_to_dict(row) -> dict[str, Any]:
    author = getattr(row, "author", None)
    atts = getattr(row, "attachments", None) or []
    return {
        "id": str(row.id),
        "body": row.body,
        "author": _user_brief(author),
        "phase_id": str(row.phase_id) if row.phase_id else None,
        "task_id": str(row.task_id) if row.task_id else None,
        "parent_id": str(row.parent_id) if row.parent_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "attachments": [_attachment_dict(a) for a in atts],
    }


def _is_feed_post(row) -> bool:
    return not row.phase_id and not row.task_id and not row.parent_id


def _add_comment(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    body: str,
    *,
    phase_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    parent_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    uid = uuid.UUID(user["id"])
    if phase_id:
        phase = db.get(ProjectPhase, phase_id)
        if not phase or phase.project_id != project.id:
            raise HTTPException(status_code=404, detail="Этап не найден")
    if task_id:
        task = db.get(ProjectTask, task_id)
        if not task or task.project_id != project.id:
            raise HTTPException(status_code=404, detail="Задача не найдена")
    if parent_id:
        parent = db.get(ProjectComment, parent_id)
        if not parent or parent.project_id != project.id:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        if not _is_feed_post(parent):
            raise HTTPException(status_code=400, detail="Можно отвечать только на записи ленты")
    if sum(bool(x) for x in (phase_id, task_id, parent_id)) > 1:
        raise HTTPException(status_code=400, detail="Некорректная привязка комментария")
    text = (body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Текст сообщения обязателен")
    row = ProjectComment(
        project_id=project.id,
        phase_id=phase_id,
        task_id=task_id,
        parent_id=parent_id,
        author_id=uid,
        body=text,
    )
    db.add(row)
    preview = text
    if len(preview) > 120:
        preview = preview[:117] + "…"
    who = _actor_label(user)
    if parent_id:
        _log_activity(db, project.id, uid, "project.feed_reply", "Ответил в ленте проекта")
        ntype, title, body_msg = (
            "project.feed_reply",
            f"Проект {project.code}: ответ в ленте",
            f"{who}: «{preview}»",
        )
    elif phase_id:
        _log_activity(db, project.id, uid, "project.comment", "Комментарий к этапу")
        ntype, title, body_msg = (
            "project.comment",
            f"Проект {project.code}: комментарий к этапу",
            f"{who}: «{preview}»",
        )
    elif task_id:
        _log_activity(db, project.id, uid, "project.comment", "Комментарий к задаче")
        ntype, title, body_msg = (
            "project.comment",
            f"Проект {project.code}: комментарий к задаче",
            f"{who}: «{preview}»",
        )
    else:
        _log_activity(db, project.id, uid, "project.feed_post", f"Опубликовал: «{preview}»")
        ntype, title, body_msg = (
            "project.feed_post",
            f"Проект {project.code}: новая запись в ленте",
            f"{who}: «{preview}»",
        )
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype=ntype,
        title=title,
        body=body_msg,
    )
    db.commit()
    db.refresh(row)
    row = db.scalar(
        select(ProjectComment)
        .where(ProjectComment.id == row.id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
    )
    return comment_to_dict(row)


def list_phase_comments(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, phase_id: uuid.UUID
) -> list[dict[str, Any]]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    phase = db.get(ProjectPhase, phase_id)
    if not phase or phase.project_id != project.id:
        raise HTTPException(status_code=404, detail="Этап не найден")
    rows = db.scalars(
        select(ProjectComment)
        .where(ProjectComment.phase_id == phase_id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
        .order_by(ProjectComment.created_at)
    ).unique().all()
    return [comment_to_dict(r) for r in rows]


def list_task_comments(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, task_id: uuid.UUID
) -> list[dict[str, Any]]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    task = db.get(ProjectTask, task_id)
    if not task or task.project_id != project.id:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    rows = db.scalars(
        select(ProjectComment)
        .where(ProjectComment.task_id == task_id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
        .order_by(ProjectComment.created_at)
    ).unique().all()
    return [comment_to_dict(r) for r in rows]


def add_phase_comment(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, phase_id: uuid.UUID, body: str
) -> dict[str, Any]:
    return _add_comment(db, user, project_id, body, phase_id=phase_id)


def add_task_comment(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, task_id: uuid.UUID, body: str
) -> dict[str, Any]:
    return _add_comment(db, user, project_id, body, task_id=task_id)


def list_feed_posts(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
    replies_preview: int = FEED_REPLY_PREVIEW,
    q: str | None = None,
) -> list[dict[str, Any]]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    query = _normalize_feed_query(q)

    base_where = [
        ProjectComment.project_id == project.id,
        ProjectComment.phase_id.is_(None),
        ProjectComment.task_id.is_(None),
        ProjectComment.parent_id.is_(None),
    ]
    if query:
        matched_ids = _feed_post_ids_matching(db, project.id, query)
        if not matched_ids:
            return []
        base_where.append(ProjectComment.id.in_(matched_ids))

    rows = db.scalars(
        select(ProjectComment)
        .where(*base_where)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
        .order_by(ProjectComment.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).unique().all()
    post_ids = [r.id for r in rows]
    counts: dict[uuid.UUID, int] = {}
    replies_by_parent: dict[uuid.UUID, list[dict[str, Any]]] = {}
    if post_ids:
        count_rows = db.execute(
            select(ProjectComment.parent_id, func.count())
            .where(ProjectComment.parent_id.in_(post_ids))
            .group_by(ProjectComment.parent_id)
        ).all()
        counts = {pid: int(cnt) for pid, cnt in count_rows}
        reply_rows = db.scalars(
            select(ProjectComment)
            .where(ProjectComment.parent_id.in_(post_ids))
            .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
            .order_by(ProjectComment.created_at)
        ).unique().all()
        for reply in reply_rows:
            replies_by_parent.setdefault(reply.parent_id, []).append(comment_to_dict(reply))
    preview_n = max(0, int(replies_preview))
    result = []
    for row in rows:
        all_replies = replies_by_parent.get(row.id, [])
        post_dict = comment_to_dict(row)
        if query:
            matched_replies = [r for r in all_replies if _comment_dict_matches(r, query)]
            # При поиске показываем совпавшие ответы (до 20), иначе обычный превью.
            if matched_replies:
                preview = matched_replies[:20]
            else:
                preview = all_replies[-preview_n:] if preview_n else []
            truncated = len(all_replies) > len(preview)
        else:
            preview = all_replies[-preview_n:] if preview_n else []
            truncated = len(all_replies) > len(preview)
        result.append(
            {
                **post_dict,
                "reply_count": counts.get(row.id, 0),
                "replies": preview,
                "replies_truncated": truncated,
                "search_match": bool(query),
            }
        )
    return result


def _normalize_feed_query(q: str | None) -> str | None:
    text = (q or "").strip()
    if not text:
        return None
    return text[:200]


def _feed_post_ids_matching(db: Session, project_id: uuid.UUID, query: str) -> set[uuid.UUID]:
    """Посты ленты, где совпал текст поста / ответа / имя вложения."""
    from backend.models.orm import ProjectComment

    pattern = f"%{query}%"
    matched: set[uuid.UUID] = set()

    # Текст поста
    matched.update(
        db.scalars(
            select(ProjectComment.id).where(
                ProjectComment.project_id == project_id,
                ProjectComment.phase_id.is_(None),
                ProjectComment.task_id.is_(None),
                ProjectComment.parent_id.is_(None),
                ProjectComment.body.ilike(pattern),
            )
        ).all()
    )

    # Текст ответа → родительский пост
    matched.update(
        db.scalars(
            select(ProjectComment.parent_id).where(
                ProjectComment.project_id == project_id,
                ProjectComment.parent_id.is_not(None),
                ProjectComment.phase_id.is_(None),
                ProjectComment.task_id.is_(None),
                ProjectComment.body.ilike(pattern),
            )
        ).all()
    )

    # Имя файла на посте или ответе
    att_rows = db.execute(
        select(ProjectComment.id, ProjectComment.parent_id)
        .join(ProjectCommentAttachment, ProjectCommentAttachment.comment_id == ProjectComment.id)
        .where(
            ProjectComment.project_id == project_id,
            ProjectComment.phase_id.is_(None),
            ProjectComment.task_id.is_(None),
            ProjectCommentAttachment.name.ilike(pattern),
        )
    ).all()
    for comment_id, parent_id in att_rows:
        matched.add(parent_id or comment_id)

    return {pid for pid in matched if pid is not None}


def _comment_dict_matches(item: dict[str, Any], query: str) -> bool:
    q = query.casefold()
    if q in (item.get("body") or "").casefold():
        return True
    for att in item.get("attachments") or []:
        if q in (att.get("name") or "").casefold():
            return True
    return False


def list_post_replies(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, post_id: uuid.UUID
) -> list[dict[str, Any]]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    post = db.get(ProjectComment, post_id)
    if not post or post.project_id != project.id or not _is_feed_post(post):
        raise HTTPException(status_code=404, detail="Запись не найдена")
    rows = db.scalars(
        select(ProjectComment)
        .where(ProjectComment.parent_id == post_id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
        .order_by(ProjectComment.created_at)
    ).unique().all()
    return [comment_to_dict(r) for r in rows]


def get_feed_post(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, post_id: uuid.UUID
) -> dict[str, Any]:
    """Полная запись ленты + вся история ответов (для модалки)."""
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    post = db.scalar(
        select(ProjectComment)
        .where(ProjectComment.id == post_id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
    )
    if not post or post.project_id != project.id or not _is_feed_post(post):
        raise HTTPException(status_code=404, detail="Запись не найдена")
    replies = list_post_replies(db, user, project_id, post_id)
    return {
        **comment_to_dict(post),
        "reply_count": len(replies),
        "replies": replies,
        "replies_truncated": False,
    }


def add_post_reply(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, post_id: uuid.UUID, body: str
) -> dict[str, Any]:
    return _add_comment(db, user, project_id, body, parent_id=post_id)


def _get_feed_comment(db: Session, project_id: uuid.UUID, comment_id: uuid.UUID):
    from backend.models.orm import ProjectComment

    row = db.get(ProjectComment, comment_id)
    if not row or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    # Вложения только для ленты (пост или ответ к посту).
    if row.phase_id or row.task_id:
        raise HTTPException(status_code=400, detail="Вложения доступны для записей ленты")
    if row.parent_id:
        parent = db.get(ProjectComment, row.parent_id)
        if not parent or not _is_feed_post(parent):
            raise HTTPException(status_code=400, detail="Вложения доступны для записей ленты")
    return row


def upload_comment_attachments(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    files: list[UploadFile],
) -> dict[str, Any]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = _get_feed_comment(db, project.id, comment_id)
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не переданы")
    if len(files) > FEED_ATTACHMENT_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {FEED_ATTACHMENT_MAX_FILES} файлов за раз")
    uid = uuid.UUID(user["id"])
    dest = FEED_ATTACHMENT_DIR / str(project.id) / str(row.id)
    for file in files:
        path, original_name, _mime, size = save_validated_upload(file, dest, max_bytes=FEED_ATTACHMENT_MAX_BYTES)
        if path.suffix.lower() not in FEED_ATTACHMENT_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail="Допустимы PDF, Office, изображения, txt/csv или zip")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        db.add(
            ProjectCommentAttachment(
                comment_id=row.id,
                uploaded_by_id=uid,
                path=rel,
                name=(original_name or path.name)[:256],
                size=int(size or 0),
            )
        )
    who = _actor_label(user)
    names = [f.filename for f in files if f and f.filename][:5]
    _notify_project_members(
        db,
        project,
        exclude_user_id=uid,
        ntype="project.attachment",
        title=f"Проект {project.code}: файлы в ленте",
        body=f"{who} прикрепил(а): {', '.join(names) if names else 'файл'}",
    )
    db.commit()
    refreshed = db.scalar(
        select(ProjectComment)
        .where(ProjectComment.id == row.id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
    )
    return comment_to_dict(refreshed)


def get_comment_attachment(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> tuple[Path, str]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = _get_feed_comment(db, project.id, comment_id)
    att = db.get(ProjectCommentAttachment, attachment_id)
    if not att or att.comment_id != row.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return path, att.name


def delete_comment_attachment(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    comment_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> dict[str, Any]:
    from backend.models.orm import ProjectComment

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = _get_feed_comment(db, project.id, comment_id)
    att = db.get(ProjectCommentAttachment, attachment_id)
    if not att or att.comment_id != row.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    if str(att.uploaded_by_id) != user["id"] and str(row.author_id) != user["id"] and not can_manage_project(db, user, project):
        raise HTTPException(status_code=403, detail="Нет прав удалить файл")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.commit()
    refreshed = db.scalar(
        select(ProjectComment)
        .where(ProjectComment.id == row.id)
        .options(joinedload(ProjectComment.author), selectinload(ProjectComment.attachments))
    )
    return comment_to_dict(refreshed)


def get_project_feed(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    *,
    limit: int = 50,
    activity_limit: int = 30,
    q: str | None = None,
) -> dict[str, Any]:
    query = _normalize_feed_query(q)
    return {
        "q": query,
        "posts": list_feed_posts(db, user, project_id, limit=limit, q=query),
        "activity": [] if query else list_activity(db, user, project_id, limit=activity_limit),
    }


def get_phase_detail(db: Session, user: dict[str, Any], project_id: uuid.UUID, phase_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = db.scalar(
        select(ProjectPhase)
        .where(ProjectPhase.id == phase_id, ProjectPhase.project_id == project.id)
        .options(joinedload(ProjectPhase.owner_user))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Этап не найден")
    tasks = list_tasks(db, user, project_id, phase_id=phase_id)
    comments = list_phase_comments(db, user, project_id, phase_id)
    data = phase_to_dict(row, task_count=len(tasks), comment_count=len(comments))
    data["tasks"] = tasks
    data["comments"] = comments
    data["can_manage"] = can_manage_project(db, user, project)
    return data


def get_task_detail(db: Session, user: dict[str, Any], project_id: uuid.UUID, task_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    row = db.scalar(
        select(ProjectTask)
        .where(ProjectTask.id == task_id, ProjectTask.project_id == project.id)
        .options(joinedload(ProjectTask.assignee), joinedload(ProjectTask.reporter), joinedload(ProjectTask.phase))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    comments = list_task_comments(db, user, project_id, task_id)
    data = task_to_dict(row)
    if row.phase:
        data["phase_name"] = row.phase.name
    data["comments"] = comments
    uid = uuid.UUID(user["id"])
    data["can_edit"] = can_manage_project(db, user, project) or row.assignee_id == uid or row.reporter_id == uid
    data["can_manage"] = can_manage_project(db, user, project)
    return data


def create_project_request(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    data: dict[str, Any],
    http_request,
) -> dict[str, Any]:
    from backend.services import request_service as rs

    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    payload = dict(data)
    payload["project_id"] = project_id
    req = rs.create_request(db, user, payload, http_request)
    return {
        "id": str(req.id),
        "number": req.number,
        "title": req.title,
        "status": req.status,
        "priority": req.priority,
        "due_at": req.due_at.isoformat() if req.due_at else None,
    }
