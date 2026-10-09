$ErrorActionPreference = "Stop"
Restart-Service -Name "WireTechCRM-Web" -Force
Start-Sleep -Seconds 5
Get-Service WireTechCRM-Web | Format-Table Name, Status -AutoSize
$paths = (Invoke-RestMethod http://127.0.0.1:8001/openapi.json).paths.PSObject.Properties.Name
$hit = $paths | Where-Object { $_ -match "/api/inbox/(all|pr)$" }
Write-Host ("Inbox routes: " + ($(if ($hit) { $hit -join ", " } else { "MISSING" })))
