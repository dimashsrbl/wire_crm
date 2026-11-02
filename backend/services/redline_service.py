"""Red Line: технолог создаёт → ведущий конструктор → конфигуратор принимает."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import RedLineApproval, RedLineRequest, User
from backend.services import dwg_service as dwg_svc
from backend.services import ncr_service as ncr_svc
from backend.services.entity_history_service import list_form_revisions, log_form_revision
from backend.services.notification_service import notify
from backend.upload_security import remove_file, save_validated_upload
from backend.user_names import user_name_fields

RL_DIR = ROOT_DIR / "data" / "redline"
RL_MAX_BYTES = 40 * 1024 * 1024
PDF_SUFFIXES = {".pdf"}

STATUS_LABELS = {
    "draft": "Черновик",
    "await_lead": "У ведущего конструктора",
    "await_configurator": "У конфигуратора",
    "closed": "Принято",
}

ROLE_LABELS = {
    "lead": "Ведущий конструктор",
    "configurator": "Конфигуратор",
}

STATUS_DECIDE_ROLE = {
    "await_lead": "lead",
    "await_configurator": "configurator",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any, max_len: int | None = None) -> str:
    s = str(value or "").strip()
    if max_len is not None:
        s = s[:max_len]
    return s


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "short_name": names["short_name"],
        "first_name": names["first_name"],
        "last_name": names["last_name"],
        "job_title": user.job_title or "",
    }


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def _ensure_redline_title(title: str) -> str:
    """Наименование чертежа + redline в конце (если ещё нет)."""
    t = _clean(title, 500)
    if not t:
        return t
    if re.search(r"\bred[\s_-]?line\b", t, flags=re.I):
        return t[:512]
    return f"{t} redline"[:512]


def can_create_redline(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return ncr_svc.is_tech_user_id(db, uuid.UUID(user["id"]))


def can_access_redline(_db: Session, user: dict[str, Any]) -> bool:
    """Смотреть могут все авторизованные."""
    return bool(user.get("id"))


def _load(db: Session, redline_id: uuid.UUID) -> RedLineRequest:
    row = db.scalars(
        select(RedLineRequest)
        .where(RedLineRequest.id == redline_id)
        .options(
            joinedload(RedLineRequest.creator),
            joinedload(RedLineRequest.lead),
            joinedload(RedLineRequest.configurator),
            selectinload(RedLineRequest.approvals).joinedload(RedLineApproval.user),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Red Line не найден")
    return row


def _can_view(_db: Session, user: dict[str, Any], _row: RedLineRequest) -> bool:
    return bool(user.get("id"))


def _can_edit_fields(db: Session, user: dict[str, Any], row: RedLineRequest) -> bool:
    uid = uuid.UUID(user["id"])
    if user.get("role") in {"admin", "management"}:
        return row.status == "draft"
    return row.status == "draft" and row.creator_id == uid


def _is_acting_lead(db: Session, uid: uuid.UUID) -> bool:
    try:
        return dwg_svc._resolve_lead(db).id == uid
    except HTTPException:
        return False


def _can_decide(db: Session, user: dict[str, Any], row: RedLineRequest) -> bool:
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        return False
    uid = uuid.UUID(user["id"])
    if user.get("role") in {"admin", "management"}:
        return True
    pending = next((a for a in row.approvals if a.role == role and a.status == "pending"), None)
    if pending and pending.user_id == uid:
        return True
    if role == "lead" and (row.lead_id == uid or _is_acting_lead(db, uid)):
        return True
    if role == "configurator" and dwg_svc.is_configurator_user_id(db, uid):
        return True
    return False


def _next_number(db: Session) -> str:
    year = datetime.now().year
    prefix = f"RL-{year}-"
    rows = db.scalars(select(RedLineRequest.number).where(RedLineRequest.number.like(f"{prefix}%"))).all()
    max_n = 0
    for num in rows:
        m = re.search(rf"^{re.escape(prefix)}(\d+)$", num or "", flags=re.I)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"{prefix}{max_n + 1:04d}"


def _rl_dict(db: Session, user: dict[str, Any], row: RedLineRequest) -> dict[str, Any]:
    uid = uuid.UUID(user["id"])
    can_edit = _can_edit_fields(db, user, row)
    can_submit = row.status == "draft" and (
        user.get("role") in {"admin", "management"} or row.creator_id == uid
    )
    return {
        "id": str(row.id),
        "number": row.number,
        "title": row.title or "",
        "part_number": row.part_number or "",
        "drawing_type": row.drawing_type or "",
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "creator": _user_brief(row.creator),
        "lead": _user_brief(row.lead),
        "configurator": _user_brief(row.configurator),
        "initiator_short_name": row.initiator_short_name or "",
        "creator_comment": row.creator_comment or "",
        "lead_comment": row.lead_comment or "",
        "revision_comment": row.revision_comment or "",
        "has_pdf": bool(row.pdf_path),
        "pdf_name": row.pdf_name or "",
        "pdf_url": f"/api/redline/{row.id}/pdf" if row.pdf_path else None,
        "submitted_at": _fmt_dt(row.submitted_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "approvals": [
            {
                "id": str(a.id),
                "role": a.role,
                "role_label": ROLE_LABELS.get(a.role, a.role),
                "user": _user_brief(a.user),
                "status": a.status,
                "comment": a.comment or "",
                "decided_at": _fmt_dt(a.decided_at),
            }
            for a in sorted(
                row.approvals,
                key=lambda x: list(ROLE_LABELS).index(x.role) if x.role in ROLE_LABELS else 99,
            )
        ],
        "revisions": list_form_revisions(
            db,
            "redline",
            row.id,
            role_labels=ROLE_LABELS,
            hide_comments={a.comment for a in row.approvals if a.status == "revision" and a.comment},
        ),
        "can_edit": can_edit,
        "can_submit": can_submit and bool(row.pdf_path),
        "can_upload_pdf": can_edit,
        "can_decide": _can_decide(db, user, row),
        "can_decide_role": STATUS_DECIDE_ROLE.get(row.status),
        "can_delete": user.get("role") == "admin" and row.status == "draft",
    }


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    lead = None
    configurator = None
    try:
        lead = _user_brief(dwg_svc._resolve_lead(db))
    except HTTPException:
        pass
    try:
        configurator = _user_brief(dwg_svc._resolve_configurator(db))
    except HTTPException:
        pass
    return {
        "can_access_nav": can_access_redline(db, user),
        "can_create": can_create_redline(db, user),
        "status_labels": STATUS_LABELS,
        "role_labels": ROLE_LABELS,
        "lead": lead,
        "configurator": configurator,
    }


def list_redlines(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_redline(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа")
    rows = db.scalars(
        select(RedLineRequest)
        .options(
            joinedload(RedLineRequest.creator),
            joinedload(RedLineRequest.lead),
            joinedload(RedLineRequest.configurator),
            selectinload(RedLineRequest.approvals).joinedload(RedLineApproval.user),
        )
        .order_by(RedLineRequest.updated_at.desc())
    ).unique().all()
    return [_rl_dict(db, user, row) for row in rows]


def _inbox_pending(db: Session, user: dict[str, Any], row: RedLineRequest) -> tuple[bool, str | None]:
    uid = uuid.UUID(user["id"])
    if row.status == "draft" and row.creator_id == uid:
        return True, "Черновик / доработка"
    role = STATUS_DECIDE_ROLE.get(row.status)
    if not role:
        return False, None
    pending = next((a for a in row.approvals if a.role == role and a.status == "pending"), None)
    if pending and pending.user_id == uid:
        return True, ROLE_LABELS.get(role, role)
    if role == "lead" and (row.lead_id == uid or _is_acting_lead(db, uid)):
        return True, ROLE_LABELS.get(role, role)
    if role == "configurator" and dwg_svc.is_configurator_user_id(db, uid):
        return True, ROLE_LABELS.get(role, role)
    return False, None


def list_redlines_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(RedLineRequest)
        .options(
            joinedload(RedLineRequest.creator),
            joinedload(RedLineRequest.lead),
            joinedload(RedLineRequest.configurator),
            selectinload(RedLineRequest.approvals).joinedload(RedLineApproval.user),
        )
        .order_by(RedLineRequest.updated_at.desc())
        .limit(400)
    ).unique().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        pending, step = _inbox_pending(db, user, row)
        items.append(
            {
                "kind": "redline",
                "id": str(row.id),
                "number": row.number,
                "title": row.title or f"Red Line {row.number}",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "Red Line",
                "phase": row.status,
                "phase_label": STATUS_LABELS.get(row.status, row.status),
                "current_stage": STATUS_LABELS.get(row.status, row.status),
                "my_pending": pending,
                "my_pending_step": step,
                "initiator_name": row.initiator_short_name or _short(row.creator),
                "part_number": row.part_number or "",
                "drawing_type": row.drawing_type or "",
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def get_redline(db: Session, user: dict[str, Any], redline_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, redline_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _rl_dict(db, user, row)


def create_redline(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create_redline(db, user):
        raise HTTPException(status_code=403, detail="Red Line создают технологи")
    uid = uuid.UUID(user["id"])
    creator = db.get(User, uid)
    if not creator:
        raise HTTPException(status_code=400, detail="Пользователь не найден")
    title = _ensure_redline_title(_clean(body.get("title"), 512))
    part_number = _clean(body.get("part_number"), 256)
    drawing_type = _clean(body.get("drawing_type"), 256)
    if not title:
        raise HTTPException(status_code=400, detail="Укажите наименование")
    if not part_number:
        raise HTTPException(status_code=400, detail="Укажите парт-номер")
    if not drawing_type:
        raise HTTPException(status_code=400, detail="Укажите тип")
    row = RedLineRequest(
        id=uuid.uuid4(),
        number=_next_number(db),
        title=title,
        part_number=part_number,
        drawing_type=drawing_type,
        status="draft",
        creator_id=uid,
        initiator_short_name=_short(creator),
        creator_comment=_clean(body.get("creator_comment"), 5000) or None,
    )
    db.add(row)
    db.commit()
    return get_redline(db, user, row.id)


def update_redline(db: Session, user: dict[str, Any], redline_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load(db, redline_id)
    if not _can_edit_fields(db, user, row):
        raise HTTPException(status_code=403, detail="Редактирование недоступно на этом этапе")
    if "title" in body:
        title = _ensure_redline_title(_clean(body.get("title"), 512))
        if not title:
            raise HTTPException(status_code=400, detail="Наименование не может быть пустым")
        row.title = title
    if "part_number" in body:
        part_number = _clean(body.get("part_number"), 256)
        if not part_number:
            raise HTTPException(status_code=400, detail="Парт-номер не может быть пустым")
        row.part_number = part_number
    if "drawing_type" in body:
        drawing_type = _clean(body.get("drawing_type"), 256)
        if not drawing_type:
            raise HTTPException(status_code=400, detail="Тип не может быть пустым")
        row.drawing_type = drawing_type
    if "creator_comment" in body and row.status == "draft":
        row.creator_comment = _clean(body.get("creator_comment"), 5000) or None
    row.updated_at = _now()
    db.commit()
    return get_redline(db, user, redline_id)


def upload_pdf(db: Session, user: dict[str, Any], redline_id: uuid.UUID, file: UploadFile) -> dict[str, Any]:
    row = _load(db, redline_id)
    if not _can_edit_fields(db, user, row):
        raise HTTPException(status_code=403, detail="Загрузка PDF недоступна на этом этапе")
    dest = RL_DIR / str(row.id)
    dest.mkdir(parents=True, exist_ok=True)
    path, original_name, _mime, _size = save_validated_upload(file, dest, max_bytes=RL_MAX_BYTES)
    if path.suffix.lower() not in PDF_SUFFIXES:
        remove_file(path)
        raise HTTPException(status_code=415, detail="Нужен PDF-файл")
    if row.pdf_path:
        remove_file(ROOT_DIR / row.pdf_path)
    row.pdf_path = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
    row.pdf_name = (original_name or path.name)[:256]
    row.updated_at = _now()
    db.commit()
    from backend.integration.document_ingest import schedule_ingest

    schedule_ingest(row.id, path, row.pdf_name or path.name, row.number)
    return get_redline(db, user, redline_id)


def get_pdf_path(db: Session, user: dict[str, Any], redline_id: uuid.UUID) -> tuple[Path, str]:
    row = _load(db, redline_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not row.pdf_path:
        raise HTTPException(status_code=404, detail="PDF ещё не загружен")
    path = ROOT_DIR / row.pdf_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден на диске")
    return path, row.pdf_name or path.name


def submit_redline(db: Session, user: dict[str, Any], redline_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    row = _load(db, redline_id)
    uid = uuid.UUID(user["id"])
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Отправить можно только черновик")
    if not (user.get("role") in {"admin", "management"} or row.creator_id == uid):
        raise HTTPException(status_code=403, detail="Отправляет автор")
    if not row.pdf_path:
        raise HTTPException(status_code=400, detail="Сначала загрузите PDF")
    if not row.title or not row.part_number or not row.drawing_type:
        raise HTTPException(status_code=400, detail="Заполните наименование, парт-номер и тип")

    row.title = _ensure_redline_title(row.title)
    comment = _clean(body.get("comment") or body.get("creator_comment") or row.creator_comment, 5000)
    row.creator_comment = comment or None
    row.revision_comment = None
    row.submitted_at = _now()
    row.updated_at = _now()

    for a in list(row.approvals):
        db.delete(a)
    db.flush()

    lead = dwg_svc._resolve_lead(db)
    row.lead_id = lead.id
    row.status = "await_lead"
    db.add(
        RedLineApproval(
            id=uuid.uuid4(),
            redline_id=row.id,
            role="lead",
            user_id=lead.id,
            status="pending",
        )
    )
    notify(
        db,
        user_id=lead.id,
        ntype="redline",
        title=f"{row.number}: Red Line на согласование",
        body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
        entity_type="redline",
        entity_id=str(row.id),
    )
    db.commit()
    return get_redline(db, user, redline_id)


def decide_redline(
    db: Session,
    user: dict[str, Any],
    redline_id: uuid.UUID,
    *,
    decision: str,
    comment: str = "",
) -> dict[str, Any]:
    row = _load(db, redline_id)
    if not _can_decide(db, user, row):
        raise HTTPException(status_code=403, detail="Нет прав на решение по этому этапу")
    decision = _clean(decision).lower()
    if decision not in {"approved", "revision"}:
        raise HTTPException(status_code=400, detail="decision: approved или revision")
    comment = _clean(comment, 5000)
    role = STATUS_DECIDE_ROLE[row.status]
    uid = uuid.UUID(user["id"])

    approval = next((a for a in row.approvals if a.role == role), None)
    if not approval:
        approval = RedLineApproval(
            id=uuid.uuid4(),
            redline_id=row.id,
            role=role,
            user_id=uid,
            status="pending",
        )
        db.add(approval)
        db.flush()
    elif approval.user_id != uid and user.get("role") not in {"admin", "management"}:
        if not (
            (role == "configurator" and dwg_svc.is_configurator_user_id(db, uid))
            or (role == "lead" and _is_acting_lead(db, uid))
        ):
            raise HTTPException(status_code=403, detail="Этот этап назначен другому сотруднику")
        approval.user_id = uid

    if decision == "revision":
        if not comment:
            raise HTTPException(status_code=400, detail="Укажите комментарий для доработки")
        approval.status = "revision"
        approval.comment = comment
        approval.decided_at = _now()
        row.status = "draft"
        row.revision_comment = comment
        row.updated_at = _now()
        log_form_revision(
            db,
            actor=user,
            entity_type="redline",
            entity_id=str(row.id),
            role=role,
            role_label=ROLE_LABELS.get(role, role),
            comment=comment,
        )
        notify(
            db,
            user_id=row.creator_id,
            ntype="redline",
            title=f"{row.number}: возврат на доработку",
            body=comment,
            entity_type="redline",
            entity_id=str(row.id),
        )
        db.commit()
        return get_redline(db, user, redline_id)

    approval.status = "approved"
    approval.comment = comment or None
    approval.decided_at = _now()
    row.updated_at = _now()

    if role == "lead":
        cfg = dwg_svc._resolve_configurator(db)
        row.lead_comment = comment or None
        row.lead_id = uid
        row.configurator_id = cfg.id
        row.status = "await_configurator"
        db.add(
            RedLineApproval(
                id=uuid.uuid4(),
                redline_id=row.id,
                role="configurator",
                user_id=cfg.id,
                status="pending",
            )
        )
        notify(
            db,
            user_id=cfg.id,
            ntype="redline",
            title=f"{row.number}: Red Line для конфигуратора",
            body=f"{row.title} · {row.part_number}" + (f"\n{comment}" if comment else ""),
            entity_type="redline",
            entity_id=str(row.id),
        )
        notify(
            db,
            user_id=row.creator_id,
            ntype="redline",
            title=f"{row.number}: согласовано ведущим",
            body="Передано конфигуратору.",
            entity_type="redline",
            entity_id=str(row.id),
        )
    else:
        row.status = "closed"
        row.closed_at = _now()
        row.configurator_id = uid
        notify(
            db,
            user_id=row.creator_id,
            ntype="redline",
            title=f"{row.number}: Red Line принят",
            body="Конфигуратор принял документ." + (f"\n{comment}" if comment else ""),
            entity_type="redline",
            entity_id=str(row.id),
        )
        if row.lead_id:
            notify(
                db,
                user_id=row.lead_id,
                ntype="redline",
                title=f"{row.number}: принят конфигуратором",
                body=row.title or "",
                entity_type="redline",
                entity_id=str(row.id),
            )

    db.commit()
    return get_redline(db, user, redline_id)


def delete_redline(db: Session, user: dict[str, Any], redline_id: uuid.UUID) -> None:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Удаляет только администратор")
    row = _load(db, redline_id)
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Удалить можно только черновик")
    if row.pdf_path:
        remove_file(ROOT_DIR / row.pdf_path)
    db.delete(row)
    db.commit()
