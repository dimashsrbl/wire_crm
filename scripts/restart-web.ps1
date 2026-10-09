#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
Restart-Service -Name "WireTechCRM-Web" -Force
Start-Sleep -Seconds 4
Get-Service WireTechCRM-Web | Format-Table Name, Status -AutoSize
$paths = (Invoke-RestMethod http://127.0.0.1:8001/openapi.json).paths.PSObject.Properties.Name
$hit = $paths | Where-Object { $_ -match "dm-candidates|directory" }
Write-Host ("DM routes: " + ($(if ($hit) { $hit -join ", " } else { "MISSING" })))
