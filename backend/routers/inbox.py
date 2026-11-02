from __future__ import annotations



import uuid



from fastapi import APIRouter, Depends, Request

from sqlalchemy import select

from sqlalchemy.orm import Session



from backend.access import apply_request_visibility, can_view_request, is_head_of_department

from backend.auth import require_user

from backend.db import get_db

from backend.models.orm import Request as RequestModel

from backend.services import pr_service as ps

from backend.services import request_service as rs



router = APIRouter(prefix="/api/inbox", tags=["inbox"])





def _filter_visible(db: Session, user: dict, rows: list[RequestModel]) -> list[dict]:

    return [rs.request_to_dict(db, r, include_details=False) for r in rows if can_view_request(db, user, r)]





def _is_mgmt(user: dict) -> bool:

    return user.get("role") in {"admin", "management"}


def _pr_inbox_item(pr: dict) -> dict:
    creator = pr.get("creator") or {}
    return {
        "kind": "pr",
        "id": pr["id"],
        "number": pr["display_number"],
        "title": f"PR {pr['display_number']}",
        "status": pr["status"],
        "type_name": "PR",
        "phase": pr.get("phase"),
        "phase_label": pr.get("phase_label"),
        "current_stage": pr.get("current_stage"),
        "my_pending": pr.get("my_pending"),
        "my_pending_step": pr.get("my_pending_step"),
        "is_initiator": bool(pr.get("is_initiator")),
        "creator_id": pr.get("creator_id") or creator.get("id"),
        "initiator_name": creator.get("short_name") or creator.get("display_name"),
        "buyer_id": pr.get("buyer_id"),
        "buyer_name": pr.get("buyer_name"),
        "updated_at": pr.get("updated_at") or pr.get("created_at"),
        "created_at": pr.get("created_at"),
        "lines_count": pr.get("lines_count") or 0,
        "active_holders": pr.get("active_holders") or [],
        "active_holders_label": pr.get("active_holders_label") or "",
        "due_date": pr.get("due_date"),
        "urgency_days": pr.get("urgency_days"),
        "priority": pr.get("priority"),
        "risk": pr.get("risk"),
    }







@router.get("/all")

def inbox_all(request: Request, db: Session = Depends(get_db)):

    """Все заявки + PR (для admin/management — компания целиком)."""

    user = require_user(request)

    from sqlalchemy import or_

    uid = uuid.UUID(user["id"])

    q = apply_request_visibility(

        select(RequestModel).where(
            or_(RequestModel.status != "draft", RequestModel.initiator_id == uid)
        ),

        user,

    ).order_by(RequestModel.updated_at.desc())

    rows = db.scalars(q.limit(300)).all()

    items: list[dict] = []

    for r in rows:

        if not can_view_request(db, user, r):

            continue

        d = rs.request_to_dict(db, r, include_details=False)

        d["kind"] = "request"

        items.append(d)

    for pr in ps.list_prs(db, user)["items"]:
        items.append(_pr_inbox_item(pr))

    from backend.services import ncr_service as ncr_svc

    for ncr in ncr_svc.list_ncrs(db, user):
        items.append(ncr)

    try:
        from backend.services import mr_service as mr_svc

        items.extend(mr_svc.list_mrs_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import dr_service as dr_svc

        items.extend(dr_svc.list_drs_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import dwg_service as dwg_svc

        items.extend(dwg_svc.list_dwgs_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import redline_service as rl_svc

        items.extend(rl_svc.list_redlines_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import rw_service as rw_svc

        items.extend(rw_svc.list_rws_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import wh_service as wh_svc

        items.extend(wh_svc.list_whs_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import ack_service as ack_svc

        items.extend(ack_svc.list_acks_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import ecp_service as ecp_svc

        items.extend(ecp_svc.list_ecps_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import devcon_service as devcon_svc

        items.extend(devcon_svc.list_devcons_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import transfer_act_service as ta_svc

        items.extend(ta_svc.list_for_inbox(db, user))
    except Exception:
        pass

    try:
        from backend.services import incoming_check_service as ic_svc

        items.extend(ic_svc.list_for_inbox(db, user))
    except Exception:
        pass

    items.sort(key=lambda x: x.get("updated_at") or x.get("created_at") or "", reverse=True)

    return items[:400]





@router.get("/pr")

def inbox_pr(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    return [_pr_inbox_item(pr) for pr in ps.list_prs(db, user)["items"]]





@router.get("/department")

def inbox_department(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    if _is_mgmt(user):

        rows = db.scalars(

            select(RequestModel)

            .where(RequestModel.status.notin_(["closed", "rejected", "draft"]))

            .order_by(RequestModel.updated_at.desc())

            .limit(300)

        ).all()

        return _filter_visible(db, user, rows)

    if not user.get("department_id"):

        return []

    dept = uuid.UUID(user["department_id"])

    rows = db.scalars(

        select(RequestModel)

        .where(

            RequestModel.target_department_id == dept,

            RequestModel.status.notin_(["closed", "rejected", "draft"]),

        )

        .order_by(RequestModel.updated_at.desc())

    ).all()

    return _filter_visible(db, user, rows)





@router.get("/assigned")

def inbox_assigned(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    q = select(RequestModel).where(RequestModel.status == "assigned")

    if not _is_mgmt(user):

        uid = uuid.UUID(user["id"])

        q = q.where(RequestModel.assignee_id == uid)

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/in-progress")

def inbox_in_progress(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    q = select(RequestModel).where(RequestModel.status == "in_progress")

    if not _is_mgmt(user):

        uid = uuid.UUID(user["id"])

        q = q.where(RequestModel.assignee_id == uid)

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/revision")

def inbox_revision(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    q = select(RequestModel).where(RequestModel.status == "revision")

    if not _is_mgmt(user):

        uid = uuid.UUID(user["id"])

        q = q.where(RequestModel.assignee_id == uid)

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/to-accept")

def inbox_to_accept(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    uid = uuid.UUID(user["id"])

    role = user.get("role")

    q = select(RequestModel).where(RequestModel.status == "submitted")

    if role not in {"admin", "management"}:

        if user.get("department_id"):

            dept = uuid.UUID(user["department_id"])

            if is_head_of_department(db, uid, dept) or role == "head":

                q = q.where(RequestModel.target_department_id == dept)

            else:

                return []

        else:

            return []

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/to-review")

def inbox_to_review(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    uid = uuid.UUID(user["id"])

    role = user.get("role")

    q = select(RequestModel).where(RequestModel.status == "review")

    if role not in {"admin", "management"}:

        if user.get("department_id"):

            dept = uuid.UUID(user["department_id"])

            if is_head_of_department(db, uid, dept) or role == "head":

                q = q.where(RequestModel.target_department_id == dept)

            else:

                return []

        else:

            return []

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/my-requests")

def inbox_my(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    uid = uuid.UUID(user["id"])

    rows = db.scalars(

        select(RequestModel).where(RequestModel.initiator_id == uid).order_by(RequestModel.updated_at.desc())

    ).all()

    return _filter_visible(db, user, rows)





@router.get("/overdue")

def inbox_overdue(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    q = apply_request_visibility(

        select(RequestModel).where(

            RequestModel.overdue.is_(True),

            RequestModel.status.notin_(["closed", "rejected"]),

        ),

        user,

    )

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)





@router.get("/escalated")

def inbox_escalated(request: Request, db: Session = Depends(get_db)):

    user = require_user(request)

    q = apply_request_visibility(

        select(RequestModel).where(

            RequestModel.escalated.is_(True),

            RequestModel.status.notin_(["closed", "rejected"]),

        ),

        user,

    )

    rows = db.scalars(q.order_by(RequestModel.updated_at.desc()).limit(300)).all()

    return _filter_visible(db, user, rows)


