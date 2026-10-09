from __future__ import annotations

import json
import mimetypes
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from backend.auth import require_user
from backend.db import get_db
from backend.schemas.api import (
    PrCostCodeCreate,
    PrCostCodeUpdate,
    PrRegisterUpdate,
    PurchaseRequisitionCreate,
    PurchaseRequisitionQuantitiesUpdate,
    PurchaseRequisitionRequestNoUpdate,
    PurchaseRequisitionUpdate,
)
from backend.services import pr_kp_service as kps
from backend.services import pr_register_service as register
from backend.services import pr_service as ps
from backend.upload_security import safe_filename

router = APIRouter(prefix="/api/pr", tags=["pr"])


@router.get("/managers")
def list_managers(request: Request, db: Session = Depends(get_db)):
    require_user(request)
    return ps.list_manager_candidates(db)


@router.get("/procurement")
def list_procurement(request: Request, db: Session = Depends(get_db)):
    """Список для назначения техдиром: Закуп + Логистика."""
    require_user(request)
    return ps.list_buyer_assignee_candidates(db)


@router.get("/logistics-candidates")
def list_logistics_candidates(request: Request, db: Session = Depends(get_db)):
    require_user(request)
    return ps.list_logistics_assignee_candidates(db)


@router.get("/cost-codes")
def list_cost_codes(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = None,
    all: bool = Query(default=False),
):
    user = require_user(request)
    return register.list_cost_codes(db, user, active_only=not all, q=q)


@router.post("/cost-codes")
def create_cost_code(body: PrCostCodeCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return register.create_cost_code(db, user, body.model_dump())


@router.patch("/cost-codes/{code}")
def update_cost_code(
    code: str,
    body: PrCostCodeUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return register.update_cost_code(db, user, code, body.model_dump(exclude_unset=True))


@router.delete("/cost-codes/{code}")
def delete_cost_code(code: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return register.delete_cost_code(db, user, code)


@router.get("/register")
def list_register(
    request: Request,
    db: Session = Depends(get_db),
    q: str | None = None,
    cost_code: str | None = None,
    status: str | None = None,
):
    user = require_user(request)
    return register.list_register(db, user, q=q, cost_code=cost_code, status=status)


@router.get("/register.xlsx")
def export_register(request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content = register.export_register_xlsx(db, user)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Register-PR-{stamp}.xlsx"'},
    )


@router.patch("/register/{pr_id}")
def update_register_row(
    pr_id: uuid.UUID,
    body: PrRegisterUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return register.update_register_row(db, user, pr_id, body.model_dump(exclude_unset=True))


@router.get("/export.xlsx")
def export_prs(
    request: Request,
    db: Session = Depends(get_db),
    date_mode: str = Query(default="all", pattern="^(all|today|day|period)$"),
    date_field: str = Query(default="created_at", pattern="^(created_at|updated_at|due_at|closed_at)$"),
    day: date | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    status: str | None = Query(default=None, pattern="^(draft|in_approval|approved|rejected|revision|closed)$"),
):
    user = require_user(request)
    content = ps.export_prs_xlsx(
        db,
        user,
        date_mode=date_mode,
        date_field=date_field,
        day=day,
        from_date=from_date,
        to_date=to_date,
        status=status,
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="wireflow-pr-{stamp}.xlsx"'},
    )


@router.get("")
def list_prs(
    request: Request,
    db: Session = Depends(get_db),
    filter: str = Query(default="all", pattern="^(all|approval|payment|logistics|closed|rejected)$"),
):
    user = require_user(request)
    return ps.list_prs(db, user, filter_key=filter)


@router.post("")
def create_pr(body: PurchaseRequisitionCreate, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.create_pr(db, user, body.model_dump())


@router.get("/{pr_id}")
def get_pr(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.get_pr(db, user, pr_id)


@router.patch("/{pr_id}")
def update_pr(
    pr_id: uuid.UUID,
    body: PurchaseRequisitionUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_pr(db, user, pr_id, body.model_dump(exclude_unset=True))


@router.delete("/{pr_id}")
def delete_pr(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.delete_pr(db, user, pr_id, request)


@router.post("/{pr_id}/submit")
def submit_pr(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return ps.submit_pr(db, user, pr_id)


@router.patch("/{pr_id}/quantities")
def update_quantities(
    pr_id: uuid.UUID,
    body: PurchaseRequisitionQuantitiesUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.update_line_quantities(
        db, user, pr_id, [i.model_dump() for i in body.items]
    )


@router.patch("/{pr_id}/request-no")
def set_request_no(
    pr_id: uuid.UUID,
    body: PurchaseRequisitionRequestNoUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return ps.set_request_no(db, user, pr_id, body.request_no)


@router.get("/{pr_id}/export.xlsx")
def export_pr(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content, filename = ps.export_pr_xlsx(db, user, pr_id)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{pr_id}/export.docx")
def export_pr_docx(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    content, filename = ps.export_pr_docx(db, user, pr_id)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{pr_id}/kp-offers")
def list_kp_offers(pr_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    return kps.list_kp_offers(db, user, pr_id)


@router.post("/{pr_id}/kp-offers")
async def create_kp_offer(
    pr_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    line_ids: str = Form(...),
    partner_id: str = Form(""),
    delivery_days_json: str = Form("{}"),
    kp_url: str = Form(""),
    comment: str = Form(""),
    files: list[UploadFile] | None = File(None),
):
    user = require_user(request)
    ids = []
    for part in (line_ids or "").split(","):
        part = part.strip()
        if not part:
            continue
        ids.append(uuid.UUID(part))
    days_by_line: dict[uuid.UUID, int] = {}
    try:
        raw = json.loads(delivery_days_json or "{}")
        if isinstance(raw, dict):
            for k, v in raw.items():
                days_by_line[uuid.UUID(str(k))] = int(v)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Некорректный delivery_days_json") from exc
    partner_uuid = uuid.UUID(partner_id) if (partner_id or "").strip() else None
    return kps.create_kp_offer(
        db,
        user,
        pr_id,
        line_ids=ids,
        partner_id=partner_uuid,
        delivery_days_by_line=days_by_line,
        kp_url=kp_url,
        comment=comment,
        files=files or [],
    )


@router.post("/{pr_id}/kp-offers/{offer_id}/decide")
def decide_kp_offer(
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
    request: Request,
    body: dict,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return kps.decide_kp_offer(
        db,
        user,
        pr_id,
        offer_id,
        decision=str(body.get("decision") or ""),
        comment=str(body.get("comment") or ""),
    )


@router.post("/{pr_id}/kp-offers/{offer_id}/cancel")
def cancel_kp_offer(
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    return kps.cancel_kp_offer(db, user, pr_id, offer_id)


@router.post("/{pr_id}/kp-skip")
def skip_kp_line(pr_id: uuid.UUID, body: dict, request: Request, db: Session = Depends(get_db)):
    user = require_user(request)
    raw = str(body.get("line_id") or "")
    try:
        line_id = uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Некорректная позиция") from exc
    return kps.set_kp_skip(db, user, pr_id, line_id=line_id, skip=bool(body.get("skip", True)))


@router.get("/{pr_id}/kp-offers/{offer_id}/attachments/{attachment_id}")
def download_kp_attachment(
    pr_id: uuid.UUID,
    offer_id: uuid.UUID,
    attachment_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_user(request)
    path, filename = kps.get_kp_attachment(db, user, pr_id, offer_id, attachment_id)
    mime, _ = mimetypes.guess_type(filename)
    return FileResponse(path, media_type=mime or "application/octet-stream", filename=safe_filename(filename))
