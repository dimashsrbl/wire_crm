"""Древовидный чек-лист заявок типа «Другое»."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import require_request_access
from backend.config import ROOT_DIR
from backend.models.orm import (
    Request,
    RequestTreeChecklistAttachment,
    RequestTreeChecklistComment,
    RequestTreeChecklistItem,
    User,
)
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import format_short_name, user_name_fields

CHECKLIST_ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024
CHECKLIST_ATTACHMENT_DIR = ROOT_DIR / "data" / "request_checklist"
CHECKLIST_ATTACHMENT_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf",
    ".docx", ".xlsx", ".pptx", ".txt", ".csv", ".zip",
}
CHECKLIST_ATTACHMENT_MAX_FILES = 10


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


def _ensure_other_type(db: Session, req: Request) -> None:
    if not req.request_type:
        db.refresh(req, ["request_type"])
    if not req.request_type or req.request_type.code != "other":
        raise HTTPException(
            status_code=400,
            detail="Древовидный чек-лист доступен только для заявок типа «Другое»",
        )


def _is_other_type(db: Session, req: Request) -> bool:
    if not req.request_type:
        db.refresh(req, ["request_type"])
    return bool(req.request_type and req.request_type.code == "other")


def _can_edit_structure(user: dict[str, Any], req: Request) -> bool:
    """Создавать пункты и назначать исполнителя может любой, кто видит заявку.

    Вызывается после require_request_access.
    """
    return True


def _can_toggle_item(user: dict[str, Any], item: RequestTreeChecklistItem) -> bool:
    """Отметить «выполнено» может только назначенный исполнитель пункта."""
    if not item.assignee_id:
        return False
    return str(item.assignee_id) == str(user.get("id") or "")


def _empty_list_payload(*, can_edit: bool) -> dict[str, Any]:
    return {
        "items": [],
        "total": 0,
        "done": 0,
        "progress_percent": 0,
        "can_edit_structure": can_edit,
        "can_toggle": False,
        "can_comment": True,
    }


def _load_item(db: Session, request_id: uuid.UUID, item_id: uuid.UUID) -> RequestTreeChecklistItem:
    item = db.scalars(
        select(RequestTreeChecklistItem)
        .where(RequestTreeChecklistItem.id == item_id, RequestTreeChecklistItem.request_id == request_id)
        .options(
            joinedload(RequestTreeChecklistItem.assignee),
            joinedload(RequestTreeChecklistItem.created_by),
            joinedload(RequestTreeChecklistItem.completed_by),
            selectinload(RequestTreeChecklistItem.comments).joinedload(RequestTreeChecklistComment.author),
            selectinload(RequestTreeChecklistItem.attachments).joinedload(RequestTreeChecklistAttachment.uploaded_by),
        )
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Пункт чек-листа не найден")
    return item


def _attachment_dict(att: RequestTreeChecklistAttachment, request_ref: str, item_id: uuid.UUID) -> dict[str, Any]:
    return {
        "id": str(att.id),
        "name": att.name,
        "size": int(att.size or 0),
        "uploaded_by": _user_brief(getattr(att, "uploaded_by", None)),
        "created_at": att.created_at.isoformat() if att.created_at else None,
        "url": f"/api/requests/{request_ref}/tree-checklist/{item_id}/attachments/{att.id}",
    }


def _comment_dict(c: RequestTreeChecklistComment) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "body": c.body,
        "author": _user_brief(getattr(c, "author", None)),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def item_to_dict(
    item: RequestTreeChecklistItem,
    *,
    user: dict[str, Any],
    request_ref: str,
    can_edit_structure: bool,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    uid = str(user.get("id") or "")
    can_toggle = _can_toggle_item(user, item)
    return {
        "id": str(item.id),
        "request_id": str(item.request_id),
        "parent_id": str(item.parent_id) if item.parent_id else None,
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
            _attachment_dict(a, request_ref, item.id) for a in (item.attachments or [])
        ],
        "comment_count": len(item.comments or []),
        "attachment_count": len(item.attachments or []),
        "children": children or [],
        "can_edit": can_edit_structure,
        "can_toggle": can_toggle,
        "can_comment": True,
        "is_mine": bool(item.assignee_id and str(item.assignee_id) == uid),
    }


def _build_tree(
    rows: list[RequestTreeChecklistItem],
    *,
    user: dict[str, Any],
    request_ref: str,
    can_edit_structure: bool,
) -> list[dict[str, Any]]:
    by_parent: dict[str | None, list[RequestTreeChecklistItem]] = {}
    for row in rows:
        key = str(row.parent_id) if row.parent_id else None
        by_parent.setdefault(key, []).append(row)
    for lst in by_parent.values():
        lst.sort(key=lambda x: (x.sort_order, x.created_at or _now()))

    def walk(parent_key: str | None) -> list[dict[str, Any]]:
        out = []
        for row in by_parent.get(parent_key, []):
            kids = walk(str(row.id))
            out.append(
                item_to_dict(row, user=user, request_ref=request_ref, can_edit_structure=can_edit_structure, children=kids)
            )
        return out

    return walk(None)


def _ensure_assignee(db: Session, assignee_id: uuid.UUID) -> User:
    user = db.get(User, assignee_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Сотрудник не найден")
    return user


def list_checklist(db: Session, user: dict[str, Any], req: Request) -> dict[str, Any]:
    require_request_access(db, user, req)
    can_edit = _can_edit_structure(user, req)
    if not _is_other_type(db, req):
        return _empty_list_payload(can_edit=can_edit)
    rows = db.scalars(
        select(RequestTreeChecklistItem)
        .where(RequestTreeChecklistItem.request_id == req.id)
        .options(
            joinedload(RequestTreeChecklistItem.assignee),
            joinedload(RequestTreeChecklistItem.created_by),
            joinedload(RequestTreeChecklistItem.completed_by),
            selectinload(RequestTreeChecklistItem.comments).joinedload(RequestTreeChecklistComment.author),
            selectinload(RequestTreeChecklistItem.attachments).joinedload(RequestTreeChecklistAttachment.uploaded_by),
        )
    ).all()
    tree = _build_tree(list(rows), user=user, request_ref=req.number, can_edit_structure=can_edit)
    total = len(rows)
    done = sum(1 for r in rows if r.is_done)
    return {
        "items": tree,
        "total": total,
        "done": done,
        "progress_percent": int(round(100 * done / total)) if total else 0,
        "can_edit_structure": can_edit,
        "can_toggle": False,
        "can_comment": True,
    }


def create_item(
    db: Session,
    user: dict[str, Any],
    req: Request,
    *,
    title: str,
    description: str = "",
    parent_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    if not _can_edit_structure(user, req):
        raise HTTPException(status_code=403, detail="Нет доступа к чек-листу")
    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Укажите название пункта")
    if parent_id:
        parent = _load_item(db, req.id, parent_id)
        if parent.request_id != req.id:
            raise HTTPException(status_code=400, detail="Родительский пункт из другой заявки")
    assignee = None
    if assignee_id:
        assignee = _ensure_assignee(db, assignee_id)
    siblings_q = select(RequestTreeChecklistItem).where(RequestTreeChecklistItem.request_id == req.id)
    if parent_id:
        siblings_q = siblings_q.where(RequestTreeChecklistItem.parent_id == parent_id)
    else:
        siblings_q = siblings_q.where(RequestTreeChecklistItem.parent_id.is_(None))
    siblings = db.scalars(siblings_q).all()
    sort_order = max((s.sort_order for s in siblings), default=-1) + 1
    item = RequestTreeChecklistItem(
        request_id=req.id,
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
            ntype="request.checklist_assigned",
            title=f"Чек-лист · {req.number}",
            body=f"Вам назначили пункт: {item.title}",
            entity_type="request",
            entity_id=req.number,
        )
    db.commit()
    loaded = _load_item(db, req.id, item.id)
    return item_to_dict(loaded, user=user, request_ref=req.number, can_edit_structure=True, children=[])


def update_item(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    require_request_access(db, user, req)
    if not _is_other_type(db, req):
        raise HTTPException(status_code=400, detail="Древовидный чек-лист доступен только для заявок типа «Другое»")
    item = _load_item(db, req.id, item_id)
    can_edit = _can_edit_structure(user, req)

    if "is_done" in payload and payload.get("is_done") is not None:
        want = bool(payload["is_done"])
        if want != bool(item.is_done):
            if not _can_toggle_item(user, item):
                if not item.assignee_id:
                    raise HTTPException(
                        status_code=403,
                        detail="Сначала назначьте исполнителя — отметить выполненным может только он",
                    )
                raise HTTPException(
                    status_code=403,
                    detail="Отметить выполненным может только назначенный исполнитель пункта",
                )
            item.is_done = want
            if want:
                item.completed_at = _now()
                item.completed_by_id = uuid.UUID(user["id"])
            else:
                item.completed_at = None
                item.completed_by_id = None

    structure_keys = {"title", "description", "assignee_id", "parent_id", "sort_order"}
    if any(k in payload for k in structure_keys):
        if not can_edit:
            raise HTTPException(status_code=403, detail="Нет прав редактировать пункты чек-листа")
        if "title" in payload and payload["title"] is not None:
            title = str(payload["title"]).strip()
            if not title:
                raise HTTPException(status_code=400, detail="Название не может быть пустым")
            item.title = title[:512]
        if "description" in payload and payload["description"] is not None:
            item.description = str(payload["description"]).strip()[:20_000]
        if "sort_order" in payload and payload["sort_order"] is not None:
            item.sort_order = int(payload["sort_order"])
        if "assignee_id" in payload:
            raw = payload.get("assignee_id")
            if raw:
                assignee = _ensure_assignee(db, uuid.UUID(str(raw)))
                prev = item.assignee_id
                item.assignee_id = assignee.id
                if prev != assignee.id and str(assignee.id) != str(user.get("id")):
                    notify(
                        db,
                        user_id=assignee.id,
                        ntype="request.checklist_assigned",
                        title=f"Чек-лист · {req.number}",
                        body=f"Вам назначили пункт: {item.title}",
                        entity_type="request",
                        entity_id=req.number,
                    )
            else:
                item.assignee_id = None
        if "parent_id" in payload:
            raw_parent = payload.get("parent_id")
            if raw_parent:
                new_parent_id = uuid.UUID(str(raw_parent))
                if new_parent_id == item.id:
                    raise HTTPException(status_code=400, detail="Нельзя сделать пункт родителем самому себе")
                parent = _load_item(db, req.id, new_parent_id)
                cursor = parent
                guard = 0
                while cursor.parent_id and guard < 100:
                    if cursor.parent_id == item.id:
                        raise HTTPException(status_code=400, detail="Нельзя создать цикл в дереве")
                    cursor = db.get(RequestTreeChecklistItem, cursor.parent_id)
                    if not cursor:
                        break
                    guard += 1
                item.parent_id = new_parent_id
            else:
                item.parent_id = None

    item.updated_at = _now()
    db.commit()
    data = list_checklist(db, user, req)

    def find(nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
        for n in nodes:
            if n["id"] == str(item_id):
                return n
            found = find(n.get("children") or [])
            if found:
                return found
        return None

    return find(data["items"]) or item_to_dict(
        _load_item(db, req.id, item_id),
        user=user,
        request_ref=req.number,
        can_edit_structure=can_edit,
        children=[],
    )


def delete_item(db: Session, user: dict[str, Any], req: Request, item_id: uuid.UUID) -> dict[str, Any]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    if not _can_edit_structure(user, req):
        raise HTTPException(status_code=403, detail="Удалять пункты может инициатор, исполнитель или руководство")
    item = _load_item(db, req.id, item_id)
    for att in list(item.attachments or []):
        remove_file(ROOT_DIR / att.path)
    db.delete(item)
    db.commit()
    return {"ok": True}


def add_comment(
    db: Session, user: dict[str, Any], req: Request, item_id: uuid.UUID, body: str
) -> dict[str, Any]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    item = _load_item(db, req.id, item_id)
    text = (body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Напишите комментарий")
    row = RequestTreeChecklistComment(
        item_id=item.id,
        author_id=uuid.UUID(user["id"]),
        body=text[:5000],
    )
    db.add(row)
    db.flush()
    targets = {item.created_by_id, item.assignee_id}
    targets.discard(None)
    targets.discard(uuid.UUID(user["id"]))
    for uid in targets:
        notify(
            db,
            user_id=uid,
            ntype="request.checklist_comment",
            title=f"Чек-лист · {req.number}",
            body=f"{item.title}: {text[:200]}",
            entity_type="request",
            entity_id=req.number,
        )
    db.commit()
    item = _load_item(db, req.id, item_id)
    return _comment_dict(next(c for c in item.comments if c.id == row.id))


def upload_attachments(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    files: list[UploadFile],
) -> list[dict[str, Any]]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    item = _load_item(db, req.id, item_id)
    if not files:
        raise HTTPException(status_code=400, detail="Файлы не переданы")
    if len(files) > CHECKLIST_ATTACHMENT_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Не больше {CHECKLIST_ATTACHMENT_MAX_FILES} файлов за раз")
    dest = CHECKLIST_ATTACHMENT_DIR / str(req.id) / str(item.id)
    created: list[RequestTreeChecklistAttachment] = []
    for file in files:
        path, original_name, _mime, size = save_validated_upload(
            file, dest, max_bytes=CHECKLIST_ATTACHMENT_MAX_BYTES
        )
        if path.suffix.lower() not in CHECKLIST_ATTACHMENT_SUFFIXES:
            remove_file(path)
            raise HTTPException(status_code=415, detail=f"Тип файла не поддерживается: {path.suffix}")
        rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
        att = RequestTreeChecklistAttachment(
            item_id=item.id,
            uploaded_by_id=uuid.UUID(user["id"]),
            path=rel,
            name=original_name[:512],
            size=int(size or 0),
        )
        db.add(att)
        created.append(att)
    db.commit()
    item = _load_item(db, req.id, item_id)
    ids = {a.id for a in created}
    return [_attachment_dict(a, req.number, item_id) for a in item.attachments if a.id in ids]


def get_attachment(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> tuple[Path, str]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    _load_item(db, req.id, item_id)
    att = db.get(RequestTreeChecklistAttachment, attachment_id)
    if not att or att.item_id != item_id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / att.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл отсутствует на диске")
    return path, att.name


def delete_attachment(
    db: Session,
    user: dict[str, Any],
    req: Request,
    item_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> dict[str, Any]:
    require_request_access(db, user, req)
    _ensure_other_type(db, req)
    item = _load_item(db, req.id, item_id)
    att = db.get(RequestTreeChecklistAttachment, attachment_id)
    if not att or att.item_id != item.id:
        raise HTTPException(status_code=404, detail="Файл не найден")
    uid = uuid.UUID(user["id"])
    if att.uploaded_by_id != uid and not _can_edit_structure(user, req):
        raise HTTPException(status_code=403, detail="Можно удалить только свой файл")
    remove_file(ROOT_DIR / att.path)
    db.delete(att)
    db.commit()
    return {"ok": True}
