"""Регрессии: должность доп. согласующего берётся из профиля, не залипает от предыдущего выбора."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
PR = (ROOT / "backend" / "services" / "pr_service.py").read_text(encoding="utf-8")
APS = (ROOT / "backend" / "services" / "approval_service.py").read_text(encoding="utf-8")


def test_approver_pick_always_refreshes_job_title():
    assert "if (jobField && opt) jobField.value = opt.dataset.job || \"\";" in APP
    assert "если при смене человека" in APP or "залипает старое название" in APP


def test_normalize_prefers_profile_job_title():
    assert "profile_job = (u.job_title or \"\").strip()" in PR
    assert "\"job_title\": (profile_job or client_job)[:256]" in PR


def test_start_approval_custom_title_prefers_profile():
    assert '((u.job_title if u else "") or ca.get("job_title") or "Согласующий")' in APS
