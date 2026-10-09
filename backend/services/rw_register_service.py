"""Регистр Rework — журнал для технологов (импорт Excel + автозаполнение из CRM)."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from io import BytesIO
from typing import Any

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.config import ROOT_DIR
from backend.models.orm import NcrReport, ReworkNumberSeq, ReworkRegisterEntry, ReworkRequest, User
from backend.access import is_workshop_head
from backend.services import ncr_service as ncr_svc
from backend.user_names import format_short_name, user_name_fields

REGISTER_TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "Register Rework.xlsm"

REGISTER_STATUSES = (
    "Выполнено",
    "В процессе",
    "Брак / Отход",
    "Ожидание запчастей",
    "На проверке ОТК",
)

_STATUS_SET = set(REGISTER_STATUSES)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def display_rw_number(number: str | None) -> str:
    digits = normalize_register_number(number, allow_legacy=True)
    return f"R-{digits}" if digits else (number or "")


def normalize_register_number(raw: str | None, *, allow_legacy: bool = False) -> str:
    s = (raw or "").strip().upper().replace(" ", "")
    if not s:
        return ""
    if s.startswith("R-"):
        s = s[2:]
    elif s.startswith("R") and len(s) > 1 and s[1:].replace("-", "").isdigit():
        s = s[1:].lstrip("-")
    if allow_legacy:
        m = re.search(r"(?:RW-)?(?:\d{4}-)?(\d+)$", s, flags=re.I)
        if m:
            return m.group(1).zfill(5)
    digits = re.sub(r"\D", "", s)
    if not digits:
        return ""
    return digits.zfill(5) if len(digits) <= 5 else digits


def can_access_rw_register(db: Session, user: dict[str, Any]) -> bool:
    """Каталог проектов и регистр Rework: технологи, ОТК, начальник цеха, admin."""
    if user.get("role") in {"admin", "management"}:
        return True
    if is_workshop_head(db, user):
        return True
    try:
        uid = uuid.UUID(user["id"])
    except Exception:
        return False
    return ncr_svc.is_tech_user_id(db, uid) or ncr_svc.is_otk_user_id(db, uid)


def require_rw_register_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access_rw_register(db, user):
        raise HTTPException(status_code=403, detail="Доступно технологам, ОТК и начальнику цеха")


def _seq_row(db: Session) -> ReworkNumberSeq:
    row = db.scalar(select(ReworkNumberSeq).where(ReworkNumberSeq.id == 1).with_for_update())
    if row is None:
        row = ReworkNumberSeq(id=1, last_number=0)
        db.add(row)
        db.flush()
    return row


def bump_number_seq(db: Session, number: str) -> None:
    digits = normalize_register_number(number, allow_legacy=True)
    if not digits or not digits.isdigit():
        return
    value = int(digits)
    seq = _seq_row(db)
    if value > int(seq.last_number or 0):
        seq.last_number = value
        db.flush()


def next_register_number(db: Session) -> str:
    """Выделить следующий R-номер (00036…)."""
    seq = _seq_row(db)
    # на всякий случай — не ниже max в таблице
    max_existing = 0
    for raw in db.scalars(select(ReworkRegisterEntry.number)).all():
        d = normalize_register_number(raw)
        if d.isdigit():
            max_existing = max(max_existing, int(d))
    for raw in db.scalars(select(ReworkRequest.number)).all():
        d = normalize_register_number(raw, allow_legacy=True)
        if d.isdigit():
            max_existing = max(max_existing, int(d))
    base = max(int(seq.last_number or 0), max_existing)
    seq.last_number = base + 1
    db.flush()
    return f"{seq.last_number:05d}"


def format_rw_number(digits: str) -> str:
    d = normalize_register_number(digits, allow_legacy=True)
    return f"R-{d}" if d else digits


def _entry_dict(row: ReworkRegisterEntry) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "number": row.number,
        "display_number": display_rw_number(row.number),
        "entry_date": row.entry_date.isoformat() if row.entry_date else None,
        "product_name": row.product_name or "",
        "drawing_no": row.drawing_no or "",
        "rev": row.rev or "",
        "batch_serial": row.batch_serial or "",
        "ncr_no": row.ncr_no or "",
        "ecp_no": row.ecp_no or "",
        "defect_reason": row.defect_reason or "",
        "works_done": row.works_done or "",
        "executor_name": row.executor_name or "",
        "controller_name": row.controller_name or "",
        "register_status": row.register_status or "",
        "site_code": row.site_code or "",
        "rework_id": str(row.rework_id) if row.rework_id else None,
        "from_import": bool(row.from_import),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_register(db: Session, user: dict[str, Any], *, q: str | None = None, status: str | None = None) -> dict[str, Any]:
    require_rw_register_access(db, user)
    ensure_imported(db)
    stmt = select(ReworkRegisterEntry).order_by(ReworkRegisterEntry.number.asc())
    if status:
        stmt = stmt.where(ReworkRegisterEntry.register_status == status.strip())
    rows = db.scalars(stmt).all()
    items = [_entry_dict(r) for r in rows]
    needle = (q or "").strip().lower()
    if needle:
        items = [
            i
            for i in items
            if needle in i["display_number"].lower()
            or needle in (i["product_name"] or "").lower()
            or needle in (i["drawing_no"] or "").lower()
            or needle in (i["defect_reason"] or "").lower()
            or needle in (i["ncr_no"] or "").lower()
            or needle in (i["executor_name"] or "").lower()
            or needle in (i["register_status"] or "").lower()
        ]
    for idx, item in enumerate(items, start=1):
        item["row_no"] = idx
        item["can_edit"] = True
    return {
        "items": items,
        "statuses": list(REGISTER_STATUSES),
        "can_export": True,
    }


def update_register_row(
    db: Session, user: dict[str, Any], entry_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    require_rw_register_access(db, user)
    row = db.get(ReworkRegisterEntry, entry_id)
    if not row:
        raise HTTPException(status_code=404, detail="Запись регистра не найдена")

    if "register_status" in payload:
        st = (payload.get("register_status") or "").strip()
        if st and st not in _STATUS_SET:
            raise HTTPException(status_code=400, detail="Некорректный статус регистра")
        row.register_status = st or None
    if "defect_reason" in payload:
        row.defect_reason = (payload.get("defect_reason") or "").strip()
    if "works_done" in payload:
        row.works_done = (payload.get("works_done") or "").strip()
    if "executor_name" in payload:
        row.executor_name = (payload.get("executor_name") or "").strip()[:256]
    if "controller_name" in payload:
        row.controller_name = (payload.get("controller_name") or "").strip()[:256]
    if "product_name" in payload:
        row.product_name = (payload.get("product_name") or "").strip()
    if "drawing_no" in payload:
        row.drawing_no = (payload.get("drawing_no") or "").strip()
    if "rev" in payload:
        row.rev = (payload.get("rev") or "").strip()[:128]
    if "batch_serial" in payload:
        row.batch_serial = (payload.get("batch_serial") or "").strip()
    if "ncr_no" in payload:
        row.ncr_no = (payload.get("ncr_no") or "").strip()[:256]
    if "ecp_no" in payload:
        row.ecp_no = (payload.get("ecp_no") or "").strip()[:128]

    # Если связан с CRM Rework — синхронизируем причину/работы обратно в документ.
    if row.rework_id and ("defect_reason" in payload or "works_done" in payload):
        rw = db.get(ReworkRequest, row.rework_id)
        if rw:
            if "defect_reason" in payload:
                rw.reason = row.defect_reason
            if "works_done" in payload:
                rw.what_to_change = row.works_done
            rw.updated_at = _now()

    row.updated_at = _now()
    db.commit()
    db.refresh(row)
    return _entry_dict(row)


def _drawings_from_rw(rw: ReworkRequest) -> tuple[str, str]:
    drawings: list[str] = []
    revs: list[str] = []
    for ln in rw.lines or []:
        d = (ln.assembly_drawing or "").strip()
        r = (ln.assembly_rev or "").strip()
        if d:
            drawings.append(d)
        if r:
            revs.append(r)
    return "\n".join(dict.fromkeys(drawings)), "\n".join(dict.fromkeys(revs))


def sync_register_from_rw(db: Session, rw: ReworkRequest) -> ReworkRegisterEntry:
    """Создать/обновить строку регистра по CRM Rework."""
    digits = normalize_register_number(rw.number, allow_legacy=True)
    if not digits:
        digits = next_register_number(db)
        rw.number = format_rw_number(digits)

    entry = db.scalar(select(ReworkRegisterEntry).where(ReworkRegisterEntry.rework_id == rw.id))
    if entry is None:
        entry = db.scalar(select(ReworkRegisterEntry).where(ReworkRegisterEntry.number == digits))
    if entry is None:
        entry = ReworkRegisterEntry(number=digits, from_import=False)
        db.add(entry)

    entry.rework_id = rw.id
    entry.number = digits
    entry.entry_date = rw.form_date or (rw.created_at.date() if rw.created_at else date.today())
    entry.product_name = (rw.product_number or "").strip()
    drawing, rev = _drawings_from_rw(rw)
    if drawing:
        entry.drawing_no = drawing
    if rev:
        entry.rev = rev
    # NCR
    if rw.ncr_id:
        ncr = db.get(NcrReport, rw.ncr_id)
        if ncr:
            entry.ncr_no = ncr.display_number or entry.ncr_no
    elif (rw.reference_document or "").upper().find("NCR") >= 0 and not entry.ncr_no:
        entry.ncr_no = rw.reference_document or ""
    if rw.reason:
        entry.defect_reason = rw.reason
    if rw.what_to_change:
        entry.works_done = rw.what_to_change
    entry.executor_name = (rw.initiator_short_name or _short(rw.creator) or entry.executor_name).strip()
    if rw.qc_engineer:
        entry.controller_name = _short(rw.qc_engineer)
    if not entry.register_status:
        entry.register_status = "В процессе" if rw.status != "closed" else "Выполнено"
    elif rw.status == "closed" and entry.register_status == "В процессе":
        entry.register_status = "Выполнено"
    entry.updated_at = _now()
    bump_number_seq(db, digits)
    db.flush()
    return entry


def ensure_imported(db: Session) -> None:
    """Идемпотентный импорт Register Rework.xlsm + выравнивание CRM-номеров."""
    count = db.scalar(select(ReworkRegisterEntry.id).limit(1))
    if count is not None:
        return
    _import_from_template(db)
    _relink_existing_reworks(db)
    db.commit()


def _cell_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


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
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _import_from_template(db: Session) -> None:
    path = REGISTER_TEMPLATE_PATH
    if not path.exists():
        seq = _seq_row(db)
        if seq.last_number < 35:
            seq.last_number = 35
        return

    wb = load_workbook(path, keep_vba=True, data_only=True)
    ws = wb["REW"] if "REW" in wb.sheetnames else wb.active
    max_num = 0
    for r in range(2, (ws.max_row or 1) + 1):
        raw_num = ws.cell(r, 3).value
        digits = normalize_register_number(_cell_str(raw_num))
        if not digits:
            continue
        product = _cell_str(ws.cell(r, 4).value)
        drawing = _cell_str(ws.cell(r, 5).value)
        reason = _cell_str(ws.cell(r, 10).value)
        works = _cell_str(ws.cell(r, 11).value)
        status = _cell_str(ws.cell(r, 14).value)
        # Пустой «хвост» R-00036 без данных — не импортируем.
        if not any([product, drawing, reason, works, status]):
            continue
        if status and status not in _STATUS_SET:
            # мягко: оставляем как есть, если близко
            for allowed in REGISTER_STATUSES:
                if allowed.lower() == status.lower():
                    status = allowed
                    break
            else:
                status = status[:64]
        entry = ReworkRegisterEntry(
            number=digits,
            entry_date=_parse_excel_date(ws.cell(r, 2).value),
            product_name=product,
            drawing_no=drawing,
            rev=_cell_str(ws.cell(r, 6).value)[:128],
            batch_serial=_cell_str(ws.cell(r, 7).value),
            ncr_no=_cell_str(ws.cell(r, 8).value)[:256],
            ecp_no=_cell_str(ws.cell(r, 9).value)[:128],
            defect_reason=reason,
            works_done=works,
            executor_name=_cell_str(ws.cell(r, 12).value)[:256],
            controller_name=_cell_str(ws.cell(r, 13).value)[:256],
            register_status=status or None,
            site_code=_cell_str(ws.cell(r, 15).value)[:64],
            from_import=True,
        )
        db.add(entry)
        max_num = max(max_num, int(digits))
    seq = _seq_row(db)
    if max_num > int(seq.last_number or 0):
        seq.last_number = max_num
    db.flush()


def _relink_existing_reworks(db: Session) -> None:
    """RW-2026-0002 → R-00035; RW-2026-0001 → R-00024 по смыслу Excel."""
    mapping = {
        "RW-2026-0002": "00035",
        "RW-2026-0001": "00024",
    }
    for old, digits in mapping.items():
        rw = db.scalar(select(ReworkRequest).where(ReworkRequest.number == old))
        if not rw:
            # уже перенумерован?
            continue
        clash = db.scalar(
            select(ReworkRequest).where(ReworkRequest.number == format_rw_number(digits), ReworkRequest.id != rw.id)
        )
        if clash:
            continue
        rw.number = format_rw_number(digits)
        entry = db.scalar(select(ReworkRegisterEntry).where(ReworkRegisterEntry.number == digits))
        if entry:
            entry.rework_id = rw.id
            # подтянуть актуальные поля CRM, не затирая импорт без нужды
            if rw.reason and not entry.defect_reason:
                entry.defect_reason = rw.reason
            if rw.what_to_change and not entry.works_done:
                entry.works_done = rw.what_to_change
        else:
            sync_register_from_rw(db, rw)
        bump_number_seq(db, digits)
    db.flush()


def export_register_xlsx(db: Session, user: dict[str, Any]) -> bytes:
    require_rw_register_access(db, user)
    ensure_imported(db)
    rows = db.scalars(select(ReworkRegisterEntry).order_by(ReworkRegisterEntry.number.asc())).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "REW"
    headers = [
        "№",
        "Дата",
        "REWORK",
        "Наименование изделия",
        "Обозначение / № чертежа",
        "Изд./Rev.",
        "№ партии / Серийный №",
        "№ NCR",
        "№ ECP",
        "Причина доработки (Дефект)",
        "Выполненные работы",
        "Исполнитель",
        "Контролер",
        "Статус",
        "Площадка",
    ]
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Border(
        left=Side(style="thin", color="CFD8DC"),
        right=Side(style="thin", color="CFD8DC"),
        top=Side(style="thin", color="CFD8DC"),
        bottom=Side(style="thin", color="CFD8DC"),
    )
    for col, title in enumerate(headers, start=1):
        cell = ws.cell(1, col, title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for i, row in enumerate(rows, start=1):
        values = [
            i,
            row.entry_date.strftime("%d.%m.%Y") if row.entry_date else "",
            display_rw_number(row.number),
            row.product_name or "",
            row.drawing_no or "",
            row.rev or "",
            row.batch_serial or "",
            row.ncr_no or "",
            row.ecp_no or "",
            row.defect_reason or "",
            row.works_done or "",
            row.executor_name or "",
            row.controller_name or "",
            row.register_status or "",
            row.site_code or "",
        ]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(i + 1, col, val)
            cell.border = thin
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    widths = [6, 12, 12, 22, 24, 10, 18, 16, 12, 28, 28, 16, 16, 18, 10]
    from openpyxl.utils import get_column_letter

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.auto_filter.ref = f"A1:O{max(1, len(rows) + 1)}"
    ws.freeze_panes = "A2"

    # лист статусов как в шаблоне
    ws2 = wb.create_sheet("Статусы")
    ws2["A1"] = "Статус в столбце N"
    for i, st in enumerate(REGISTER_STATUSES, start=2):
        ws2.cell(i, 1, st)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
