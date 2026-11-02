from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from backend.auth import AuthMiddleware
from backend.config import ROOT_DIR, get_settings
from backend.db import SessionLocal, init_db
from backend.health import router as health_router
from backend.logging_config import RequestLoggingMiddleware, configure_logging
from backend.routers import (
    admin_documents,
    admin_signatures,
    approvals,
    archive,
    audit,
    auth,
    bom,
    chat,
    conference,
    dashboard,
    department_workload,
    deletion_requests,
    edit_requests,
    ecp,
    devcon,
    ta,
    incoming_checks,
    product_passports,
    catalog,
    stock,
    shop,
    departments,
    dimash,
    entity_history,
    face,
    inbox,
    integration,
    kpi,
    meetings,
    dr,
    dwg,
    mr,
    ncr,
    rw,
    ts,
    ack,
    otk_datasheets,
    redline,
    wh,
    notifications,
    partners,
    planner,
    profile,
    pr,
    pr_change_requests,
    pr_payments,
    projects,
    reports,
    request_types,
    requests,
    staff_positions,
    statuses,
    tech_projects,
    users,
)
from backend.meeting_reminder_worker import run_meeting_reminder_job
from backend.planner_reminder_worker import run_planner_reminder_job
from backend.pr_reminder_worker import run_pr_reminder_job
from backend.services import mail_service as _mail_service  # noqa: F401 — after_commit listeners
from backend.seed import run_seed
from backend.sla_worker import run_sla_job
from backend.users import cleanup_expired_sessions, ensure_bootstrap_admin
from backend.websocket import websocket_endpoint

settings = get_settings()
logger = configure_logging("web")
FRONTEND_DIR = ROOT_DIR / "frontend"
templates = Jinja2Templates(directory=str(FRONTEND_DIR / "templates"))

app = FastAPI(title="WireFlow", version=settings.wiretech_app_version)
app.add_middleware(AuthMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(departments.router)
app.include_router(staff_positions.router)
app.include_router(request_types.router)
app.include_router(requests.router)
app.include_router(inbox.router)
app.include_router(dashboard.router)
app.include_router(department_workload.router)
app.include_router(archive.router)
app.include_router(kpi.router)
app.include_router(chat.router)
app.include_router(conference.router)
app.include_router(meetings.router)
app.include_router(notifications.router)
app.include_router(partners.router)
app.include_router(planner.router)
app.include_router(pr.router)
app.include_router(pr_change_requests.router)
app.include_router(deletion_requests.router)
app.include_router(edit_requests.router)
app.include_router(pr_payments.router)
app.include_router(pr_payments.accounting_router)
app.include_router(ncr.router)
app.include_router(mr.router)
app.include_router(dr.router)
app.include_router(dwg.router)
app.include_router(rw.router)
app.include_router(wh.router)
app.include_router(ts.router)
app.include_router(ack.router)
app.include_router(otk_datasheets.router)
app.include_router(ecp.router)
app.include_router(devcon.router)
app.include_router(ta.router)
app.include_router(incoming_checks.router)
app.include_router(product_passports.router)
app.include_router(catalog.router)
app.include_router(stock.router)
app.include_router(shop.router)
app.include_router(redline.router)
app.include_router(face.router)
app.include_router(approvals.router)
app.include_router(admin_signatures.router)
app.include_router(admin_documents.router)
app.include_router(projects.router)
app.include_router(tech_projects.router)
app.include_router(bom.router)
app.include_router(profile.router)
app.include_router(statuses.router)
app.include_router(reports.router)
app.include_router(audit.router)
app.include_router(integration.router)
app.include_router(dimash.router)
app.include_router(entity_history.router)
app.include_router(health_router)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")

scheduler = BackgroundScheduler()


@app.on_event("startup")
def startup() -> None:
    logger.info("web_starting", extra={"event": "web.start"})
    try:
        from alembic import command
        from alembic.config import Config

        alembic_cfg = Config(str(ROOT_DIR / "alembic.ini"))
        command.upgrade(alembic_cfg, "head")
        logger.info("alembic_upgraded", extra={"event": "db.migrate"})
    except Exception:
        logger.exception("alembic_upgrade_failed", extra={"event": "db.migrate_error"})
        raise
    init_db()
    db = SessionLocal()
    try:
        cleanup_expired_sessions(db)
        if settings.wiretech_seed_enabled:
            ensure_bootstrap_admin(db)
            run_seed(db, include_demo_users=settings.wiretech_demo_seed_enabled and not settings.is_production)
        from backend.services import approval_service as aps

        aps.ensure_pr_approval_route(db)
    finally:
        db.close()
    try:
        from backend.services import stock_service as stock_svc

        stock_db = SessionLocal()
        try:
            stock_svc.ensure_backfill(stock_db)
            stock_db.commit()
        except Exception:
            stock_db.rollback()
            logger.exception("stock_backfill_failed", extra={"event": "stock.backfill_error"})
        finally:
            stock_db.close()
    except Exception:
        logger.exception("stock_backfill_failed", extra={"event": "stock.backfill_error"})
    try:
        from backend.integration.document_ingest import start_existing_backfill

        start_existing_backfill()
    except Exception:
        logger.exception("ai_document_backfill_failed", extra={"event": "ai.ingest.error"})

    if settings.wiretech_embedded_scheduler_enabled:
        # A real first run is the heartbeat. Marking startup itself as a
        # successful SLA cycle can make readiness green while the job is broken.
        run_sla_job()
        run_planner_reminder_job()
        run_pr_reminder_job()
        scheduler.add_job(
            run_sla_job,
            "interval",
            minutes=settings.wiretech_sla_check_interval_min,
            id="sla_check",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_planner_reminder_job,
            "interval",
            minutes=1,
            id="planner_reminders",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_meeting_reminder_job,
            "interval",
            minutes=1,
            id="meeting_reminders",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            run_pr_reminder_job,
            "interval",
            minutes=60,
            id="pr_reminders",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        logger.info("web_started", extra={"event": "web.ready"})
        return
    logger.info("web_started", extra={"event": "web.ready"})


@app.on_event("shutdown")
def shutdown() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
    logger.info("web_stopped", extra={"event": "web.stop"})


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/tg", response_class=HTMLResponse)
def telegram_miniapp(request: Request):
    """Отдельный фронт Telegram Mini App. Основной сайт не использует этот шаблон."""
    return templates.TemplateResponse(request, "tg.html")


@app.websocket("/ws/chat/{channel_id}")
async def ws_chat(websocket: WebSocket, channel_id: str):
    await websocket_endpoint(websocket, channel_id)


def main() -> None:
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.wiretech_bind_host,
        port=settings.wiretech_crm_port,
        reload=not settings.is_production,
        proxy_headers=settings.is_production,
        forwarded_allow_ips="127.0.0.1" if settings.is_production else None,
    )


if __name__ == "__main__":
    main()
