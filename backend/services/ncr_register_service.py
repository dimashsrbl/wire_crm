"""Единый регистр NCR: старый журнал из Excel + NCR из системы (правки — ОТК)."""

from __future__ import annotations

import io
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from backend.config import ROOT_DIR
from backend.models.orm import (
    DevconRequest,
    EcpRequest,
    MrRequest,
    NcrNumberSeq,
    NcrRegisterEntry,
    NcrReport,
    ReworkRequest,
    User,
)
from backend.services import ncr_service as ncr_svc
from backend.user_names import user_name_fields

REGISTER_STATUS_LABELS = ncr_svc.STATUS_LABELS

# Исходный журнал ОТК — из него разово подтягиваются старые NCR.
REGISTER_TEMPLATE_PATH = ROOT_DIR / "data" / "docs" / "NCR Register.xlsm"
LEGACY_YEAR_YY = "26"

# Колонки регистра — один в один как в журнале ОТК.
REGISTER_COLUMNS = (
    "№",
    "Дата / Date",
    "NCR",
    "Продукт",
    "Деталь / Part No",
    "Серийный номер",
    "Несоответствие",
    "Причина / Root Cause",
    "Наименование поставщика / Supplier",
    "Решение / Disposition",
    "№ документа по решению / Doc number",
    "Статус / Status",
)

# Статусы регистра с описанием по форме (лист-справочник журнала).
REGISTER_STATUSES = (
    ("Открыто", "Зафиксировано в Разделе 1 и 2."),
    ("Изоляция", "Детали перемещены в карантин (Раздел 3)."),
    ("Анализ", "Проводится поиск причин (Раздел 4.1)."),
    ("Исправление", "Выполняются КД или переделка (Раздел 4.2)."),
    ("Проверка", "Оценка результативности (Раздел 6)."),
    ("Закрыто", "Запрошенные действия завершены (Раздел 5)."),
    ("Внешний", "Внешний NCR (legacy; новые идут по общему маршруту)."),
    ("Аннулировано", "Ошибка регистрации."),
)
_STATUS_SET = {name for name, _ in REGISTER_STATUSES}

DISPOSITIONS = ("REWORK", "CON", "DEV", "ECP", "MR", "SCRAP")

# Статус NCR в системе → статус строки регистра.
CRM_STATUS_TO_REGISTER = {
    "tech_assign": "Открыто",
    "tech_work": "Анализ",
    "otk_close": "Проверка",
    "closed": "Закрыто",
    "external": "Внешний",
}

# Решения из п.4.2 карточки NCR в порядке формы: флаг, номер документа, код.
_CRM_DISPOSITIONS = (
    ("disp_concession", "disp_concession_doc", "CON"),
    ("disp_rework", "disp_rework_doc", "REWORK"),
    ("disp_scrap", "disp_scrap_doc", "SCRAP"),
    ("disp_mfg", "disp_mfg_doc", "MR"),
    ("disp_ecp", "disp_ecp_doc", "ECP"),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def can_access_ncr_register(db: Session, user: dict[str, Any]) -> bool:
    """Просмотр регистра NCR — все активные сотрудники."""
    return ncr_svc.can_access_ncr_nav(db, user)


def can_edit_ncr_register(db: Session, user: dict[str, Any]) -> bool:
    """Редактирование регистра NCR — только ОТК и admin/management."""
    if user.get("role") in {"admin", "management"}:
        return True
    try:
        uid = uuid.UUID(user["id"])
    except Exception:
        return False
    return ncr_svc.is_otk_user_id(db, uid)


def require_ncr_register_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access_ncr_register(db, user):
        raise HTTPException(status_code=403, detail="Регистр NCR недоступен")


def require_ncr_register_edit(db: Session, user: dict[str, Any]) -> None:
    if not can_edit_ncr_register(db, user):
        raise HTTPException(status_code=403, detail="Редактирование регистра NCR доступно сотрудникам ОТК")


def _suffix_numeric(suffix: str | None) -> int:
    digits = re.sub(r"\D", "", (suffix or "").strip())
    if not digits:
        return 0
    try:
        return int(digits)
    except ValueError:
        return 0


def sync_ncr_number_seq(db: Session, year_yy: str | None = None) -> None:
    """Синхронизировать счётчик с max(number_suffix) в ncr_reports."""
    years: set[str]
    if year_yy:
        years = {year_yy.zfill(2)[-2:]}
    else:
        years = {yy for (yy,) in db.execute(select(NcrReport.year_yy).distinct()).all() if yy}
        years.add(datetime.now(timezone.utc).strftime("%y"))

    for yy in years:
        max_n = 0
        for raw in db.scalars(select(NcrReport.number_suffix).where(NcrReport.year_yy == yy)).all():
            max_n = max(max_n, _suffix_numeric(raw))
        seq = db.get(NcrNumberSeq, yy)
        if seq is None:
            if max_n > 0:
                db.add(NcrNumberSeq(year_yy=yy, last_number=max_n))
        elif max_n > int(seq.last_number or 0):
            seq.last_number = max_n
    db.flush()


def bump_ncr_number_seq(db: Session, year_yy: str, suffix: str) -> None:
    value = _suffix_numeric(suffix)
    if value <= 0:
        return
    yy = year_yy.zfill(2)[-2:]
    seq = db.scalar(select(NcrNumberSeq).where(NcrNumberSeq.year_yy == yy).with_for_update())
    if seq is None:
        db.add(NcrNumberSeq(year_yy=yy, last_number=value))
        db.flush()
        return
    if value > int(seq.last_number or 0):
        seq.last_number = value
        db.flush()


def peek_next_ncr_suffix(db: Session, year_yy: str) -> str:
    """Следующий номер без резервирования (для формы и регистра)."""
    yy = year_yy.zfill(2)[-2:]
    sync_ncr_number_seq(db, yy)
    seq = db.get(NcrNumberSeq, yy)
    next_n = int(seq.last_number or 0) + 1 if seq else 1
    return f"{next_n:05d}"


def next_ncr_suffix(db: Session, year_yy: str) -> str:
    """Выделить следующий номер NCR для года."""
    yy = year_yy.zfill(2)[-2:]
    sync_ncr_number_seq(db, yy)
    for _ in range(5):
        seq = db.scalar(select(NcrNumberSeq).where(NcrNumberSeq.year_yy == yy).with_for_update())
        if seq is None:
            try:
                with db.begin_nested():
                    db.add(NcrNumberSeq(year_yy=yy, last_number=0))
                    db.flush()
            except Exception:
                continue
            continue
        seq.last_number += 1
        db.flush()
        return f"{int(seq.last_number):05d}"
    raise HTTPException(status_code=500, detail="Не удалось выделить номер NCR")


def _short(user: User | None) -> str:
    if not user:
        return ""
    names = user_name_fields(user)
    return names["short_name"] or user.display_name or ""


def normalize_register_number(raw: Any) -> str:
    """«NCR-00001», «WT-NCR-26-00091», 91 → «00091» (последняя группа цифр)."""
    groups = re.findall(r"\d+", str(raw or ""))
    if not groups:
        return ""
    digits = groups[-1].lstrip("0") or "0"
    return digits.zfill(5) if len(digits) <= 5 else digits


def legacy_display_number(number: str) -> str:
    return f"NCR-{number}" if number else ""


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
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _normalize_status(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    for name in _STATUS_SET:
        if name.lower() == text.lower():
            return name
    return text[:32]


def _normalize_disposition(raw: str) -> str:
    text = (raw or "").strip().upper()
    if not text:
        return ""
    parts = [p.strip() for p in re.split(r"[,/;]+", text) if p.strip()]
    known = [p for p in parts if p in DISPOSITIONS]
    return ", ".join(known) if known else text[:64]


def _crm_disposition(row: NcrReport) -> tuple[str, str]:
    """Решение и номера документов по п.4.2 карточки NCR."""
    codes: list[str] = []
    docs: list[str] = []
    for flag, doc_field, code in _CRM_DISPOSITIONS:
        if getattr(row, flag, None) != "yes":
            continue
        codes.append(code)
        doc = (getattr(row, doc_field, None) or "").strip()
        if doc and doc not in docs:
            docs.append(doc)
    return ", ".join(codes), ", ".join(docs)


def _apply_ncr_to_entry(entry: NcrRegisterEntry, row: NcrReport) -> bool:
    """Обновить строку регистра из карточки NCR. Данные журнала не затираем пустыми полями."""
    before = (
        entry.ncr_id,
        entry.entry_date,
        entry.product_name,
        entry.part_name,
        entry.serial_number,
        entry.nonconformity,
        entry.root_cause,
        entry.supplier_name,
        entry.disposition,
        entry.doc_number,
        entry.register_status,
    )
    entry.ncr_id = row.id
    if entry.entry_date is None and row.created_at:
        entry.entry_date = row.created_at.date()
    # Наименование NCR (part_name) всегда из названия детали карточки — даже если раньше
    # в журнале лежал только Part No (иначе поиск по «lighting» не находит).
    title = (row.product_name or "").strip() or (row.part_number or "").strip()
    if title:
        entry.part_name = title
    for field, value in (
        ("product_name", row.project_name),
        ("serial_number", row.serial_number),
        ("nonconformity", row.description),
        ("root_cause", row.root_cause_analysis),
        ("supplier_name", getattr(row, "supplier_name", None) or ""),
    ):
        text = (value or "").strip()
        if text:
            setattr(entry, field, text)
    disposition, docs = _crm_disposition(row)
    if disposition:
        entry.disposition = disposition
    if docs:
        entry.doc_number = docs[:128]
    # Статус регистра всегда тянем из CRM для связанных карточек
    # (раньше «Открыто» не переписывалось на Анализ/Проверка/Закрыто).
    derived_status = CRM_STATUS_TO_REGISTER.get(row.status)
    if derived_status:
        entry.register_status = derived_status
    after = (
        entry.ncr_id,
        entry.entry_date,
        entry.product_name,
        entry.part_name,
        entry.serial_number,
        entry.nonconformity,
        entry.root_cause,
        entry.supplier_name,
        entry.disposition,
        entry.doc_number,
        entry.register_status,
    )
    if before != after:
        entry.updated_at = _now()
        return True
    return False


def sync_register_from_ncr(db: Session, row: NcrReport) -> NcrRegisterEntry | None:
    """Создать/обновить строку регистра по карточке NCR из системы."""
    yy = (row.year_yy or datetime.now(timezone.utc).strftime("%y")).zfill(2)[-2:]
    number = normalize_register_number(row.number_suffix or row.display_number)
    entry = db.scalar(select(NcrRegisterEntry).where(NcrRegisterEntry.ncr_id == row.id))
    if not number:
        if entry is None:
            return None
        updated = _apply_ncr_to_entry(entry, row)
        db.flush()
        entry._sync_changed = updated  # type: ignore[attr-defined]
        return entry
    created = False
    if entry is None:
        entry = db.scalar(
            select(NcrRegisterEntry).where(
                NcrRegisterEntry.year_yy == yy, NcrRegisterEntry.number == number
            )
        )
    if entry is None:
        entry = NcrRegisterEntry(year_yy=yy, number=number, from_import=False)
        db.add(entry)
        created = True
    entry.year_yy = yy
    entry.number = number
    updated = _apply_ncr_to_entry(entry, row)
    db.flush()
    entry._sync_changed = created or updated  # type: ignore[attr-defined]
    return entry


def _import_legacy_journal(db: Session) -> int:
    """Разовый импорт старого журнала ОТК (строки без карточек в системе)."""
    path = REGISTER_TEMPLATE_PATH
    if not path.exists():
        return 0
    wb = load_workbook(path, data_only=True)
    ws = wb["NCR"] if "NCR" in wb.sheetnames else wb.active
    added = 0
    for r in range(2, (ws.max_row or 1) + 1):
        number = normalize_register_number(ws.cell(r, 3).value)
        if not number:
            continue
        entry_date = _parse_excel_date(ws.cell(r, 2).value)
        yy = f"{entry_date.year % 100:02d}" if entry_date else LEGACY_YEAR_YY
        exists = db.scalar(
            select(NcrRegisterEntry.id).where(
                NcrRegisterEntry.year_yy == yy, NcrRegisterEntry.number == number
            )
        )
        if exists:
            continue
        db.add(
            NcrRegisterEntry(
                year_yy=yy,
                number=number,
                entry_date=entry_date,
                product_name=_cell_str(ws.cell(r, 4).value),
                part_name=_cell_str(ws.cell(r, 5).value),
                serial_number=_cell_str(ws.cell(r, 6).value),
                nonconformity=_cell_str(ws.cell(r, 7).value),
                root_cause=_cell_str(ws.cell(r, 8).value),
                supplier_name=_cell_str(ws.cell(r, 9).value)[:256],
                disposition=_normalize_disposition(_cell_str(ws.cell(r, 10).value)),
                doc_number=_cell_str(ws.cell(r, 11).value)[:128],
                register_status=_normalize_status(_cell_str(ws.cell(r, 12).value)),
                comment=_cell_str(ws.cell(r, 13).value),
                from_import=True,
            )
        )
        added += 1
    db.flush()
    return added


def ensure_register(db: Session) -> None:
    """Идемпотентно: дотянуть старый журнал + все карточки NCR из системы."""
    changed = _import_legacy_journal(db) > 0
    rows = db.scalars(
        select(NcrReport).options(
            joinedload(NcrReport.creator),
            joinedload(NcrReport.tech_assignee),
        )
    ).unique().all()
    for row in rows:
        entry = sync_register_from_ncr(db, row)
        if entry is not None and getattr(entry, "_sync_changed", False):
            changed = True
    if changed:
        db.commit()


def _form_link(code: str, form_id: uuid.UUID, number: str, href_prefix: str) -> dict[str, Any]:
    num = (number or "").strip()
    return {
        "code": code,
        "id": str(form_id),
        "number": num,
        "href": f"#{href_prefix}/{form_id}",
    }


def _links_by_ncr_id(db: Session, ncr_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Связанные формы (RW/MR/ECP/DEV-CON) по ncr_id."""
    out: dict[uuid.UUID, list[dict[str, Any]]] = {nid: [] for nid in ncr_ids}
    if not ncr_ids:
        return out

    for row in db.scalars(select(ReworkRequest).where(ReworkRequest.ncr_id.in_(ncr_ids))).all():
        if row.ncr_id in out:
            out[row.ncr_id].append(_form_link("REWORK", row.id, row.number or "", "rw"))

    for row in db.scalars(select(MrRequest).where(MrRequest.ncr_id.in_(ncr_ids))).all():
        if row.ncr_id in out:
            out[row.ncr_id].append(_form_link("MR", row.id, row.number or "", "mr"))

    for row in db.scalars(select(EcpRequest).where(EcpRequest.ncr_id.in_(ncr_ids))).all():
        if row.ncr_id in out:
            out[row.ncr_id].append(_form_link("ECP", row.id, row.number or "", "ecp"))

    for row in db.scalars(select(DevconRequest).where(DevconRequest.ncr_id.in_(ncr_ids))).all():
        if row.ncr_id in out:
            # CON / DEV в журнале — оба ведут на DEV-CON
            out[row.ncr_id].append(_form_link("CON", row.id, row.number or "", "devcon"))
            out[row.ncr_id].append(_form_link("DEV", row.id, row.number or "", "devcon"))

    return out


def _lookup_forms_by_numbers(db: Session, numbers: set[str]) -> dict[str, dict[str, Any]]:
    """Номер документа (upper) → ссылка на форму."""
    index: dict[str, dict[str, Any]] = {}
    wanted = {n.strip().upper() for n in numbers if (n or "").strip()}
    if not wanted:
        return index

    def put(link: dict[str, Any]) -> None:
        num = (link.get("number") or "").strip().upper()
        if num in wanted and num not in index:
            index[num] = link

    for rid, number in db.execute(
        select(ReworkRequest.id, ReworkRequest.number).where(ReworkRequest.number.in_(wanted))
    ).all():
        put(_form_link("REWORK", rid, number or "", "rw"))
    for rid, number in db.execute(
        select(MrRequest.id, MrRequest.number).where(MrRequest.number.in_(wanted))
    ).all():
        put(_form_link("MR", rid, number or "", "mr"))
    for rid, number in db.execute(
        select(EcpRequest.id, EcpRequest.number).where(EcpRequest.number.in_(wanted))
    ).all():
        put(_form_link("ECP", rid, number or "", "ecp"))
    for rid, number in db.execute(
        select(DevconRequest.id, DevconRequest.number).where(DevconRequest.number.in_(wanted))
    ).all():
        link = _form_link("DEV", rid, number or "", "devcon")
        put(link)
        put({**link, "code": "CON"})
    return index


def _attach_form_links(
    db: Session,
    items: list[dict[str, Any]],
    *,
    by_ncr: dict[uuid.UUID, list[dict[str, Any]]],
) -> None:
    pending_numbers: set[str] = set()
    for item in items:
        for token in re.split(r"[,;/]+", item.get("doc_number") or ""):
            num = token.strip().upper()
            if num:
                pending_numbers.add(num)
    by_number = _lookup_forms_by_numbers(db, pending_numbers)

    for item in items:
        links: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()

        def add(link: dict[str, Any] | None) -> None:
            if not link:
                return
            key = (link.get("code") or "", link.get("id") or "")
            if key in seen:
                return
            seen.add(key)
            links.append(link)

        ncr_raw = item.get("ncr_id")
        if ncr_raw:
            try:
                for link in by_ncr.get(uuid.UUID(str(ncr_raw)), []):
                    add(link)
            except (TypeError, ValueError):
                pass

        for token in re.split(r"[,;/]+", item.get("doc_number") or ""):
            num = token.strip().upper()
            if not num:
                continue
            hit = by_number.get(num)
            if hit:
                add(hit)

        item["form_links"] = links


def _entry_dict(entry: NcrRegisterEntry, *, can_edit: bool = False) -> dict[str, Any]:
    row = entry.ncr
    # Наименование NCR: из живой карточки (название детали), иначе из строки регистра / legacy
    ncr_title = ""
    ncr_kind = None
    if row is not None:
        ncr_title = (row.product_name or "").strip() or (row.part_number or "").strip()
        ncr_kind = (getattr(row, "ncr_kind", None) or "internal").strip().lower()
    part_display = ncr_title or (entry.part_name or "")
    return {
        "id": str(entry.id),
        "year_yy": entry.year_yy,
        "number": entry.number,
        "display_number": (row.display_number if row else legacy_display_number(entry.number)),
        "date": entry.entry_date.isoformat() if entry.entry_date else None,
        "product_name": entry.product_name or "",
        "part_name": part_display,
        "ncr_title": part_display,
        "ncr_kind": ncr_kind,  # internal | external | None (legacy журнал)
        "serial_number": entry.serial_number or "",
        "nonconformity": entry.nonconformity or "",
        "root_cause": entry.root_cause or "",
        "supplier_name": entry.supplier_name or "",
        "disposition": entry.disposition or "",
        "doc_number": entry.doc_number or "",
        "register_status": entry.register_status or "",
        "comment": entry.comment or "",
        "ncr_id": str(entry.ncr_id) if entry.ncr_id else None,
        "crm_status": row.status if row else None,
        "crm_status_label": REGISTER_STATUS_LABELS.get(row.status, row.status) if row else None,
        "initiator": _short(row.creator) if row else "",
        "from_import": bool(entry.from_import),
        "can_edit": can_edit,
        "form_links": [],
    }


def list_register(
    db: Session,
    user: dict[str, Any],
    *,
    q: str | None = None,
    status: str | None = None,
    year_yy: str | None = None,
) -> dict[str, Any]:
    require_ncr_register_access(db, user)
    can_edit = can_edit_ncr_register(db, user)
    sync_ncr_number_seq(db)
    ensure_register(db)
    yy_current = datetime.now(timezone.utc).strftime("%y")

    stmt = select(NcrRegisterEntry).options(
        joinedload(NcrRegisterEntry.ncr).joinedload(NcrReport.creator)
    )
    if status:
        stmt = stmt.where(NcrRegisterEntry.register_status == status.strip())
    if year_yy:
        stmt = stmt.where(NcrRegisterEntry.year_yy == year_yy.strip()[-2:])
    entries = db.scalars(stmt).unique().all()
    entries = sorted(entries, key=lambda e: (e.year_yy, _suffix_numeric(e.number)), reverse=True)
    items = [_entry_dict(e, can_edit=can_edit) for e in entries]

    ncr_ids = [e.ncr_id for e in entries if e.ncr_id]
    by_ncr = _links_by_ncr_id(db, ncr_ids)
    _attach_form_links(db, items, by_ncr=by_ncr)

    needle = (q or "").strip().lower()
    if needle:
        items = [
            i
            for i in items
            if needle in (i["display_number"] or "").lower()
            or needle in (i["product_name"] or "").lower()
            or needle in (i["part_name"] or "").lower()
            or needle in (i["serial_number"] or "").lower()
            or needle in (i["nonconformity"] or "").lower()
            or needle in (i["root_cause"] or "").lower()
            or needle in (i["supplier_name"] or "").lower()
            or needle in (i["doc_number"] or "").lower()
            or needle in (i["comment"] or "").lower()
        ]
    for idx, item in enumerate(items, start=1):
        item["row_no"] = idx

    next_suffix = peek_next_ncr_suffix(db, yy_current)
    seq_row = db.get(NcrNumberSeq, yy_current)
    last_suffix = f"{int(seq_row.last_number):05d}" if seq_row and seq_row.last_number else None

    return {
        "items": items,
        "columns": list(REGISTER_COLUMNS),
        "statuses": [{"name": n, "description": d} for n, d in REGISTER_STATUSES],
        "dispositions": list(DISPOSITIONS),
        "can_edit_register": can_edit,
        "can_export": True,
        "year_yy": yy_current,
        "next_number_suffix": next_suffix,
        "next_display_number": ncr_svc._display_number(yy_current, next_suffix),
        "last_number_suffix": last_suffix,
        "last_display_number": (
            ncr_svc._display_number(yy_current, last_suffix) if last_suffix else None
        ),
        "in_system": sum(1 for i in items if i["ncr_id"]),
        "legacy": sum(1 for i in items if not i["ncr_id"]),
        "total": len(items),
        "status_labels": REGISTER_STATUS_LABELS,
    }


_TEXT_FIELDS = {
    "product_name": None,
    "part_name": None,
    "serial_number": None,
    "nonconformity": None,
    "root_cause": None,
    "supplier_name": 256,
    "doc_number": 128,
    "comment": None,
}


def update_register_row(
    db: Session, user: dict[str, Any], entry_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, Any]:
    require_ncr_register_edit(db, user)
    entry = db.get(NcrRegisterEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Строка регистра не найдена")

    for field, limit in _TEXT_FIELDS.items():
        if field not in payload:
            continue
        text = str(payload.get(field) or "").strip()
        setattr(entry, field, text[:limit] if limit else text)
    if "disposition" in payload:
        entry.disposition = _normalize_disposition(str(payload.get("disposition") or ""))
    if "register_status" in payload:
        raw = str(payload.get("register_status") or "").strip()
        if raw and raw not in _STATUS_SET:
            raise HTTPException(status_code=400, detail="Некорректный статус регистра")
        entry.register_status = raw or None
    if "entry_date" in payload:
        raw = str(payload.get("entry_date") or "").strip()
        entry.entry_date = _parse_excel_date(raw) if raw else None
    entry.updated_at = _now()
    db.commit()
    db.refresh(entry)
    return _entry_dict(entry, can_edit=True)


def export_register_xlsx(db: Session, user: dict[str, Any]) -> bytes:
    """Excel в том же виде, что и журнал ОТК: те же 13 колонок и оформление."""
    data = list_register(db, user)
    items = data["items"]

    wb = Workbook()
    ws = wb.active
    ws.title = "NCR"
    header_fill = PatternFill("solid", fgColor="B4C6E7")
    header_font = Font(bold=True, size=12)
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
    ws.row_dimensions[1].height = 42.75

    for i, item in enumerate(items, start=1):
        entry_date = ""
        if item.get("date"):
            try:
                entry_date = datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y")
            except ValueError:
                entry_date = str(item["date"])[:10]
        values = [
            i,
            entry_date,
            item.get("display_number") or "",
            item.get("product_name") or "",
            item.get("part_name") or "",
            item.get("serial_number") or "",
            item.get("nonconformity") or "",
            item.get("root_cause") or "",
            item.get("supplier_name") or "",
            item.get("disposition") or "",
            item.get("doc_number") or "",
            item.get("register_status") or "",
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(i + 1, col, value)
            cell.border = thin
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    widths = [4.7, 14.1, 13.7, 22.6, 51.0, 20.0, 55.6, 30.9, 39.9, 26.6, 29.6, 19.7]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.auto_filter.ref = f"A1:L{max(1, len(items) + 1)}"
    ws.freeze_panes = "A2"

    # Лист-справочник как в исходном журнале: статусы и допустимые решения.
    ws2 = wb.create_sheet("Справочник")
    ws2["A1"] = "Название статуса"
    ws2["B1"] = "Описание по форме"
    ws2["D1"] = "Решение / Disposition"
    for row_idx, (name, description) in enumerate(REGISTER_STATUSES, start=2):
        ws2.cell(row_idx, 1, name)
        ws2.cell(row_idx, 2, description)
    for row_idx, code in enumerate(DISPOSITIONS, start=2):
        ws2.cell(row_idx, 4, code)
    ws2.column_dimensions["A"].width = 16
    ws2.column_dimensions["B"].width = 45
    ws2.column_dimensions["D"].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
