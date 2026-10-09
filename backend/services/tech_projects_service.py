"""Каталог наименований проектов для технологов и ОТК (не Cost Code из PR)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.orm import TechProject, User
from backend.services import rw_register_service as rreg


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_name(raw: Any) -> str:
    name = " ".join(str(raw or "").strip().split())
    if not name:
        raise HTTPException(status_code=400, detail="Укажите название проекта")
    if len(name) > 256:
        raise HTTPException(status_code=400, detail="Название проекта слишком длинное")
    return name


def require_access(db: Session, user: dict[str, Any]) -> None:
    rreg.require_rw_register_access(db, user)


def project_dict(row: TechProject) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name or "",
        "is_active": bool(row.is_active),
        "sort_order": int(row.sort_order or 0),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_projects(db: Session, user: dict[str, Any], *, active_only: bool = True) -> list[dict[str, Any]]:
    require_access(db, user)
    stmt = select(TechProject).order_by(TechProject.sort_order.asc(), TechProject.name.asc())
    if active_only:
        stmt = stmt.where(TechProject.is_active.is_(True))
    return [project_dict(r) for r in db.scalars(stmt).all()]


def list_projects_for_meta(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Для meta форм MR/DR/RW: общий каталог технологов и ОТК."""
    if not rreg.can_access_rw_register(db, user):
        return []
    return list_projects(db, user, active_only=True)


def require_project_name(db: Session, raw: Any, *, allow_inactive: bool = False) -> str:
    """Принять id или точное название из каталога технологов."""
    text = str(raw or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Выберите наименование проекта")
    try:
        pid = uuid.UUID(text)
    except ValueError:
        pid = None
    if pid:
        row = db.get(TechProject, pid)
        if not row or (not row.is_active and not allow_inactive):
            raise HTTPException(status_code=400, detail="Проект не найден в каталоге технологов")
        return row.name
    stmt = select(TechProject).where(TechProject.name == text)
    if not allow_inactive:
        stmt = stmt.where(TechProject.is_active.is_(True))
    row = db.scalar(stmt)
    if not row:
        stmt2 = select(TechProject).where(TechProject.name.ilike(text))
        if not allow_inactive:
            stmt2 = stmt2.where(TechProject.is_active.is_(True))
        row = db.scalar(stmt2)
    if not row:
        raise HTTPException(status_code=400, detail="Выберите проект из списка технологов")
    return row.name


def compose_project_label(names: list[str], extra: str = "") -> str:
    """«Проект 1, Проект 2 и последующие проекты»."""
    clean_names = [n.strip() for n in names if (n or "").strip()]
    extra = " ".join(str(extra or "").strip().split())
    if clean_names and extra:
        # если дописка уже начинается с «и»/«с» — без лишней запятой
        if extra.lower().startswith(("и ", "and ", "с ", "со ")):
            return f"{', '.join(clean_names)} {extra}"
        return f"{', '.join(clean_names)}, {extra}"
    if clean_names:
        return ", ".join(clean_names)
    return extra


def apply_project_name(db: Session, row: Any, raw: Any) -> str:
    """Один проект (совместимость)."""
    return apply_project_selection(db, row, project_names=[raw] if raw else [], extra="")


def apply_project_selection(
    db: Session,
    row: Any,
    *,
    project_names: list[Any] | None = None,
    tech_project_ids: list[Any] | None = None,
    extra: str = "",
    legacy_project_name: Any = None,
) -> str:
    """Несколько проектов из каталога + опциональная ручная дописка."""
    selected: list[str] = []
    for raw in tech_project_ids or []:
        if raw is None or str(raw).strip() == "":
            continue
        selected.append(require_project_name(db, raw, allow_inactive=True))
    for raw in project_names or []:
        if raw is None or str(raw).strip() == "":
            continue
        selected.append(require_project_name(db, raw, allow_inactive=True))

    # уникальные, порядок сохранения
    uniq: list[str] = []
    seen: set[str] = set()
    for n in selected:
        key = n.casefold()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(n)

    extra_s = " ".join(str(extra or "").strip().split())
    if not uniq and not extra_s:
        # legacy: одно поле project_name
        legacy = str(legacy_project_name or "").strip()
        if legacy:
            if legacy == (getattr(row, "project_name", None) or "").strip():
                composed = legacy
            else:
                # попробовать как один проект из каталога
                try:
                    composed = require_project_name(db, legacy, allow_inactive=True)
                except HTTPException:
                    composed = legacy
            row.project_name = composed[:512]
            if hasattr(row, "cost_code"):
                row.cost_code = None
            return row.project_name
        raise HTTPException(
            status_code=400,
            detail="Укажите проект: выберите из списка или введите свой вариант",
        )

    if not uniq and extra_s:
        row.project_name = extra_s[:512]
        if hasattr(row, "cost_code"):
            row.cost_code = None
        return row.project_name

    composed = compose_project_label(uniq, extra_s)
    if len(composed) > 512:
        raise HTTPException(status_code=400, detail="Слишком длинное наименование проекта (макс. 512 символов)")
    row.project_name = composed
    if hasattr(row, "cost_code"):
        row.cost_code = None
    return composed


def apply_from_body(db: Session, row: Any, body: dict[str, Any]) -> str | None:
    """Разобрать body форм RW/MR/DR: project_names[] + project_name_extra."""
    names = body.get("project_names")
    ids = body.get("tech_project_ids")
    extra = body.get("project_name_extra")
    has_multi = isinstance(names, list) or isinstance(ids, list) or ("project_name_extra" in body)
    if has_multi:
        return apply_project_selection(
            db,
            row,
            project_names=names if isinstance(names, list) else [],
            tech_project_ids=ids if isinstance(ids, list) else [],
            extra=str(extra or ""),
            legacy_project_name=body.get("project_name"),
        )
    raw = body.get("tech_project_id") or body.get("project_name")
    if raw:
        return apply_project_selection(
            db,
            row,
            project_names=[raw],
            extra="",
            legacy_project_name=raw,
        )
    return None


def create_project(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    require_access(db, user)
    name = _clean_name(body.get("name"))
    exists = db.scalar(select(TechProject.id).where(TechProject.name.ilike(name)))
    if exists:
        raise HTTPException(status_code=409, detail=f"Проект «{name}» уже есть в списке")
    max_sort = db.scalar(select(TechProject.sort_order).order_by(TechProject.sort_order.desc()).limit(1)) or 0
    row = TechProject(
        name=name,
        is_active=True if body.get("is_active", True) else False,
        sort_order=int(body.get("sort_order") or (max_sort + 1)),
        created_by_id=uuid.UUID(user["id"]) if user.get("id") else None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return project_dict(row)


def update_project(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    require_access(db, user)
    row = db.get(TechProject, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Проект не найден")
    if "name" in body:
        name = _clean_name(body.get("name"))
        clash = db.scalar(
            select(TechProject.id).where(TechProject.name.ilike(name), TechProject.id != project_id)
        )
        if clash:
            raise HTTPException(status_code=409, detail=f"Проект «{name}» уже есть в списке")
        row.name = name
    if "is_active" in body:
        row.is_active = bool(body.get("is_active"))
    if "sort_order" in body and body.get("sort_order") is not None:
        row.sort_order = int(body.get("sort_order"))
    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return project_dict(row)


def delete_project(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    """Мягкое удаление — деактивация (чтобы старые документы сохранили имя)."""
    require_access(db, user)
    row = db.get(TechProject, project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Проект не найден")
    row.is_active = False
    row.updated_at = _now()
    db.commit()
    return {"ok": True, "id": str(project_id)}
