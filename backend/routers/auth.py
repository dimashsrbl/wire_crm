from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from backend.audit import log_audit
from backend.auth import CSRF_COOKIE, SESSION_COOKIE, require_admin, require_user
from backend.config import get_settings
from backend.db import get_db
from backend.login_security import login_key, login_limiter
from backend.schemas.api import LoginLockoutClear, LoginRequest
from backend.users import authenticate, create_session, delete_session, user_to_dict

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_auth_cookies(response: Response, token: str, csrf_token: str) -> None:
    settings = get_settings()
    max_age = settings.wiretech_session_hours * 3600
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.wiretech_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.wiretech_cookie_secure,
        samesite="lax",
        path="/",
    )


def _enrich_user_flags(db: Session, data: dict) -> dict:
    try:
        from backend.services import pr_payment_service as pps

        uid = uuid.UUID(data["id"])
        data["is_accountant"] = pps.is_accountant_user(db, uid)
        data["is_office_manager"] = pps.is_office_manager_user(db, uid)
    except Exception:
        data["is_accountant"] = False
        data["is_office_manager"] = False
    try:
        from backend.access import is_workshop_head

        data["is_workshop_head"] = is_workshop_head(db, data)
    except Exception:
        data["is_workshop_head"] = False
    try:
        from backend.services import ncr_service as ncr_svc

        uid = uuid.UUID(data["id"])
        data["is_otk"] = ncr_svc.is_otk_user_id(db, uid)
        data["can_ncr"] = ncr_svc.can_access_ncr_nav(db, data)
        data["can_create_ncr"] = ncr_svc.can_create_ncr(db, data)
    except Exception:
        data["is_otk"] = False
        data["can_ncr"] = False
        data["can_create_ncr"] = False
    try:
        from backend.services import bom_service as bom_svc

        data["can_bom"] = bom_svc.can_access_bom(data, db)
        data["is_project_manager"] = bom_svc.is_project_manager_user(data)
    except Exception:
        data["can_bom"] = data.get("role") in {"admin", "management"}
        data["is_project_manager"] = False
    try:
        from backend.services import mr_service as mr_svc

        data["can_mr"] = mr_svc.can_access_mr_nav(db, data)
        data["can_create_mr"] = mr_svc.can_create_mr(db, data)
    except Exception:
        data["can_mr"] = False
        data["can_create_mr"] = False
    try:
        from backend.services import dr_service as dr_svc

        data["can_dr"] = dr_svc.can_access_dr(db, data)
        data["can_create_dr"] = dr_svc.can_create_dr(db, data)
    except Exception:
        data["can_dr"] = False
        data["can_create_dr"] = False
    try:
        from backend.services import dwg_service as dwg_svc

        data["can_dwg"] = dwg_svc.can_access_dwg(db, data)
        data["can_create_dwg"] = dwg_svc.can_create_dwg(db, data)
    except Exception:
        data["can_dwg"] = False
        data["can_create_dwg"] = False
    try:
        from backend.services import redline_service as rl_svc

        data["can_redline"] = rl_svc.can_access_redline(db, data)
        data["can_create_redline"] = rl_svc.can_create_redline(db, data)
    except Exception:
        data["can_redline"] = bool(data.get("id"))
        data["can_create_redline"] = False
    try:
        from backend.services import ecp_service as ecp_svc

        data["can_ecp"] = ecp_svc.can_access_ecp(db, data)
        data["can_create_ecp"] = ecp_svc.can_create_ecp(db, data)
    except Exception:
        data["can_ecp"] = False
        data["can_create_ecp"] = False
    try:
        from backend.services import devcon_service as devcon_svc

        data["can_devcon"] = devcon_svc.can_access_devcon(db, data)
        data["can_create_devcon"] = devcon_svc.can_create_devcon(db, data)
    except Exception:
        data["can_devcon"] = False
        data["can_create_devcon"] = False
    try:
        from backend.services import rw_service as rw_svc

        data["can_rw"] = rw_svc.can_access_rw(db, data)
        data["can_create_rw"] = rw_svc.can_create_rw(db, data)
    except Exception:
        data["can_rw"] = False
        data["can_create_rw"] = False
    try:
        from backend.services import wh_service as wh_svc

        data["can_wh"] = wh_svc.can_access_wh_nav(db, data)
    except Exception:
        data["can_wh"] = False
    try:
        from backend.services import transfer_act_service as ta_svc

        data["can_ta"] = ta_svc.can_access_ta_nav(db, data)
        data["can_create_ta"] = ta_svc.can_create_ta(db, data)
    except Exception:
        data["can_ta"] = False
        data["can_create_ta"] = False
    try:
        from backend.services import incoming_check_service as ic_svc

        data["can_ic"] = ic_svc.can_access(db, data)
        data["can_create_ic"] = ic_svc.can_create(db, data)
        from backend.services import incoming_check_register_service as ic_reg

        data["can_ic_register"] = ic_reg.can_access_ic_register(db, data)
        data["can_edit_ic_register"] = ic_reg.can_edit_ic_register(db, data)
    except Exception:
        data["can_ic"] = False
        data["can_create_ic"] = False
        data["can_ic_register"] = False
        data["can_edit_ic_register"] = False
    try:
        from backend.services import product_passport_service as pp_svc

        data["can_pp"] = pp_svc.can_access(db, data)
        data["can_create_pp"] = pp_svc.can_create(db, data)
        data["can_pp_register"] = pp_svc.can_access_pp_register(db, data)
    except Exception:
        data["can_pp"] = False
        data["can_create_pp"] = False
        data["can_pp_register"] = False
    try:
        from backend.services import catalog_service as catalog_svc
        from backend.services import stock_service as stock_svc

        data["can_catalog"] = catalog_svc.can_view_catalog(db, data)
        data["can_manage_catalog"] = catalog_svc.can_manage_catalog(db, data)
        data["can_stock"] = stock_svc.can_view_stock(db, data)
    except Exception:
        data["can_catalog"] = data.get("role") in {"admin", "management"}
        data["can_manage_catalog"] = data.get("role") == "admin"
        data["can_stock"] = data.get("role") in {"admin", "management"}
    try:
        from backend.services import shop_issue_service as shop_svc

        data["can_shop"] = shop_svc.can_view(db, data)
        data["can_shop_issue"] = shop_svc.can_issue(db, data)
    except Exception:
        data["can_shop"] = data.get("role") in {"admin", "management"}
        data["can_shop_issue"] = data.get("role") == "admin"
    try:
        from backend.services import ts_service as ts_svc

        data["can_ts"] = ts_svc.can_access_ts(db, data)
        data["can_manage_ts"] = ts_svc.can_manage_ts(data)
        data["can_view_all_ts"] = ts_svc.can_view_all_ts(data)
    except Exception:
        data["can_ts"] = bool(data.get("id"))
        data["can_manage_ts"] = data.get("role") == "admin"
        data["can_view_all_ts"] = data.get("role") in {"admin", "management"}
    try:
        from backend.access import headed_department_ids

        uid = uuid.UUID(data["id"])
        headed = headed_department_ids(db, uid)
        data["headed_department_ids"] = [str(x) for x in headed]
        data["is_department_head"] = bool(headed) or (
            data.get("role") == "head" and bool(data.get("department_id"))
        )
        data["can_department_workload"] = data.get("role") in {"admin", "management"} or data["is_department_head"]
    except Exception:
        data["headed_department_ids"] = []
        data["is_department_head"] = False
        data["can_department_workload"] = data.get("role") in {"admin", "management"}
    try:
        from backend.services import pr_service as prs
        from backend.services import pr_register_service as preg

        uid = uuid.UUID(data["id"])
        data["is_procurement"] = prs.is_procurement_user_id(db, uid)
        data["can_pr_register"] = preg.can_access_pr_register(db, data)
        from backend.services import ncr_register_service as ncr_reg

        data["can_ncr_register"] = ncr_reg.can_access_ncr_register(db, data)
        data["can_edit_ncr_register"] = ncr_reg.can_edit_ncr_register(db, data)
        from backend.services import rw_register_service as rreg

        data["can_rw_register"] = rreg.can_access_rw_register(db, data)
    except Exception:
        data["is_procurement"] = False
        data["can_pr_register"] = data.get("role") in {"admin", "management"}
        data["can_ncr_register"] = True
        data["can_edit_ncr_register"] = data.get("role") in {"admin", "management"} or bool(data.get("is_otk"))
        data["can_rw_register"] = data.get("role") in {"admin", "management"}
    try:
        from backend.services import otk_datasheet_service as otk_ds

        data["can_otk_datasheets"] = otk_ds.can_view_datasheets(db, data)
        data["can_manage_otk_datasheets"] = otk_ds.can_manage_datasheets(db, data)
    except Exception:
        data["can_otk_datasheets"] = False
        data["can_manage_otk_datasheets"] = False
    return data


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    key = login_key(request, body.login)
    retry_after = login_limiter.retry_after(key)
    if retry_after:
        log_audit(
            db,
            request=request,
            actor=None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=body.login,
            meta={"reason": "locked", "retry_after": retry_after},
        )
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Слишком много попыток входа. Повторите позже",
            headers={"Retry-After": str(retry_after)},
        )

    user = authenticate(db, body.login, body.password)
    if not user:
        locked_for = login_limiter.failure(key)
        log_audit(
            db,
            request=request,
            actor=None,
            action="auth.login_failed",
            entity_type="user",
            entity_id=body.login,
            meta={"reason": "invalid_credentials", "locked_for": locked_for or None},
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Неверный логин или пароль")
    login_limiter.success(key)
    token = create_session(db, user.id)
    csrf_token = secrets.token_urlsafe(32)
    _set_auth_cookies(response, token, csrf_token)
    return {
        "token": token,  # Compatibility for temporary Bearer API clients.
        "csrf_token": csrf_token,
        "user": _enrich_user_flags(db, user_to_dict(user)),
    }


@router.get("/me")
def me(request: Request, response: Response, db: Session = Depends(get_db)):
    user_dict = require_user(request)
    from backend.users import get_user_by_id

    user = get_user_by_id(db, user_dict["id"])
    if not user:
        raise HTTPException(status_code=401, detail="Пользователь не найден")
    if getattr(request.state, "auth_source", None) == "bearer":
        csrf_token = secrets.token_urlsafe(32)
        _set_auth_cookies(response, request.state.auth_token, csrf_token)
        response.headers["X-CSRF-Token"] = csrf_token
    return _enrich_user_flags(db, user_to_dict(user))


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = getattr(request.state, "auth_token", "")
    if token:
        delete_session(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/lockouts")
def list_login_lockouts(request: Request):
    require_admin(request)
    return {"items": login_limiter.snapshot()}


@router.post("/lockouts/clear")
def clear_login_lockouts(body: LoginLockoutClear, request: Request, db: Session = Depends(get_db)):
    actor = require_admin(request)
    login = (body.login or "").strip()
    if login:
        cleared = login_limiter.clear_for_login(login)
        scope = login
    else:
        cleared = login_limiter.clear_all()
        scope = "all"
    log_audit(
        db,
        request=request,
        actor=actor,
        action="auth.lockout_cleared",
        entity_type="user",
        entity_id=scope,
        meta={"cleared": cleared},
    )
    db.commit()
    return {"ok": True, "cleared": cleared, "scope": scope}
