from pathlib import Path
s = Path(r"c:/Apps/WireTechCRM/frontend/static/app.js").read_text(encoding="utf-8")
checks = {
    "no_esign_hint": "Электронную подпись" not in s,
    "has_dashboard_nav": 'label: "Дашборд"' in s,
    "has_stats_nav": 'label: "Статистика"' in s,
    "has_all_tab": '["all", "Все"]' in s,
    "no_export_title": "Выгрузка заявок в Excel" not in s,
    "has_pr_card": "prInboxCard" in s,
}
Path(r"c:/Apps/WireTechCRM/scripts/check2.txt").write_text(
    "\n".join(f"{k}={v}" for k, v in checks.items()), encoding="utf-8"
)
print(checks)
