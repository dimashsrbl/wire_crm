$ErrorActionPreference = "Stop"
cd C:\Apps\WireTechCRM
# Pull AppEnvironment from NSSM if possible
$nssm = "C:\Tools\nssm\nssm.exe"
$envBlock = & $nssm get WireTechCRM-Web AppEnvironmentExtra 2>$null
if ($envBlock) { Write-Host "got env block" }
$env:WIRETECH_ENVIRONMENT = "production"
& .\.venv\Scripts\python.exe -m alembic upgrade head
Write-Host "alembic_exit=$LASTEXITCODE"
