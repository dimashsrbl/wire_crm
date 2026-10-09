"""Древовидный чек-лист проекта."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import can_edit_project_checklist, require_project_access
from backend.config import ROOT_DIR
from backend.models.orm import (
    Project,
    ProjectChecklistAttachment,
    ProjectChecklistComment,
    ProjectChecklistItem,
    ProjectMember,
    ProjectPlanBlock,
    User,
)
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import format_short_name, user_name_fields

CHECKLIST_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
CHECKLIST_ATTACHMENT_DIR = ROOT_DIR / "data" / "project_checklist"
CHECKLIST_ATTACHMENT_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf",
    ".docx", ".xlsx", ".pptx", ".txt", ".csv", ".zip",
}
CHECKLIST_ATTACHMENT_MAX_FILES = 10
PLAN_COLORS = ["teal", "blue", "amber", "rose", "violet", "green", "slate"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "login": user.login,
        "display_name": names["display_name"],
        "short_name": names["short_name"] or format_short_name(user.last_name, user.first_name, user.display_name),
        "job_title": user.job_title,
    }


def _get_project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Проект не найден")
    return project


def _load_item(db: Session, project_id: uuid.UUID, item_id: uuid.UUID) -> ProjectChecklistItem:
    item = db.scalars(
        select(ProjectChecklistItem)
        .where(ProjectChecklistItem.id == item_id, ProjectChecklistItem.project_id == project_id)
        .options(
            joinedload(ProjectChecklistItem.assignee),
            joinedload(ProjectChecklistItem.created_by),
            joinedload(ProjectChecklistItem.completed_by),
            selectinload(ProjectChecklistItem.comments).joinedload(ProjectChecklistComment.author),
            selectinload(ProjectChecklistItem.attachments).joinedload(ProjectChecklistAttachment.uploaded_by),
        )
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Пункт чек-листа не найден")
    return item


def _attachment_dict(att: ProjectChecklistAttachment, project_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, Any]:
    return {
        "id": str(att.id),
        "name": att.name,
        "size": int(att.size or 0),
        "uploaded_by": _user_brief(getattr(att, "uploaded_by", None)),
        "created_at": att.created_at.isoformat() if att.created_at else None,
        "url": f"/api/projects/{project_id}/checklist/{item_id}/attachments/{att.id}",
    }


def _comment_dict(c: ProjectChecklistComment) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "body": c.body,
        "author": _user_brief(getattr(c, "author", None)),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def item_to_dict(
    item: ProjectChecklistItem,
    *,
    user: dict[str, Any],
    can_edit_structure: bool,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    uid = str(user.get("id") or "")
    return {
        "id": str(item.id),
        "project_id": str(item.project_id),
        "parent_id": str(item.parent_id) if item.parent_id else None,
        "block_id": str(item.block_id) if item.block_id else None,
        "title": item.title,
        "description": item.description or "",
        "is_done": bool(item.is_done),
        "completed_at": item.completed_at.isoformat() if item.completed_at else None,
        "completed_by": _user_brief(getattr(item, "completed_by", None)),
        "assignee_id": str(item.assignee_id) if item.assignee_id else None,
        "assignee": _user_brief(getattr(item, "assignee", None)),
        "created_by": _user_brief(getattr(item, "created_by", None)),
        "sort_order": item.sort_order,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "comments": [_comment_dict(c) for c in (item.comments or [])],
        "attachments": [
            _attachment_dict(a, item.project_id, item.id) for a in (item.attachments or [])
        ],
        "comment_count": len(item.comments or []),
        "attachment_count": len(item.attachments or []),
        "children": children or [],
        "can_edit": can_edit_structure,
        "can_toggle": True,
        "can_comment": True,
        "is_mine": bool(item.assignee_id and str(item.assignee_id) == uid),
    }


def _build_tree(
    rows: list[ProjectChecklistItem],
    *,
    user: dict[str, Any],
    can_edit_structure: bool,
) -> list[dict[str, Any]]:
    by_parent: dict[str | None, list[ProjectChecklistItem]] = {}
    for row in rows:
        key = str(row.parent_id) if row.parent_id else None
        by_parent.setdefault(key, []).append(row)
    for lst in by_parent.values():
        lst.sort(key=lambda x: (x.sort_order, x.created_at or _now()))

    def walk(parent_key: str | None) -> list[dict[str, Any]]:
        out = []
        for row in by_parent.get(parent_key, []):
            kids = walk(str(row.id))
            out.append(item_to_dict(row, user=user, can_edit_structure=can_edit_structure, children=kids))
        return out

    return walk(None)


def _sync_project_progress(db: Session, project: Project) -> None:
    rows = db.scalars(
        select(ProjectChecklistItem).where(ProjectChecklistItem.project_id == project.id)
    ).all()
    if not rows:
        return
    done = sum(1 for r in rows if r.is_done)
    project.progress_percent = int(round(100 * done / len(rows)))
    project.updated_at = _now()


def _ensure_assignee_on_project(db: Session, project_id: uuid.UUID, assignee_id: uuid.UUID) -> User:
    user = db.get(User, assignee_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Сотрудник не найден")
    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == assignee_id
        )
    )
    project = db.get(Project, project_id)
    if not member and project and project.owner_user_id != assignee_id and project.created_by != assignee_id:
        raise HTTPException(status_code=400, detail="Назначить можно только участника проекта")
    return user


def _item_load_options():
    return (
        joinedload(ProjectChecklistItem.assignee),
        joinedload(ProjectChecklistItem.created_by),
        joinedload(ProjectChecklistItem.completed_by),
        selectinload(ProjectChecklistItem.comments).joinedload(ProjectChecklistComment.author),
        selectinload(ProjectChecklistItem.attachments).joinedload(ProjectChecklistAttachment.uploaded_by),
    )


def _load_all_items(db: Session, project_id: uuid.UUID) -> list[ProjectChecklistItem]:
    return list(
        db.scalars(
            select(ProjectChecklistItem)
            .where(ProjectChecklistItem.project_id == project_id)
            .options(*_item_load_options())
        ).all()
    )


def _block_stats(rows: list[ProjectChecklistItem], block_id: uuid.UUID) -> tuple[int, int, int]:
    block_rows = [r for r in rows if r.block_id == block_id]
    total = len(block_rows)
    done = sum(1 for r in block_rows if r.is_done)
    pct = int(round(100 * done / total)) if total else 0
    return total, done, pct


def _load_block(db: Session, project_id: uuid.UUID, block_id: uuid.UUID) -> ProjectPlanBlock:
    block = db.scalars(
        select(ProjectPlanBlock).where(
            ProjectPlanBlock.id == block_id, ProjectPlanBlock.project_id == project_id
        )
    ).first()
    if not block:
        raise HTTPException(status_code=404, detail="Блок плана не найден")
    return block


def list_plan(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    rows = _load_all_items(db, project_id)
    blocks = db.scalars(
        select(ProjectPlanBlock)
        .where(ProjectPlanBlock.project_id == project_id)
        .order_by(ProjectPlanBlock.sort_order, ProjectPlanBlock.created_at)
    ).all()
    can_edit = can_edit_project_checklist(db, user, project)
    block_payloads = []
    for block in blocks:
        block_rows = [r for r in rows if r.block_id == block.id]
        total, done, pct = _block_stats(rows, block.id)
        block_payloads.append(
            {
                "id": str(block.id),
                "title": block.title,
                "description": block.description or "",
                "color": block.color,
                "sort_order": block.sort_order,
                "progress_percent": pct,
                "done": done,
                "total": total,
                "items": _build_tree(block_rows, user=user, can_edit_structure=can_edit),
            }
        )
    unassigned = [r for r in rows if r.block_id is None]
    total = len(rows)
    done = sum(1 for r in rows if r.is_done)
    return {
        "blocks": block_payloads,
        "unassigned_items": _build_tree(unassigned, user=user, can_edit_structure=can_edit),
        "total": total,
        "done": done,
        "progress_percent": int(round(100 * done / total)) if total else 0,
        "can_edit_structure": can_edit,
        "can_toggle": True,
        "can_comment": True,
    }


def list_checklist(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    return list_plan(db, user, project_id)


def create_block(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    *,
    title: str,
    description: str = "",
    color: str | None = None,
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_edit_project_checklist(db, user, project):
        raise HTTPException(status_code=403, detail="Структуру плана может менять только инициатор или менеджер проекта")
    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название блока")
    existing = db.scalars(select(ProjectPlanBlock).where(ProjectPlanBlock.project_id == project_id)).all()
    sort_order = max((b.sort_order for b in existing), default=-1) + 1
    pick_color = color if color in PLAN_COLORS else PLAN_COLORS[len(existing) % len(PLAN_COLORS)]
    block = ProjectPlanBlock(
        project_id=project.id,
        title=title[:256],
        description=(description or "").strip()[:20_000],
        color=pick_color,
        sort_order=sort_order,
        created_by_id=uuid.UUID(user["id"]),
    )
    db.add(block)
    db.commit()
    db.refresh(block)
    return {
        "id": str(block.id),
        "title": block.title,
        "description": block.description or "",
        "color": block.color,
        "sort_order": block.sort_order,
        "progress_percent": 0,
        "done": 0,
        "total": 0,
        "items": [],
    }


def update_block(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    block_id: uuid.UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_edit_project_checklist(db, user, project):
        raise HTTPException(status_code=403, detail="Структуру плана может менять только инициатор или менеджер проекта")
    block = _load_block(db, project_id, block_id)
    if "title" in payload and payload["title"] is not None:
        title = str(payload["title"]).strip()
        if not title:
            raise HTTPException(status_code=400, detail="Название не может быть пустым")
        block.title = title[:256]
    if "description" in payload and payload["description"] is not None:
        block.description = str(payload["description"]).strip()[:20_000]
    if "color" in payload and payload["color"] is not None:
        color = str(payload["color"])
        if color not in PLAN_COLORS:
            raise HTTPException(status_code=400, detail="Недопустимый цвет блока")
        block.color = color
    if "sort_order" in payload and payload["sort_order"] is not None:
        block.sort_order = int(payload["sort_order"])
    block.updated_at = _now()
    db.commit()
    rows = _load_all_items(db, project_id)
    total, done, pct = _block_stats(rows, block.id)
    block_rows = [r for r in rows if r.block_id == block.id]
    can_edit = can_edit_project_checklist(db, user, project)
    return {
        "id": str(block.id),
        "title": block.title,
        "description": block.description or "",
        "color": block.color,
        "sort_order": block.sort_order,
        "progress_percent": pct,
        "done": done,
        "total": total,
        "items": _build_tree(block_rows, user=user, can_edit_structure=can_edit),
    }


def delete_block(db: Session, user: dict[str, Any], project_id: uuid.UUID, block_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_edit_project_checklist(db, user, project):
        raise HTTPException(status_code=403, detail="Структуру плана может менять только инициатор или менеджер проекта")
    block = _load_block(db, project_id, block_id)
    db.delete(block)
    _sync_project_progress(db, project)
    db.commit()
    return {"ok": True}


def create_item(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    *,
    title: str,
    description: str = "",
    parent_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    block_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_edit_project_checklist(db, user, project):
        raise HTTPException(status_code=403, detail="Структуру чек-листа может менять только инициатор или менеджер проекта")
    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название пункта")
    resolved_block_id = block_id
    if parent_id:
        parent = _load_item(db, project_id, parent_id)
        if parent.project_id != project.id:
            raise HTTPException(status_code=400, detail="Родительский пункт из другого проекта")
        if parent.block_id:
            resolved_block_id = parent.block_id
    if resolved_block_id:
        _load_block(db, project_id, resolved_block_id)
    assignee = None
    if assignee_id:
        assignee = _ensure_assignee_on_project(db, project_id, assignee_id)
    siblings_q = select(ProjectChecklistItem).where(ProjectChecklistItem.project_id == project_id)
    if parent_id:
        siblings_q = siblings_q.where(ProjectChecklistItem.parent_id == parent_id)
    else:
        siblings_q = siblings_q.where(ProjectChecklistItem.parent_id.is_(None))
    siblings = db.scalars(siblings_q).all()
    sort_order = max((s.sort_order for s in siblings), default=-1) + 1
    item = ProjectChecklistItem(
        project_id=project.id,
        block_id=resolved_block_id,
        parent_id=parent_id,
        title=title[:512],
        description=(description or "").strip()[:20_000],
        assignee_id=assignee.id if assignee else None,
        created_by_id=uuid.UUID(user["id"]),
        sort_order=sort_order,
    )
    db.add(item)
    db.flush()
    if assignee and str(assignee.id) != str(user.get("id")):
        notify(
            db,
            user_id=assignee.id,
            ntype="project.checklist_assigned",
            title=f"Чек-лист · {project.name}",
            body=f"Вам назначили пункт: {item.title}",
            entity_type="project",
            entity_id=str(project.id),
        )
    _sync_project_progress(db, project)
    db.commit()
    loaded = _load_item(db, project_id, item.id)
    return item_to_dict(loaded, user=user, can_edit_structure=True, children=[])


def update_item(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    item = _load_item(db, project_id, item_id)
    can_edit = can_edit_project_checklist(db, user, project)

    # Галочка — любой участник с доступом.
    if "is_done" in payload and payload.get("is_done") is not None:
        want = bool(payload["is_done"])
        if want != bool(item.is_done):
            item.is_done = want
            if want:
                item.completed_at = _now()
                item.completed_by_id = uuid.UUID(user["id"])
            else:
                item.completed_at = None
                item.completed_by_id = None

    structure_keys = {"title", "description", "assignee_id", "parent_id", "sort_order", "block_id"}
    if any(k in payload for k in structure_keys):
        if not can_edit:
            raise HTTPException(status_code=403, detail="Редактировать пункты может только инициатор или менеджер")
        if "title" in payload and payload["title"] is not None:
            title = str(payload["title"]).strip()
            if not title:
                raise HTTPException(status_code=400, detail="Название не может быть пустым")
            item.title = title[:512]
        if "description" in payload and payload["description"] is not None:
            item.description = str(payload["description"]).strip()[:20_000]
        if "sort_order" in payload and payload["sort_order"] is not None:
            item.sort_order = int(payload["sort_order"])
        if "block_id" in payload:
            raw_block = payload.get("block_id")
            if raw_block:
                item.block_id = _load_block(db, project_id, uuid.UUID(str(raw_block))).id
            else:
                item.block_id = None
        if "assignee_id" in payload:
            raw = payload.get("assignee_id")
            if raw:
                assignee = _ensure_assignee_on_project(db, project_id, uuid.UUID(str(raw)))
                prev = item.assignee_id
                item.assignee_id = assignee.id
                if prev != assignee.id and str(assignee.id) != str(user.get("id")):
                    notify(
                        db,
                        user_id=assignee.id,
                        ntype="project.checklist_assigned",
                        title=f"Чек-лист · {project.name}",
                        body=f"Вам назначили пункт: {item.title}",
                        entity_type="project",
                        entity_id=str(project.id),
                    )
            else:
                item.assignee_id = None
        if "parent_id" in payload:
            raw_parent = payload.get("parent_id")
            if raw_parent:
                new_parent_id = uuid.UUID(str(raw_parent))
                if new_parent_id == item.id:
                    raise HTTPException(status_code=400, detail="Нельзя сделать пункт родителем самому себе")
                parent = _load_item(db, project_id, new_parent_id)
                # Запрет циклов: parent не должен быть потомком item.
                cursor = parent
                guard = 0
                while cursor.parent_id and guard < 100:
                    if cursor.parent_id == item.id:
                        raise HTTPException(status_code=400, detail="Нельзя создать цикл в дереве")
                    cursor = db.get(ProjectChecklistItem, cursor.parent_id)
                    if not cursor:
                        break
                    guard += 1
                item.parent_id = new_parent_id
                if parent.block_id:
                    item.block_id = parent.block_id
            else:
                item.parent_id = None

    item.updated_at = _now()
    _sync_project_progress(db, project)
    db.commit()
    loaded = _load_item(db, project_id, item_id)
    kids = [
        item_to_dict(c, user=user, can_edit_structure=can_edit, children=[])
        for c in db.scalars(
            select(ProjectChecklistItem).where(ProjectChecklistItem.parent_id == item_id)
        ).all()
    ]
    # Reload with children from full tree is nicer; return flat children count via list
    data = list_plan(db, user, project_id)

    def find(nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
        for n in nodes:
            if n["id"] == str(item_id):
                return n
            found = find(n.get("children") or [])
            if found:
                return found
        return None

    for block in data.get("blocks") or []:
        found = find(block.get("items") or [])
        if found:
            return found
    return find(data.get("unassigned_items") or []) or item_to_dict(loaded, user=user, can_edit_structure=can_edit, children=kids)


def delete_item(db: Session, user: dict[str, Any], project_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    if not can_edit_project_checklist(db, user, project):
        raise HTTPException(status_code=403, detail="Удалять пункты может только инициатор или менеджер")
    item = _load_item(db, project_id, item_id)
    for att in list(item.attachments or []):
        remove_file(ROOT_DIR / att.path)
    db.delete(item)
    db.flush()
    _sync_project_progress(db, project)
    db.commit()
    return {"ok": True}


def add_comment(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, item_id: uuid.UUID, body: str
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    item = _load_item(db, project_id, item_id)
    text = (body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Напишите комментарий")
    row = ProjectChecklistComment(
        item_id=item.id,
        author_id=uuid.UUID(user["id"]),
        body=text[:5000],
    )
    db.add(row)
    db.flush()
    # Уведомить создателя пункта и ответственного (кроме автора комментария).
    targets = {item.created_by_id, item.assignee_id}
    targets.discard(None)
    targets.discard(uuid.UUID(user["id"]))
    for uid in targets:
        notify(
            db,
            user_id=uid,
            ntype="project.checklist_comment",
            title=f"Чек-лист · {project.name}",
            body=f"{item.title}: {text[:200]}",
            entity_type="project",
            entity_id=str(project.id),
        )
    db.commit()
    item = _load_item(db, project_id, item_id)
    return _comment_dict(next(c for c in item.comments if c.id == row.id))


def upload_attachments(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    files: list[UploadFile],
) -> list[dict[str, Any]]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    item = _load_item(db, project_id, item_id)
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не переданы")
    if len(files) > CHECKLIST_ATTACHMENT_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {CHECKLIST_ATTACHMENT_MAX_FILES} файлов за раз")
    dest = CHECKLIST_ATTACHMENT_DIR / str(project.id) / str(item.id)
    created: list[ProjectChecklistAttachment] = []
    for file in files:
        path, original_name, _mime, size = save_validated_upload(
            file, dest, max_bytes=CHECKLIST_ATTACHMENT_MAX_BYTES
        )
        if path.suffix.lower() not in CHECKLIST_ATTACHMENT_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail=f"Тип файла не поддерживается: {path.suffix}")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        att = ProjectChecklistAttachment(
            item_id=item.id,
            uploaded_by_id=uuid.UUID(user["id"]),
            path=rel,
            name=original_name[:512],
            size=int(size or 0),
        )
        db.add(att)
        created.append(att)
    db.commit()
    item = _load_item(db, project_id, item_id)
    ids = {a.id for a in created}
    return [_attachment_dict(a, project_id, item_id) for a in item.attachments if a.id in ids]


def get_attachment(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> tuple[Path, str]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    _load_item(db, project_id, item_id)
    att = db.get(ProjectChecklistAttachment, attachment_id)
    if not att or att.item_id != item_id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл отсутствует на диске")
    return path, att.name


def delete_attachment(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> dict[str, Any]:
    project = _get_project(db, project_id)
    require_project_access(db, user, project)
    item = _load_item(db, project_id, item_id)
    att = db.get(ProjectChecklistAttachment, attachment_id)
    if not att or att.item_id != item.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    uid = uuid.UUID(user["id"])
    if (
        att.uploaded_by_id != uid
        and not can_edit_project_checklist(db, user, project)
    ):
        raise HTTPException(status_code=403, detail="Можно удалить только свой файл")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.commit()
    return {"ok": True}
