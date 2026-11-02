"""Паспорт изделия: ОТК заполняет, подписывает Mark-подписью, видят ОТК / руководство / admin."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from io import BytesIO
from typing import Any

from docx import Document
from docx.table import _Cell as DocxCell
from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from backend.config import ROOT_DIR
from backend.models.orm import ProductPassport, User
from backend.services import ncr_service as ncr_svc
from backend.signature_font import set_docx_cell_signature
from backend.timeutil import app_tz, fmt_date_ru
from backend.user_names import user_name_fields

DOCX_TEMPLATE = ROOT_DIR / "data" / "docs" / "Паспорт изделия.docx"

STATUS_LABELS = {
    "draft": "Черновик",
    "signed": "Подписан",
}

STAGE_KEYS = ("mk", "visual", "inprocess", "final")
STAGE_STATUS_VALUES = {"", "passed", "failed"}
STAGE_STATUS_LABELS = {
    "": "—",
    "passed": "Пройден",
    "failed": "Не пройден",
}


def _now() -> datetime:
    return datetime.now(tz=app_tz())


def _today() -> date:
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
        "job_title": (user.job_title or "").strip(),
    }


def _is_otk(db: Session, user: dict[str, Any]) -> bool:
    if not user.get("id"):
        return False
    try:
        return ncr_svc.is_otk_user_id(db, uuid.UUID(user["id"]))
    except (TypeError, ValueError):
        return False


def can_access(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    return _is_otk(db, user)


def can_access_pp_register(db: Session, user: dict[str, Any]) -> bool:
    """Регистр паспортов: ОТК, руководство, админ."""
    return can_access(db, user)


def can_create(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    return _is_otk(db, user)


def require_access(db: Session, user: dict[str, Any]) -> None:
    if not can_access(db, user):
        raise HTTPException(status_code=403, detail="Паспорт изделия доступен только ОТК и руководству")


def _next_number(db: Session) -> str:
    year = _now().year
    prefix = f"PP-{year}-"
    rows = db.scalars(select(ProductPassport.number).where(ProductPassport.number.like(f"{prefix}%"))).all()
    max_n = 0
    for num in rows:
        match = re.search(rf"^{re.escape(prefix)}(\d+)$", num or "")
        if match:
            max_n = max(max_n, int(match.group(1)))
    return f"{prefix}{max_n + 1:04d}"


def _norm_stage_status(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if text in {"passed", "pass", "ok", "пройден", "yes", "1", "true"}:
        return "passed"
    if text in {"failed", "fail", "не пройден", "no", "0", "false"}:
        return "failed"
    return ""


def _fields_from_body(body: dict[str, Any]) -> dict[str, str]:
    return {
        "product_name": _clean(body.get("product_name"), 512),
        "part_number": _clean(body.get("part_number"), 256),
        "serial_number": _clean(body.get("serial_number"), 256),
        "work_order": _clean(body.get("work_order"), 256),
        "drawing_no": _clean(body.get("drawing_no"), 256),
        "drawing_rev": _clean(body.get("drawing_rev"), 64),
        "mk_status": _norm_stage_status(body.get("mk_status")),
        "mk_protocol": _clean(body.get("mk_protocol"), 128),
        "visual_status": _norm_stage_status(body.get("visual_status")),
        "visual_protocol": _clean(body.get("visual_protocol"), 128),
        "inprocess_status": _norm_stage_status(body.get("inprocess_status")),
        "inprocess_protocol": _clean(body.get("inprocess_protocol"), 128),
        "final_status": _norm_stage_status(body.get("final_status")),
        "final_protocol": _clean(body.get("final_protocol"), 128),
        "signer_position": _clean(body.get("signer_position"), 256),
    }


def _load(db: Session, passport_id: uuid.UUID) -> ProductPassport:
    row = db.scalars(
        select(ProductPassport)
        .where(ProductPassport.id == passport_id)
        .options(joinedload(ProductPassport.creator))
    ).unique().first()
    if not row:
        raise HTTPException(status_code=404, detail="Паспорт изделия не найден")
    return row


def _dict(db: Session, user: dict[str, Any], row: ProductPassport) -> dict[str, Any]:
    uid = str(user.get("id") or "")
    editable = row.status == "draft" and (
        uid == str(row.creator_id) or user.get("role") == "admin" or _is_otk(db, user)
    )
    can_sign = editable
    can_delete = row.status == "draft" and (
        uid == str(row.creator_id) or user.get("role") == "admin"
    )
    inspector = _user_brief(row.creator)
    return {
        "id": str(row.id),
        "number": row.number,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "product_name": row.product_name or "",
        "part_number": row.part_number or "",
        "serial_number": row.serial_number or "",
        "work_order": row.work_order or "",
        "drawing_no": row.drawing_no or "",
        "drawing_rev": row.drawing_rev or "",
        "inspection_date": row.inspection_date.isoformat() if row.inspection_date else "",
        "mk_status": row.mk_status or "",
        "mk_protocol": row.mk_protocol or "",
        "visual_status": row.visual_status or "",
        "visual_protocol": row.visual_protocol or "",
        "inprocess_status": row.inprocess_status or "",
        "inprocess_protocol": row.inprocess_protocol or "",
        "final_status": row.final_status or "",
        "final_protocol": row.final_protocol or "",
        "signer_position": row.signer_position or (inspector or {}).get("job_title") or "",
        "inspector": inspector,
        "signed_at": _fmt_dt(row.signed_at),
        "closed_at": _fmt_dt(row.closed_at),
        "created_at": _fmt_dt(row.created_at),
        "updated_at": _fmt_dt(row.updated_at),
        "can_edit": editable,
        "can_sign": can_sign,
        "can_delete": can_delete,
        "stage_labels": STAGE_STATUS_LABELS,
    }


def list_passports(db: Session, user: dict[str, Any], query: str = "") -> dict[str, Any]:
    require_access(db, user)
    q = (
        select(ProductPassport)
        .options(joinedload(ProductPassport.creator))
        .order_by(ProductPassport.created_at.desc())
    )
    needle = _clean(query, 128)
    if needle:
        like = f"%{needle}%"
        q = q.where(
            or_(
                ProductPassport.number.ilike(like),
                ProductPassport.product_name.ilike(like),
                ProductPassport.part_number.ilike(like),
                ProductPassport.serial_number.ilike(like),
                ProductPassport.drawing_no.ilike(like),
                ProductPassport.work_order.ilike(like),
            )
        )
    rows = db.scalars(q.limit(1000)).unique().all()
    return {
        "can_create": can_create(db, user),
        "items": [_dict(db, user, row) for row in rows],
    }


def get_passport(db: Session, user: dict[str, Any], passport_id: uuid.UUID) -> dict[str, Any]:
    require_access(db, user)
    return _dict(db, user, _load(db, passport_id))


def create_passport(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if not can_create(db, user):
        raise HTTPException(status_code=403, detail="Паспорт изделия создаёт ОТК")
    creator = db.get(User, uuid.UUID(user["id"]))
    if not creator:
        raise HTTPException(status_code=400, detail="Пользователь не найден")
    fields = _fields_from_body(body or {})
    if not fields["signer_position"]:
        fields["signer_position"] = (creator.job_title or "").strip()[:256]
    row = ProductPassport(
        number=_next_number(db),
        status="draft",
        creator_id=creator.id,
        **fields,
    )
    db.add(row)
    db.commit()
    return get_passport(db, user, row.id)


def update_passport(
    db: Session, user: dict[str, Any], passport_id: uuid.UUID, body: dict[str, Any]
) -> dict[str, Any]:
    require_access(db, user)
    row = _load(db, passport_id)
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Подписанный паспорт нельзя менять")
    if not (
        str(row.creator_id) == str(user.get("id"))
        or user.get("role") == "admin"
        or _is_otk(db, user)
    ):
        raise HTTPException(status_code=403, detail="Нет права править")
    fields = _fields_from_body(body or {})
    for key, value in fields.items():
        setattr(row, key, value)
    row.updated_at = _now()
    db.commit()
    return get_passport(db, user, row.id)


def sign_passport(db: Session, user: dict[str, Any], passport_id: uuid.UUID) -> dict[str, Any]:
    require_access(db, user)
    row = _load(db, passport_id)
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Уже подписан")
    if not (
        str(row.creator_id) == str(user.get("id"))
        or user.get("role") == "admin"
        or _is_otk(db, user)
    ):
        raise HTTPException(status_code=403, detail="Подписывает ОТК, заполнивший паспорт")
    now = _now()
    row.status = "signed"
    row.inspection_date = now.date()
    row.signed_at = now
    row.closed_at = now
    if not (row.signer_position or "").strip():
        row.signer_position = (row.creator.job_title or "").strip()[:256] if row.creator else ""
    row.updated_at = now
    db.commit()
    return get_passport(db, user, row.id)


def delete_passport(db: Session, user: dict[str, Any], passport_id: uuid.UUID) -> dict[str, Any]:
    require_access(db, user)
    row = _load(db, passport_id)
    if row.status != "draft":
        raise HTTPException(status_code=400, detail="Удалить можно только черновик")
    if not (str(row.creator_id) == str(user.get("id")) or user.get("role") == "admin"):
        raise HTTPException(status_code=403, detail="Удалить может автор или админ")
    db.delete(row)
    db.commit()
    return {"ok": True}


def _docx_tc_cells(table, row_idx: int) -> list[DocxCell]:
    row = table.rows[row_idx]
    return [DocxCell(tc, table) for tc in row._tr.tc_lst]


def _docx_set_cell(cell: DocxCell, text: str) -> None:
    value = text or ""
    if cell.paragraphs:
        para = cell.paragraphs[0]
        if para.runs:
            para.runs[0].text = value
            for run in para.runs[1:]:
                run.text = ""
        else:
            para.add_run(value)
        for extra in cell.paragraphs[1:]:
            for run in extra.runs:
                run.text = ""
    else:
        cell.text = value


def _stage_status_text(status: str) -> str:
    if status == "passed":
        return "Пройден"
    if status == "failed":
        return "Не пройден"
    return "Пройден   /   Не пройден"


def export_docx(db: Session, user: dict[str, Any], passport_id: uuid.UUID) -> tuple[bytes, str]:
    require_access(db, user)
    row = _load(db, passport_id)
    if not DOCX_TEMPLATE.exists():
        raise HTTPException(status_code=500, detail="Шаблон паспорта изделия не найден")
    doc = Document(str(DOCX_TEMPLATE))
    inspector = _user_brief(row.creator) or {}
    full_name = inspector.get("display_name") or inspector.get("short_name") or ""
    short_name = inspector.get("short_name") or full_name
    position = (row.signer_position or inspector.get("job_title") or "").strip()
    date_s = fmt_date_ru(row.inspection_date or (row.signed_at.date() if row.signed_at else None) or _today())

    if len(doc.tables) >= 1:
        t0 = doc.tables[0]
        values = [
            (1, row.product_name or ""),
            (2, row.part_number or ""),
            (3, row.serial_number or ""),
            (4, row.work_order or ""),
            (5, row.drawing_no or ""),
            (6, row.drawing_rev or ""),
            (7, date_s if row.status == "signed" else ""),
        ]
        for ri, val in values:
            if ri < len(t0.rows):
                cells = _docx_tc_cells(t0, ri)
                if len(cells) > 1:
                    _docx_set_cell(cells[1], val)

    if len(doc.tables) >= 2:
        t1 = doc.tables[1]
        stages = [
            (2, row.mk_status, row.mk_protocol),
            (3, row.visual_status, row.visual_protocol),
            (4, row.inprocess_status, row.inprocess_protocol),
            (5, row.final_status, row.final_protocol),
        ]
        for ri, status, protocol in stages:
            if ri >= len(t1.rows):
                continue
            cells = _docx_tc_cells(t1, ri)
            if len(cells) > 1:
                _docx_set_cell(cells[1], _stage_status_text(status))
            if len(cells) > 2:
                _docx_set_cell(cells[2], protocol or "")
            if len(cells) > 3:
                if row.status == "signed" and status == "passed" and short_name:
                    set_docx_cell_signature(cells[3], short_name)
                else:
                    _docx_set_cell(cells[3], "")

    if len(doc.tables) >= 3:
        t2 = doc.tables[2]
        release = [
            (1, full_name),
            (2, position),
        ]
        for ri, val in release:
            if ri < len(t2.rows):
                cells = _docx_tc_cells(t2, ri)
                if len(cells) > 1:
                    _docx_set_cell(cells[1], val)
        if len(t2.rows) > 3:
            cells = _docx_tc_cells(t2, 3)
            if len(cells) > 1:
                if row.status == "signed" and short_name:
                    set_docx_cell_signature(cells[1], short_name)
                else:
                    _docx_set_cell(cells[1], "")
        if len(t2.rows) > 4:
            cells = _docx_tc_cells(t2, 4)
            if len(cells) > 1:
                _docx_set_cell(cells[1], date_s if row.status == "signed" else "")

    # Номер в начале документа (первый параграф «№»)
    if doc.paragraphs:
        p0 = doc.paragraphs[0]
        label = f"№ {row.number}"
        if p0.runs:
            p0.runs[0].text = label
            for run in p0.runs[1:]:
                run.text = ""
        else:
            p0.add_run(label)

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue(), f"{row.number}.docx"


REGISTER_COLUMNS = (
    "№",
    "Номер",
    "Дата",
    "Название продукции",
    "Part number",
    "Серийный номер",
    "Work Order",
    "№ чертежа",
    "Rev",
    "МК Тест",
    "Визуал",
    "Промежуточный",
    "Финальный",
    "Заполнил",
    "Должность",
    "Статус",
)


def _stage_short(status: str) -> str:
    if status == "passed":
        return "Пройден"
    if status == "failed":
        return "Не пройден"
    return ""


def list_register(db: Session, user: dict[str, Any], *, q: str | None = None) -> dict[str, Any]:
    require_access(db, user)
    rows = db.scalars(
        select(ProductPassport)
        .options(joinedload(ProductPassport.creator))
        .order_by(ProductPassport.created_at.desc())
    ).unique().all()
    items = []
    for row in rows:
        inspector = _user_brief(row.creator) or {}
        items.append(
            {
                "id": str(row.id),
                "number": row.number,
                "date": row.inspection_date.isoformat()
                if row.inspection_date
                else ((row.signed_at.date().isoformat() if row.signed_at else "") or ""),
                "product_name": row.product_name or "",
                "part_number": row.part_number or "",
                "serial_number": row.serial_number or "",
                "work_order": row.work_order or "",
                "drawing_no": row.drawing_no or "",
                "drawing_rev": row.drawing_rev or "",
                "mk_status": _stage_short(row.mk_status or ""),
                "mk_protocol": row.mk_protocol or "",
                "visual_status": _stage_short(row.visual_status or ""),
                "visual_protocol": row.visual_protocol or "",
                "inprocess_status": _stage_short(row.inprocess_status or ""),
                "inprocess_protocol": row.inprocess_protocol or "",
                "final_status": _stage_short(row.final_status or ""),
                "final_protocol": row.final_protocol or "",
                "inspector_name": inspector.get("short_name") or inspector.get("display_name") or "",
                "signer_position": row.signer_position or inspector.get("job_title") or "",
                "status": row.status,
                "status_label": STATUS_LABELS.get(row.status, row.status),
            }
        )
    needle = (q or "").strip().lower()
    if needle:
        tokens = [t for t in needle.split() if t]

        def _match(item: dict[str, Any]) -> bool:
            blob = " ".join(
                str(item.get(k) or "")
                for k in (
                    "number",
                    "product_name",
                    "part_number",
                    "serial_number",
                    "work_order",
                    "drawing_no",
                    "inspector_name",
                    "status_label",
                )
            ).lower()
            return all(t in blob for t in tokens)

        items = [i for i in items if _match(i)]
    for idx, item in enumerate(items, start=1):
        item["row_no"] = idx
    return {
        "items": items,
        "columns": list(REGISTER_COLUMNS),
        "can_export": True,
        "can_create": can_create(db, user),
        "total": len(items),
        "signed": sum(1 for i in items if i["status"] == "signed"),
        "draft": sum(1 for i in items if i["status"] == "draft"),
    }


def export_register_xlsx(db: Session, user: dict[str, Any]) -> bytes:
    data = list_register(db, user)
    items = list(reversed(data["items"]))
    wb = Workbook()
    ws = wb.active
    ws.title = "Паспорта изделий"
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
    ws.row_dimensions[1].height = 32

    for i, item in enumerate(items, start=1):
        entry_date = ""
        if item.get("date"):
            try:
                entry_date = datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y")
            except ValueError:
                entry_date = str(item["date"])[:10]
        values = [
            i,
            item.get("number") or "",
            entry_date,
            item.get("product_name") or "",
            item.get("part_number") or "",
            item.get("serial_number") or "",
            item.get("work_order") or "",
            item.get("drawing_no") or "",
            item.get("drawing_rev") or "",
            item.get("mk_status") or "",
            item.get("visual_status") or "",
            item.get("inprocess_status") or "",
            item.get("final_status") or "",
            item.get("inspector_name") or "",
            item.get("signer_position") or "",
            item.get("status_label") or "",
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(i + 1, col, value)
            cell.border = thin
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    widths = [5, 14, 12, 28, 16, 16, 14, 16, 8, 12, 12, 14, 12, 18, 16, 12]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.auto_filter.ref = f"A1:P{max(1, len(items) + 1)}"
    ws.freeze_panes = "A2"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
