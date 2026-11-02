"""Запрос материалов со склада (из Rework / ПЗ → начальник склада)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.access import get_head_for_department, is_workshop_head, is_workshop_head_user_id
from backend.models.orm import Department, MrRequest, ReworkRequest, StockPile, User, WhIssueLog, WhLine, WhRequest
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


def warehouse_staff(db: Session) -> list[User]:
    """Все активные сотрудники отдела склада."""
    wh = _dept_by_code(db, "warehouse")
    clauses = [User.job_title.ilike("%склад%")]
    if wh:
        clauses.append(User.department_id == wh.id)
    return list(
        db.scalars(
            select(User).where(User.is_active.is_(True), or_(*clauses)).order_by(User.display_name)
        ).all()
    )


def _staff_options(db: Session) -> list[dict[str, str]]:
    options = []
    for person in warehouse_staff(db):
        names = user_name_fields(person)
        options.append(
            {
                "id": str(person.id),
                "name": names.get("short_name") or person.display_name or person.login,
            }
        )
    return options


def _require_issuer(db: Session, raw: Any) -> User:
    try:
        issuer_id = uuid.UUID(str(raw or ""))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Укажите, кто отдал") from exc
    allowed = {person.id for person in warehouse_staff(db)}
    if issuer_id not in allowed:
        raise HTTPException(status_code=400, detail="Отдать может сотрудник склада")
    issuer = db.get(User, issuer_id)
    if not issuer or not issuer.is_active:
        raise HTTPException(status_code=400, detail="Отдать может сотрудник склада")
    return issuer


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


def can_record_issue(db: Session, user: dict[str, Any]) -> bool:
    """Любой активный сотрудник отдела «Склад», не только заведующий."""
    if user.get("role") == "admin":
        return True
    uid = uuid.UUID(user["id"])
    if _is_warehouse_user(db, uid):
        return True
    person = db.get(User, uid)
    if not person or not person.is_active:
        return False
    dept = db.get(Department, person.department_id) if person.department_id else None
    blob = " ".join(
        part
        for part in (
            person.job_title or "",
            dept.name if dept else "",
            dept.code if dept else "",
        )
        if part
    ).lower()
    return "склад" in blob or "warehouse" in blob


def can_view_issue_log(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return can_access_wh(db, user)


def _issue_dict(row: WhIssueLog) -> dict[str, Any]:
    issuer = _user_brief(row.issuer)
    recipient = _user_brief(row.recipient)
    deleted_by = _user_brief(getattr(row, "deleted_by", None))
    return {
        "id": str(row.id),
        "item_name": row.item_name,
        "qty": row.qty,
        "unit": row.unit or "",
        "issuer": issuer,
        "issuer_id": str(row.issuer_id),
        "issuer_name": (issuer or {}).get("short_name") or (issuer or {}).get("display_name") or "",
        "recipient_id": str(row.recipient_id) if row.recipient_id else "",
        "recipient_name": row.recipient_name or (recipient or {}).get("short_name") or "",
        "face_score": row.face_score or "",
        "expect_return": bool(row.expect_return),
        "comment": row.comment or "",
        "returned_at": _fmt_dt(row.returned_at),
        "created_at": _fmt_dt(row.created_at),
        "deleted_at": _fmt_dt(getattr(row, "deleted_at", None)),
        "delete_comment": getattr(row, "delete_comment", None) or "",
        "deleted_by_name": (deleted_by or {}).get("short_name")
        or (deleted_by or {}).get("display_name")
        or "",
        "is_deleted": bool(getattr(row, "deleted_at", None)),
        "pile_id": str(row.stock_pile_id) if row.stock_pile_id else "",
        "from_stock": bool(row.stock_pile_id),
        "supplier_name": (
            row.stock_pile.supplier.name
            if getattr(row, "stock_pile", None) is not None and row.stock_pile.supplier is not None
            else ""
        ),
    }


def list_issue_log(
    db: Session, user: dict[str, Any], query: str = "", *, deleted: bool = False
) -> dict[str, Any]:
    if not can_view_issue_log(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к журналу склада")
    q = (
        select(WhIssueLog)
        .options(
            joinedload(WhIssueLog.issuer),
            joinedload(WhIssueLog.recipient),
            joinedload(WhIssueLog.returned_by),
            joinedload(WhIssueLog.deleted_by),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.good),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.supplier),
        )
        .order_by(
            WhIssueLog.deleted_at.desc() if deleted else WhIssueLog.created_at.desc()
        )
    )
    if deleted:
        q = q.where(WhIssueLog.deleted_at.is_not(None))
    else:
        q = q.where(WhIssueLog.deleted_at.is_(None))
    needle = _clean(query, 128)
    if needle:
        like = f"%{needle}%"
        q = q.where(or_(WhIssueLog.item_name.ilike(like), WhIssueLog.recipient_name.ilike(like)))
    rows = db.scalars(q.limit(5000)).all()
    can_rec = can_record_issue(db, user)
    return {
        "can_record": can_rec,
        "can_delete": can_rec,
        "can_edit": can_rec,
        "staff": _staff_options(db) if can_rec else [],
        "deleted_view": bool(deleted),
        "items": [_issue_dict(row) for row in rows],
    }


def _load_issue(db: Session, issue_id: uuid.UUID) -> WhIssueLog | None:
    return db.scalar(
        select(WhIssueLog)
        .where(WhIssueLog.id == issue_id)
        .options(
            joinedload(WhIssueLog.issuer),
            joinedload(WhIssueLog.recipient),
            joinedload(WhIssueLog.returned_by),
            joinedload(WhIssueLog.deleted_by),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.good),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.supplier),
        )
    )


def _apply_issue_edit(row: WhIssueLog, fields: dict[str, Any], issuer: User | None) -> None:
    if row.deleted_at:
        raise HTTPException(status_code=400, detail="Удалённую выдачу нельзя править")
    if row.returned_at and not fields["expect_return"]:
        raise HTTPException(status_code=400, detail="Позиция уже возвращена")
    row.item_name = fields["item_name"]
    row.qty = fields["qty"]
    row.unit = fields["unit"]
    row.comment = fields["comment"]
    row.expect_return = bool(fields["expect_return"])
    if issuer is not None:
        row.issuer_id = issuer.id


def update_issue(db: Session, user: dict[str, Any], issue_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    """Правка строки журнала. Кто забрал и подпись Face ID не меняются."""
    if not can_record_issue(db, user):
        raise HTTPException(status_code=403, detail="Править выдачу может сотрудник отдела Склад")
    row = _load_issue(db, issue_id)
    if not row:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    fields = _issue_lines(body)[0]
    issuer = None
    raw_issuer = body.get("issuer_id")
    if raw_issuer and str(raw_issuer) != str(row.issuer_id):
        issuer = _require_issuer(db, raw_issuer)
    if row.stock_pile_id:
        from backend.services import stock_service as stock

        old_qty = stock.parse_qty(row.qty)
        new_qty = stock.parse_qty(fields["qty"])
        if new_qty <= 0:
            raise HTTPException(status_code=400, detail="Укажите количество")
        if row.returned_at and (new_qty != old_qty or bool(fields["expect_return"]) != bool(row.expect_return)):
            raise HTTPException(status_code=400, detail="Позиция уже возвращена")
        if new_qty != old_qty or bool(fields["expect_return"]) != bool(row.expect_return):
            pile = stock.lock_pile_by_id(db, row.stock_pile_id)
            stock.apply_issue_change(
                db,
                pile,
                old_qty=old_qty,
                old_expect=bool(row.expect_return),
                old_returned=bool(row.returned_at),
                new_qty=new_qty,
                new_expect=bool(fields["expect_return"]),
                new_returned=bool(row.returned_at),
                issue_id=row.id,
                number=row.item_name,
                kind="adjust",
            )
        fields = {**fields, "item_name": row.item_name, "unit": row.unit or fields["unit"]}
    _apply_issue_edit(row, fields, issuer)
    db.commit()
    loaded = _load_issue(db, row.id)
    return _issue_dict(loaded or row)


def delete_issue(db: Session, user: dict[str, Any], issue_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    """Мягкое удаление записи выдачи — только склад, с обязательным комментарием."""
    if not can_record_issue(db, user):
        raise HTTPException(status_code=403, detail="Удалить выдачу может сотрудник отдела Склад")
    comment = _clean(body.get("comment") or body.get("delete_comment"), 2000)
    if not comment:
        raise HTTPException(status_code=400, detail="Укажите комментарий — почему удаляете")
    row = db.scalar(
        select(WhIssueLog)
        .where(WhIssueLog.id == issue_id)
        .options(
            joinedload(WhIssueLog.issuer),
            joinedload(WhIssueLog.recipient),
            joinedload(WhIssueLog.returned_by),
            joinedload(WhIssueLog.deleted_by),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.good),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.supplier),
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if row.deleted_at:
        raise HTTPException(status_code=400, detail="Уже удалено")
    if row.stock_pile_id and not row.returned_at:
        from backend.services import stock_service as stock

        pile = stock.lock_pile_by_id(db, row.stock_pile_id)
        stock.apply_issue_change(
            db,
            pile,
            old_qty=stock.parse_qty(row.qty),
            old_expect=bool(row.expect_return),
            old_returned=False,
            new_qty=stock.parse_qty(0),
            new_expect=False,
            new_returned=False,
            issue_id=row.id,
            number=row.item_name,
            kind="restore",
        )
    row.deleted_at = _now()
    row.deleted_by_id = uuid.UUID(user["id"])
    row.delete_comment = comment
    db.commit()
    loaded = db.scalar(
        select(WhIssueLog)
        .where(WhIssueLog.id == row.id)
        .options(
            joinedload(WhIssueLog.issuer),
            joinedload(WhIssueLog.recipient),
            joinedload(WhIssueLog.returned_by),
            joinedload(WhIssueLog.deleted_by),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.good),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.supplier),
        )
    )
    return _issue_dict(loaded or row)


def record_issue(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_record_issue(db, user):
        raise HTTPException(status_code=403, detail="Записать выдачу может любой сотрудник отдела Склад")
    lines = _issue_lines(body)
    issuer = _require_issuer(db, body.get("issuer_id"))
    image = str(body.get("image_base64") or "")
    from backend.services import face_gateway as fg

    found = fg.identify_live(image_base64=image)
    if not found.get("match"):
        raise HTTPException(status_code=403, detail=fg.human_reason(found.get("reason")))
    recipient_name = fg.recognized_short_name(found)[:256]
    if not recipient_name:
        raise HTTPException(status_code=403, detail="Лицо узнано, но имя в Face ID пустое")
    score = found.get("score")
    now = _now()
    from backend.models.orm import CatalogGood
    from backend.services import stock_service as stock

    created: list[WhIssueLog] = []
    for line in lines:
        pile = None
        item_name = line["item_name"]
        unit = line["unit"]
        if line.get("pile_id"):
            try:
                pile_id = uuid.UUID(line["pile_id"])
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Позиция склада не найдена") from exc
            pile = stock.lock_pile_by_id(db, pile_id)
            qty = stock.parse_qty(line["qty"])
            if qty <= 0:
                raise HTTPException(status_code=400, detail="Укажите количество")
            good = db.get(CatalogGood, pile.good_id)
            if good:
                item_name = good.name[:512]
                unit = good.unit or unit
        row = WhIssueLog(
            item_name=item_name,
            qty=line["qty"],
            unit=unit,
            issuer_id=issuer.id,
            recipient_id=None,
            recipient_name=recipient_name,
            face_score="" if score is None else str(score)[:32],
            face_check_id=str(found.get("check_id") or "")[:64],
            expect_return=line["expect_return"],
            comment=line["comment"],
            created_at=now,
            stock_pile_id=pile.id if pile else None,
        )
        db.add(row)
        db.flush()
        if pile:
            stock.apply_issue_change(
                db,
                pile,
                old_qty=stock.parse_qty(0),
                old_expect=False,
                old_returned=False,
                new_qty=stock.parse_qty(line["qty"]),
                new_expect=bool(line["expect_return"]),
                new_returned=False,
                issue_id=row.id,
                number=item_name,
                kind="issue",
            )
        created.append(row)
    db.commit()
    return {"count": len(created)}


def _issue_lines(body: dict[str, Any]) -> list[dict[str, Any]]:
    raw = body.get("lines")
    source = raw if isinstance(raw, list) and raw else [body]
    lines: list[dict[str, Any]] = []
    for item in source:
        if not isinstance(item, dict):
            continue
        item_name = _clean(item.get("item_name") or item.get("name"), 512)
        qty = _clean(item.get("qty"), 64)
        if not item_name and not qty and not _clean(item.get("comment"), 1):
            continue
        if not item_name:
            raise HTTPException(status_code=400, detail="Укажите товар")
        if not qty:
            raise HTTPException(status_code=400, detail="Укажите количество")
        lines.append(
            {
                "item_name": item_name,
                "qty": qty,
                "unit": _clean(item.get("unit"), 64),
                "comment": _clean(item.get("comment"), 2000),
                "expect_return": item.get("expect_return") in {True, "true", "1", 1, "on"},
                "pile_id": str(item.get("pile_id") or "").strip(),
            }
        )
    if not lines:
        raise HTTPException(status_code=400, detail="Добавьте товар")
    return lines


def return_issue(db: Session, user: dict[str, Any], issue_id: uuid.UUID) -> dict[str, Any]:
    if not can_record_issue(db, user):
        raise HTTPException(status_code=403, detail="Возврат отмечает сотрудник отдела Склад")
    row = db.scalar(
        select(WhIssueLog)
        .where(WhIssueLog.id == issue_id)
        .options(joinedload(WhIssueLog.issuer), joinedload(WhIssueLog.recipient), joinedload(WhIssueLog.returned_by))
    )
    if not row:
        raise HTTPException(status_code=404, detail="Запись не найдена")
    if row.deleted_at:
        raise HTTPException(status_code=400, detail="Запись удалена")
    if not row.expect_return:
        raise HTTPException(status_code=400, detail="Эта выдача без возврата")
    if row.returned_at:
        raise HTTPException(status_code=400, detail="Уже возвращено")
    if row.stock_pile_id:
        from backend.services import stock_service as stock

        pile = stock.lock_pile_by_id(db, row.stock_pile_id)
        stock.apply_issue_change(
            db,
            pile,
            old_qty=stock.parse_qty(row.qty),
            old_expect=True,
            old_returned=False,
            new_qty=stock.parse_qty(row.qty),
            new_expect=True,
            new_returned=True,
            issue_id=row.id,
            number=row.item_name,
            kind="return",
        )
    row.returned_at = _now()
    row.returned_by_id = uuid.UUID(user["id"])
    db.commit()
    loaded = db.scalar(
        select(WhIssueLog)
        .where(WhIssueLog.id == row.id)
        .options(
            joinedload(WhIssueLog.issuer),
            joinedload(WhIssueLog.recipient),
            joinedload(WhIssueLog.returned_by),
            joinedload(WhIssueLog.deleted_by),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.good),
            joinedload(WhIssueLog.stock_pile).joinedload(StockPile.supplier),
        )
    )
    return _issue_dict(loaded or row)
