#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
Set-Location "C:\Apps\WireTechCRM"

$nssm = "C:\Tools\nssm\nssm.exe"
$extra = & $nssm get WireTechCRM-Web AppEnvironmentExtra 2>$null
if ($extra) {
  foreach ($line in ($extra -split "`r?`n")) {
    if ($line -match "^\s*([^=]+)=(.*)$") {
      Set-Item -Path "Env:$($Matches[1].Trim())" -Value $Matches[2].Trim()
    }
  }
}
$env:WIRETECH_ENVIRONMENT = "production"

Write-Host "Running alembic upgrade head..."
& ".\.venv\Scripts\python.exe" -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "alembic failed: $LASTEXITCODE" }

Write-Host "Restarting WireTechCRM-Web..."
Restart-Service -Name "WireTechCRM-Web" -Force
Start-Sleep -Seconds 4
Get-Service WireTechCRM-Web | Format-Table Name, Status -AutoSize

$paths = (Invoke-RestMethod http://127.0.0.1:8001/openapi.json).paths.PSObject.Properties.Name
Write-Host ("attachment route: " + ($paths -contains "/api/approvals/tasks/{task_id}/attachment"))
Write-Host "Done."
