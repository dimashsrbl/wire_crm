"""Комплектация / BOM для ПМ — матрица статусов и спецификации поставщиков."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from backend.config import ROOT_DIR
from backend.models.orm import (
    BomCellStatus,
    BomColumnPermission,
    BomColumnViewPermission,
    BomLine,
    BomLineQty,
    BomLot,
    BomSheetCell,
    BomSheetHistory,
    BomSupplier,
    Partner,
)

EXCEL_PATH = ROOT_DIR / "data" / "docs" / "Список комплектующих расчеты КП.xlsx"

# Первые 3 поставщика (MVP)
MVP_SUPPLIERS: list[tuple[str, str, int]] = [
    ("MBD", "MBD", 1),
    ("AUTOTECHNIK", "AUTOTECHNIK", 2),
    ("ROLETEKNIK", "ROLETEKNIK", 3),
]

_META_HEADERS = {
    "TOTAL",
    "TOTAL QUANTITY",
    "PRICE",
    "MRQ",
    "MOQ",
    "#",
    "COMMENTS",
    "INVOICE",
    "COST CODE",
}

_WT_RE = re.compile(r"(WT/\d{2}-\d{3})", re.I)
_KIT_RE = re.compile(r"(\d+)\s*KIT", re.I)
_KP_RE = re.compile(r"\bKP\s*\d+", re.I)
_PAREN_NUM_RE = re.compile(r"\((\d+)\)")
_PCT_RE = re.compile(r"\((\d+)\s*%\)")


def _clean(s: Any) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def _num(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    try:
        return Decimal(str(v).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return None


def _is_meta_header(upper: str) -> bool:
    if not upper:
        return True
    if upper in _META_HEADERS:
        return True
    if upper.startswith("TOTAL QUANTITY"):
        return True
    return False


def _parse_lot_header(raw: str) -> dict[str, Any] | None:
    """Распознать столбец-позицию. KP135 / RESERVE / WT/… / свободное имя с платформой."""
    text = _clean(raw)
    if not text:
        return None
    upper = text.upper()
    if _is_meta_header(upper):
        return None
    if "DESCR" in upper or (
        "PART" in upper and "KIT" not in upper and "WT/" not in upper and "RESERVE" not in upper and not _KP_RE.search(text)
    ):
        if "KIT" not in upper and not _KP_RE.search(text):
            return None

    code_m = _WT_RE.search(text)
    code = code_m.group(1).upper() if code_m else ""
    kits_m = _KIT_RE.search(text)
    kits = int(kits_m.group(1)) if kits_m else 0
    is_reserve = "RESERVE" in upper
    is_kp = bool(_KP_RE.search(text))
    if not kits and (is_kp or is_reserve):
        pm = _PAREN_NUM_RE.search(text)
        if pm:
            kits = int(pm.group(1))

    platform = ""
    for name in (
        "ARLAN",
        "ALAN2 MRAP",
        "ALAN 4X4",
        "ALAN2",
        "BARYS 8X8",
        "BARYS 6X6",
        "BARYS",
        "SOVA",
        "CTIS",
        "AGRO MASH",
        "AGRO",
    ):
        if name in upper:
            platform = name.title() if name != "ALAN2 MRAP" else "ALAN2 MRAP"
            if name == "ALAN2":
                platform = "ALAN2"
            if name == "ARLAN":
                platform = "ARLAN"
            if name.startswith("BARYS"):
                platform = name
            break
    if "CTIS" in upper and "ARLAN" in upper:
        platform = "CTIS ARLAN"
    elif "CTIS" in upper and "BARYS 8" in upper:
        platform = "CTIS BARYS 8X8"
    elif "CTIS" in upper and "BARYS 6" in upper:
        platform = "CTIS BARYS 6X6"
    elif "CTIS" in upper and "ALAN" in upper:
        platform = "CTIS ALAN 4X4"

    # KP135 (50) BARYS 8X8 — без WT/ и без слова KIT
    if not code and not is_reserve and "KIT" not in upper and not is_kp and not platform:
        return None

    label = text
    if len(label) > 120:
        label = label[:117] + "…"
    if is_kp and not code:
        kp_m = _KP_RE.search(text)
        code = kp_m.group(0).upper().replace(" ", "") if kp_m else ""
    return {
        "code": code,
        "label": label,
        "platform": platform or ("RESERVE" if is_reserve else ""),
        "kits_qty": kits,
        "is_reserve": is_reserve,
        "match_key": f"{code}|{platform}|{kits}|{int(is_reserve)}|{label[:40]}".upper(),
    }


def _free_lot_from_header(header: str) -> dict[str, Any]:
    label = _clean(header)
    if len(label) > 120:
        label = label[:117] + "…"
    return {
        "code": "",
        "label": label,
        "platform": "",
        "kits_qty": 0,
        "is_reserve": False,
        "match_key": f"FREE|{label.upper()}",
    }


def _parse_status(raw: Any) -> tuple[str, str, int | None]:
    text = _clean(raw)
    if not text:
        return "", "", None
    note = ""
    pct = None
    m = _PCT_RE.search(text)
    if m:
        pct = int(m.group(1))
    # secondary logistics note stays as note if separate
    return text, note, pct


def _status_tone(status: str) -> str:
    s = status.upper()
    if "СВХ" in status.upper() or "SVH" in s:
        return "svh"
    if s.startswith("PO") or " PO" in f" {s}":
        return "po"
    if s.startswith("KP") or "KP" in s[:6]:
        return "kp"
    if s.startswith("APP"):
        return "app"
    if status.strip():
        return "other"
    return "empty"


def _ensure_partner(db: Session, name: str) -> Partner:
    existing = db.scalars(select(Partner).where(func.lower(Partner.name) == name.lower()).limit(1)).first()
    if existing:
        return existing
    # fuzzy contains
    existing = db.scalars(select(Partner).where(Partner.name.ilike(f"%{name}%")).limit(1)).first()
    if existing:
        return existing
    p = Partner(name=name, description="Импорт из файла комплектации КП", is_active=True)
    db.add(p)
    db.flush()
    return p


def _lot_fingerprint(lot: dict[str, Any]) -> str:
    if lot.get("code"):
        return f"CODE:{lot['code']}|R:{int(lot['is_reserve'])}|K:{lot['kits_qty']}|P:{lot['platform']}"
    return f"RES:{lot['platform']}|K:{lot['kits_qty']}|L:{lot['label'][:50]}"


def _create_lot_row(db: Session, parsed: dict[str, Any], sort: int) -> BomLot:
    lot = BomLot(
        code=parsed.get("code") or "",
        label=parsed["label"],
        platform=parsed.get("platform") or "",
        kits_qty=int(parsed.get("kits_qty") or 0),
        is_reserve=bool(parsed.get("is_reserve")),
        is_position=True,
        sort_order=sort,
        calc_mode="manual",
    )
    db.add(lot)
    db.flush()
    return lot


def _resolve_or_create_lot(
    db: Session,
    parsed: dict[str, Any],
    lots_by_fp: dict[str, BomLot],
    sort_counter: list[int],
) -> BomLot:
    fp = _lot_fingerprint(parsed)
    lot = lots_by_fp.get(fp)
    if lot:
        return lot
    if parsed.get("code"):
        lot = next(
            (
                L
                for L in lots_by_fp.values()
                if L.code == parsed["code"] and L.is_reserve == parsed["is_reserve"]
            ),
            None,
        )
        if lot:
            lots_by_fp[fp] = lot
            return lot
    if parsed.get("is_reserve") and parsed.get("platform"):
        lot = next(
            (
                L
                for L in lots_by_fp.values()
                if L.is_reserve
                and L.platform == parsed["platform"]
                and L.kits_qty == parsed["kits_qty"]
            ),
            None,
        )
        if lot:
            lots_by_fp[fp] = lot
            return lot
    sort_counter[0] += 1
    lot = _create_lot_row(db, parsed, sort_counter[0])
    lots_by_fp[fp] = lot
    return lot


def _header_to_lot(
    db: Session,
    header: Any,
    lots_by_fp: dict[str, BomLot],
    sort_counter: list[int],
) -> BomLot | None:
    """Столбец количества из заголовка Excel (позиция). Meta → None."""
    h = _clean(header)
    if not h:
        return None
    if _is_meta_header(h.upper()):
        return None
    parsed = _parse_lot_header(h) or _free_lot_from_header(h)
    return _resolve_or_create_lot(db, parsed, lots_by_fp, sort_counter)


def import_mvp_from_excel(db: Session, *, path: Path | None = None) -> dict[str, Any]:
    try:
        import openpyxl
    except ImportError as e:
        raise HTTPException(status_code=500, detail="openpyxl не установлен на сервере") from e

    xlsx = path or EXCEL_PATH
    if not xlsx.exists():
        raise HTTPException(status_code=404, detail=f"Файл не найден: {xlsx.name}")

    wb = openpyxl.load_workbook(xlsx, data_only=True)
    if "Проекты" not in wb.sheetnames:
        raise HTTPException(status_code=400, detail="В файле нет листа «Проекты»")

    # Clear previous MVP data (safe re-import)
    sheet_keys = [s[0] for s in MVP_SUPPLIERS]
    old_suppliers = db.scalars(select(BomSupplier).where(BomSupplier.sheet_key.in_(sheet_keys))).all()
    old_ids = [s.id for s in old_suppliers]
    if old_ids:
        db.execute(delete(BomCellStatus).where(BomCellStatus.supplier_id.in_(old_ids)))
        line_ids = db.scalars(select(BomLine.id).where(BomLine.supplier_id.in_(old_ids))).all()
        if line_ids:
            db.execute(delete(BomLineQty).where(BomLineQty.line_id.in_(line_ids)))
            db.execute(delete(BomLine).where(BomLine.id.in_(line_ids)))
        db.execute(delete(BomSupplier).where(BomSupplier.id.in_(old_ids)))
    # Keep lots if used only by MVP — for simplicity wipe all lots on reimport of MVP
    db.execute(delete(BomLineQty))
    db.execute(delete(BomCellStatus))
    db.execute(delete(BomSheetCell))
    db.execute(delete(BomLine))
    db.execute(delete(BomSupplier))
    db.execute(delete(BomColumnViewPermission))
    db.execute(delete(BomColumnPermission))
    db.execute(delete(BomLot))
    db.flush()

    ov = wb["Проекты"]
    # Build lots from overview header row 2
    lots_by_fp: dict[str, BomLot] = {}
    overview_col_to_lot: dict[int, BomLot] = {}
    sort_counter = [0]
    for col in range(4, (ov.max_column or 4) + 1):
        lot = _header_to_lot(db, ov.cell(2, col).value or "", lots_by_fp, sort_counter)
        if not lot:
            continue
        overview_col_to_lot[col] = lot

    # Create suppliers + statuses from overview
    supplier_rows = {1: ("MBD", "MBD"), 2: ("AUTOTECHNIK", "AUTOTECHNIK"), 3: ("ROLETEKNIK", "ROLETEKNIK")}
    # Find row numbers by name in column C
    name_to_row: dict[str, int] = {}
    note_row: dict[str, int] = {}
    for r in range(3, (ov.max_row or 3) + 1):
        name = _clean(ov.cell(r, 3).value)
        if not name:
            # maybe note row under previous
            continue
        key = name.upper().replace("\\", "")
        for sheet_key, display in [("MBD", "MBD"), ("AUTOTECHNIK", "AUTOTECHNIK"), ("ROLETEKNIK", "ROLETEKNIK")]:
            if key == sheet_key or key.startswith(sheet_key):
                name_to_row[sheet_key] = r
                # next row if no number in B might be note (На СВХ)
                nxt = r + 1
                if nxt <= (ov.max_row or 0):
                    nb = ov.cell(nxt, 2).value
                    nc = _clean(ov.cell(nxt, 3).value)
                    if nb is None and not nc:
                        note_row[sheet_key] = nxt

    suppliers: dict[str, BomSupplier] = {}
    for sheet_key, display, order in MVP_SUPPLIERS:
        partner = _ensure_partner(db, display)
        sup = BomSupplier(name=display, sheet_key=sheet_key, partner_id=partner.id, sort_order=order)
        db.add(sup)
        db.flush()
        suppliers[sheet_key] = sup

        row = name_to_row.get(sheet_key)
        if row:
            # Несколько колонок Excel могут ссылаться на одну партию — мержим.
            merged: dict[uuid.UUID, dict[str, Any]] = {}
            for col, lot in overview_col_to_lot.items():
                st, note, pct = _parse_status(ov.cell(row, col).value)
                if sheet_key in note_row:
                    n2 = _clean(ov.cell(note_row[sheet_key], col).value)
                    if n2:
                        if not st:
                            st, note = n2, ""
                        elif n2 and n2 not in (note or "") and n2 != st:
                            note = f"{note}; {n2}".strip("; ") if note else n2
                if not st and not note:
                    continue
                prev = merged.get(lot.id)
                if not prev:
                    merged[lot.id] = {"status_text": st, "note": note, "percent": pct}
                else:
                    if st and st not in prev["status_text"]:
                        prev["status_text"] = f"{prev['status_text']}; {st}".strip("; ") if prev["status_text"] else st
                    if note and note not in (prev["note"] or ""):
                        prev["note"] = f"{prev['note']}; {note}".strip("; ") if prev["note"] else note
                    if pct is not None and prev["percent"] is None:
                        prev["percent"] = pct
            for lot_id, cell in merged.items():
                db.add(
                    BomCellStatus(
                        supplier_id=sup.id,
                        lot_id=lot_id,
                        status_text=cell["status_text"],
                        note=cell["note"],
                        percent=cell["percent"],
                    )
                )

    # Import line items per supplier sheet
    lines_count = 0
    for sheet_key, display, _order in MVP_SUPPLIERS:
        if sheet_key not in wb.sheetnames:
            continue
        ws = wb[sheet_key]
        # find header row
        header_row = 1
        for r in range(1, min(6, (ws.max_row or 1) + 1)):
            vals = [_clean(ws.cell(r, c).value).upper() for c in range(1, min(12, (ws.max_column or 1) + 1))]
            joined = " ".join(vals)
            if "DESCR" in joined or ("PART" in joined and "NUMBER" in joined):
                header_row = r
                break

        # map columns
        col_meta: dict[int, str] = {}
        col_lots: dict[int, BomLot] = {}
        for c in range(1, (ws.max_column or 1) + 1):
            h = _clean(ws.cell(header_row, c).value)
            hu = h.upper()
            if not h:
                continue
            if "DESCR" in hu:
                col_meta[c] = "description"
            elif hu in {"#"}:
                col_meta[c] = "num"
            elif "COST CODE" in hu:
                col_meta[c] = "cost_code"
            elif "ALTERNATIVE" in hu:
                col_meta[c] = "alt"
            elif "PART MUNBER" in hu or hu == "PART NUMBER" or hu.startswith("PART NUMBER"):
                col_meta[c] = "part_number"
            elif "SUPLIER PART" in hu or "SUPPLIER PART" in hu or "ERICH" in hu:
                # first supplier pn vs second - Roleteknik has separate
                if "ERICH" in hu:
                    col_meta[c] = "alt"
                elif col_meta and "supplier_pn" in col_meta.values():
                    col_meta[c] = "supplier_pn"
                else:
                    col_meta[c] = "supplier_pn"
            elif "ITEMS TO PURCHASE" in hu:
                col_meta[c] = "purchase"
            elif hu in {"PRICE"}:
                col_meta[c] = "price"
            elif hu in {"TOTAL QUANTITY"} or (hu == "TOTAL" and c < 20):
                # Roleteknik has TOTAL qty then PRICE then TOTAL money
                if "total_qty" not in col_meta.values():
                    col_meta[c] = "total_qty"
                else:
                    col_meta[c] = "total_money"
            elif hu in {"MRQ", "MOQ"} or "MOQ" in hu or "MRQ" in hu:
                col_meta[c] = "moq"
            elif "COMMENT" in hu:
                col_meta[c] = "comments"
            else:
                lot = _header_to_lot(db, h, lots_by_fp, sort_counter)
                if lot:
                    col_lots[c] = lot

        # For MBD/AUTOTECHNIK: B is part number OR supplier pn Erich
        # Fix: if description in A and part in B
        if sheet_key in {"MBD", "AUTOTECHNIK"}:
            # override by known layout
            col_meta = {
                1: "description",
                2: "part_number" if sheet_key == "MBD" else "alt",
                3: "purchase",
                4: "supplier_pn",
            }
            # rebuild lot cols from header — включая KP135 / второй блок
            col_lots = {}
            for c in range(5, (ws.max_column or 5) + 1):
                h = _clean(ws.cell(header_row, c).value)
                if not h:
                    continue
                hu = h.upper()
                if hu == "TOTAL QUANTITY":
                    # берём первый TOTAL QUANTITY как справочный; итог всё равно пересчитаем
                    if "total_qty" not in col_meta.values():
                        col_meta[c] = "total_qty"
                    continue
                if hu == "PRICE":
                    if "price" not in col_meta.values():
                        col_meta[c] = "price"
                    continue
                if hu == "TOTAL":
                    continue
                lot = _header_to_lot(db, h, lots_by_fp, sort_counter)
                if lot:
                    col_lots[c] = lot

        if sheet_key == "ROLETEKNIK":
            col_meta = {
                1: "num",
                2: "description",
                3: "part_number",
                4: "cost_code",
                5: "supplier_pn",
                6: "moq",
            }
            col_lots = {}
            for c in range(7, (ws.max_column or 7) + 1):
                h = _clean(ws.cell(header_row, c).value)
                hu = h.upper()
                if not h:
                    continue
                if hu in {"TOTAL"} and "total_qty" not in col_meta.values():
                    col_meta[c] = "total_qty"
                    continue
                if hu == "PRICE":
                    if "price" not in col_meta.values():
                        col_meta[c] = "price"
                    continue
                if hu == "TOTAL":
                    continue
                if hu in {"MRQ", "MOQ"} or "MOQ" in hu:
                    col_meta[c] = "moq2"
                    continue
                lot = _header_to_lot(db, h, lots_by_fp, sort_counter)
                if lot:
                    col_lots[c] = lot

        sup = suppliers[sheet_key]
        line_order = 0
        for r in range(header_row + 1, (ws.max_row or header_row) + 1):
            desc = ""
            part = ""
            spn = ""
            alt = ""
            cost = ""
            purch = ""
            price = None
            total_qty = None
            moq = None
            comments = ""
            qtys: dict[uuid.UUID, Decimal] = {}

            for c, kind in col_meta.items():
                v = ws.cell(r, c).value
                if kind == "description":
                    desc = _clean(v)
                elif kind == "part_number":
                    part = _clean(v)
                elif kind == "supplier_pn":
                    spn = _clean(v)
                elif kind == "alt":
                    alt = _clean(v)
                elif kind == "cost_code":
                    cost = _clean(v)
                elif kind == "purchase":
                    purch = _clean(v)
                elif kind == "price":
                    if price is None:
                        price = _num(v)
                elif kind == "total_qty":
                    if total_qty is None:
                        total_qty = _num(v)
                elif kind in {"moq", "moq2"}:
                    if moq is None:
                        moq = _num(v)
                elif kind == "comments":
                    comments = _clean(v)

            for c, lot in col_lots.items():
                q = _num(ws.cell(r, c).value)
                if q is not None and q != 0:
                    qtys[lot.id] = q

            if not desc or desc.upper() in {"DESCRIPTION", "DESCRTIPTION", "TOTAL"}:
                continue
            if desc.upper().startswith("TOTAL"):
                continue

            line_order += 1
            line = BomLine(
                supplier_id=sup.id,
                description=desc,
                part_number=part,
                supplier_part_number=spn,
                alt_part_number=alt,
                cost_code=cost,
                purchase_flag=purch,
                unit_price=price,
                total_qty=Decimal("0"),
                moq=moq,
                comments=comments,
                sort_order=line_order,
            )
            db.add(line)
            db.flush()
            for lot_id, q in qtys.items():
                db.add(BomLineQty(line_id=line.id, lot_id=lot_id, qty=q, is_manual=True))
            db.flush()
            _refresh_line_total(db, line)
            lines_count += 1

    db.flush()
    _refresh_all_line_totals(db)
    # Excel-like sheets for each supplier
    all_lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    for _sk, sup in suppliers.items():
        calc = _assign_sheet_columns(db, all_lots)
        _hydrate_sheet_from_lines(db, sup.id, all_lots, calc)
    db.commit()
    return {
        "suppliers": len(suppliers),
        "lots": len(lots_by_fp),
        "lines": lines_count,
        "file": xlsx.name,
    }


def is_project_manager_user(user: dict[str, Any]) -> bool:
    """PM по должности (роль в системе может быть employee/head)."""
    jt = (user.get("job_title") or "").lower()
    hints = (
        "проектн",
        "project manager",
        "проджект",
        "projectmanager",
        "менеджер проект",
    )
    if any(h in jt for h in hints):
        return True
    dept = user.get("department") or {}
    dn = f"{dept.get('name') or ''} {dept.get('code') or ''}".lower()
    if "проект" in dn and ("менедж" in dn or "pm" in dn.split()):
        return True
    return False


def _is_bom_privileged(user: dict[str, Any]) -> bool:
    return user.get("role") in {"admin", "management"} or is_project_manager_user(user)


def _user_department_id(user: dict[str, Any]) -> str | None:
    dept = user.get("department_id")
    return str(dept) if dept else None


def _dept_has_any_column_access(db: Session, department_id: str | None) -> bool:
    if not department_id:
        return False
    try:
        did = uuid.UUID(str(department_id))
    except ValueError:
        return False
    if db.scalars(select(BomColumnViewPermission).where(BomColumnViewPermission.department_id == did).limit(1)).first():
        return True
    if db.scalars(select(BomColumnPermission).where(BomColumnPermission.department_id == did).limit(1)).first():
        return True
    return False


def can_access_bom(user: dict[str, Any], db: Session | None = None) -> bool:
    """Админ / руководство / PM — всегда. Остальные — если отделу выдан доступ к столбцам."""
    if _is_bom_privileged(user):
        return True
    if db is None:
        return False
    return _dept_has_any_column_access(db, _user_department_id(user))


def can_edit_bom(user: dict[str, Any], db: Session | None = None) -> bool:
    """Полное управление структурой — привилегированные. Отделы правят только свои столбцы."""
    return _is_bom_privileged(user)


def _require_access(user: dict[str, Any], db: Session | None = None) -> None:
    if not can_access_bom(user, db):
        raise HTTPException(
            status_code=403,
            detail="Комплектация доступна руководству, project manager или отделам с доступом к столбцам",
        )


def _require_edit(user: dict[str, Any], db: Session | None = None) -> None:
    _require_access(user, db)
    if not can_edit_bom(user, db):
        raise HTTPException(
            status_code=403,
            detail="Структуру комплектации могут менять только администратор, руководство и project manager",
        )


def can_view_column(
    user: dict[str, Any],
    view_department_ids: list[str] | None,
    edit_department_ids: list[str] | None = None,
) -> bool:
    """Пустой список видимости = столбец открыт всем с доступом к BOM.
    Если список задан — только эти отделы (+ руководство/PM). Наличие права на edit тоже даёт просмотр."""
    if _is_bom_privileged(user):
        return True
    dept = _user_department_id(user)
    if not dept:
        return not (view_department_ids or [])
    views = set(view_department_ids or [])
    edits = set(edit_department_ids or [])
    if not views:
        return True
    return dept in views or dept in edits


def can_edit_column(
    user: dict[str, Any],
    edit_department_ids: list[str] | None,
    view_department_ids: list[str] | None = None,
) -> bool:
    """Редактирование: привилегированные всегда.
    Пустой список edit = может править любой, кто видит столбец.
    Непустой = только перечисленные отделы (и они должны видеть столбец)."""
    if _is_bom_privileged(user):
        return True
    if not can_view_column(user, view_department_ids, edit_department_ids):
        return False
    edits = list(edit_department_ids or [])
    if not edits:
        return True
    dept = _user_department_id(user)
    return bool(dept) and dept in set(edits)


def _permissions_maps(db: Session) -> tuple[dict[uuid.UUID, list[str]], dict[uuid.UUID, list[str]]]:
    edit_map: dict[uuid.UUID, list[str]] = {}
    for lot_id, dept_id in db.execute(
        select(BomColumnPermission.lot_id, BomColumnPermission.department_id)
    ).all():
        edit_map.setdefault(lot_id, []).append(str(dept_id))
    view_map: dict[uuid.UUID, list[str]] = {}
    for lot_id, dept_id in db.execute(
        select(BomColumnViewPermission.lot_id, BomColumnViewPermission.department_id)
    ).all():
        view_map.setdefault(lot_id, []).append(str(dept_id))
    return edit_map, view_map


def _permissions_map(db: Session) -> dict[uuid.UUID, list[str]]:
    """Обратная совместимость: только edit-права."""
    edit_map, _view = _permissions_maps(db)
    return edit_map


def _sync_lot_permissions(db: Session, lot_id: uuid.UUID, department_ids: list[Any] | None) -> None:
    if department_ids is None:
        return
    db.execute(delete(BomColumnPermission).where(BomColumnPermission.lot_id == lot_id))
    seen: set[uuid.UUID] = set()
    for raw in department_ids:
        if not raw:
            continue
        did = uuid.UUID(str(raw))
        if did in seen:
            continue
        seen.add(did)
        db.add(BomColumnPermission(lot_id=lot_id, department_id=did))
    db.flush()


def _sync_lot_view_permissions(db: Session, lot_id: uuid.UUID, department_ids: list[Any] | None) -> None:
    if department_ids is None:
        return
    db.execute(delete(BomColumnViewPermission).where(BomColumnViewPermission.lot_id == lot_id))
    seen: set[uuid.UUID] = set()
    for raw in department_ids:
        if not raw:
            continue
        did = uuid.UUID(str(raw))
        if did in seen:
            continue
        seen.add(did)
        db.add(BomColumnViewPermission(lot_id=lot_id, department_id=did))
    db.flush()


def _short_lot_label(lot: BomLot) -> str:
    if lot.code and lot.kits_qty:
        base = f"{lot.code} · {lot.kits_qty} kit"
    elif lot.code:
        base = lot.code
    elif lot.kits_qty:
        base = f"{lot.kits_qty} kit"
    else:
        base = lot.label[:40]
    if lot.platform:
        base += f" {lot.platform}"
    if lot.is_reserve:
        base = "Reserve · " + base
    return base


def _lot_dict(
    lot: BomLot,
    *,
    user: dict[str, Any] | None = None,
    edit_department_ids: list[str] | None = None,
    view_department_ids: list[str] | None = None,
) -> dict[str, Any]:
    edits = list(edit_department_ids or [])
    views = list(view_department_ids or [])
    u = user or {}
    return {
        "id": str(lot.id),
        "code": lot.code or "",
        "label": lot.label,
        "platform": lot.platform or "",
        "kits_qty": lot.kits_qty,
        "is_reserve": bool(lot.is_reserve),
        "is_position": bool(getattr(lot, "is_position", True)),
        "sort_order": lot.sort_order,
        "short_label": _short_lot_label(lot),
        "base_lot_id": str(lot.base_lot_id) if lot.base_lot_id else None,
        "calc_mode": lot.calc_mode or "manual",
        "reserve_ratio": float(lot.reserve_ratio) if lot.reserve_ratio is not None else None,
        "sheet_col_index": lot.sheet_col_index if getattr(lot, "sheet_col_index", None) is not None else None,
        "edit_department_ids": edits,
        "view_department_ids": views,
        "can_view": can_view_column(u, views, edits),
        "can_edit_values": can_edit_column(u, edits, views),
    }


def _require_column_edit(db: Session, user: dict[str, Any], lot_id: uuid.UUID) -> BomLot:
    _require_access(user, db)
    lot = db.get(BomLot, lot_id)
    if not lot:
        raise HTTPException(status_code=404, detail="Столбец не найден")
    edit_map, view_map = _permissions_maps(db)
    edits = edit_map.get(lot_id, [])
    views = view_map.get(lot_id, [])
    if not can_edit_column(user, edits, views):
        raise HTTPException(
            status_code=403,
            detail="Этот столбец могут редактировать только назначенные отделы (или руководство)",
        )
    return lot


def _require_column_view(db: Session, user: dict[str, Any], lot_id: uuid.UUID) -> BomLot:
    _require_access(user, db)
    lot = db.get(BomLot, lot_id)
    if not lot:
        raise HTTPException(status_code=404, detail="Столбец не найден")
    edit_map, view_map = _permissions_maps(db)
    if not can_view_column(user, view_map.get(lot_id, []), edit_map.get(lot_id, [])):
        raise HTTPException(status_code=403, detail="Нет доступа к этому столбцу")
    return lot


def _visible_lots(
    lots: list[BomLot],
    user: dict[str, Any],
    edit_map: dict[uuid.UUID, list[str]],
    view_map: dict[uuid.UUID, list[str]],
) -> list[BomLot]:
    return [
        lot
        for lot in lots
        if can_view_column(user, view_map.get(lot.id, []), edit_map.get(lot.id, []))
    ]


def _scale_factor(lot: BomLot, base: BomLot) -> Decimal:
    mode = (lot.calc_mode or "manual").lower()
    if mode == "reserve":
        if lot.reserve_ratio is not None:
            return Decimal(str(lot.reserve_ratio))
        return Decimal("0.5")
    if mode == "scale":
        base_kits = int(base.kits_qty or 0)
        lot_kits = int(lot.kits_qty or 0)
        if base_kits <= 0:
            raise HTTPException(status_code=400, detail="У базовой партии kits_qty должен быть > 0")
        return Decimal(lot_kits) / Decimal(base_kits)
    return Decimal("1")


def _get_or_create_qty(db: Session, line_id: uuid.UUID, lot_id: uuid.UUID) -> BomLineQty:
    row = db.scalars(
        select(BomLineQty).where(BomLineQty.line_id == line_id, BomLineQty.lot_id == lot_id)
    ).first()
    if row:
        return row
    row = BomLineQty(line_id=line_id, lot_id=lot_id, qty=Decimal("0"), is_manual=True)
    db.add(row)
    db.flush()
    return row


def _position_lot_ids(db: Session) -> set[uuid.UUID]:
    return set(
        db.scalars(select(BomLot.id).where(BomLot.is_position.is_(True))).all()
    )


def _refresh_line_total(db: Session, line: BomLine, position_ids: set[uuid.UUID] | None = None) -> None:
    """TOTAL QUANTITY = сумма только столбцов-позиций."""
    ids = position_ids if position_ids is not None else _position_lot_ids(db)
    total = Decimal("0")
    for q in db.scalars(select(BomLineQty).where(BomLineQty.line_id == line.id)).all():
        if q.lot_id not in ids:
            continue
        if q.qty is not None:
            total += Decimal(str(q.qty))
    line.total_qty = total


def _refresh_all_line_totals(db: Session) -> None:
    pos = _position_lot_ids(db)
    for line in db.scalars(select(BomLine)).all():
        _refresh_line_total(db, line, pos)


def recalc_lot_qtys(db: Session, lot_id: uuid.UUID, *, force: bool = False) -> dict[str, Any]:
    lot = db.get(BomLot, lot_id)
    if not lot:
        raise HTTPException(status_code=404, detail="Партия не найдена")
    if (lot.calc_mode or "manual") == "manual" or not lot.base_lot_id:
        return {"updated": 0, "skipped": 0, "lot_id": str(lot_id)}
    base = db.get(BomLot, lot.base_lot_id)
    if not base:
        raise HTTPException(status_code=400, detail="Базовая партия не найдена")
    factor = _scale_factor(lot, base)
    base_qtys = {
        q.line_id: q
        for q in db.scalars(select(BomLineQty).where(BomLineQty.lot_id == base.id)).all()
    }
    updated = 0
    skipped = 0
    touched_lines: set[uuid.UUID] = set()
    for line_id, bq in base_qtys.items():
        target = _get_or_create_qty(db, line_id, lot.id)
        if target.is_manual and not force:
            skipped += 1
            continue
        target.qty = (Decimal(str(bq.qty or 0)) * factor).quantize(Decimal("0.0001"))
        target.is_manual = False
        updated += 1
        touched_lines.add(line_id)
    for line_id in touched_lines:
        line = db.get(BomLine, line_id)
        if line:
            _refresh_line_total(db, line)
    db.commit()
    return {"updated": updated, "skipped": skipped, "lot_id": str(lot_id), "factor": float(factor)}


def recalc_all_formula_lots(db: Session, *, force: bool = False) -> dict[str, Any]:
    lots = db.scalars(
        select(BomLot).where(BomLot.calc_mode.in_(["scale", "reserve"]), BomLot.base_lot_id.is_not(None))
    ).all()
    results = []
    for lot in lots:
        # recalc without nested commit issues — do inline
        results.append(recalc_lot_qtys(db, lot.id, force=force))
    return {"lots": results}


def _shift_lot_sort_orders(
    db: Session,
    *,
    is_position: bool,
    from_sort: int,
    inclusive: bool = True,
) -> None:
    """Сдвинуть sort_order столбцов того же типа, чтобы вставить новый между ними."""
    lots = db.scalars(select(BomLot).order_by(BomLot.sort_order)).all()
    for lot in lots:
        if bool(getattr(lot, "is_position", True)) != bool(is_position):
            continue
        if inclusive and lot.sort_order >= from_sort:
            lot.sort_order = int(lot.sort_order) + 1
        elif not inclusive and lot.sort_order > from_sort:
            lot.sort_order = int(lot.sort_order) + 1
    db.flush()


def create_lot(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_edit(user, db)
    label = _clean(body.get("label") or body.get("code") or "Новый столбец")
    if not label:
        raise HTTPException(status_code=400, detail="Укажите название столбца")
    code = _clean(body.get("code") or "")
    platform = _clean(body.get("platform") or "")
    kits_qty = int(body.get("kits_qty") or 0)
    is_reserve = bool(body.get("is_reserve"))
    is_position = True if body.get("is_position") is None else bool(body.get("is_position"))
    calc_mode = _clean(body.get("calc_mode") or "manual").lower() or "manual"
    if calc_mode not in {"manual", "scale", "reserve"}:
        raise HTTPException(status_code=400, detail="calc_mode: manual | scale | reserve")
    base_lot_id = body.get("base_lot_id") or None
    base_uuid = uuid.UUID(str(base_lot_id)) if base_lot_id else None
    if calc_mode in {"scale", "reserve"} and not base_uuid:
        raise HTTPException(status_code=400, detail="Для формулы укажите базовую партию")
    if base_uuid and not db.get(BomLot, base_uuid):
        raise HTTPException(status_code=400, detail="Базовая партия не найдена")
    reserve_ratio = _num(body.get("reserve_ratio")) if body.get("reserve_ratio") is not None else None

    insert_before_raw = body.get("insert_before_lot_id") or None
    insert_after_raw = body.get("insert_after_lot_id") or None
    max_sort = db.scalar(select(func.coalesce(func.max(BomLot.sort_order), 0))) or 0
    sort_order = int(max_sort) + 1

    if insert_before_raw and insert_after_raw:
        raise HTTPException(status_code=400, detail="Укажите либо insert_before_lot_id, либо insert_after_lot_id")
    if insert_before_raw:
        before = db.get(BomLot, uuid.UUID(str(insert_before_raw)))
        if not before:
            raise HTTPException(status_code=400, detail="Столбец для вставки не найден")
        if body.get("is_position") is None:
            is_position = bool(getattr(before, "is_position", True))
        if bool(getattr(before, "is_position", True)) != bool(is_position):
            raise HTTPException(
                status_code=400,
                detail="Вставка слева должна быть в той же группе столбцов (позиция / обычный)",
            )
        sort_order = int(before.sort_order)
        _shift_lot_sort_orders(db, is_position=is_position, from_sort=sort_order, inclusive=True)
    elif insert_after_raw:
        after = db.get(BomLot, uuid.UUID(str(insert_after_raw)))
        if not after:
            raise HTTPException(status_code=400, detail="Столбец для вставки не найден")
        if body.get("is_position") is None:
            is_position = bool(getattr(after, "is_position", True))
        if bool(getattr(after, "is_position", True)) != bool(is_position):
            raise HTTPException(
                status_code=400,
                detail="Вставка справа должна быть в той же группе столбцов (позиция / обычный)",
            )
        sort_order = int(after.sort_order) + 1
        _shift_lot_sort_orders(db, is_position=is_position, from_sort=int(after.sort_order), inclusive=False)
    elif body.get("sort_order") is not None:
        # Явная позиция (работает даже без insert_* на клиенте)
        sort_order = int(body.get("sort_order") or 0)
        _shift_lot_sort_orders(db, is_position=is_position, from_sort=sort_order, inclusive=True)

    lot = BomLot(
        code=code,
        label=label,
        platform=platform,
        kits_qty=kits_qty,
        is_reserve=is_reserve or calc_mode == "reserve",
        is_position=is_position,
        sort_order=sort_order,
        base_lot_id=base_uuid,
        calc_mode=calc_mode,
        reserve_ratio=reserve_ratio,
    )
    db.add(lot)
    db.flush()
    _sync_lot_permissions(db, lot.id, body.get("edit_department_ids"))
    _sync_lot_view_permissions(db, lot.id, body.get("view_department_ids"))
    # seed statuses empty; seed qtys from formula if applicable
    if calc_mode in {"scale", "reserve"} and base_uuid:
        factor = _scale_factor(lot, db.get(BomLot, base_uuid))  # type: ignore[arg-type]
        for bq in db.scalars(select(BomLineQty).where(BomLineQty.lot_id == base_uuid)).all():
            qty = (Decimal(str(bq.qty or 0)) * factor).quantize(Decimal("0.0001"))
            db.add(BomLineQty(line_id=bq.line_id, lot_id=lot.id, qty=qty, is_manual=False))
            line = db.get(BomLine, bq.line_id)
            if line:
                _refresh_line_total(db, line)
    db.commit()
    db.refresh(lot)
    # сетка пересоберётся при следующем открытии
    db.execute(delete(BomSheetCell))
    db.commit()
    edit_map, view_map = _permissions_maps(db)
    return _lot_dict(
        lot,
        user=user,
        edit_department_ids=edit_map.get(lot.id, []),
        view_department_ids=view_map.get(lot.id, []),
    )


def update_lot(db: Session, user: dict[str, Any], lot_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_edit(user, db)
    lot = db.get(BomLot, lot_id)
    if not lot:
        raise HTTPException(status_code=404, detail="Столбец не найден")
    kits_changed = False
    formula_changed = False
    position_changed = False
    if "label" in body:
        lot.label = _clean(body.get("label") or lot.label) or lot.label
    if "code" in body:
        lot.code = _clean(body.get("code") or "")
    if "platform" in body:
        lot.platform = _clean(body.get("platform") or "")
    if "kits_qty" in body:
        new_kits = int(body.get("kits_qty") or 0)
        kits_changed = new_kits != lot.kits_qty
        lot.kits_qty = new_kits
    if "is_reserve" in body:
        lot.is_reserve = bool(body.get("is_reserve"))
    if "is_position" in body:
        new_pos = bool(body.get("is_position"))
        position_changed = new_pos != bool(lot.is_position)
        lot.is_position = new_pos
    if "calc_mode" in body:
        mode = _clean(body.get("calc_mode") or "manual").lower() or "manual"
        if mode not in {"manual", "scale", "reserve"}:
            raise HTTPException(status_code=400, detail="calc_mode: manual | scale | reserve")
        formula_changed = mode != (lot.calc_mode or "manual")
        lot.calc_mode = mode
    if "base_lot_id" in body:
        raw = body.get("base_lot_id")
        new_base = uuid.UUID(str(raw)) if raw else None
        if new_base == lot.id:
            raise HTTPException(status_code=400, detail="Столбец не может ссылаться сам на себя")
        if new_base and not db.get(BomLot, new_base):
            raise HTTPException(status_code=400, detail="Базовая партия не найдена")
        formula_changed = formula_changed or new_base != lot.base_lot_id
        lot.base_lot_id = new_base
    if "reserve_ratio" in body:
        lot.reserve_ratio = _num(body.get("reserve_ratio"))
        formula_changed = True
    if "sort_order" in body:
        lot.sort_order = int(body.get("sort_order") or 0)
    if "edit_department_ids" in body:
        _sync_lot_permissions(db, lot.id, body.get("edit_department_ids") or [])
    if "view_department_ids" in body:
        _sync_lot_view_permissions(db, lot.id, body.get("view_department_ids") or [])
    if position_changed:
        _refresh_all_line_totals(db)
    db.execute(delete(BomSheetCell))
    db.commit()
    if (kits_changed or formula_changed) and (lot.calc_mode or "manual") in {"scale", "reserve"} and lot.base_lot_id:
        recalc_lot_qtys(db, lot.id, force=False)
        lot = db.get(BomLot, lot_id)
    edit_map, view_map = _permissions_maps(db)
    return _lot_dict(
        lot,  # type: ignore[arg-type]
        user=user,
        edit_department_ids=edit_map.get(lot_id, []),
        view_department_ids=view_map.get(lot_id, []),
    )


def delete_lot(db: Session, user: dict[str, Any], lot_id: uuid.UUID) -> dict[str, Any]:
    _require_edit(user, db)
    lot = db.get(BomLot, lot_id)
    if not lot:
        raise HTTPException(status_code=404, detail="Партия не найдена")
    # clear dependents that reference as base
    for child in db.scalars(select(BomLot).where(BomLot.base_lot_id == lot_id)).all():
        child.base_lot_id = None
        child.calc_mode = "manual"
    db.execute(delete(BomLineQty).where(BomLineQty.lot_id == lot_id))
    db.execute(delete(BomCellStatus).where(BomCellStatus.lot_id == lot_id))
    db.execute(delete(BomSheetCell))
    db.delete(lot)
    db.commit()
    return {"ok": True}


def reorder_lots(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Выставить sort_order по списку id (одна группа: позиции или обычные)."""
    _require_edit(user, db)
    raw_ids = body.get("lot_ids") or []
    if not raw_ids:
        raise HTTPException(status_code=400, detail="Укажите lot_ids")
    want_pos = True if body.get("is_position") is None else bool(body.get("is_position"))
    ids: list[uuid.UUID] = []
    for raw in raw_ids:
        ids.append(uuid.UUID(str(raw)))
    lots = {lot.id: lot for lot in db.scalars(select(BomLot)).all()}
    for i, lid in enumerate(ids):
        lot = lots.get(lid)
        if not lot:
            raise HTTPException(status_code=400, detail=f"Столбец не найден: {lid}")
        if bool(getattr(lot, "is_position", True)) != want_pos:
            raise HTTPException(status_code=400, detail="В списке смешаны позиции и обычные столбцы")
        lot.sort_order = (i + 1) * 10
    db.execute(delete(BomSheetCell))
    db.commit()
    return {"ok": True, "count": len(ids)}


def set_qty(
    db: Session,
    user: dict[str, Any],
    line_id: uuid.UUID,
    lot_id: uuid.UUID,
    *,
    qty: Any,
    manual: bool = True,
) -> dict[str, Any]:
    _require_column_edit(db, user, lot_id)
    line = db.get(BomLine, line_id)
    if not line:
        raise HTTPException(status_code=404, detail="Позиция не найдена")
    value = _num(qty)
    if value is None:
        value = Decimal("0")
    row = _get_or_create_qty(db, line_id, lot_id)
    row.qty = value
    row.is_manual = bool(manual)
    _refresh_line_total(db, line)
    # cascade: update formula children that use this lot as base (non-manual only)
    children = db.scalars(
        select(BomLot).where(
            BomLot.base_lot_id == lot_id,
            BomLot.calc_mode.in_(["scale", "reserve"]),
        )
    ).all()
    cascaded = 0
    for child in children:
        factor = _scale_factor(child, db.get(BomLot, lot_id))  # type: ignore[arg-type]
        target = _get_or_create_qty(db, line_id, child.id)
        if target.is_manual:
            continue
        target.qty = (value * factor).quantize(Decimal("0.0001"))
        target.is_manual = False
        cascaded += 1
    if children:
        _refresh_line_total(db, line)
    db.commit()
    price = float(line.unit_price) if line.unit_price is not None else None
    tq = float(line.total_qty) if line.total_qty is not None else None
    return {
        "line_id": str(line_id),
        "lot_id": str(lot_id),
        "qty": float(value),
        "is_manual": bool(manual),
        "total_qty": tq,
        "unit_price": price,
        "total_amount": (tq * price) if tq is not None and price is not None else None,
        "cascaded": cascaded,
    }


def _normalize_fill(value: Any) -> str:
    """Разрешённые заливки: пусто или #RRGGBB."""
    if value is None:
        return ""
    s = str(value).strip()
    if not s or s.lower() in {"none", "transparent", "clear"}:
        return ""
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", s):
        return s.upper()
    if re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        return f"#{s.upper()}"
    return ""


def set_cell_status(
    db: Session,
    user: dict[str, Any],
    supplier_id: uuid.UUID,
    lot_id: uuid.UUID,
    *,
    status_text: str = "",
    note: str = "",
    percent: int | None = None,
    fill: str | None = None,
) -> dict[str, Any]:
    if not db.get(BomSupplier, supplier_id):
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    _require_column_edit(db, user, lot_id)
    st = _clean(status_text)
    nt = _clean(note)
    pct = percent
    if pct is None:
        m = _PCT_RE.search(st)
        if m:
            pct = int(m.group(1))
    row = db.scalars(
        select(BomCellStatus).where(
            BomCellStatus.supplier_id == supplier_id,
            BomCellStatus.lot_id == lot_id,
        )
    ).first()
    fill_provided = fill is not None
    fill_val = _normalize_fill(fill) if fill_provided else (getattr(row, "fill", "") if row else "")
    if not st and not nt and not fill_val:
        if row:
            db.delete(row)
            db.commit()
        return {"status_text": "", "note": "", "percent": None, "tone": "empty", "fill": ""}
    if not row:
        row = BomCellStatus(supplier_id=supplier_id, lot_id=lot_id)
        db.add(row)
    row.status_text = st
    row.note = nt
    row.percent = pct
    if fill_provided or not getattr(row, "fill", None):
        row.fill = fill_val
    db.commit()
    return {
        "status_text": row.status_text,
        "note": row.note,
        "percent": row.percent,
        "tone": _status_tone(row.status_text or row.note),
        "fill": row.fill or "",
    }


def update_line(db: Session, user: dict[str, Any], line_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_edit(user, db)
    line = db.get(BomLine, line_id)
    if not line:
        raise HTTPException(status_code=404, detail="Позиция не найдена")
    for field in (
        "description",
        "part_number",
        "supplier_part_number",
        "alt_part_number",
        "cost_code",
        "purchase_flag",
        "comments",
    ):
        if field in body:
            setattr(line, field, _clean(body.get(field) or ""))
    if "unit_price" in body:
        line.unit_price = _num(body.get("unit_price"))
    if "moq" in body:
        line.moq = _num(body.get("moq"))
    if not line.description:
        raise HTTPException(status_code=400, detail="Описание обязательно")
    db.commit()
    return {
        "id": str(line.id),
        "description": line.description,
        "part_number": line.part_number,
        "supplier_part_number": line.supplier_part_number,
        "alt_part_number": line.alt_part_number,
        "cost_code": line.cost_code,
        "purchase_flag": line.purchase_flag,
        "unit_price": float(line.unit_price) if line.unit_price is not None else None,
        "total_qty": float(line.total_qty) if line.total_qty is not None else None,
        "moq": float(line.moq) if line.moq is not None else None,
        "comments": line.comments,
    }


def create_line(db: Session, user: dict[str, Any], supplier_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_edit(user, db)
    if not db.get(BomSupplier, supplier_id):
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    desc = _clean(body.get("description") or "")
    if not desc:
        raise HTTPException(status_code=400, detail="Укажите описание")
    max_sort = (
        db.scalar(select(func.coalesce(func.max(BomLine.sort_order), 0)).where(BomLine.supplier_id == supplier_id))
        or 0
    )
    line = BomLine(
        supplier_id=supplier_id,
        description=desc,
        part_number=_clean(body.get("part_number") or ""),
        supplier_part_number=_clean(body.get("supplier_part_number") or ""),
        alt_part_number=_clean(body.get("alt_part_number") or ""),
        cost_code=_clean(body.get("cost_code") or ""),
        purchase_flag=_clean(body.get("purchase_flag") or "P"),
        unit_price=_num(body.get("unit_price")),
        moq=_num(body.get("moq")),
        comments=_clean(body.get("comments") or ""),
        sort_order=max_sort + 1,
        total_qty=Decimal("0"),
    )
    db.add(line)
    db.commit()
    db.refresh(line)
    return {
        "id": str(line.id),
        "description": line.description,
        "part_number": line.part_number,
        "supplier_part_number": line.supplier_part_number,
        "alt_part_number": line.alt_part_number,
        "cost_code": line.cost_code,
        "purchase_flag": line.purchase_flag,
        "unit_price": float(line.unit_price) if line.unit_price is not None else None,
        "total_qty": float(line.total_qty) if line.total_qty is not None else 0,
        "moq": float(line.moq) if line.moq is not None else None,
        "comments": line.comments,
        "qtys": {},
        "qty_manual": {},
    }


def delete_line(db: Session, user: dict[str, Any], line_id: uuid.UUID) -> dict[str, Any]:
    _require_edit(user, db)
    line = db.get(BomLine, line_id)
    if not line:
        raise HTTPException(status_code=404, detail="Позиция не найдена")
    db.execute(delete(BomLineQty).where(BomLineQty.line_id == line_id))
    db.delete(line)
    db.commit()
    return {"ok": True}


def create_supplier(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_edit(user, db)
    name = _clean(body.get("name") or "")
    if not name:
        raise HTTPException(status_code=400, detail="Укажите название поставщика")
    sheet_key = _clean(body.get("sheet_key") or name).upper().replace(" ", "_")[:120]
    existing = db.scalars(select(BomSupplier).where(BomSupplier.sheet_key == sheet_key)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Такой поставщик уже есть")
    partner = _ensure_partner(db, name)
    max_sort = db.scalar(select(func.coalesce(func.max(BomSupplier.sort_order), 0))) or 0
    sup = BomSupplier(name=name, sheet_key=sheet_key, partner_id=partner.id, sort_order=max_sort + 1)
    db.add(sup)
    db.commit()
    db.refresh(sup)
    return {
        "id": str(sup.id),
        "name": sup.name,
        "sheet_key": sup.sheet_key,
        "partner_id": str(sup.partner_id) if sup.partner_id else None,
    }


def matrix(db: Session, user: dict[str, Any] | None = None) -> dict[str, Any]:
    u = user or {}
    _require_access(u, db)
    suppliers = db.scalars(
        select(BomSupplier).options(joinedload(BomSupplier.partner)).order_by(BomSupplier.sort_order)
    ).all()
    all_lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    edit_map, view_map = _permissions_maps(db)
    lots = _visible_lots(all_lots, u, edit_map, view_map)
    visible_ids = {l.id for l in lots}
    if not suppliers:
        return {
            "suppliers": [],
            "lots": [],
            "cells": {},
            "needs_import": True,
            "can_edit": can_edit_bom(u, db),
            "can_edit_cells": any(
                can_edit_column(u, edit_map.get(l.id, []), view_map.get(l.id, [])) for l in lots
            ),
            "can_access": True,
        }

    statuses = db.scalars(select(BomCellStatus)).all()
    cells: dict[str, dict[str, Any]] = {}
    for st in statuses:
        if st.lot_id not in visible_ids:
            continue
        key = f"{st.supplier_id}:{st.lot_id}"
        cells[key] = {
            "status_text": st.status_text,
            "note": st.note,
            "percent": st.percent,
            "tone": _status_tone(st.status_text or st.note),
            "fill": getattr(st, "fill", "") or "",
        }

    line_counts = dict(
        db.execute(
            select(BomLine.supplier_id, func.count()).group_by(BomLine.supplier_id)
        ).all()
    )

    lot_dicts = [
        _lot_dict(
            l,
            user=u,
            edit_department_ids=edit_map.get(l.id, []),
            view_department_ids=view_map.get(l.id, []),
        )
        for l in lots
    ]
    return {
        "needs_import": False,
        "can_edit": can_edit_bom(u, db),
        "can_edit_cells": any(ld.get("can_edit_values") for ld in lot_dicts),
        "can_access": True,
        "lots": lot_dicts,
        "suppliers": [
            {
                "id": str(s.id),
                "name": s.name,
                "sheet_key": s.sheet_key,
                "sort_order": s.sort_order,
                "partner_id": str(s.partner_id) if s.partner_id else None,
                "partner_name": s.partner.name if s.partner else None,
                "lines_count": int(line_counts.get(s.id, 0)),
            }
            for s in suppliers
        ],
        "cells": cells,
    }


def supplier_detail(db: Session, supplier_id: uuid.UUID, user: dict[str, Any] | None = None) -> dict[str, Any]:
    u = user or {}
    _require_access(u, db)
    sup = db.scalars(
        select(BomSupplier)
        .where(BomSupplier.id == supplier_id)
        .options(
            joinedload(BomSupplier.partner),
            selectinload(BomSupplier.lines).selectinload(BomLine.qtys),
        )
    ).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Поставщик не найден")

    all_lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    edit_map, view_map = _permissions_maps(db)
    lots = _visible_lots(all_lots, u, edit_map, view_map)
    visible_ids = {l.id for l in lots}

    statuses = {
        str(st.lot_id): {
            "status_text": st.status_text,
            "note": st.note,
            "percent": st.percent,
            "tone": _status_tone(st.status_text or st.note),
            "fill": getattr(st, "fill", "") or "",
        }
        for st in db.scalars(select(BomCellStatus).where(BomCellStatus.supplier_id == sup.id)).all()
        if st.lot_id in visible_ids
    }

    lines_out = []
    for line in sorted(sup.lines, key=lambda x: x.sort_order):
        qty_map = {}
        manual_map = {}
        for q in line.qtys:
            if q.lot_id not in visible_ids:
                continue
            qty_map[str(q.lot_id)] = float(q.qty) if q.qty is not None else None
            manual_map[str(q.lot_id)] = bool(q.is_manual)
        tq = float(line.total_qty) if line.total_qty is not None else None
        price = float(line.unit_price) if line.unit_price is not None else None
        lines_out.append(
            {
                "id": str(line.id),
                "description": line.description,
                "part_number": line.part_number,
                "supplier_part_number": line.supplier_part_number,
                "alt_part_number": line.alt_part_number,
                "cost_code": line.cost_code,
                "purchase_flag": line.purchase_flag,
                "unit_price": price,
                "total_qty": tq,
                "total_amount": (tq * price) if tq is not None and price is not None else None,
                "moq": float(line.moq) if line.moq is not None else None,
                "comments": line.comments,
                "qtys": qty_map,
                "qty_manual": manual_map,
            }
        )

    lot_dicts = [
        _lot_dict(
            l,
            user=u,
            edit_department_ids=edit_map.get(l.id, []),
            view_department_ids=view_map.get(l.id, []),
        )
        for l in lots
    ]
    return {
        "can_edit": can_edit_bom(u, db),
        "can_edit_cells": any(ld.get("can_edit_values") for ld in lot_dicts),
        "can_access": True,
        "supplier": {
            "id": str(sup.id),
            "name": sup.name,
            "sheet_key": sup.sheet_key,
            "partner_id": str(sup.partner_id) if sup.partner_id else None,
            "partner_name": sup.partner.name if sup.partner else None,
        },
        "lots": lot_dicts,
        "statuses": statuses,
        "lines": lines_out,
    }


# --- Excel-like sheet ---------------------------------------------------------

FIXED_SHEET_COLS: list[tuple[int, str, str]] = [
    (0, "description", "Описание"),
    (1, "part_number", "Part No"),
    (2, "supplier_pn", "Supplier PN"),
]


def _col_letter(idx: int) -> str:
    n = int(idx)
    if n < 0:
        return "A"
    letters = ""
    while True:
        letters = chr(65 + (n % 26)) + letters
        n = n // 26 - 1
        if n < 0:
            break
    return letters


def _actor_display(user: dict[str, Any]) -> tuple[uuid.UUID | None, str, str]:
    login = str(user.get("login") or "")
    name = " ".join(
        p for p in [str(user.get("first_name") or "").strip(), str(user.get("last_name") or "").strip()] if p
    ).strip()
    if not name:
        name = str(user.get("full_name") or user.get("name") or login or "Пользователь")
    actor_id = None
    raw_id = user.get("id")
    if raw_id and str(raw_id) not in {"local", "anonymous"}:
        try:
            actor_id = uuid.UUID(str(raw_id))
        except ValueError:
            actor_id = None
    return actor_id, login, name


def _history_summary(changes: list[dict[str, Any]]) -> str:
    n = len(changes)
    if n == 0:
        return "Без изменений"
    if n == 1:
        ch = changes[0]
        addr = f"{_col_letter(int(ch['c']))}{int(ch['r']) + 1}"
        after = (ch.get("after_raw") or "∅")[:40]
        return f"{addr} → {after}"
    return f"Изменено ячеек: {n}"


def _sheet_activity_meta(db: Session, supplier_id: uuid.UUID) -> dict[str, Any]:
    last = db.scalars(
        select(BomSheetHistory)
        .where(BomSheetHistory.supplier_id == supplier_id)
        .order_by(BomSheetHistory.created_at.desc())
        .limit(1)
    ).first()
    if not last:
        return {"last_saved_at": None, "last_saved_by": None, "last_saved_summary": None}
    return {
        "last_saved_at": last.created_at.isoformat() if last.created_at else None,
        "last_saved_by": last.actor_name or last.actor_login,
        "last_saved_summary": last.summary,
    }


def list_sheet_history(
    db: Session,
    supplier_id: uuid.UUID,
    user: dict[str, Any],
    *,
    limit: int = 50,
) -> dict[str, Any]:
    _require_access(user, db)
    if not db.get(BomSupplier, supplier_id):
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    lim = max(1, min(int(limit or 50), 200))
    rows = db.scalars(
        select(BomSheetHistory)
        .where(BomSheetHistory.supplier_id == supplier_id)
        .order_by(BomSheetHistory.created_at.desc())
        .limit(lim)
    ).all()
    return {
        "items": [
            {
                "id": str(row.id),
                "actor_login": row.actor_login,
                "actor_name": row.actor_name or row.actor_login,
                "cell_count": row.cell_count,
                "summary": row.summary,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "changes": row.changes_json or [],
            }
            for row in rows
        ]
    }


def restore_sheet_history(
    db: Session,
    supplier_id: uuid.UUID,
    user: dict[str, Any],
    event_id: uuid.UUID,
) -> dict[str, Any]:
    """Откатить сохранение: вернуть before_* из записи истории."""
    _require_edit(user, db)
    event = db.get(BomSheetHistory, event_id)
    if not event or event.supplier_id != supplier_id:
        raise HTTPException(status_code=404, detail="Запись истории не найдена")
    cells = [
        {
            "r": int(ch["r"]),
            "c": int(ch["c"]),
            "raw": ch.get("before_raw") or "",
            "display": ch.get("before_display") or "",
        }
        for ch in (event.changes_json or [])
    ]
    return save_supplier_sheet(db, supplier_id, user, {"cells": cells})


def export_supplier_sheet_xlsx(db: Session, supplier_id: uuid.UUID, user: dict[str, Any]) -> bytes:
    _require_access(user, db)
    from io import BytesIO

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as e:
        raise HTTPException(status_code=500, detail="openpyxl не установлен на сервере") from e

    sheet = get_supplier_sheet(db, supplier_id, user)
    wb = Workbook()
    ws = wb.active
    ws.title = (sheet.get("supplier_name") or "BOM")[:31]

    header_fill = PatternFill("solid", fgColor="1F2937")
    header_font = Font(color="FFFFFF", bold=True)
    formula_font = Font(color="1D4ED8")

    cells_map = {(int(c["r"]), int(c["c"])): c for c in (sheet.get("cells") or [])}
    row_count = max(int(sheet.get("row_count") or 1), 1)
    col_count = max(int(sheet.get("col_count") or 1), 1)

    for r in range(row_count):
        for c in range(col_count):
            cell = cells_map.get((r, c))
            if not cell:
                continue
            raw = cell.get("raw") or ""
            display = cell.get("display") or ""
            xl = ws.cell(row=r + 1, column=c + 1)
            if raw.startswith("="):
                xl.value = raw
                xl.font = formula_font
            else:
                txt = raw if raw != "" else display
                if txt and re.fullmatch(r"-?\d+(\.\d+)?", str(txt).strip()):
                    xl.value = float(txt)
                else:
                    xl.value = txt
            fill = (cell.get("fill") or "").lstrip("#")
            if fill and re.fullmatch(r"[0-9A-Fa-f]{6}", fill):
                xl.fill = PatternFill("solid", fgColor=fill.upper())
            if r == 0:
                if not fill:
                    xl.fill = header_fill
                xl.font = header_font
                xl.alignment = Alignment(wrap_text=True, vertical="center")

    for c in range(1, col_count + 1):
        ws.column_dimensions[get_column_letter(c)].width = 14 if c > 3 else 28
    ws.freeze_panes = "D2"
    if row_count > 0 and col_count > 0:
        ws.auto_filter.ref = f"A1:{get_column_letter(col_count)}{row_count}"

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _assign_sheet_columns(db: Session, lots: list[BomLot]) -> dict[str, int]:
    """Разложить столбцы: fixed → позиции → TOTAL QTY/PRICE/TOTAL → обычные."""
    pos = sorted([l for l in lots if bool(getattr(l, "is_position", True))], key=lambda x: x.sort_order)
    other = sorted([l for l in lots if not bool(getattr(l, "is_position", True))], key=lambda x: x.sort_order)
    col = 3
    for lot in pos:
        lot.sheet_col_index = col
        col += 1
    calc = {"total_qty": col, "price": col + 1, "total": col + 2}
    col += 3
    for lot in other:
        lot.sheet_col_index = col
        col += 1
    db.flush()
    return calc


def _cell_key(r: int, c: int) -> str:
    return f"{r}:{c}"


def _set_cell_map(cells: dict[str, dict[str, str]], r: int, c: int, raw: Any, display: Any = None) -> None:
    raw_s = "" if raw is None else str(raw)
    if raw_s == "" and display is None:
        return
    disp = raw_s if display is None else str(display)
    cells[_cell_key(r, c)] = {"raw": raw_s, "display": disp}


def _hydrate_sheet_from_lines(
    db: Session,
    supplier_id: uuid.UUID,
    lots: list[BomLot],
    calc: dict[str, int],
) -> dict[str, dict[str, str]]:
    """Построить сетку из BomLine / BomLineQty и записать в bom_sheet_cells."""
    lines = db.scalars(
        select(BomLine)
        .where(BomLine.supplier_id == supplier_id)
        .options(selectinload(BomLine.qtys))
        .order_by(BomLine.sort_order)
    ).all()
    cells: dict[str, dict[str, str]] = {}
    # header
    for c, _kind, label in FIXED_SHEET_COLS:
        _set_cell_map(cells, 0, c, label, label)
    pos_lots = [l for l in lots if bool(getattr(l, "is_position", True))]
    other_lots = [l for l in lots if not bool(getattr(l, "is_position", True))]
    for lot in pos_lots + other_lots:
        if lot.sheet_col_index is None:
            continue
        label = lot.label or _short_lot_label(lot)
        _set_cell_map(cells, 0, int(lot.sheet_col_index), label, label)
    _set_cell_map(cells, 0, calc["total_qty"], "TOTAL QUANTITY", "TOTAL QUANTITY")
    _set_cell_map(cells, 0, calc["price"], "PRICE", "PRICE")
    _set_cell_map(cells, 0, calc["total"], "TOTAL", "TOTAL")

    pos_cols = sorted(
        int(l.sheet_col_index) for l in pos_lots if l.sheet_col_index is not None
    )
    for i, line in enumerate(lines):
        r = i + 1
        _set_cell_map(cells, r, 0, line.description or "")
        _set_cell_map(cells, r, 1, line.part_number or "")
        _set_cell_map(cells, r, 2, line.supplier_part_number or line.alt_part_number or "")
        qty_by_lot = {q.lot_id: q for q in line.qtys}
        for lot in pos_lots + other_lots:
            if lot.sheet_col_index is None:
                continue
            q = qty_by_lot.get(lot.id)
            if q and q.qty is not None and Decimal(str(q.qty)) != 0:
                val = float(q.qty)
                raw = str(int(val)) if val == int(val) else str(val)
                _set_cell_map(cells, r, int(lot.sheet_col_index), raw, raw)
        # formulas
        tq_c = calc["total_qty"]
        pr_c = calc["price"]
        tot_c = calc["total"]
        excel_row = r + 1  # Univer/Excel 1-based rows in formulas; our r is 0-based header
        if pos_cols:
            a = _col_letter(pos_cols[0])
            b = _col_letter(pos_cols[-1])
            formula = f"=SUM({a}{excel_row}:{b}{excel_row})"
        else:
            formula = "0"
        _set_cell_map(cells, r, tq_c, formula, str(line.total_qty or ""))
        price = float(line.unit_price) if line.unit_price is not None else None
        if price is not None:
            raw_p = str(int(price)) if price == int(price) else str(price)
            _set_cell_map(cells, r, pr_c, raw_p, raw_p)
        tot_f = f"={_col_letter(tq_c)}{excel_row}*{_col_letter(pr_c)}{excel_row}"
        amount = None
        if line.total_qty is not None and price is not None:
            amount = float(line.total_qty) * price
        _set_cell_map(cells, r, tot_c, tot_f, "" if amount is None else str(amount))

    db.execute(delete(BomSheetCell).where(BomSheetCell.supplier_id == supplier_id))
    for key, payload in cells.items():
        rs, cs = key.split(":")
        db.add(
            BomSheetCell(
                supplier_id=supplier_id,
                row_index=int(rs),
                col_index=int(cs),
                raw=payload["raw"],
                display=payload.get("display") or "",
                fill=payload.get("fill") or "",
            )
        )
    db.flush()
    return cells


def _load_cells_map(db: Session, supplier_id: uuid.UUID) -> dict[str, dict[str, str]]:
    rows = db.scalars(select(BomSheetCell).where(BomSheetCell.supplier_id == supplier_id)).all()
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        out[_cell_key(row.row_index, row.col_index)] = {
            "raw": row.raw or "",
            "display": row.display or "",
            "fill": getattr(row, "fill", "") or "",
        }
    return out


def _columns_meta(
    lots: list[BomLot],
    calc: dict[str, int],
    user: dict[str, Any],
    edit_map: dict[uuid.UUID, list[str]],
    view_map: dict[uuid.UUID, list[str]],
    *,
    include_totals: bool = True,
) -> list[dict[str, Any]]:
    meta: list[dict[str, Any]] = []
    privileged = can_edit_bom(user)
    for c, kind, label in FIXED_SHEET_COLS:
        meta.append(
            {
                "col_index": c,
                "kind": kind,
                "label": label,
                "lot_id": None,
                "is_position": False,
                "can_edit": privileged,
                "can_view": True,
                "readonly": kind == "description" and False,
            }
        )
    for lot in lots:
        if lot.sheet_col_index is None:
            continue
        edits = edit_map.get(lot.id, [])
        views = view_map.get(lot.id, [])
        if not can_view_column(user, views, edits):
            continue
        meta.append(
            {
                "col_index": int(lot.sheet_col_index),
                "kind": "lot",
                "label": lot.label,
                "lot_id": str(lot.id),
                "is_position": bool(lot.is_position),
                "can_edit": can_edit_column(user, edits, views),
                "can_view": True,
                "edit_department_ids": edits,
                "view_department_ids": views,
                "short_label": _short_lot_label(lot),
            }
        )
    if include_totals:
        for kind, label in (
            ("total_qty", "TOTAL QUANTITY"),
            ("price", "PRICE"),
            ("total", "TOTAL"),
        ):
            meta.append(
                {
                    "col_index": calc[kind],
                    "kind": kind,
                    "label": label,
                    "lot_id": None,
                    "is_position": False,
                    "can_edit": privileged and kind == "price",
                    "can_view": True,
                    "formula_col": kind in {"total_qty", "total"},
                }
            )
    meta.sort(key=lambda x: x["col_index"])
    return meta


def get_supplier_sheet(db: Session, supplier_id: uuid.UUID, user: dict[str, Any]) -> dict[str, Any]:
    _require_access(user, db)
    sup = db.get(BomSupplier, supplier_id)
    if not sup:
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    all_lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    calc = _assign_sheet_columns(db, all_lots)
    cells = _load_cells_map(db, supplier_id)
    if not cells:
        cells = _hydrate_sheet_from_lines(db, supplier_id, all_lots, calc)
        db.commit()
    else:
        db.commit()  # persist sheet_col_index updates
    edit_map, view_map = _permissions_maps(db)
    privileged = can_edit_bom(user, db)
    visible_lots = _visible_lots(all_lots, user, edit_map, view_map)
    columns = _columns_meta(
        visible_lots, calc, user, edit_map, view_map, include_totals=privileged
    )
    can_edit_map = {str(c["col_index"]): bool(c.get("can_edit")) for c in columns}
    # Скрытые lot-столбцы: не отдаём значения и помечаем для UI
    hidden_cols: list[int] = []
    for lot in all_lots:
        if lot.sheet_col_index is None:
            continue
        if can_view_column(user, view_map.get(lot.id, []), edit_map.get(lot.id, [])):
            continue
        hidden_cols.append(int(lot.sheet_col_index))
        can_edit_map[str(int(lot.sheet_col_index))] = False
    if not privileged:
        for kind in ("total_qty", "price", "total"):
            hidden_cols.append(int(calc[kind]))
            can_edit_map[str(int(calc[kind]))] = False
    hidden_set = set(hidden_cols)
    max_row = max((int(k.split(":")[0]) for k in cells), default=0)
    max_col = max((int(k.split(":")[1]) for k in cells), default=2)
    for c in columns:
        max_col = max(max_col, int(c["col_index"]))
    lot_dicts = [
        _lot_dict(
            l,
            user=user,
            edit_department_ids=edit_map.get(l.id, []),
            view_department_ids=view_map.get(l.id, []),
        )
        for l in visible_lots
    ]
    can_edit_cells = privileged or any(ld.get("can_edit_values") for ld in lot_dicts)
    return {
        "supplier_id": str(supplier_id),
        "supplier_name": sup.name,
        "can_edit": privileged,
        "can_edit_cells": can_edit_cells,
        "header_row": 0,
        "data_start_row": 1,
        "calc_cols": calc if privileged else {},
        "columns": columns,
        "can_edit_map": can_edit_map,
        "hidden_col_indices": sorted(hidden_set),
        "row_count": max_row + 1,
        "col_count": max_col + 1,
        "cells": [
            {
                "r": int(k.split(":")[0]),
                "c": int(k.split(":")[1]),
                "raw": v["raw"],
                "display": v.get("display") or "",
                "fill": v.get("fill") or "",
            }
            for k, v in cells.items()
            if int(k.split(":")[1]) not in hidden_set
        ],
        "lots": lot_dicts,
        **_sheet_activity_meta(db, supplier_id),
    }


def save_supplier_sheet(
    db: Session,
    supplier_id: uuid.UUID,
    user: dict[str, Any],
    body: dict[str, Any],
) -> dict[str, Any]:
    _require_access(user, db)
    sup = db.get(BomSupplier, supplier_id)
    if not sup:
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    calc = _assign_sheet_columns(db, lots)
    edit_map, view_map = _permissions_maps(db)
    privileged = can_edit_bom(user, db)
    col_lot: dict[int, BomLot] = {
        int(l.sheet_col_index): l for l in lots if l.sheet_col_index is not None
    }
    patches = body.get("cells") or []
    if not isinstance(patches, list):
        raise HTTPException(status_code=400, detail="cells должен быть массивом")

    existing = {
        (row.row_index, row.col_index): row
        for row in db.scalars(select(BomSheetCell).where(BomSheetCell.supplier_id == supplier_id)).all()
    }
    rejected = 0
    saved = 0
    history_changes: list[dict[str, Any]] = []
    for item in patches:
        try:
            r = int(item.get("r"))
            c = int(item.get("c"))
        except (TypeError, ValueError):
            continue
        if r < 0 or c < 0:
            continue
        # permissions
        if c in col_lot:
            lot = col_lot[c]
            edits = edit_map.get(lot.id, [])
            views = view_map.get(lot.id, [])
            if not can_edit_column(user, edits, views):
                rejected += 1
                continue
        elif c == calc.get("total_qty") or c == calc.get("total") or c == calc.get("price") or c <= 2:
            if not privileged:
                rejected += 1
                continue
        else:
            if not privileged:
                rejected += 1
                continue
        raw = "" if item.get("raw") is None else str(item.get("raw"))
        display = "" if item.get("display") is None else str(item.get("display"))
        if not display and raw and not raw.startswith("="):
            display = raw
        fill_provided = "fill" in item and item.get("fill") is not None
        fill_val = _normalize_fill(item.get("fill")) if fill_provided else None
        row = existing.get((r, c))
        before_raw = (row.raw if row else "") or ""
        before_display = (row.display if row else "") or ""
        before_fill = (getattr(row, "fill", "") if row else "") or ""
        after_fill = fill_val if fill_provided else before_fill
        if before_raw == raw and before_display == display and before_fill == after_fill:
            continue
        history_changes.append(
            {
                "r": r,
                "c": c,
                "addr": f"{_col_letter(c)}{r + 1}",
                "before_raw": before_raw,
                "after_raw": raw,
                "before_display": before_display,
                "after_display": display,
                "before_fill": before_fill,
                "after_fill": after_fill,
            }
        )
        if raw == "" and display == "" and not after_fill:
            if row:
                db.delete(row)
                existing.pop((r, c), None)
                saved += 1
            continue
        if not row:
            row = BomSheetCell(supplier_id=supplier_id, row_index=r, col_index=c)
            db.add(row)
            existing[(r, c)] = row
        row.raw = raw
        row.display = display
        if fill_provided:
            row.fill = after_fill
        saved += 1

    if history_changes:
        actor_id, login, name = _actor_display(user)
        db.add(
            BomSheetHistory(
                supplier_id=supplier_id,
                actor_id=actor_id,
                actor_login=login,
                actor_name=name,
                cell_count=len(history_changes),
                summary=_history_summary(history_changes),
                changes_json=history_changes,
            )
        )

    # sync back to lines/qtys for matrix compatibility (data rows only)
    _sync_sheet_to_lines(db, supplier_id, lots, calc, existing)
    db.commit()
    return {
        "ok": True,
        "saved": saved,
        "rejected": rejected,
        "sheet": get_supplier_sheet(db, supplier_id, user),
        "history_summary": _history_summary(history_changes) if history_changes else None,
    }


def _sync_sheet_to_lines(
    db: Session,
    supplier_id: uuid.UUID,
    lots: list[BomLot],
    calc: dict[str, int],
    existing: dict[tuple[int, int], BomSheetCell],
) -> None:
    """Обновить BomLine / BomLineQty по ячейкам (строки данных)."""
    max_row = max((r for r, _c in existing.keys()), default=0)
    lines = list(
        db.scalars(
            select(BomLine)
            .where(BomLine.supplier_id == supplier_id)
            .options(selectinload(BomLine.qtys))
            .order_by(BomLine.sort_order)
        ).all()
    )
    pos_ids = {l.id for l in lots if bool(getattr(l, "is_position", True))}

    def cell_raw(r: int, c: int) -> str:
        row = existing.get((r, c))
        return (row.raw if row else "") or ""

    def cell_num(r: int, c: int) -> Decimal | None:
        row = existing.get((r, c))
        if not row:
            return None
        txt = (row.display or row.raw or "").strip()
        if not txt or txt.startswith("="):
            # try display only; formula results should be in display from client
            txt = (row.display or "").strip()
        return _num(txt)

    for r in range(1, max_row + 1):
        desc = cell_raw(r, 0).strip()
        if not desc or desc.upper() in {"DESCRIPTION", "Описание".upper()}:
            continue
        idx = r - 1
        if idx < len(lines):
            line = lines[idx]
        else:
            line = BomLine(
                supplier_id=supplier_id,
                description=desc,
                sort_order=idx + 1,
                total_qty=Decimal("0"),
            )
            db.add(line)
            db.flush()
            lines.append(line)
        line.description = desc
        line.part_number = cell_raw(r, 1).strip()
        line.supplier_part_number = cell_raw(r, 2).strip()
        price = cell_num(r, calc["price"])
        if price is not None:
            line.unit_price = price
        for lot in lots:
            if lot.sheet_col_index is None:
                continue
            qv = cell_num(r, int(lot.sheet_col_index))
            if qv is None:
                continue
            target = _get_or_create_qty(db, line.id, lot.id)
            target.qty = qv
            target.is_manual = True
        # refresh total from position qtys
        total = Decimal("0")
        for q in db.scalars(select(BomLineQty).where(BomLineQty.line_id == line.id)).all():
            if q.lot_id in pos_ids and q.qty is not None:
                total += Decimal(str(q.qty))
        # prefer computed TOTAL QUANTITY display if present
        tq = cell_num(r, calc["total_qty"])
        line.total_qty = tq if tq is not None else total


def rebuild_sheet_totals(db: Session, supplier_id: uuid.UUID, user: dict[str, Any]) -> dict[str, Any]:
    """Пересобрать формулы TOTAL QUANTITY / TOTAL по позициям."""
    _require_edit(user, db)
    lots = list(db.scalars(select(BomLot).order_by(BomLot.sort_order)).all())
    calc = _assign_sheet_columns(db, lots)
    existing = {
        (row.row_index, row.col_index): row
        for row in db.scalars(select(BomSheetCell).where(BomSheetCell.supplier_id == supplier_id)).all()
    }
    if not existing:
        _hydrate_sheet_from_lines(db, supplier_id, lots, calc)
        db.commit()
        return get_supplier_sheet(db, supplier_id, user)

    pos_cols = sorted(
        int(l.sheet_col_index)
        for l in lots
        if bool(getattr(l, "is_position", True)) and l.sheet_col_index is not None
    )
    max_row = max((r for r, _c in existing.keys()), default=0)
    for r in range(1, max_row + 1):
        excel_row = r + 1
        if pos_cols:
            formula = f"=SUM({_col_letter(pos_cols[0])}{excel_row}:{_col_letter(pos_cols[-1])}{excel_row})"
        else:
            formula = "0"
        tq_c = calc["total_qty"]
        pr_c = calc["price"]
        tot_c = calc["total"]
        row = existing.get((r, tq_c))
        if not row:
            row = BomSheetCell(supplier_id=supplier_id, row_index=r, col_index=tq_c)
            db.add(row)
            existing[(r, tq_c)] = row
        row.raw = formula
        tot_row = existing.get((r, tot_c))
        if not tot_row:
            tot_row = BomSheetCell(supplier_id=supplier_id, row_index=r, col_index=tot_c)
            db.add(tot_row)
            existing[(r, tot_c)] = tot_row
        tot_row.raw = f"={_col_letter(tq_c)}{excel_row}*{_col_letter(pr_c)}{excel_row}"
    db.commit()
    return get_supplier_sheet(db, supplier_id, user)
