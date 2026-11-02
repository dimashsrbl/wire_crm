"""Справочник товаров и поставщиков."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models.orm import CatalogGood, CatalogSupplier, IncomingCheck, TransferAct
from backend.services import ncr_service as ncr_svc
from backend.services import pr_service as pr_svc
from backend.services.transfer_act_service import is_technician_user_id


def norm_key(value: Any, limit: int = 256) -> str:
    return " ".join(str(value or "").strip().casefold().split())[:limit]


def unit_key(value: Any) -> str:
    return norm_key(value, 64) or "шт"


_PART_LETTER = "A-Za-zА-Яа-яЁё"
_PART_TOKEN = re.compile(
    rf"(?<![{_PART_LETTER}0-9])"
    rf"([{_PART_LETTER}]{{2,}}(?:-[{_PART_LETTER}0-9]+)*\d[{_PART_LETTER}0-9_-]*)"
    rf"(?![{_PART_LETTER}0-9])"
)


def part_tokens(value: Any) -> list[str]:
    return [match.group(1) for match in _PART_TOKEN.finditer(str(value or ""))]


def _tidy_good_name(value: str) -> str:
    text = re.sub(r"\s+([,;])", r"\1", value)
    text = text.replace(".,", ",").replace(".;", ";")
    text = re.sub(r"([,;])(?:\s*[,;])+", r"\1", text)
    text = text.strip(" ,;")
    return " ".join(text.split())


def split_embedded_part(name: str, part_number: str = "") -> tuple[str, str]:
    """Если номер детали вписан в название, отделяет его."""
    title = " ".join(str(name or "").split())
    part = " ".join(str(part_number or "").split())
    token = part or ""
    if not token:
        tokens = part_tokens(title)
        if not tokens:
            return title, ""
        token = max(tokens, key=len)
    if token and title:
        title = _PART_TOKEN.sub(lambda match: "" if match.group(1).casefold() == token.casefold() else match.group(0), title)
        title = _tidy_good_name(title)
    return title or token, token[:256]


def can_view_catalog(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") in {"admin", "management"}:
        return True
    if not user.get("id"):
        return False
    try:
        uid = uuid.UUID(str(user["id"]))
    except (TypeError, ValueError):
        return False
    from backend.services.wh_service import can_record_issue

    return (
        ncr_svc.is_otk_user_id(db, uid)
        or pr_svc.is_procurement_user_id(db, uid)
        or is_technician_user_id(db, uid)
        or can_record_issue(db, user)
    )


def can_manage_catalog(db: Session, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    if user.get("role") == "management":
        return False
    return can_view_catalog(db, user)


def _require_view(db: Session, user: dict[str, Any]) -> None:
    if not can_view_catalog(db, user):
        raise HTTPException(status_code=403, detail="Нет доступа к справочнику")


def _require_manage(db: Session, user: dict[str, Any]) -> None:
    if not can_manage_catalog(db, user):
        raise HTTPException(status_code=403, detail="Менять справочник могут ОТК, закуп, техник и склад")


def _actor_id(user: dict[str, Any] | None) -> uuid.UUID | None:
    if not user or not user.get("id"):
        return None
    try:
        return uuid.UUID(str(user["id"]))
    except (TypeError, ValueError):
        return None


def _supplier_dict(row: CatalogSupplier) -> dict[str, Any]:
    return {"id": str(row.id), "name": row.name}


def _good_dict(row: CatalogGood) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "part_number": row.part_number or "",
        "unit": row.unit or "",
    }


def list_suppliers(db: Session, user: dict[str, Any], query: str = "") -> dict[str, Any]:
    _require_view(db, user)
    q = select(CatalogSupplier).where(CatalogSupplier.is_active.is_(True)).order_by(CatalogSupplier.name)
    needle = norm_key(query)
    if needle:
        q = q.where(CatalogSupplier.name_key.contains(needle))
    rows = db.scalars(q.limit(300)).all()
    return {"can_manage": can_manage_catalog(db, user), "items": [_supplier_dict(row) for row in rows]}


def list_goods(db: Session, user: dict[str, Any], query: str = "") -> dict[str, Any]:
    _require_view(db, user)
    q = select(CatalogGood).where(CatalogGood.is_active.is_(True)).order_by(CatalogGood.name)
    needle = norm_key(query)
    if needle:
        like = f"%{needle}%"
        q = q.where(or_(CatalogGood.name_key.ilike(like), CatalogGood.part_key.ilike(like)))
    rows = db.scalars(q.limit(300)).all()
    return {"can_manage": can_manage_catalog(db, user), "items": [_good_dict(row) for row in rows]}


def find_or_create_supplier(
    db: Session,
    name: str,
    created_by: uuid.UUID | None = None,
) -> CatalogSupplier | None:
    title = " ".join(str(name or "").split())[:256]
    key = norm_key(title)
    if not key:
        return None
    found = db.scalar(select(CatalogSupplier).where(CatalogSupplier.name_key == key))
    if found:
        if not found.is_active:
            found.is_active = True
        return found
    row = CatalogSupplier(name=title, name_key=key, created_by_id=created_by)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        found = db.scalar(select(CatalogSupplier).where(CatalogSupplier.name_key == key))
        if found:
            return found
        raise
    return row


def find_or_create_good(
    db: Session,
    name: str,
    part_number: str = "",
    unit: str = "",
    created_by: uuid.UUID | None = None,
) -> CatalogGood | None:
    title, part = split_embedded_part(name, part_number)
    title = title[:1024]
    part = part[:256]
    part_k = norm_key(part)
    unit_k = unit_key(unit)
    if not title and not part_k:
        return None
    if part_k:
        found = db.scalar(select(CatalogGood).where(CatalogGood.part_key == part_k))
        if found:
            if not found.is_active:
                found.is_active = True
            return found
    else:
        found = db.scalar(
            select(CatalogGood).where(
                CatalogGood.part_key == "",
                CatalogGood.name_key == norm_key(title, 1024),
                CatalogGood.unit_key == unit_k,
            )
        )
        if found:
            if not found.is_active:
                found.is_active = True
            return found
    row = CatalogGood(
        name=title or part,
        part_number=part,
        unit="" if not str(unit or "").strip() else " ".join(str(unit).split())[:64],
        part_key=part_k,
        name_key=norm_key(title or part, 1024),
        unit_key=unit_k,
        created_by_id=created_by,
    )
    if not row.unit:
        row.unit = "шт" if unit_k == "шт" else row.unit
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        if part_k:
            found = db.scalar(select(CatalogGood).where(CatalogGood.part_key == part_k))
        else:
            found = db.scalar(
                select(CatalogGood).where(
                    CatalogGood.part_key == "",
                    CatalogGood.name_key == row.name_key,
                    CatalogGood.unit_key == unit_k,
                )
            )
        if found:
            return found
        raise
    return row


def create_supplier(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_manage(db, user)
    row = find_or_create_supplier(db, str(body.get("name") or ""), _actor_id(user))
    if not row:
        raise HTTPException(status_code=400, detail="Укажите поставщика")
    db.commit()
    return _supplier_dict(row)


def create_good(db: Session, user: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    _require_manage(db, user)
    row = find_or_create_good(
        db,
        str(body.get("name") or ""),
        str(body.get("part_number") or ""),
        str(body.get("unit") or ""),
        _actor_id(user),
    )
    if not row:
        raise HTTPException(status_code=400, detail="Укажите товар")
    db.commit()
    return _good_dict(row)


def update_good(db: Session, user: dict[str, Any], good_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_manage(db, user)
    row = db.get(CatalogGood, good_id)
    if not row or not row.is_active:
        raise HTTPException(status_code=404, detail="Товар не найден")
    name = row.name
    part = row.part_number or ""
    unit = row.unit or ""
    if "name" in body:
        name = " ".join(str(body.get("name") or "").split())[:1024]
    if "part_number" in body:
        part = " ".join(str(body.get("part_number") or "").split())[:256]
    if "unit" in body:
        unit = " ".join(str(body.get("unit") or "").split())[:64]
    if "name" in body or "part_number" in body:
        name, part = split_embedded_part(name, part)
        name = name[:1024]
        part = part[:256]
    if not name and not part:
        raise HTTPException(status_code=400, detail="Укажите название")
    if not name:
        name = part
    part_k = norm_key(part)
    unit_k = unit_key(unit)
    if part_k:
        other = db.scalar(select(CatalogGood).where(CatalogGood.part_key == part_k, CatalogGood.id != row.id))
    else:
        other = db.scalar(
            select(CatalogGood).where(
                CatalogGood.part_key == "",
                CatalogGood.name_key == norm_key(name, 1024),
                CatalogGood.unit_key == unit_k,
                CatalogGood.id != row.id,
            )
        )
    if other:
        raise HTTPException(status_code=400, detail="Такой товар уже есть")
    row.name = name
    row.part_number = part
    row.unit = unit or ("шт" if unit_k == "шт" else "")
    row.part_key = part_k
    row.name_key = norm_key(name, 1024)
    row.unit_key = unit_k
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Такой товар уже есть") from None
    return _good_dict(row)


def delete_good(db: Session, user: dict[str, Any], good_id: uuid.UUID) -> dict[str, Any]:
    _require_manage(db, user)
    row = db.get(CatalogGood, good_id)
    if not row or not row.is_active:
        raise HTTPException(status_code=404, detail="Товар не найден")
    row.is_active = False
    db.commit()
    return {"ok": True}


def update_supplier(db: Session, user: dict[str, Any], supplier_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    _require_manage(db, user)
    row = db.get(CatalogSupplier, supplier_id)
    if not row or not row.is_active:
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    title = " ".join(str(body.get("name") or "").split())[:256]
    key = norm_key(title)
    if not key:
        raise HTTPException(status_code=400, detail="Укажите поставщика")
    other = db.scalar(select(CatalogSupplier).where(CatalogSupplier.name_key == key, CatalogSupplier.id != row.id))
    if other:
        raise HTTPException(status_code=400, detail="Такой поставщик уже есть")
    row.name = title
    row.name_key = key
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Такой поставщик уже есть") from None
    return _supplier_dict(row)


def delete_supplier(db: Session, user: dict[str, Any], supplier_id: uuid.UUID) -> dict[str, Any]:
    _require_manage(db, user)
    row = db.get(CatalogSupplier, supplier_id)
    if not row or not row.is_active:
        raise HTTPException(status_code=404, detail="Поставщик не найден")
    row.is_active = False
    db.commit()
    return {"ok": True}


def attach_incoming(db: Session, row: IncomingCheck, user_id: uuid.UUID | None) -> None:
    supplier = find_or_create_supplier(db, row.supplier, user_id) if (row.supplier or "").strip() else None
    row.supplier_id = supplier.id if supplier else None
    for line in row.lines:
        if not (line.description or "").strip() and not (line.part_number or "").strip():
            line.good_id = None
            continue
        good = find_or_create_good(db, line.description, line.part_number, line.unit, user_id)
        line.good_id = good.id if good else None


_SKIP_CATALOG = {
    "",
    "—",
    "-",
    "описание",
    "№ детали",
    "из списка или новое",
    "№ из списка",
}


def worth_catalog_text(value: Any) -> bool:
    text = " ".join(str(value or "").split())
    return text.casefold() not in _SKIP_CATALOG and len(text) >= 2


def import_known_catalog(db: Session) -> dict[str, int]:
    """Карточки из уже введённых актов, входного контроля, склада и поставщиков NCR.

    Остатки не двигает: в справочник попадает только название.
    """
    from sqlalchemy.orm import selectinload

    from backend.models.orm import NcrReport, WhIssueLog, WhLine

    stats = {"act_lines": 0, "ic_lines": 0, "issue_items": 0, "wh_lines": 0, "suppliers": 0}
    acts = db.scalars(select(TransferAct).options(selectinload(TransferAct.lines))).unique().all()
    for act in acts:
        for line in act.lines:
            if not worth_catalog_text(line.description) and not worth_catalog_text(line.part_number):
                continue
            good = find_or_create_good(db, line.description, line.part_number, "шт", act.creator_id)
            if good:
                line.good_id = good.id
                stats["act_lines"] += 1
    checks = db.scalars(select(IncomingCheck).options(selectinload(IncomingCheck.lines))).unique().all()
    for check in checks:
        if worth_catalog_text(check.supplier):
            supplier = find_or_create_supplier(db, check.supplier, check.creator_id)
            if supplier:
                check.supplier_id = supplier.id
                stats["suppliers"] += 1
        for line in check.lines:
            if not worth_catalog_text(line.description) and not worth_catalog_text(line.part_number):
                continue
            good = find_or_create_good(db, line.description, line.part_number, line.unit, check.creator_id)
            if good:
                line.good_id = good.id
                stats["ic_lines"] += 1
    for line in db.scalars(select(WhLine)).all():
        if not worth_catalog_text(line.name):
            continue
        if find_or_create_good(db, line.name, "", line.unit, None):
            stats["wh_lines"] += 1
    for row in db.scalars(select(WhIssueLog).where(WhIssueLog.deleted_at.is_(None))).all():
        if not worth_catalog_text(row.item_name):
            continue
        if find_or_create_good(db, row.item_name, "", row.unit, row.issuer_id):
            stats["issue_items"] += 1
    for name in db.scalars(select(NcrReport.supplier_name).where(NcrReport.supplier_name != "")).all():
        if worth_catalog_text(name) and find_or_create_supplier(db, name, None):
            stats["suppliers"] += 1
    stats["parts_split"] = repair_embedded_parts(db)
    db.flush()
    return stats


def repair_embedded_parts(db: Session) -> int:
    """Вынимает номер из названия, если колонка номера пустая."""
    changed = 0
    seen: set[str] = set()
    rows = db.scalars(select(CatalogGood).where(CatalogGood.part_number == "")).all()
    for row in rows:
        title, part = split_embedded_part(row.name, "")
        part_k = norm_key(part)
        if not part_k or part_k in seen:
            continue
        other = db.scalar(
            select(CatalogGood).where(CatalogGood.part_key == part_k, CatalogGood.id != row.id)
        )
        if other:
            seen.add(part_k)
            continue
        seen.add(part_k)
        row.part_number = part[:256]
        row.part_key = part_k
        if title and title != row.name:
            row.name = title[:1024]
            row.name_key = norm_key(title, 1024)
        changed += 1
    return changed


def attach_act(db: Session, row: TransferAct, user_id: uuid.UUID | None) -> None:
    for line in row.lines:
        if not (line.description or "").strip() and not (line.part_number or "").strip():
            line.good_id = None
            continue
        good = find_or_create_good(db, line.description, line.part_number, "шт", user_id)
        line.good_id = good.id if good else None
