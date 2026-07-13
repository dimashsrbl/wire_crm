from __future__ import annotations

import calendar
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from backend.models.orm import PersonalTask, PersonalTaskCategory

ALLOWED_KINDS = {"task", "note"}
ALLOWED_COLORS = {"blue", "green", "amber", "rose", "slate"}
ALLOWED_PRIORITIES = {"low", "normal", "high", "urgent"}
ALLOWED_RECURRENCES = {"none", "daily", "weekdays", "weekly", "monthly"}
ALLOWED_VIEWS = {"all", "inbox", "today", "upcoming", "nodate", "notes", "done", "category"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _local_tz():
    return datetime.now().astimezone().tzinfo or timezone.utc


def _start_of_day(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=_local_tz()).astimezone(timezone.utc)


def _end_of_day(value: date) -> datetime:
    return datetime.combine(value + timedelta(days=1), time.min, tzinfo=_local_tz()).astimezone(timezone.utc)


def _normalize_color(color: str | None) -> str:
    mapping = {"yellow": "amber", "red": "rose", "purple": "rose", "gray": "slate"}
    value = mapping.get(color or "", color or "blue")
    return value if value in ALLOWED_COLORS else "blue"


def next_recurrence_due(current: datetime | None, recurrence: str) -> datetime | None:
    if recurrence not in ALLOWED_RECURRENCES or recurrence == "none":
        return None
    base = current or _now()
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    local = base.astimezone(_local_tz())

    if recurrence == "daily":
        nxt = local + timedelta(days=1)
    elif recurrence == "weekdays":
        nxt = local + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
    elif recurrence == "weekly":
        nxt = local + timedelta(days=7)
    elif recurrence == "monthly":
        year, month = local.year, local.month
        day = local.day
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
        last_day = calendar.monthrange(year, month)[1]
        nxt = local.replace(year=year, month=month, day=min(day, last_day))
    else:
        return None
    return nxt.astimezone(timezone.utc)


def _get_owned_task(db: Session, task_id: uuid.UUID, user_id: uuid.UUID) -> PersonalTask:
    row = db.get(PersonalTask, task_id)
    if not row or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    return row


def _get_owned_category(db: Session, category_id: uuid.UUID, user_id: uuid.UUID) -> PersonalTaskCategory:
    row = db.get(PersonalTaskCategory, category_id)
    if not row or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Категория не найдена")
    return row


def _subtask_stats(db: Session, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    if not task_ids:
        return {}
    stats: dict[uuid.UUID, tuple[int, int]] = {}
    children = db.scalars(select(PersonalTask).where(PersonalTask.parent_id.in_(task_ids))).all()
    for parent_id in task_ids:
        items = [c for c in children if c.parent_id == parent_id]
        stats[parent_id] = (len(items), sum(1 for c in items if c.is_done))
    return stats


def category_to_dict(row: PersonalTaskCategory) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "color": row.color,
        "sort_order": row.sort_order,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def task_to_dict(
    row: PersonalTask,
    *,
    subtasks: list[PersonalTask] | None = None,
    subtasks_total: int = 0,
    subtasks_done: int = 0,
) -> dict[str, Any]:
    category = getattr(row, "category", None)
    data: dict[str, Any] = {
        "id": str(row.id),
        "parent_id": str(row.parent_id) if row.parent_id else None,
        "category_id": str(row.category_id) if row.category_id else None,
        "category_name": category.name if category else None,
        "category_color": category.color if category else None,
        "kind": row.kind,
        "title": row.title,
        "content": row.content or "",
        "priority": row.priority,
        "is_done": row.is_done,
        "is_pinned": row.is_pinned,
        "due_at": row.due_at.isoformat() if row.due_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "reminder_at": row.reminder_at.isoformat() if row.reminder_at else None,
        "reminder_sent_at": row.reminder_sent_at.isoformat() if row.reminder_sent_at else None,
        "recurrence": row.recurrence,
        "color": row.color,
        "sort_order": row.sort_order,
        "subtasks_total": subtasks_total,
        "subtasks_done": subtasks_done,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
    if subtasks is not None:
        data["subtasks"] = [task_to_dict(child) for child in subtasks]
    return data


def _validate_parent(db: Session, user_id: uuid.UUID, parent_id: uuid.UUID | None) -> PersonalTask | None:
    if not parent_id:
        return None
    parent = _get_owned_task(db, parent_id, user_id)
    if parent.parent_id is not None:
        raise HTTPException(status_code=400, detail="Подзадачи поддерживаются только на один уровень")
    if parent.kind != "task":
        raise HTTPException(status_code=400, detail="Родительской записью может быть только задача")
    return parent


def _validate_category(db: Session, user_id: uuid.UUID, category_id: uuid.UUID | None) -> None:
    if category_id:
        _get_owned_category(db, category_id, user_id)


def list_categories(db: Session, user_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(PersonalTaskCategory)
        .where(PersonalTaskCategory.user_id == user_id)
        .order_by(PersonalTaskCategory.sort_order.asc(), PersonalTaskCategory.name.asc())
    ).all()
    return [category_to_dict(row) for row in rows]


def create_category(db: Session, user_id: uuid.UUID, *, name: str, color: str, sort_order: int) -> dict[str, Any]:
    name_norm = name.strip()
    if not name_norm:
        raise HTTPException(status_code=400, detail="Укажите название категории")
    exists = db.scalar(
        select(PersonalTaskCategory).where(
            PersonalTaskCategory.user_id == user_id,
            PersonalTaskCategory.name == name_norm,
        )
    )
    if exists:
        raise HTTPException(status_code=400, detail="Категория с таким названием уже есть")
    row = PersonalTaskCategory(
        user_id=user_id,
        name=name_norm,
        color=_normalize_color(color),
        sort_order=sort_order,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return category_to_dict(row)


def update_category(
    db: Session, user_id: uuid.UUID, category_id: uuid.UUID, data: dict[str, Any]
) -> dict[str, Any]:
    row = _get_owned_category(db, category_id, user_id)
    if "name" in data and data["name"] is not None:
        name_norm = data["name"].strip()
        if not name_norm:
            raise HTTPException(status_code=400, detail="Укажите название категории")
        exists = db.scalar(
            select(PersonalTaskCategory).where(
                PersonalTaskCategory.user_id == user_id,
                PersonalTaskCategory.name == name_norm,
                PersonalTaskCategory.id != category_id,
            )
        )
        if exists:
            raise HTTPException(status_code=400, detail="Категория с таким названием уже есть")
        row.name = name_norm
    if "color" in data and data["color"] is not None:
        row.color = _normalize_color(data["color"])
    if "sort_order" in data and data["sort_order"] is not None:
        row.sort_order = data["sort_order"]
    db.commit()
    db.refresh(row)
    return category_to_dict(row)


def delete_category(db: Session, user_id: uuid.UUID, category_id: uuid.UUID) -> None:
    row = _get_owned_category(db, category_id, user_id)
    db.delete(row)
    db.commit()


def _apply_view_filter(query, view: str, category_id: uuid.UUID | None):
    today = datetime.now(_local_tz()).date()
    start_today = _start_of_day(today)
    end_today = _end_of_day(today)

    if view == "inbox":
        return query.where(PersonalTask.parent_id.is_(None), PersonalTask.is_done.is_(False), PersonalTask.kind == "task")
    if view == "today":
        return query.where(
            PersonalTask.kind == "task",
            PersonalTask.is_done.is_(False),
            PersonalTask.due_at.is_not(None),
            PersonalTask.due_at >= start_today,
            PersonalTask.due_at < end_today,
        )
    if view == "upcoming":
        return query.where(
            PersonalTask.kind == "task",
            PersonalTask.is_done.is_(False),
            PersonalTask.due_at.is_not(None),
            PersonalTask.due_at >= end_today,
        )
    if view == "nodate":
        return query.where(PersonalTask.kind == "task", PersonalTask.is_done.is_(False), PersonalTask.due_at.is_(None))
    if view == "notes":
        return query.where(PersonalTask.kind == "note")
    if view == "done":
        return query.where(PersonalTask.is_done.is_(True))
    if view == "category":
        if not category_id:
            raise HTTPException(status_code=422, detail="Укажите category_id для представления category")
        return query.where(PersonalTask.category_id == category_id, PersonalTask.is_done.is_(False))
    return query.where(PersonalTask.parent_id.is_(None))


def list_tasks(
    db: Session,
    user_id: uuid.UUID,
    *,
    view: str = "all",
    kind: str | None = None,
    done: bool | None = None,
    priority: str | None = None,
    category_id: uuid.UUID | None = None,
    q: str | None = None,
    due_from: datetime | None = None,
    due_to: datetime | None = None,
    parent_id: uuid.UUID | None = None,
    include_subtasks: bool = False,
) -> list[dict[str, Any]]:
    if view not in ALLOWED_VIEWS:
        raise HTTPException(status_code=422, detail="Неизвестное представление")
    query = (
        select(PersonalTask)
        .where(PersonalTask.user_id == user_id)
        .options(joinedload(PersonalTask.category))
    )
    if parent_id is not None:
        query = query.where(PersonalTask.parent_id == parent_id)
    else:
        query = _apply_view_filter(query, view, category_id)

    if kind in ALLOWED_KINDS:
        query = query.where(PersonalTask.kind == kind)
    if done is not None:
        query = query.where(PersonalTask.is_done.is_(done))
    if priority in ALLOWED_PRIORITIES:
        query = query.where(PersonalTask.priority == priority)
    if category_id and view != "category":
        query = query.where(PersonalTask.category_id == category_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(PersonalTask.title.ilike(like), PersonalTask.content.ilike(like)))
    if due_from is not None:
        query = query.where(PersonalTask.due_at.is_not(None), PersonalTask.due_at >= due_from)
    if due_to is not None:
        query = query.where(PersonalTask.due_at.is_not(None), PersonalTask.due_at < due_to)

    rows = list(
        db.scalars(
            query.order_by(
                PersonalTask.is_pinned.desc(),
                PersonalTask.is_done.asc(),
                PersonalTask.due_at.asc().nulls_last(),
                PersonalTask.sort_order.asc(),
                PersonalTask.updated_at.desc(),
            )
        ).unique().all()
    )

    parent_ids = [row.id for row in rows if row.parent_id is None]
    stats = _subtask_stats(db, parent_ids)

    result = []
    for row in rows:
        total, done_count = stats.get(row.id, (0, 0))
        subtasks = None
        if include_subtasks and row.parent_id is None and total:
            subtasks = list(
                db.scalars(
                    select(PersonalTask)
                    .where(PersonalTask.parent_id == row.id)
                    .order_by(PersonalTask.sort_order.asc(), PersonalTask.created_at.asc())
                ).all()
            )
        result.append(task_to_dict(row, subtasks=subtasks, subtasks_total=total, subtasks_done=done_count))
    return result


def get_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, *, include_subtasks: bool = True) -> dict[str, Any]:
    row = db.scalar(
        select(PersonalTask)
        .where(PersonalTask.id == task_id, PersonalTask.user_id == user_id)
        .options(joinedload(PersonalTask.category))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    subtasks = None
    total = done_count = 0
    if row.parent_id is None:
        stats = _subtask_stats(db, [row.id])
        total, done_count = stats.get(row.id, (0, 0))
        if include_subtasks and total:
            subtasks = list(
                db.scalars(
                    select(PersonalTask)
                    .where(PersonalTask.parent_id == row.id)
                    .order_by(PersonalTask.sort_order.asc(), PersonalTask.created_at.asc())
                ).all()
            )
    return task_to_dict(row, subtasks=subtasks, subtasks_total=total, subtasks_done=done_count)


def create_task(db: Session, user_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    kind = data.get("kind", "task")
    if kind not in ALLOWED_KINDS:
        raise HTTPException(status_code=400, detail="kind: task или note")
    parent = _validate_parent(db, user_id, data.get("parent_id"))
    _validate_category(db, user_id, data.get("category_id"))
    priority = data.get("priority", "normal")
    recurrence = data.get("recurrence", "none")
    if priority not in ALLOWED_PRIORITIES:
        raise HTTPException(status_code=400, detail="Недопустимый приоритет")
    if recurrence not in ALLOWED_RECURRENCES:
        raise HTTPException(status_code=400, detail="Недопустимый тип повтора")
    if kind == "note":
        priority = "normal"
        recurrence = "none"
        data["due_at"] = data.get("due_at")
    if parent:
        kind = "task"
        recurrence = "none"

    row = PersonalTask(
        user_id=user_id,
        parent_id=parent.id if parent else None,
        category_id=data.get("category_id"),
        kind=kind,
        title=data["title"].strip(),
        content=(data.get("content") or "").strip(),
        priority=priority,
        is_done=False,
        is_pinned=bool(data.get("is_pinned")),
        due_at=data.get("due_at"),
        reminder_at=data.get("reminder_at"),
        recurrence=recurrence,
        color=_normalize_color(data.get("color")),
        sort_order=int(data.get("sort_order") or 0),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return task_to_dict(row)


def update_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    row = _get_owned_task(db, task_id, user_id)
    if "category_id" in data:
        _validate_category(db, user_id, data["category_id"])
    if "priority" in data and data["priority"] is not None and data["priority"] not in ALLOWED_PRIORITIES:
        raise HTTPException(status_code=400, detail="Недопустимый приоритет")
    if "recurrence" in data and data["recurrence"] is not None and data["recurrence"] not in ALLOWED_RECURRENCES:
        raise HTTPException(status_code=400, detail="Недопустимый тип повтора")
    if "kind" in data and data["kind"] not in ALLOWED_KINDS:
        raise HTTPException(status_code=400, detail="kind: task или note")
    if "title" in data and data["title"] is not None:
        data["title"] = data["title"].strip()
        if not data["title"]:
            raise HTTPException(status_code=400, detail="Заголовок не может быть пустым")
    if "content" in data and data["content"] is not None:
        data["content"] = data["content"].strip()
    if "color" in data and data["color"] is not None:
        data["color"] = _normalize_color(data["color"])
    if "reminder_at" in data and data["reminder_at"] != row.reminder_at:
        row.reminder_sent_at = None

    for field, value in data.items():
        setattr(row, field, value)
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    total, done_count = _subtask_stats(db, [row.id]).get(row.id, (0, 0))
    return task_to_dict(row, subtasks_total=total, subtasks_done=done_count)


def toggle_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> dict[str, Any]:
    row = _get_owned_task(db, task_id, user_id)
    if row.kind != "task":
        raise HTTPException(status_code=400, detail="Отметка выполнения только для задач")

    if row.is_done:
        row.is_done = False
        row.completed_at = None
    else:
        if row.recurrence and row.recurrence != "none":
            next_due = next_recurrence_due(row.due_at or _now(), row.recurrence)
            row.due_at = next_due
            row.is_done = False
            row.completed_at = None
            row.reminder_sent_at = None
        else:
            row.is_done = True
            row.completed_at = _now()

    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    total, done_count = _subtask_stats(db, [row.id]).get(row.id, (0, 0))
    return task_to_dict(row, subtasks_total=total, subtasks_done=done_count)


def delete_task(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> None:
    row = _get_owned_task(db, task_id, user_id)
    db.delete(row)
    db.commit()


def reorder_tasks(db: Session, user_id: uuid.UUID, items: list[dict[str, Any]]) -> dict[str, int]:
    updated = 0
    for item in items:
        row = _get_owned_task(db, uuid.UUID(str(item["id"])), user_id)
        row.sort_order = int(item["sort_order"])
        row.updated_at = _now()
        updated += 1
    db.commit()
    return {"updated": updated}


def list_subtasks(db: Session, user_id: uuid.UUID, task_id: uuid.UUID) -> list[dict[str, Any]]:
    parent = _get_owned_task(db, task_id, user_id)
    if parent.parent_id is not None:
        raise HTTPException(status_code=400, detail="Подзадачи доступны только у задач верхнего уровня")
    rows = db.scalars(
        select(PersonalTask)
        .where(PersonalTask.parent_id == parent.id)
        .order_by(PersonalTask.sort_order.asc(), PersonalTask.created_at.asc())
    ).all()
    return [task_to_dict(row) for row in rows]


def create_subtask(db: Session, user_id: uuid.UUID, task_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    parent = _get_owned_task(db, task_id, user_id)
    if parent.parent_id is not None:
        raise HTTPException(status_code=400, detail="Подзадачи доступны только у задач верхнего уровня")
    payload = {
        **data,
        "parent_id": parent.id,
        "kind": "task",
        "category_id": parent.category_id,
        "recurrence": "none",
    }
    return create_task(db, user_id, payload)


def planner_summary(db: Session, user_id: uuid.UUID) -> dict[str, int]:
    today = datetime.now(_local_tz()).date()
    start_today = _start_of_day(today)
    end_today = _end_of_day(today)
    base = select(func.count()).select_from(PersonalTask).where(PersonalTask.user_id == user_id)
    return {
        "inbox": db.scalar(
            base.where(
                PersonalTask.parent_id.is_(None),
                PersonalTask.kind == "task",
                PersonalTask.is_done.is_(False),
            )
        )
        or 0,
        "today": db.scalar(
            base.where(
                PersonalTask.kind == "task",
                PersonalTask.is_done.is_(False),
                PersonalTask.due_at.is_not(None),
                PersonalTask.due_at >= start_today,
                PersonalTask.due_at < end_today,
            )
        )
        or 0,
        "overdue": db.scalar(
            base.where(
                PersonalTask.kind == "task",
                PersonalTask.is_done.is_(False),
                PersonalTask.due_at.is_not(None),
                PersonalTask.due_at < start_today,
            )
        )
        or 0,
        "notes": db.scalar(base.where(PersonalTask.kind == "note")) or 0,
        "done": db.scalar(base.where(PersonalTask.is_done.is_(True))) or 0,
    }
