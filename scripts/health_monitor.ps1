[CmdletBinding()]
param(
    [string]$Url = "https://crm.example.local/api/health/ready",
    [string]$LogPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "logs\health-monitor.log"),
    [ValidateRange(1, 300)]
    [int]$TimeoutSeconds = 15,
    [ValidateRange(1, 1024)]
    [int]$RotateAtMB = 10
)

$ErrorActionPreference = "Stop"
$logDirectory = Split-Path -Parent ([IO.Path]::GetFullPath($LogPath))
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
if ((Test-Path -LiteralPath $LogPath) -and (Get-Item -LiteralPath $LogPath).Length -ge ($RotateAtMB * 1MB)) {
    Move-Item -LiteralPath $LogPath -Destination "$LogPath.1" -Force
}

try {
    $started = Get-Date
    $response = Invoke-WebRequest -Uri $Url -Method Get -TimeoutSec $TimeoutSeconds -UseBasicParsing
    $payload = $response.Content | ConvertFrom-Json
    if ($response.StatusCode -ne 200 -or $payload.ok -ne $true) {
        throw "Endpoint вернул status=$($response.StatusCode), ok=$($payload.ok)"
    }
    $line = "$(Get-Date -Format o) OK duration_ms=$([math]::Round(((Get-Date) - $started).TotalMilliseconds)) url=$Url"
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
    Write-Output $line
    exit 0
}
catch {
    $line = "$(Get-Date -Format o) ERROR url=$Url message=$($_.Exception.Message.Replace([Environment]::NewLine, ' '))"
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
    Write-Error $line
    exit 2
}
