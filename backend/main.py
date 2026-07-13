from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from backend.auth import AuthMiddleware
from backend.config import ROOT_DIR, get_settings
from backend.db import SessionLocal, init_db
from backend.health import router as health_router, write_scheduler_status
from backend.logging_config import RequestLoggingMiddleware, configure_logging
from backend.routers import (
    archive,
    audit,
    auth,
    chat,
    dashboard,
    departments,
    inbox,
    integration,
    kpi,
    notifications,
    planner,
    profile,
    projects,
    reports,
    request_types,
    requests,
    users,
)
from backend.seed import run_seed
from backend.planner_reminder_worker import run_planner_reminder_job
from backend.sla_worker import run_sla_job
from backend.users import cleanup_expired_sessions, ensure_bootstrap_admin
from backend.websocket import websocket_endpoint

settings = get_settings()
logger = configure_logging("web")
FRONTEND_DIR = ROOT_DIR / "frontend"
templates = Jinja2Templates(directory=str(FRONTEND_DIR / "templates"))

app = FastAPI(title="WireTech CRM", version=settings.wiretech_app_version)
app.add_middleware(AuthMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(departments.router)
app.include_router(request_types.router)
app.include_router(requests.router)
app.include_router(inbox.router)
app.include_router(dashboard.router)
app.include_router(archive.router)
app.include_router(kpi.router)
app.include_router(chat.router)
app.include_router(notifications.router)
app.include_router(planner.router)
app.include_router(projects.router)
app.include_router(profile.router)
app.include_router(reports.router)
app.include_router(audit.router)
app.include_router(integration.router)
app.include_router(health_router)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")

scheduler = BackgroundScheduler()


@app.on_event("startup")
def startup() -> None:
    logger.info("web_starting", extra={"event": "web.start"})
    init_db()
    db = SessionLocal()
    try:
        cleanup_expired_sessions(db)
        if settings.wiretech_seed_enabled:
            ensure_bootstrap_admin(db)
            run_seed(db, include_demo_users=settings.wiretech_demo_seed_enabled and not settings.is_production)
    finally:
        db.close()

    if settings.wiretech_embedded_scheduler_enabled:
        # A real first run is the heartbeat. Marking startup itself as a
        # successful SLA cycle can make readiness green while the job is broken.
        run_sla_job()
        run_planner_reminder_job()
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
        scheduler.start()
        write_scheduler_status("ok", mode="embedded")
    logger.info("web_started", extra={"event": "web.ready"})


@app.on_event("shutdown")
def shutdown() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
    logger.info("web_stopped", extra={"event": "web.stop"})


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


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
