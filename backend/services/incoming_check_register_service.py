"""Регистр входного контроля ОТК: старый журнал Excel + позиции из IC в системе."""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import IncomingCheck, IncomingCheckLine, IncomingCheckRegisterEntry, User
from backend.services import incoming_check_service as ic_svc
from backend.services import ncr_service as ncr_svc
from backend.user_names import user_name_fields

REGISTER_TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "ЖУРНАЛ РЕГИСТРАЦИИ ВХОДНОГО КОНТРОЛЯ.xlsx"

REGISTER_COLUMNS = (
    "№",
    "Название поставщика",
    "№ накладной / инвойса",
    "Наименование деталей",
    "PART NUMBER",
    "№ КД / спецификации",
    "Брак, шт",
    "№ ПНС / NCR / CON / REWORK",
    "Кол-во в инвойсе",
    "Кол-во факт",
    "Передано на склад",
    "Изолировано",
    "Сертификат",
    "Проект",
    "Дата контроля",
    "Инспектор ОТК",
    "Статус",
    "№ листа передачи",
    "Комментарий",
)

REGISTER_STATUSES = ("проверен", "КАРАНТИН")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def can_access_ic_register(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return ic_svc.can_access(db, user)


def can_edit_ic_register(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        return ncr_svc.is_otk_user_id(db, uuid.UUID(user["id"]))
    except Exception:
        return False


def require_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access_ic_register(db, user):
        raise HTTPException(status_code=403, detail="Регистр входного контроля недоступен")


def require_edit(db: Session, user: dict[str, Any]) -> None:
    if not can_edit_ic_register(db, user):
        raise HTTPException(status_code=403, detail="Редактирование регистра — только ОТК")


def _cell_str(value: Any, limit: int | None = None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        text = value.date().isoformat()
    elif isinstance(value, date):
        text = value.isoformat()
    else:
        text = str(value).replace("\r\n", "\n").strip()
    if limit is not None:
        return text[:limit]
    return text


def _qty_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return _cell_str(value, 64)


def _parse_excel_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _next_seq(db: Session) -> int:
    max_n = db.scalar(select(func.max(IncomingCheckRegisterEntry.seq_no))) or 0
    return int(max_n) + 1


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def _crm_status_label(status: str | None) -> str:
    if status == "closed":
        return "проверен"
    if status == "await_warehouse":
        return "у склада"
    if status == "draft":
        return "черновик"
    return (status or "").strip()


def _import_legacy_journal(db: Session) -> int:
    """Разовый импорт старого журнала ОТК (идемпотентно по source_row)."""
    path = REGISTER_TEMPLATE_PATH
    if not path.exists():
        return 0
    existing_rows = {
        int(r)
        for r in db.scalars(
            select(IncomingCheckRegisterEntry.source_row).where(
                IncomingCheckRegisterEntry.from_import.is_(True),
                IncomingCheckRegisterEntry.source_row.is_not(None),
            )
        ).all()
        if r is not None
    }
    wb = load_workbook(path, data_only=True)
    ws = wb.active
    seq = _next_seq(db)
    added = 0
    for r in range(3, (ws.max_row or 1) + 1):
        vals = [ws.cell(r, c).value for c in range(1, 19)]
        if not any(v is not None and str(v).strip() != "" for v in vals):
            continue
        if r in existing_rows:
            continue
        db.add(
            IncomingCheckRegisterEntry(
                seq_no=seq,
                entry_date=_parse_excel_date(vals[13]),
                supplier_name=_cell_str(vals[0], 256),
                invoice_no=_cell_str(vals[1], 256),
                part_name=_cell_str(vals[2]),
                part_number=_cell_str(vals[3], 256),
                drawing_spec=_cell_str(vals[4]),
                reject_qty=_qty_str(vals[5]),
                ncr_refs=_cell_str(vals[6]),
                invoice_qty=_qty_str(vals[7]),
                actual_qty=_qty_str(vals[8]),
                transfer_qty=_qty_str(vals[9]),
                hold_qty=_qty_str(vals[10]),
                has_certificate=_cell_str(vals[11], 64),
                project=_cell_str(vals[12], 256),
                inspector_name=_cell_str(vals[14], 256),
                register_status=_cell_str(vals[15], 64),
                transfer_sheet_no=_cell_str(vals[16], 128),
                comment=_cell_str(vals[17]),
                from_import=True,
                source_row=r,
            )
        )
        seq += 1
        added += 1
    if added:
        db.flush()
    return added


def sync_register_from_ic(db: Session, row: IncomingCheck) -> int:
    """Создать/обновить строки регистра по позициям IC (после отправки/подписи)."""
    if row.status == "draft":
        return 0
    changed = 0
    inspector = _short(row.creator)
    status = _crm_status_label(row.status)
    project = (row.project_number or row.project_name or "").strip()[:256]
    for line in sorted(row.lines or [], key=lambda x: x.sort_order or 0):
        entry = db.scalar(
            select(IncomingCheckRegisterEntry).where(
                IncomingCheckRegisterEntry.incoming_check_line_id == line.id
            )
        )
        created = False
        if entry is None:
            entry = IncomingCheckRegisterEntry(
                seq_no=_next_seq(db),
                from_import=False,
                incoming_check_line_id=line.id,
            )
            db.add(entry)
            created = True
        before = (
            entry.entry_date,
            entry.supplier_name,
            entry.invoice_no,
            entry.part_name,
            entry.part_number,
            entry.invoice_qty,
            entry.actual_qty,
            entry.transfer_qty,
            entry.hold_qty,
            entry.project,
            entry.inspector_name,
            entry.register_status,
            entry.transfer_sheet_no,
            entry.comment,
            entry.incoming_check_id,
        )
        entry.incoming_check_id = row.id
        entry.entry_date = row.inspection_date
        entry.supplier_name = (row.supplier or "")[:256]
        entry.invoice_no = (row.invoice_no or "")[:256]
        entry.part_name = line.description or ""
        entry.part_number = (line.part_number or "")[:256]
        entry.invoice_qty = (line.invoice_qty or "")[:64]
        entry.actual_qty = (line.actual_qty or "")[:64]
        entry.transfer_qty = (line.transfer_qty or "")[:64]
        entry.hold_qty = (line.hold_qty or "")[:64]
        entry.project = project
        if inspector:
            entry.inspector_name = inspector[:256]
        entry.register_status = status[:64]
        entry.transfer_sheet_no = (row.number or "")[:128]
        if row.remarks and not entry.comment:
            entry.comment = row.remarks
        after = (
            entry.entry_date,
            entry.supplier_name,
            entry.invoice_no,
            entry.part_name,
            entry.part_number,
            entry.invoice_qty,
            entry.actual_qty,
            entry.transfer_qty,
            entry.hold_qty,
            entry.project,
            entry.inspector_name,
            entry.register_status,
            entry.transfer_sheet_no,
            entry.comment,
            entry.incoming_check_id,
        )
        if created or before != after:
            entry.updated_at = _now()
            changed += 1
    if changed:
        db.flush()
    return changed


def _sync_all_ic(db: Session) -> int:
    rows = db.scalars(
        select(IncomingCheck)
        .where(IncomingCheck.status != "draft")
        .options(
            selectinload(IncomingCheck.lines),
            joinedload(IncomingCheck.creator),
        )
    ).unique().all()
    total = 0
    for row in rows:
        total += sync_register_from_ic(db, row)
    return total


def ensure_register(db: Session) -> None:
    """Идемпотентно: дотянуть старый журнал + IC из системы."""
    changed = _import_legacy_journal(db) > 0
    if _sync_all_ic(db) > 0:
        changed = True
    if changed:
        db.commit()


def _entry_dict(entry: IncomingCheckRegisterEntry, *, can_edit: bool) -> dict[str, Any]:
    return {
        "id": str(entry.id),
        "seq_no": int(entry.seq_no or 0),
        "date": entry.entry_date.isoformat() if entry.entry_date else "",
        "supplier_name": entry.supplier_name or "",
        "invoice_no": entry.invoice_no or "",
        "part_name": entry.part_name or "",
        "part_number": entry.part_number or "",
        "drawing_spec": entry.drawing_spec or "",
        "reject_qty": entry.reject_qty or "",
        "ncr_refs": entry.ncr_refs or "",
        "invoice_qty": entry.invoice_qty or "",
        "actual_qty": entry.actual_qty or "",
        "transfer_qty": entry.transfer_qty or "",
        "hold_qty": entry.hold_qty or "",
        "has_certificate": entry.has_certificate or "",
        "project": entry.project or "",
        "inspector_name": entry.inspector_name or "",
        "register_status": entry.register_status or "",
        "transfer_sheet_no": entry.transfer_sheet_no or "",
        "comment": entry.comment or "",
        "from_import": bool(entry.from_import),
        "incoming_check_id": str(entry.incoming_check_id) if entry.incoming_check_id else None,
        "can_edit": can_edit,
    }


def list_register(db: Session, user: dict[str, Any], *, q: str | None = None) -> dict[str, Any]:
    require_access(db, user)
    can_edit = can_edit_ic_register(db, user)
    ensure_register(db)
    entries = db.scalars(
        select(IncomingCheckRegisterEntry).order_by(
            IncomingCheckRegisterEntry.seq_no.desc(),
            IncomingCheckRegisterEntry.created_at.desc(),
        )
    ).all()
    items = [_entry_dict(e, can_edit=can_edit) for e in entries]
    needle = (q or "").strip().lower()
    if needle:
        tokens = [t for t in needle.split() if t]
        def _match(item: dict[str, Any]) -> bool:
            blob = " ".join(
                str(item.get(k) or "")
                for k in (
                    "supplier_name",
                    "invoice_no",
                    "part_name",
                    "part_number",
                    "drawing_spec",
                    "ncr_refs",
                    "project",
                    "inspector_name",
                    "register_status",
                    "transfer_sheet_no",
                    "comment",
                )
            ).lower()
            return all(t in blob for t in tokens)

        items = [i for i in items if _match(i)]
    for idx, item in enumerate(items, start=1):
        item["row_no"] = idx
    return {
        "items": items,
        "columns": list(REGISTER_COLUMNS),
        "statuses": list(REGISTER_STATUSES),
        "can_edit_register": can_edit,
        "can_export": True,
        "total": len(items),
        "legacy": sum(1 for i in items if i["from_import"] and not i["incoming_check_id"]),
        "in_system": sum(1 for i in items if i["incoming_check_id"]),
    }


_TEXT_FIELDS = {
    "supplier_name": 256,
    "invoice_no": 256,
    "part_name": None,
    "part_number": 256,
    "drawing_spec": None,
    "reject_qty": 64,
    "ncr_refs": None,
    "invoice_qty": 64,
    "actual_qty": 64,
    "transfer_qty": 64,
    "hold_qty": 64,
    "has_certificate": 64,
    "project": 256,
    "inspector_name": 256,
    "register_status": 64,
    "transfer_sheet_no": 128,
    "comment": None,
}


def update_register_row(
    db: Session, user: dict[str, Any], entry_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    require_edit(db, user)
    entry = db.get(IncomingCheckRegisterEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Строка регистра не найдена")
    for field, limit in _TEXT_FIELDS.items():
        if field not in payload:
            continue
        text = str(payload.get(field) or "").strip()
        setattr(entry, field, text[:limit] if limit else text)
    if "entry_date" in payload:
        raw = str(payload.get("entry_date") or "").strip()
        entry.entry_date = _parse_excel_date(raw) if raw else None
    entry.updated_at = _now()
    db.commit()
    db.refresh(entry)
    return _entry_dict(entry, can_edit=True)


def export_register_xlsx(db: Session, user: dict[str, Any]) -> bytes:
    data = list_register(db, user)
    items = list(reversed(data["items"]))  # как в журнале: старые сверху
    wb = Workbook()
    ws = wb.active
    ws.title = "Входной контроль"
    header_fill = PatternFill("solid", fgColor="B4C6E7")
    header_font = Font(bold=True, size=11)
    thin = Border(
        left=Side(style="thin", color="B0B7C3"),
        right=Side(style="thin", color="B0B7C3"),
        top=Side(style="thin", color="B0B7C3"),
        bottom=Side(style="thin", color="B0B7C3"),
    )
    for col, title in enumerate(REGISTER_COLUMNS, start=1):
        cell = ws.cell(1, col, title)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = thin
        cell.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 36

    for i, item in enumerate(items, start=1):
        entry_date = ""
        if item.get("date"):
            try:
                entry_date = datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y")
            except ValueError:
                entry_date = str(item["date"])[:10]
        values = [
            i,
            item.get("supplier_name") or "",
            item.get("invoice_no") or "",
            item.get("part_name") or "",
            item.get("part_number") or "",
            item.get("drawing_spec") or "",
            item.get("reject_qty") or "",
            item.get("ncr_refs") or "",
            item.get("invoice_qty") or "",
            item.get("actual_qty") or "",
            item.get("transfer_qty") or "",
            item.get("hold_qty") or "",
            item.get("has_certificate") or "",
            item.get("project") or "",
            entry_date,
            item.get("inspector_name") or "",
            item.get("register_status") or "",
            item.get("transfer_sheet_no") or "",
            item.get("comment") or "",
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(i + 1, col, value)
            cell.border = thin
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    widths = [5, 22, 18, 28, 16, 22, 10, 18, 12, 12, 12, 12, 10, 12, 12, 18, 12, 18, 28]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.auto_filter.ref = f"A1:S{max(1, len(items) + 1)}"
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
