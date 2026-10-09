from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
INDEX = (ROOT / "frontend" / "templates" / "index.html").read_text(encoding="utf-8")


def test_critical_frontend_uses_shared_feedback_and_cookie_websocket() -> None:
    assert "function confirmModal(" in APP
    assert "function uploadWithProgress(" in APP
    assert "alert(" not in APP
    assert "prompt(" not in APP
    assert "confirm(" not in APP
    assert "?token=" not in APP
    assert "new WebSocket(`${proto}://${location.host}/ws/chat/${channelId}`)" in APP


def test_completion_surfaces_are_wired_to_actual_api_routes() -> None:
    expected = [
        "/api/requests/${number}/attachments",
        "/api/requests/${number}/watchers",
        "/api/requests/${number}/checklist",
        "/api/departments",
        "/api/admin/sla",
        "/api/audit/export.csv",
        "/api/chats/channels/dm",
        "/api/chats/dm-candidates",
        "/api/users/directory",
    ]
    for route in expected:
        assert route in APP
    assert "form_data_json" in APP
    assert "form_schema_json" in APP


def test_mobile_and_global_feedback_hosts_exist() -> None:
    assert 'id="menuBtn"' in INDEX
    assert 'id="toastRegion"' in INDEX
    assert 'id="globalLoading"' in INDEX


def test_notification_alerts_are_wired() -> None:
    assert "playNotificationSound" in APP
    assert "showDesktopNotification" in APP
    assert "checkForNewNotificationAlerts" in APP
    assert "notif-alert-settings" in APP


def test_planner_v2_surfaces_are_wired() -> None:
    assert "/api/planner/summary" in APP
    assert "/api/planner/categories" in APP
    assert "planner-page-v2" in APP
    assert "planner.reminder" in APP
    assert "plannerOpenTask" in APP
    assert "cal-chip-planner" in APP
    assert "prompt(" not in APP


def test_projects_module_surfaces_are_wired() -> None:
    assert "#projects" in APP
    assert "/api/projects/summary" in APP
    assert "renderProjects" in APP
    assert "renderProject(" in APP
    assert "project-kanban" in APP
    assert 'entity_type === "project"' in APP
    assert "openProjectRequestModal" in APP
    assert "openProjectPhasePanel" in APP
    assert "openProjectTaskPanel" in APP
    assert "PROJECT_PHASE_STATUS_LABELS" in APP
    assert "renderProjectFeed" in APP
    assert "/api/projects/${projectId}/feed" in APP
