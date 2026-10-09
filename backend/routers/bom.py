from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.services import bom_service as bs

router = APIRouter(prefix="/api/bom", tags=["bom"])


class BomLotIn(BaseModel):
    label: str = Field(min_length=1, max_length=256)
    code: str = ""
    platform: str = ""
    kits_qty: int = 0
    is_reserve: bool = False
    is_position: bool = True
    calc_mode: str = "manual"
    base_lot_id: uuid.UUID | None = None
    reserve_ratio: float | None = None
    sort_order: int | None = None
    edit_department_ids: list[uuid.UUID] = Field(default_factory=list)
    view_department_ids: list[uuid.UUID] = Field(default_factory=list)
    insert_before_lot_id: uuid.UUID | None = None
    insert_after_lot_id: uuid.UUID | None = None


class BomLotPatch(BaseModel):
    label: str | None = None
    code: str | None = None
    platform: str | None = None
    kits_qty: int | None = None
    is_reserve: bool | None = None
    is_position: bool | None = None
    calc_mode: str | None = None
    base_lot_id: uuid.UUID | None = None
    reserve_ratio: float | None = None
    sort_order: int | None = None
    edit_department_ids: list[uuid.UUID] | None = None
    view_department_ids: list[uuid.UUID] | None = None


class BomQtyIn(BaseModel):
    qty: float | int | str = 0
    manual: bool = True


class BomCellIn(BaseModel):
    status_text: str = ""
    note: str = ""
    percent: int | None = None
    fill: str | None = None


class BomLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=1024)
    part_number: str = ""
    supplier_part_number: str = ""
    alt_part_number: str = ""
    cost_code: str = ""
    purchase_flag: str = "P"
    unit_price: float | None = None
    moq: float | None = None
    comments: str = ""


class BomLinePatch(BaseModel):
    description: str | None = None
    part_number: str | None = None
    supplier_part_number: str | None = None
    alt_part_number: str | None = None
    cost_code: str | None = None
    purchase_flag: str | None = None
    unit_price: float | None = None
    moq: float | None = None
    comments: str | None = None


class BomSupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    sheet_key: str = ""


class BomRecalcIn(BaseModel):
    lot_id: uuid.UUID | None = None
    force: bool = False


@router.get("/matrix")
def bom_matrix(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.matrix(db, user)


@router.get("/suppliers/{supplier_id}")
def bom_supplier(supplier_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.supplier_detail(db, supplier_id, user)


@router.post("/import-mvp")
def bom_import_mvp(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    bs._require_edit(user)
    return bs.import_mvp_from_excel(db)


@router.post("/lots")
def bom_create_lot(body: BomLotIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.create_lot(db, user, body.model_dump())


@router.patch("/lots/{lot_id}")
def bom_update_lot(lot_id: uuid.UUID, body: BomLotPatch, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.update_lot(db, user, lot_id, body.model_dump(exclude_unset=True))


@router.delete("/lots/{lot_id}")
def bom_delete_lot(lot_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.delete_lot(db, user, lot_id)


class BomLotReorderIn(BaseModel):
    lot_ids: list[uuid.UUID]
    is_position: bool = True


@router.post("/lots/reorder")
def bom_reorder_lots(body: BomLotReorderIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.reorder_lots(db, user, body.model_dump())


@router.put("/lines/{line_id}/qtys/{lot_id}")
def bom_set_qty(line_id: uuid.UUID, lot_id: uuid.UUID, body: BomQtyIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.set_qty(db, user, line_id, lot_id, qty=body.qty, manual=body.manual)


@router.put("/cells/{supplier_id}/{lot_id}")
def bom_set_cell(
    supplier_id: uuid.UUID,
    lot_id: uuid.UUID,
    body: BomCellIn,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return bs.set_cell_status(
        db,
        user,
        supplier_id,
        lot_id,
        status_text=body.status_text,
        note=body.note,
        percent=body.percent,
        fill=body.fill,
    )


@router.post("/suppliers")
def bom_create_supplier(body: BomSupplierIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.create_supplier(db, user, body.model_dump())


@router.post("/suppliers/{supplier_id}/lines")
def bom_create_line(supplier_id: uuid.UUID, body: BomLineIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.create_line(db, user, supplier_id, body.model_dump())


@router.patch("/lines/{line_id}")
def bom_update_line(line_id: uuid.UUID, body: BomLinePatch, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.update_line(db, user, line_id, body.model_dump(exclude_unset=True))


@router.delete("/lines/{line_id}")
def bom_delete_line(line_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.delete_line(db, user, line_id)


@router.post("/recalc")
def bom_recalc(body: BomRecalcIn, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    bs._require_edit(user)
    if body.lot_id:
        return bs.recalc_lot_qtys(db, body.lot_id, force=body.force)
    return bs.recalc_all_formula_lots(db, force=body.force)


class BomSheetCellPatch(BaseModel):
    r: int
    c: int
    raw: str = ""
    display: str = ""
    fill: str | None = None


class BomSheetPut(BaseModel):
    cells: list[BomSheetCellPatch] = Field(default_factory=list)


@router.get("/suppliers/{supplier_id}/sheet")
def bom_get_sheet(supplier_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.get_supplier_sheet(db, supplier_id, user)


@router.put("/suppliers/{supplier_id}/sheet")
def bom_put_sheet(supplier_id: uuid.UUID, body: BomSheetPut, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.save_supplier_sheet(db, supplier_id, user, body.model_dump())


@router.get("/suppliers/{supplier_id}/sheet/history")
def bom_sheet_history(
    supplier_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    limit: int = 50,
):
    user = require_user(request)
    return bs.list_sheet_history(db, supplier_id, user, limit=limit)


@router.post("/suppliers/{supplier_id}/sheet/history/{event_id}/restore")
def bom_sheet_history_restore(
    supplier_id: uuid.UUID,
    event_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return bs.restore_sheet_history(db, supplier_id, user, event_id)


@router.get("/suppliers/{supplier_id}/sheet/export.xlsx")
def bom_sheet_export_xlsx(supplier_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    from datetime import datetime, timezone

    from fastapi.responses import Response

    user = require_user(request)
    content = bs.export_supplier_sheet_xlsx(db, supplier_id, user)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    safe = re.sub(r"[^\w\-]+", "_", str(supplier_id))[:20]
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="bom-sheet-{safe}-{stamp}.xlsx"'},
    )


@router.post("/suppliers/{supplier_id}/sheet/rebuild-totals")
def bom_rebuild_totals(supplier_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return bs.rebuild_sheet_totals(db, supplier_id, user)
