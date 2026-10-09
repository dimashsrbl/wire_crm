$ErrorActionPreference = "Stop"
Set-Location "c:\Apps\WireTechCRM"

Write-Host "Seeding PR approval route..."
python -c @"
from backend.db import SessionLocal, init_db
from backend.services.approval_service import ensure_pr_approval_route, get_route
init_db()
db = SessionLocal()
try:
    tpl = ensure_pr_approval_route(db)
    route = get_route(db, 'pr')
    print('OK template', tpl.id, 'steps', len(route['steps']))
    for s in route['steps']:
        print(' -', s['sort_order'], s['step_key'], s['title'])
finally:
    db.close()
"@

Write-Host "Restarting WireTechCRM-Web..."
Restart-Service -Name "WireTechCRM-Web" -Force
Start-Sleep -Seconds 4
Get-Service WireTechCRM-Web | Format-Table Name, Status -AutoSize

try {
    $code = (Invoke-WebRequest "http://127.0.0.1:8001/openapi.json" -UseBasicParsing).StatusCode
    Write-Host "API status: $code"
} catch {
    Write-Host "API check failed: $($_.Exception.Message)"
}
