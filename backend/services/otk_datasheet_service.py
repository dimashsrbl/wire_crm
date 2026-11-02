"""Библиотека даташитов ОТК: проекты и файлы (из ознакомления или вручную)."""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import is_head_of_department
from backend.config import ROOT_DIR
from backend.models.orm import (
    AckFile,
    AckSheet,
    Department,
    OtkDatasheetFile,
    OtkDatasheetProject,
    User,
)
from backend.services import ncr_service as ncr_svc
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.users import user_name_fields

DS_DIR = ROOT_DIR / "data" / "otk_datasheets"
MAX_BYTES = 80 * 1024 * 1024


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    text = str(value or "").strip()
    if max_len is not None:
        return text[:max_len]
    return text


def _fmt_dt(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "login": user.login,
    }


def _otk_department(db: Session) -> Department | None:
    return db.scalar(select(Department).where(Department.code == "otk"))


def is_otk_head_user_id(db: Session, user_id: uuid.UUID) -> bool:
    """Начальник отдела ОТК (department_heads + сотрудник ОТК)."""
    if not ncr_svc.is_otk_user_id(db, user_id):
        return False
    dept = _otk_department(db)
    if not dept:
        return False
    return is_head_of_department(db, user_id, dept.id)


def is_otk_head(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        return is_otk_head_user_id(db, uuid.UUID(user["id"]))
    except (TypeError, ValueError):
        return False


def can_view_datasheets(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        return ncr_svc.is_otk_user_id(db, uuid.UUID(user["id"]))
    except (TypeError, ValueError):
        return False


def can_manage_datasheets(db: Session, user: dict[str, Any]) -> bool:
    """Добавлять/удалять/переименовывать — глава ОТК (и admin)."""
    return is_otk_head(db, user)


def _require_view(db: Session, user: dict[str, Any]) -> None:
    if not can_view_datasheets(db, user):
        raise HTTPException(status_code=403, detail="Даташиты доступны сотрудникам ОТК")


def _require_manage(db: Session, user: dict[str, Any]) -> None:
    if not can_manage_datasheets(db, user):
        raise HTTPException(status_code=403, detail="Править даташиты может только глава ОТК")


def signer_is_otk_head_on_sheet(db: Session, row: AckSheet, user_id: uuid.UUID) -> bool:
    """Глава ОТК есть в листе ознакомления."""
    if not is_otk_head_user_id(db, user_id):
        return False
    return any(s.user_id == user_id for s in (row.signers or []))


def can_send_from_ack(db: Session, user: dict[str, Any], row: AckSheet) -> bool:
    if row.status != "closed":
        return False
    if not _sheet_has_files(row):
        return False
    try:
        uid = uuid.UUID(user["id"])
    except (TypeError, ValueError):
        return False
    if user.get("role") in {"admin", "management"}:
        # admin может помочь, но только если глава ОТК реально в листе — иначе любой admin
        return True
    return signer_is_otk_head_on_sheet(db, row, uid)


def _sheet_has_files(row: AckSheet) -> bool:
    if row.files:
        return True
    return bool(row.order_file_path)


def ack_datasheet_flags(db: Session, user: dict[str, Any], row: AckSheet) -> dict[str, Any]:
    sent_ids = {
        str(f.source_ack_file_id)
        for f in db.scalars(
            select(OtkDatasheetFile).where(
                OtkDatasheetFile.source_ack_id == row.id,
                OtkDatasheetFile.source_ack_file_id.is_not(None),
            )
        ).all()
        if f.source_ack_file_id
    }
    return {
        "can_send_to_datasheets": can_send_from_ack(db, user, row),
        "datasheet_sent_file_ids": sorted(sent_ids),
    }


def notify_otk_head_after_ack_closed(db: Session, row: AckSheet) -> None:
    """После закрытия ознакомления — главе ОТК из листа, если есть файлы."""
    if not _sheet_has_files(row):
        return
    heading = (row.order_number or row.number or "").strip()
    for signer in row.signers or []:
        if not is_otk_head_user_id(db, signer.user_id):
            continue
        notify(
            db,
            user_id=signer.user_id,
            ntype="ack",
            title=f"{row.number}: даташиты в папку ОТК?",
            body=(
                f"Ознакомление «{heading}» закрыто. "
                "При необходимости отметьте PDF/файлы и отправьте в библиотеку «Даташиты»."
            ),
            entity_type="ack",
            entity_id=str(row.id),
        )


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    _require_view(db, user)
    return {
        "can_view": True,
        "can_manage": can_manage_datasheets(db, user),
    }


def _project_dict(project: OtkDatasheetProject, *, can_manage: bool) -> dict[str, Any]:
    files = sorted(project.files or [], key=lambda f: f.sort_order)
    return {
        "id": str(project.id),
        "name": project.name,
        "files_count": len(files),
        "file_names": [f.original_name or Path(f.path).name for f in files],
        "created_by": _user_brief(project.created_by),
        "created_at": _fmt_dt(project.created_at),
        "updated_at": _fmt_dt(project.updated_at),
        "can_manage": can_manage,
    }


def _file_dict(row: OtkDatasheetFile) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "original_name": row.original_name or Path(row.path).name,
        "url": f"/api/otk-datasheets/files/{row.id}",
        "uploaded_by": _user_brief(row.uploaded_by),
        "source_ack_id": str(row.source_ack_id) if row.source_ack_id else None,
        "source_ack_file_id": str(row.source_ack_file_id) if row.source_ack_file_id else None,
        "created_at": _fmt_dt(row.created_at),
        "sort_order": row.sort_order,
    }


def list_projects(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    _require_view(db, user)
    can_manage = can_manage_datasheets(db, user)
    rows = db.scalars(
        select(OtkDatasheetProject)
        .options(selectinload(OtkDatasheetProject.files), joinedload(OtkDatasheetProject.created_by))
        .order_by(OtkDatasheetProject.name.asc())
    ).unique().all()
    return {
        "can_manage": can_manage,
        "items": [_project_dict(p, can_manage=can_manage) for p in rows],
    }


def create_project(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_manage(db, user)
    name = _clean(body.get("name"), 256)
    if not name:
        raise HTTPException(status_code=400, detail="Укажите название проекта")
    exists = db.scalar(
        select(OtkDatasheetProject.id).where(OtkDatasheetProject.name.ilike(name))
    )
    if exists:
        raise HTTPException(status_code=409, detail="Проект с таким названием уже есть")
    row = OtkDatasheetProject(name=name, created_by_id=uuid.UUID(user["id"]))
    db.add(row)
    db.commit()
    loaded = db.scalar(
        select(OtkDatasheetProject)
        .where(OtkDatasheetProject.id == row.id)
        .options(selectinload(OtkDatasheetProject.files), joinedload(OtkDatasheetProject.created_by))
    )
    return _project_dict(loaded or row, can_manage=True)


def rename_project(
    db: Session, user: dict[str, Any], project_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    _require_manage(db, user)
    row = _get_project(db, project_id)
    name = _clean(body.get("name"), 256)
    if not name:
        raise HTTPException(status_code=400, detail="Укажите название проекта")
    clash = db.scalar(
        select(OtkDatasheetProject.id).where(
            OtkDatasheetProject.name.ilike(name),
            OtkDatasheetProject.id != project_id,
        )
    )
    if clash:
        raise HTTPException(status_code=409, detail="Проект с таким названием уже есть")
    row.name = name
    row.updated_at = _now()
    db.commit()
    return get_project(db, user, project_id)


def delete_project(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    _require_manage(db, user)
    row = _get_project(db, project_id)
    folder = DS_DIR / str(row.id)
    for f in list(row.files or []):
        remove_file(ROOT_DIR / f.path)
    db.delete(row)
    db.commit()
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True}


def _get_project(db: Session, project_id: uuid.UUID) -> OtkDatasheetProject:
    row = db.scalar(
        select(OtkDatasheetProject)
        .where(OtkDatasheetProject.id == project_id)
        .options(
            selectinload(OtkDatasheetProject.files).joinedload(OtkDatasheetFile.uploaded_by),
            joinedload(OtkDatasheetProject.created_by),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Проект не найден")
    return row


def get_project(db: Session, user: dict[str, Any], project_id: uuid.UUID) -> dict[str, Any]:
    _require_view(db, user)
    row = _get_project(db, project_id)
    can_manage = can_manage_datasheets(db, user)
    data = _project_dict(row, can_manage=can_manage)
    data["files"] = [_file_dict(f) for f in sorted(row.files or [], key=lambda x: x.sort_order)]
    return data


def upload_file(
    db: Session,
    user: dict[str, Any],
    project_id: uuid.UUID,
    file: UploadFile,
) -> dict[str, Any]:
    _require_manage(db, user)
    project = _get_project(db, project_id)
    dest = DS_DIR / str(project.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=MAX_BYTES)
    max_sort = max((f.sort_order for f in (project.files or [])), default=0)
    row = OtkDatasheetFile(
        project_id=project.id,
        sort_order=max_sort + 1,
        path=str(path.relative_to(ROOT_DIR)).replace("\\", "/"),
        original_name=(original_name or path.name)[:256],
        uploaded_by_id=uuid.UUID(user["id"]),
    )
    db.add(row)
    project.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(row.id, path, row.original_name, project.name)
    loaded = db.scalar(
        select(OtkDatasheetFile)
        .where(OtkDatasheetFile.id == row.id)
        .options(joinedload(OtkDatasheetFile.uploaded_by))
    )
    return _file_dict(loaded or row)


def delete_file(db: Session, user: dict[str, Any], file_id: uuid.UUID) -> dict[str, Any]:
    _require_manage(db, user)
    row = db.scalar(
        select(OtkDatasheetFile)
        .where(OtkDatasheetFile.id == file_id)
        .options(joinedload(OtkDatasheetFile.project))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Файл не найден")
    project = row.project
    removed_id = row.id
    remove_file(ROOT_DIR / row.path)
    db.delete(row)
    if project:
        project.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_delete

    schedule_delete(removed_id)
    return {"ok": True}


def file_path(db: Session, user: dict[str, Any], file_id: uuid.UUID) -> tuple[Path, str]:
    _require_view(db, user)
    row = db.get(OtkDatasheetFile, file_id)
    if not row:
        raise HTTPException(status_code=404, detail="Файл не найден")
    path = ROOT_DIR / row.path
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл на диске не найден")
    return path, row.original_name or path.name


def _resolve_or_create_project(
    db: Session, user: dict[str, Any], body: dict[str, Any]
) -> OtkDatasheetProject:
    project_id_raw = body.get("project_id")
    if project_id_raw:
        try:
            pid = uuid.UUID(str(project_id_raw))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный проект") from exc
        return _get_project(db, pid)
    name = _clean(body.get("project_name") or body.get("name"), 256)
    if not name:
        raise HTTPException(status_code=400, detail="Выберите проект или укажите название нового")
    existing = db.scalar(
        select(OtkDatasheetProject)
        .where(OtkDatasheetProject.name.ilike(name))
        .options(selectinload(OtkDatasheetProject.files), joinedload(OtkDatasheetProject.created_by))
    )
    if existing:
        return existing
    row = OtkDatasheetProject(name=name, created_by_id=uuid.UUID(user["id"]))
    db.add(row)
    db.flush()
    return row


def send_from_ack(
    db: Session, user: dict[str, Any], ack_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    """Глава ОТК копирует выбранные файлы закрытого ознакомления в проект даташитов."""
    row = db.scalar(
        select(AckSheet)
        .where(AckSheet.id == ack_id)
        .options(selectinload(AckSheet.files), selectinload(AckSheet.signers))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Лист ознакомления не найден")
    if not can_send_from_ack(db, user, row):
        raise HTTPException(
            status_code=403,
            detail="Отправить в Даташиты может глава ОТК после закрытия ознакомления",
        )
    raw_ids = body.get("file_ids") or body.get("files") or []
    if not isinstance(raw_ids, list) or not raw_ids:
        raise HTTPException(status_code=400, detail="Отметьте хотя бы один файл")
    wanted: set[uuid.UUID] = set()
    for raw in raw_ids:
        try:
            wanted.add(uuid.UUID(str(raw)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный id файла") from exc

    ack_files = [f for f in (row.files or []) if f.id in wanted]
    if len(ack_files) != len(wanted):
        # legacy single file without ack_files row — not selectable by uuid
        raise HTTPException(status_code=400, detail="Некоторые файлы не найдены в листе")

    project = _resolve_or_create_project(db, user, body)
    dest = DS_DIR / str(project.id)
    dest.mkdir(parents=True, exist_ok=True)
    max_sort = max((f.sort_order for f in (project.files or [])), default=0)
    created = 0
    skipped = 0
    for ack_file in sorted(ack_files, key=lambda f: f.sort_order):
        already = db.scalar(
            select(OtkDatasheetFile.id).where(
                OtkDatasheetFile.project_id == project.id,
                OtkDatasheetFile.source_ack_file_id == ack_file.id,
            )
        )
        if already:
            skipped += 1
            continue
        src = ROOT_DIR / ack_file.path
        if not src.exists():
            raise HTTPException(status_code=400, detail=f"Файл не найден на диске: {ack_file.original_name}")
        safe_name = (ack_file.original_name or src.name).replace("/", "_").replace("\\", "_")[:200]
        target = dest / f"{uuid.uuid4().hex[:10]}_{safe_name}"
        shutil.copy2(src, target)
        max_sort += 1
        db.add(
            OtkDatasheetFile(
                project_id=project.id,
                sort_order=max_sort,
                path=str(target.relative_to(ROOT_DIR)).replace("\\", "/"),
                original_name=(ack_file.original_name or safe_name)[:256],
                uploaded_by_id=uuid.UUID(user["id"]),
                source_ack_id=row.id,
                source_ack_file_id=ack_file.id,
            )
        )
        created += 1
    project.updated_at = _now()
    db.commit()
    return {
        "ok": True,
        "project_id": str(project.id),
        "project_name": project.name,
        "created": created,
        "skipped": skipped,
    }
