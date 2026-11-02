"""Входной контроль: ОТК заполняет список передачи, начальник склада подписывает."""

from __future__ import annotations

import re
import uuid
from copy import deepcopy
from datetime import datetime
from io import BytesIO
from typing import Any

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.table import _Cell
from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import IncomingCheck, IncomingCheckLine, User
from backend.services import ncr_service as ncr_svc
from backend.services import wh_service as wh_svc
from backend.services.notification_service import notify
from backend.signature_font import apply_docx_run_mark, render_signature_png
from backend.timeutil import app_tz, fmt_date_ru
from backend.user_names import user_name_fields

DOCX_TEMPLATE = ROOT_DIR / "data" / "docs" / "Список передачи материалов шаблон.docx"
_DATA_ROW_START = 6
_DATA_ROW_COUNT = 10

WAREHOUSE_LOGIN = "dosmukhambetov.n"

STATUS_LABELS = {
    "draft": "Черновик",
    "await_warehouse": "У склада",
    "closed": "Подписан складом",
}


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def _today():
    return _now().date()


def _clean(val: Any, limit: int | None = None) -> str:
    text = str(val or "").strip()
    if limit is not None:
        return text[:limit]
    return text


def _fmt_dt(dt: datetime | None) -> str | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=app_tz())
    return dt.astimezone(app_tz()).isoformat()


def _user_brief(user: User | None) -> dict[str, Any] | None:
    if not user:
        return None
    names = user_name_fields(user)
    return {
        "id": str(user.id),
        "login": user.login,
        "display_name": user.display_name or "",
        "short_name": names["short_name"] or user.display_name or "",
    }


def _resolve_warehouse_head(db: Session) -> User:
    person = db.scalar(select(User).where(User.login == WAREHOUSE_LOGIN, User.is_active.is_(True)))
    if person:
        return person
    return wh_svc._resolve_wh_head(db)  # noqa: SLF001


def is_warehouse_signer(db: Session, user: dict[str, Any]) -> bool:
    """Подписывает только начальник склада (сейчас dosmukhambetov.n)."""
    if not user.get("id"):
        return False
    try:
        return _resolve_warehouse_head(db).id == uuid.UUID(user["id"])
    except HTTPException:
        return False


def _is_otk(db: Session, user: dict[str, Any]) -> bool:
    if not user.get("id"):
        return False
    try:
        return ncr_svc.is_otk_user_id(db, uuid.UUID(user["id"]))
    except (TypeError, ValueError):
        return False


def _is_warehouse(db: Session, user: dict[str, Any]) -> bool:
    if not user.get("id"):
        return False
    try:
        return wh_svc._is_warehouse_user(db, uuid.UUID(user["id"]))  # noqa: SLF001
    except (TypeError, ValueError):
        return False


def can_create(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    return _is_otk(db, user)


def can_access(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return _is_otk(db, user) or _is_warehouse(db, user) or is_warehouse_signer(db, user)


def _can_view_row(db: Session, user: dict[str, Any], row: IncomingCheck) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if _is_otk(db, user):
        return True
    if str(row.creator_id) == str(user.get("id")):
        return True
    if row.status == "draft":
        return False
    return _is_warehouse(db, user) or is_warehouse_signer(db, user)


def _next_number(db: Session) -> str:
    year = _now().year
    prefix = f"IC-{year}-"
    rows = db.scalars(select(IncomingCheck.number).where(IncomingCheck.number.like(f"{prefix}%"))).all()
    max_n = 0
    for num in rows:
        match = re.search(rf"^{re.escape(prefix)}(\d+)$", num or "")
        if match:
            max_n = max(max_n, int(match.group(1)))
    return f"{prefix}{max_n + 1:04d}"


def _parse_lines(body: dict[str, Any], *, strict: bool) -> list[dict[str, str]]:
    raw = body.get("lines")
    if not isinstance(raw, list):
        raw = []
    lines: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        line = {
            "description": _clean(item.get("description"), 1024),
            "part_number": _clean(item.get("part_number"), 256),
            "unit": _clean(item.get("unit"), 64),
            "invoice_qty": _clean(item.get("invoice_qty"), 64),
            "actual_qty": _clean(item.get("actual_qty"), 64),
            "transfer_qty": _clean(item.get("transfer_qty"), 64),
            "hold_qty": _clean(item.get("hold_qty"), 64),
        }
        if not any(line.values()):
            continue
        if strict:
            missing = [
                label
                for key, label in (
                    ("description", "описание"),
                    ("unit", "единицу"),
                    ("invoice_qty", "количество"),
                    ("actual_qty", "факт"),
                    ("transfer_qty", "передать на склад"),
                    ("hold_qty", "изолировать"),
                )
                if not line[key]
            ]
            if missing:
                raise HTTPException(
                    status_code=400,
                    detail=f"В строке заполните: {', '.join(missing)}",
                )
        lines.append(line)
    if strict and not lines:
        raise HTTPException(status_code=400, detail="Добавьте хотя бы одну позицию")
    return lines


def _header(body: dict[str, Any]) -> dict[str, str]:
    return {
        "project_name": _clean(body.get("project_name"), 256),
        "project_number": _clean(body.get("project_number"), 128),
        "supplier": _clean(body.get("supplier"), 256),
        "invoice_no": _clean(body.get("invoice_no"), 128),
        "remarks": _clean(body.get("remarks"), 4000),
    }


def _require_header(fields: dict[str, str]) -> None:
    missing = [
        label
        for key, label in (
            ("project_name", "наименование проекта"),
            ("project_number", "номер проекта"),
            ("supplier", "поставщика"),
            ("invoice_no", "инвойс"),
        )
        if not fields[key]
    ]
    if missing:
        raise HTTPException(status_code=400, detail=f"Укажите: {', '.join(missing)}")


def _replace_lines(row: IncomingCheck, lines: list[dict[str, str]]) -> None:
    row.lines.clear()
    for index, line in enumerate(lines, start=1):
        row.lines.append(IncomingCheckLine(sort_order=index, **line))


def _load(db: Session, check_id: uuid.UUID) -> IncomingCheck:
    row = db.scalars(
        select(IncomingCheck)
        .where(IncomingCheck.id == check_id)
        .options(
            selectinload(IncomingCheck.lines),
            joinedload(IncomingCheck.creator),
            joinedload(IncomingCheck.warehouse_signer),
        )
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Входной контроль не найден")
    return row


def _dict(
    db: Session,
    user: dict[str, Any],
    row: IncomingCheck,
    *,
    head_user: User | None = None,
    include_lines: bool = True,
) -> dict[str, Any]:
    if head_user is None:
        try:
            head_user = _resolve_warehouse_head(db)
        except HTTPException:
            head_user = None
    head = _user_brief(head_user)
    signer = _user_brief(row.warehouse_signer)
    uid = str(user.get("id") or "")
    editable = row.status == "draft" and (uid == str(row.creator_id) or user.get("role") == "admin")
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "project_name": row.project_name or "",
        "project_number": row.project_number or "",
        "supplier": row.supplier or "",
        "invoice_no": row.invoice_no or "",
        "inspection_date": row.inspection_date.isoformat() if row.inspection_date else "",
        "remarks": row.remarks or "",
        "inspector": _user_brief(row.creator),
        "warehouse_head": signer or head,
        "warehouse_signed": bool(row.warehouse_signed_at),
        "warehouse_signed_at": _fmt_dt(row.warehouse_signed_at),
        "submitted_at": _fmt_dt(row.submitted_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_edit": editable,
        "can_submit": editable,
        "can_delete": can_delete_check(user, row),
        "can_sign": row.status == "await_warehouse" and head_user is not None and str(head_user.id) == uid,
        "lines": [] if not include_lines else [
            {
                "id": str(line.id),
                "description": line.description or "",
                "part_number": line.part_number or "",
                "unit": line.unit or "",
                "invoice_qty": line.invoice_qty or "",
                "actual_qty": line.actual_qty or "",
                "transfer_qty": line.transfer_qty or "",
                "hold_qty": line.hold_qty or "",
            }
            for line in sorted(row.lines or [], key=lambda item: item.sort_order)
        ],
    }


def list_checks(db: Session, user: dict[str, Any], query: str = "") -> dict[str, Any]:
    if not can_access(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к входному контролю")
    q = (
        select(IncomingCheck)
        .options(joinedload(IncomingCheck.creator), joinedload(IncomingCheck.warehouse_signer))
        .order_by(IncomingCheck.created_at.desc())
    )
    if user.get("role") not in {"admin", "management"} and not _is_otk(db, user):
        q = q.where(IncomingCheck.status != "draft")
    needle = _clean(query, 128)
    if needle:
        like = f"%{needle}%"
        q = q.where(
            or_(
                IncomingCheck.number.ilike(like),
                IncomingCheck.project_name.ilike(like),
                IncomingCheck.project_number.ilike(like),
                IncomingCheck.supplier.ilike(like),
                IncomingCheck.invoice_no.ilike(like),
            )
        )
    rows = db.scalars(q.limit(1000)).unique().all()
    visible = [row for row in rows if _can_view_row(db, user, row)]
    try:
        head_user = _resolve_warehouse_head(db)
    except HTTPException:
        head_user = None
    return {
        "can_create": can_create(db, user),
        "items": [_dict(db, user, row, head_user=head_user, include_lines=False) for row in visible],
    }


def get_check(db: Session, user: dict[str, Any], check_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, check_id)
    if not _can_view_row(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    return _dict(db, user, row)


def create_check(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create(db, user):
        raise HTTPException(status_code=403, detail="Входной контроль запускает ОТК")
    fields = _header(body)
    row = IncomingCheck(
        number=_next_number(db),
        status="draft",
        creator_id=uuid.UUID(user["id"]),
        inspection_date=_today(),
        **fields,
    )
    _replace_lines(row, _parse_lines(body, strict=False))
    db.add(row)
    from backend.services import catalog_service as catalog

    catalog.attach_incoming(db, row, row.creator_id)
    db.commit()
    return get_check(db, user, row.id)


def update_check(db: Session, user: dict[str, Any], check_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    row = _load(db, check_id)
    if not _can_view_row(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if row.status != "draft" or not (str(row.creator_id) == str(user.get("id")) or user.get("role") == "admin"):
        raise HTTPException(status_code=400, detail="Править можно только свой черновик")
    fields = _header(body)
    for key, value in fields.items():
        setattr(row, key, value)
    if "lines" in body:
        _replace_lines(row, _parse_lines(body, strict=False))
    from backend.services import catalog_service as catalog

    catalog.attach_incoming(db, row, uuid.UUID(str(user["id"])))
    row.updated_at = _now()
    db.commit()
    return get_check(db, user, row.id)


def submit_check(db: Session, user: dict[str, Any], check_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, check_id)
    if row.status != "draft" or not (str(row.creator_id) == str(user.get("id")) or user.get("role") == "admin"):
        raise HTTPException(status_code=400, detail="Отправить на склад можно только свой черновик")
    fields = {
        "project_name": row.project_name,
        "project_number": row.project_number,
        "supplier": row.supplier,
        "invoice_no": row.invoice_no,
        "remarks": row.remarks,
    }
    _require_header(fields)
    _parse_lines(
        {
            "lines": [
                {
                    "description": line.description,
                    "part_number": line.part_number,
                    "unit": line.unit,
                    "invoice_qty": line.invoice_qty,
                    "actual_qty": line.actual_qty,
                    "transfer_qty": line.transfer_qty,
                    "hold_qty": line.hold_qty,
                }
                for line in row.lines
            ]
        },
        strict=True,
    )
    head = _resolve_warehouse_head(db)
    row.status = "await_warehouse"
    row.submitted_at = _now()
    row.updated_at = _now()
    notify(
        db,
        user_id=head.id,
        ntype="ic",
        title=f"{row.number}: входной контроль на склад",
        body=f"{row.project_name} · инвойс {row.invoice_no}".strip(" ·"),
        entity_type="ic",
        entity_id=str(row.id),
    )
    from backend.services import incoming_check_register_service as ic_reg

    ic_reg.sync_register_from_ic(db, row)
    db.commit()
    return get_check(db, user, row.id)


def can_delete_check(user: dict[str, Any], row: IncomingCheck) -> bool:
    if user.get("role") == "admin":
        return True
    return row.status == "draft" and bool(user.get("id")) and str(user.get("id")) == str(row.creator_id)


def delete_check(db: Session, user: dict[str, Any], check_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, check_id)
    if not _can_view_row(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if not can_delete_check(user, row):
        raise HTTPException(status_code=403, detail="Удалить входной контроль может админ, а черновик — его автор")
    from backend.services import stock_service as stock

    stock.void_receipts(db, "ic_line", [line.id for line in row.lines])
    db.delete(row)
    db.commit()
    return {"ok": True}


def sign_check(db: Session, user: dict[str, Any], check_id: uuid.UUID) -> dict[str, Any]:
    row = _load(db, check_id)
    if not _can_view_row(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    if row.status != "await_warehouse":
        raise HTTPException(status_code=400, detail="Подписать можно документ, который ждёт склад")
    if not is_warehouse_signer(db, user):
        raise HTTPException(status_code=403, detail="Подписывает только начальник склада")
    now = _now()
    row.status = "closed"
    row.warehouse_signer_id = uuid.UUID(user["id"])
    row.warehouse_signed_at = now
    row.closed_at = now
    row.updated_at = now
    notify(
        db,
        user_id=row.creator_id,
        ntype="ic",
        title=f"{row.number}: склад подписал",
        body="Начальник склада согласовал список передачи.",
        entity_type="ic",
        entity_id=str(row.id),
    )
    from backend.services import stock_service as stock

    stock.post_incoming_check(db, row)
    from backend.services import incoming_check_register_service as ic_reg

    ic_reg.sync_register_from_ic(db, row)
    db.commit()
    return get_check(db, user, row.id)


def list_for_inbox(db: Session, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not can_access(db, user):
        return []
    q = (
        select(IncomingCheck)
        .options(joinedload(IncomingCheck.creator))
        .order_by(IncomingCheck.updated_at.desc())
        .limit(200)
    )
    if user.get("role") not in {"admin", "management"} and not _is_otk(db, user):
        q = q.where(IncomingCheck.status != "draft")
    signer = is_warehouse_signer(db, user)
    uid = str(user.get("id") or "")
    items: list[dict[str, Any]] = []
    for row in db.scalars(q).unique().all():
        if not _can_view_row(db, user, row):
            continue
        pending = (row.status == "draft" and uid == str(row.creator_id)) or (
            row.status == "await_warehouse" and signer
        )
        step = "Черновик" if row.status == "draft" else ("Подпись склада" if row.status == "await_warehouse" else "")
        inspector = _user_brief(row.creator) or {}
        items.append(
            {
                "kind": "ic",
                "id": str(row.id),
                "number": row.number,
                "title": row.project_name or row.number,
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
                "type_name": "Входной контроль",
                "my_pending": pending,
                "my_pending_step": step if pending else "",
                "initiator_name": inspector.get("short_name") or inspector.get("display_name") or "",
                "project_name": row.project_name or "",
                "invoice_no": row.invoice_no or "",
                "updated_at": _fmt_dt(row.updated_at),
                "created_at": _fmt_dt(row.created_at),
            }
        )
    return items


def _row_cells(row) -> list[_Cell]:
    parent = row._parent
    return [_Cell(tc, parent) for tc in row._tr.findall(qn("w:tc"))]


def _set_cell_lines(cell: _Cell, lines: list[str]) -> None:
    values = [str(line or "") for line in lines] or [""]
    while len(cell.paragraphs) < len(values):
        cell.add_paragraph("")
    for index, para in enumerate(cell.paragraphs):
        value = values[index] if index < len(values) else ""
        if para.runs:
            para.runs[0].text = value
            for run in para.runs[1:]:
                run.text = ""
        elif value:
            para.add_run(value)


def _append_mark(cell: _Cell, short_name: str) -> None:
    name = (short_name or "").strip()
    if not name:
        return
    para = cell.paragraphs[0]
    png = render_signature_png(name)
    if png:
        para.add_run().add_picture(BytesIO(png), height=Pt(16))
        para.add_run(f"  {name}")
        return
    run = para.add_run(f"  {name}")
    apply_docx_run_mark(run)


def _person_names(user: User | None) -> tuple[str, str]:
    if not user:
        return "", ""
    fields = user_name_fields(user)
    full = (getattr(user, "display_name", None) or fields["short_name"] or "").strip()
    short = (fields["short_name"] or full).strip()
    return full, short


def _ensure_inspector_value(row) -> _Cell:
    cells = _row_cells(row)
    if len(cells) > 1:
        return cells[1]
    tc = OxmlElement("w:tc")
    tc_pr = OxmlElement("w:tcPr")
    span = OxmlElement("w:gridSpan")
    span.set(qn("w:val"), "7")
    tc_pr.append(span)
    tc.append(tc_pr)
    tc.append(OxmlElement("w:p"))
    row._tr.append(tc)
    return _Cell(tc, row._parent)


def _write_line(row, index: int, line: IncomingCheckLine | None) -> None:
    cells = _row_cells(row)
    if not cells:
        return
    _set_cell_lines(cells[0], [str(index)])
    if line is None:
        for cell in cells[1:]:
            _set_cell_lines(cell, [""])
        return
    part = (line.part_number or "").strip()
    desc = (line.description or "").strip()
    body = [desc, part] if part else [desc]
    slots = [body, [line.unit], [line.invoice_qty], [line.actual_qty], [line.transfer_qty], [line.hold_qty]]
    for cell, lines in zip(cells[1:], slots, strict=False):
        _set_cell_lines(cell, lines)


def _prepare_data_rows(table, count: int):
    extra = max(0, count - _DATA_ROW_COUNT)
    anchor = table.rows[_DATA_ROW_START + _DATA_ROW_COUNT - 1]._tr
    for _ in range(extra):
        clone = deepcopy(anchor)
        anchor.addnext(clone)
        anchor = clone
    rows = table.rows
    width = max(_DATA_ROW_COUNT, count)
    data_rows = [rows[_DATA_ROW_START + i] for i in range(width)]
    remarks = rows[_DATA_ROW_START + _DATA_ROW_COUNT + extra]
    sign = rows[_DATA_ROW_START + _DATA_ROW_COUNT + 1 + extra]
    return data_rows, remarks, sign


def render_docx_bytes(row: IncomingCheck, head: User | None) -> bytes:
    if not DOCX_TEMPLATE.is_file():
        raise HTTPException(status_code=500, detail="Шаблон списка передачи не найден")
    doc = Document(str(DOCX_TEMPLATE))
    table = doc.tables[0]
    rows = table.rows
    title = _row_cells(rows[0])[0]
    bits = [f"Документ: {row.number}"]
    if (row.project_name or "").strip():
        bits.append(f"Проект: {row.project_name.strip()}")
    if (row.project_number or "").strip():
        bits.append(f"№ проекта: {row.project_number.strip()}")
    for bit in bits:
        title.add_paragraph(bit)

    supplier_cells = _row_cells(rows[1])
    invoice_cells = _row_cells(rows[2])
    date_cells = _row_cells(rows[3])
    if len(supplier_cells) > 1:
        _set_cell_lines(supplier_cells[1], [row.supplier or ""])
    if len(invoice_cells) > 1:
        _set_cell_lines(invoice_cells[1], [row.invoice_no or ""])
    if len(date_cells) > 1:
        _set_cell_lines(date_cells[1], [fmt_date_ru(row.inspection_date)])

    inspector_full, _inspector_short = _person_names(row.creator)
    _set_cell_lines(_ensure_inspector_value(rows[4]), [inspector_full])

    lines = list(row.lines or [])
    data_rows, remarks_row, sign_row = _prepare_data_rows(table, len(lines))
    for index, data_row in enumerate(data_rows, start=1):
        _write_line(data_row, index, lines[index - 1] if index <= len(lines) else None)

    remark_cells = _row_cells(remarks_row)
    if len(remark_cells) > 1:
        _set_cell_lines(remark_cells[1], [row.remarks or ""])

    signer = row.warehouse_signer or head
    full_name, short_name = _person_names(signer)
    sign_cells = _row_cells(sign_row)
    if len(sign_cells) > 1:
        _set_cell_lines(sign_cells[1], [full_name])
    signed = bool(row.warehouse_signed_at)
    if signed and len(sign_cells) > 2:
        _append_mark(sign_cells[2], short_name)
    if signed and len(sign_cells) > 3:
        sign_cells[3].paragraphs[0].add_run(" " + fmt_date_ru(row.warehouse_signed_at))

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_docx(db: Session, user: dict[str, Any], check_id: uuid.UUID) -> tuple[bytes, str]:
    row = _load(db, check_id)
    if not _can_view_row(db, user, row):
        raise HTTPException(status_code=403, detail="Нет доступа")
    try:
        head = _resolve_warehouse_head(db)
    except HTTPException:
        head = None
    return render_docx_bytes(row, head), f"{row.number}.docx"
