[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [string]$NssmPath,
    [string]$AppRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$WebServiceName = "WireTechCRM-Web",
    [string]$SchedulerServiceName = "WireTechCRM-Scheduler",
    [string]$PostgresServiceName = "postgresql-x64-16"
)

$ErrorActionPreference = "Stop"
$AppRoot = [IO.Path]::GetFullPath($AppRoot)
$NssmPath = [IO.Path]::GetFullPath($NssmPath)
$Python = Join-Path $AppRoot ".venv\Scripts\python.exe"
$LogDir = Join-Path $AppRoot "logs"

if (-not (Test-Path -LiteralPath $NssmPath -PathType Leaf)) { throw "nssm.exe not found: $NssmPath" }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "Python venv not found: $Python" }
if (-not (Test-Path -LiteralPath (Join-Path $AppRoot ".env") -PathType Leaf)) { throw ".env not found" }
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Invoke-Nssm {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    & $NssmPath @Arguments
    if ($LASTEXITCODE -ne 0) { throw ("nssm failed with exit code {0}: {1}" -f $LASTEXITCODE, $Arguments) }
}

function Install-WireTechService {
    param([string]$Name, [string]$Module)
    $existing = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if (-not $existing) {
        Invoke-Nssm install $Name $Python "-m $Module"
    }
    Invoke-Nssm set $Name AppDirectory $AppRoot
    Invoke-Nssm set $Name AppExit Default Restart
    Invoke-Nssm set $Name AppRestartDelay 5000
    Invoke-Nssm set $Name Start SERVICE_AUTO_START
    Invoke-Nssm set $Name AppStdout (Join-Path $LogDir "$Name-stdout.log")
    Invoke-Nssm set $Name AppStderr (Join-Path $LogDir "$Name-stderr.log")
    Invoke-Nssm set $Name AppRotateFiles 1
    Invoke-Nssm set $Name AppRotateOnline 1
    Invoke-Nssm set $Name AppRotateBytes 10485760
    if (Get-Service -Name $PostgresServiceName -ErrorAction SilentlyContinue) {
        Invoke-Nssm set $Name DependOnService $PostgresServiceName
    }
}

if ($PSCmdlet.ShouldProcess("$WebServiceName, $SchedulerServiceName", "Install NSSM services")) {
    Install-WireTechService -Name $WebServiceName -Module "backend.production_web"
    Install-WireTechService -Name $SchedulerServiceName -Module "backend.sla_worker"
    Write-Host "Services installed but not started." -ForegroundColor Green
    Write-Host "Assign a dedicated service account to both services in services.msc, Log On."
    Write-Host "Then run: .\scripts\service_control.ps1 -Action start"
}
