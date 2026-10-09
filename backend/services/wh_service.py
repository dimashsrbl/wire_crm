"""Запрос материалов со склада (из Rework / ПЗ → начальник склада)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_workshop_head, is_workshop_head_user_id
from backend.models.orm import Department, MrRequest, ReworkRequest, User, WhLine, WhRequest
from backend.services.notification_service import notify
from backend.user_names import user_name_fields

STATUS_LABELS = {
    "await_wh_head": "Ожидает склад",
    "issued": "Выдано",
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


def _dept_by_code(db: Session, code: str) -> Department | None:
    return db.scalar(select(Department).where(Department.code == code))


def _resolve_wh_head(db: Session) -> User:
    wh = _dept_by_code(db, "warehouse")
    if wh:
        head = get_head_for_department(db, wh.id)
        if head and head.is_active:
            return head
        users = db.scalars(
            select(User)
            .where(User.is_active.is_(True), User.department_id == wh.id)
            .order_by(User.display_name)
        ).all()
        for u in users:
            jt = (u.job_title or "").lower()
            if "начальн" in jt and "склад" in jt:
                return u
        if users:
            return users[0]
    for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all():
        blob = f"{u.display_name or ''} {u.job_title or ''}".lower()
        if "нуржан" in blob or ("начальн" in blob and "склад" in blob):
            return u
    raise HTTPException(status_code=400, detail="Не удалось определить начальника склада")


def _is_warehouse_user(db: Session, uid: uuid.UUID) -> bool:
    u = db.get(User, uid)
    if not u or not u.is_active:
        return False
    wh = _dept_by_code(db, "warehouse")
    if wh and u.department_id == wh.id:
        return True
    try:
        return _resolve_wh_head(db).id == uid
    except HTTPException:
        return False


def can_access_wh_nav(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_workshop_head(db, user):
        return True
    if _is_warehouse_user(db, uid):
        return True
    if db.scalar(select(WhRequest.id).where(WhRequest.creator_id == uid).limit(1)):
        return True
    return False


def can_access_wh(db: Session, user: dict[str, Any]) -> bool:
    return can_access_wh_nav(db, user)


def _wh_load_options():
    return (
        selectinload(WhRequest.lines),
        joinedload(WhRequest.creator),
        joinedload(WhRequest.wh_head),
        joinedload(WhRequest.issuer),
        joinedload(WhRequest.rework).selectinload(ReworkRequest.lines),
        joinedload(WhRequest.rework).joinedload(ReworkRequest.creator),
        joinedload(WhRequest.rework).joinedload(ReworkRequest.master),
        joinedload(WhRequest.mr).selectinload(MrRequest.lines),
        joinedload(WhRequest.mr).joinedload(MrRequest.creator),
        joinedload(WhRequest.mr).joinedload(MrRequest.assignee),
        joinedload(WhRequest.mr).selectinload(MrRequest.approvals),
    )


def _load(db: Session, wh_id: uuid.UUID) -> WhRequest:
    row = db.scalars(
        select(WhRequest).where(WhRequest.id == wh_id).options(*_wh_load_options())
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Запрос на склад не найден")
    return row


def _can_view(db: Session, user: dict[str, Any], row: WhRequest) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if is_workshop_head_user_id(db, uid):
        return True
    if row.creator_id == uid or row.wh_head_id == uid or row.issuer_id == uid:
        return True
    if _is_warehouse_user(db, uid):
        return True
    rw = row.rework
    if rw and (
        rw.creator_id == uid
        or rw.master_id == uid
        or rw.workshop_id == uid
        or rw.tech_dir_id == uid
        or rw.pm_id == uid
        or rw.otk_head_id == uid
        or rw.qc_engineer_id == uid
    ):
        return True
    mr = row.mr
    if mr:
        from backend.services import mr_service as mrs

        if mrs._can_view(db, user, mr):
            return True
    return False


def _can_issue(db: Session, user: dict[str, Any], row: WhRequest) -> bool:
    if row.status != "await_wh_head":
        return False
    if user.get("role") in {"admin", "management"}:
        return True
    uid = uuid.UUID(user["id"])
    if row.wh_head_id == uid:
        return True
    return _is_warehouse_user(db, uid)


def _next_number(db: Session) -> str:
    year = _now().year
    prefix = f"WH-{year}-"
    last = db.scalar(
        select(WhRequest.number)
        .where(WhRequest.number.like(f"{prefix}%"))
        .order_by(WhRequest.number.desc())
        .limit(1)
    )
    n = 1
    if last:
        try:
            n = int(last.rsplit("-", 1)[-1]) + 1
        except ValueError:
            n = 1
    return f"{prefix}{n:04d}"


def _rework_brief(rw: ReworkRequest | None) -> dict[str, Any] | None:
    if not rw:
        return None
    from backend.services.rw_service import STATUS_LABELS as RW_STATUS

    return {
        "id": str(rw.id),
        "number": rw.number,
        "product_number": rw.product_number or "",
        "reason": rw.reason or "",
        "what_to_change": rw.what_to_change or "",
        "reference_document": rw.reference_document or "",
        "status": rw.status,
        "status_label": RW_STATUS.get(rw.status, rw.status),
        "master": _user_brief(rw.master),
        "creator": _user_brief(rw.creator),
        "lines": [
            {
                "id": str(ln.id),
                "action": ln.action or "",
                "assembly_drawing": ln.assembly_drawing or "",
                "component_no": ln.component_no or "",
                "qty": ln.qty or "",
            }
            for ln in sorted(rw.lines or [], key=lambda x: x.sort_order)
        ],
    }


def _mr_brief(mr: MrRequest | None) -> dict[str, Any] | None:
    if not mr:
        return None
    from backend.services.mr_service import STATUS_LABELS as MR_STATUS

    return {
        "id": str(mr.id),
        "number": mr.number,
        "project_name": mr.project_name or "",
        "cost_code": mr.cost_code or "",
        "category": mr.category or "",
        "basis": mr.basis or "",
        "status": mr.status,
        "status_label": MR_STATUS.get(mr.status, mr.status),
        "creator": _user_brief(mr.creator),
        "assignee": _user_brief(mr.assignee),
        "lines": [
            {
                "id": str(ln.id),
                "name": ln.name or "",
                "drawing_no": ln.drawing_no or "",
                "edition": ln.edition or "",
                "qty": ln.qty or "",
            }
            for ln in sorted(mr.lines or [], key=lambda x: x.sort_order)
        ],
    }


def _wh_dict(db: Session, user: dict[str, Any], row: WhRequest) -> dict[str, Any]:
    src = "ПЗ" if row.mr_id else ("Rework" if row.rework_id else "")
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "note": row.note or "",
        "issue_comment": row.issue_comment or "",
        "creator": _user_brief(row.creator),
        "wh_head": _user_brief(row.wh_head),
        "issuer": _user_brief(row.issuer),
        "rework_id": str(row.rework_id) if row.rework_id else None,
        "mr_id": str(row.mr_id) if row.mr_id else None,
        "source": "mr" if row.mr_id else ("rw" if row.rework_id else None),
        "rework": _rework_brief(row.rework),
        "mr": _mr_brief(row.mr),
        "lines": [
            {
                "id": str(ln.id),
                "sort_order": ln.sort_order,
                "name": ln.name or "",
                "qty": ln.qty or "",
                "unit": ln.unit or "",
                "note": ln.note or "",
            }
            for ln in sorted(row.lines, key=lambda x: x.sort_order)
        ],
        "submitted_at": _fmt_dt(row.submitted_at),
        "issued_at": _fmt_dt(row.issued_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_issue": _can_issue(db, user, row),
        "kind": "wh",
        "title": f"Склад · {row.number}" + (f" · {src}" if src else ""),
        "my_pending": _can_issue(db, user, row),
        "phase": row.status,
        "phase_label": STATUS_LABELS.get(row.status, row.status),
        "current_stage": STATUS_LABELS.get(row.status, row.status),
        "can_delete": user.get("role") == "admin",
    }


def meta(db: Session, user: dict[str, Any]) -> dict[str, Any]:
    head = None
    try:
        head = _user_brief(_resolve_wh_head(db))
    except HTTPException:
        pass
    return {
        "can_access_nav": can_access_wh_nav(db, user),
        "status_labels": STATUS_LABELS,
        "wh_head": head,
    }


def list_whs(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_wh(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к запросам склада")
    rows = db.scalars(
        select(WhRequest).options(*_wh_load_options()).order_by(WhRequest.updated_at.desc())
    ).unique().all()
    return [_wh_dict(db, user, r) for r in rows if _can_view(db, user, r)]


def list_whs_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access_wh_nav(db, user):
        return []
    items = []
    for d in list_whs(db, user):
        items.append(
            {
                "kind": "wh",
                "id": d["id"],
                "number": d["number"],
                "title": d["title"],
                "status": d["status"],
                "status_label": d["status_label"],
                "phase": d["phase"],
                "phase_label": d["phase_label"],
                "current_stage": d["current_stage"],
                "my_pending": d["my_pending"],
                "updated_at": d["updated_at"],
                "created_at": d["created_at"],
                "initiator_name": (d.get("creator") or {}).get("short_name") or "",
            }
        )
    return items


def _linked_briefs(db: Session, user: dict[str, Any], rows: list[WhRequest]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        if _can_view(db, user, r):
            out.append(
                {
                    "id": str(r.id),
                    "number": r.number,
                    "status": r.status,
                    "status_label": STATUS_LABELS.get(r.status, r.status),
                    "lines_count": len(r.lines or []),
                    "created_at": _fmt_dt(r.created_at),
                    "issued_at": _fmt_dt(r.issued_at),
                }
            )
    return out


def list_for_rework(db: Session, user: dict[str, Any], rework_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(WhRequest)
        .where(WhRequest.rework_id == rework_id)
        .options(
            selectinload(WhRequest.lines),
            joinedload(WhRequest.creator),
            joinedload(WhRequest.wh_head),
            joinedload(WhRequest.issuer),
            joinedload(WhRequest.rework),
            joinedload(WhRequest.mr),
        )
        .order_by(WhRequest.created_at.desc())
    ).unique().all()
    return _linked_briefs(db, user, list(rows))


def list_for_mr(db: Session, user: dict[str, Any], mr_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(WhRequest)
        .where(WhRequest.mr_id == mr_id)
        .options(
            selectinload(WhRequest.lines),
            joinedload(WhRequest.creator),
            joinedload(WhRequest.wh_head),
            joinedload(WhRequest.issuer),
            joinedload(WhRequest.rework),
            joinedload(WhRequest.mr),
        )
        .order_by(WhRequest.created_at.desc())
    ).unique().all()
    return _linked_briefs(db, user, list(rows))


def get_wh(db: Session, user: dict[str, Any], wh_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, wh_id)
    if not _can_view(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _wh_dict(db, user, row)


def _parse_lines(body: dict[str, Any]) -> list[dict[str, str]]:
    cleaned_lines: list[dict[str, str]] = []
    for raw in body.get("lines") or []:
        name = _clean((raw or {}).get("name"), 512)
        qty = _clean((raw or {}).get("qty"), 64)
        if not name and not qty:
            continue
        if not name:
            raise HTTPException(status_code=400, detail="Укажите наименование позиции")
        if not qty:
            raise HTTPException(status_code=400, detail="Укажите количество")
        cleaned_lines.append(
            {
                "name": name,
                "qty": qty,
                "unit": _clean((raw or {}).get("unit"), 64),
                "note": _clean((raw or {}).get("note"), 512),
            }
        )
    if not cleaned_lines:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну позицию")
    return cleaned_lines


def _create_wh_row(
    db: Session,
    user: dict[str, Any],
    *,
    cleaned_lines: list[dict[str, str]],
    note: str,
    rework_id: uuid.UUID | None,
    mr_id: uuid.UUID | None,
    notify_title_src: str,
    notify_who: str,
) -> WhRequest:
    head = _resolve_wh_head(db)
    uid = uuid.UUID(user["id"])
    row = WhRequest(
        id=uuid.uuid4(),
        number=_next_number(db),
        status="await_wh_head",
        rework_id=rework_id,
        mr_id=mr_id,
        creator_id=uid,
        wh_head_id=head.id,
        note=note,
        submitted_at=_now(),
        updated_at=_now(),
    )
    db.add(row)
    db.flush()
    for i, ln in enumerate(cleaned_lines):
        db.add(
            WhLine(
                id=uuid.uuid4(),
                wh_id=row.id,
                sort_order=i,
                name=ln["name"],
                qty=ln["qty"],
                unit=ln["unit"],
                note=ln["note"],
            )
        )
    lines_txt = "; ".join(
        f"{ln['name']} × {ln['qty']}" + (f" {ln['unit']}" if ln["unit"] else "") for ln in cleaned_lines[:8]
    )
    if len(cleaned_lines) > 8:
        lines_txt += f" … (+{len(cleaned_lines) - 8})"
    notify(
        db,
        user_id=head.id,
        ntype="wh",
        title=f"{row.number}: запрос со склада (цех)",
        body=f"{notify_title_src} · {notify_who}\n{lines_txt}" + (f"\n{note}" if note else ""),
        entity_type="wh",
        entity_id=str(row.id),
    )
    db.commit()
    return row


def create_from_rework(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Совместимость: create с rework_id или mr_id."""
    return create_wh(db, user, body)


def create_wh(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    from backend.services import mr_service as mrs
    from backend.services import rw_service as rws

    rw_id_raw = body.get("rework_id")
    mr_id_raw = body.get("mr_id")
    if bool(rw_id_raw) == bool(mr_id_raw):
        raise HTTPException(status_code=400, detail="Укажите rework_id или mr_id")

    cleaned_lines = _parse_lines(body)
    note = _clean(body.get("note"), 4000)

    if mr_id_raw:
        try:
            mr_id = uuid.UUID(str(mr_id_raw))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Некорректный mr_id") from exc
        mr = mrs._load_mr(db, mr_id)
        if not mrs._can_view(db, user, mr):
            raise HTTPException(status_code=403, detail="Нет доступа к ПЗ")
        if not mrs._can_request_warehouse(db, user, mr):
            raise HTTPException(
                status_code=403,
                detail="Запрос на склад из ПЗ доступен цеху после отправки на согласование",
            )
        who = _user_brief(db.get(User, uuid.UUID(user["id"])))
        who_name = (who or {}).get("short_name") or "цех"
        row = _create_wh_row(
            db,
            user,
            cleaned_lines=cleaned_lines,
            note=note,
            rework_id=None,
            mr_id=mr.id,
            notify_title_src=f"ПЗ {mr.number}",
            notify_who=who_name,
        )
        return get_wh(db, user, row.id)

    try:
        rw_id = uuid.UUID(str(rw_id_raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный rework_id") from exc
    rw = rws._load_rw(db, rw_id)
    if not rws._can_view(db, user, rw):
        raise HTTPException(status_code=403, detail="Нет доступа к Rework")
    if not rws._is_master_actor(db, user, rw) and user.get("role") not in {"admin", "management"}:
        raise HTTPException(status_code=403, detail="Запрос на склад может отправить мастер на этапе выполнения")
    master_name = ""
    if rw.master:
        master_name = _user_brief(rw.master)["short_name"] or ""
    if not master_name:
        master_name = "мастер"
    row = _create_wh_row(
        db,
        user,
        cleaned_lines=cleaned_lines,
        note=note,
        rework_id=rw.id,
        mr_id=None,
        notify_title_src=f"Rework {rw.number}",
        notify_who=master_name,
    )
    return get_wh(db, user, row.id)


def issue_wh(db: Session, user: dict[str, Any], wh_id: uuid.UUID, body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    row = _load(db, wh_id)
    if not _can_issue(db, user, row):
        raise HTTPException(status_code=403, detail="Выдать может начальник склада")
    uid = uuid.UUID(user["id"])
    row.status = "issued"
    row.issuer_id = uid
    row.issued_at = _now()
    row.issue_comment = _clean(body.get("comment") or body.get("issue_comment"), 2000) or None
    row.updated_at = _now()

    notify(
        db,
        user_id=row.creator_id,
        ntype="wh",
        title=f"{row.number}: материалы выданы",
        body="Склад выдал запрошенные позиции."
        + (f"\n{row.issue_comment}" if row.issue_comment else ""),
        entity_type="wh",
        entity_id=str(row.id),
    )
    db.commit()
    return get_wh(db, user, wh_id)
