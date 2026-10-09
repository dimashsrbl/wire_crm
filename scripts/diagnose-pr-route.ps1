$ErrorActionPreference = "Stop"
Set-Location "c:\Apps\WireTechCRM"
$out = "c:\Apps\WireTechCRM\scripts\diagnose-pr-route-out.txt"
Write-Host "Diagnosing PR route..."
python scripts\diagnose_pr_route.py *>&1 | Tee-Object -FilePath $out
Write-Host "Restarting service..."
Restart-Service WireTechCRM-Web -Force
Start-Sleep 4
$status = (Get-Service WireTechCRM-Web).Status
"Service: $status" | Tee-Object -FilePath $out -Append
Write-Host ("Service: " + $status)
