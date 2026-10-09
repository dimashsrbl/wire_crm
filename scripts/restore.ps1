[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupPath,
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$DatabaseHost = "127.0.0.1",
    [int]$DatabasePort = 5432,
    [string]$DatabaseName = "wiretech_crm",
    [string]$DatabaseUser = "wiretech",
    [string]$AttachmentsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\attachments"),
    [string]$AvatarsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\avatars"),
    [string]$ApprovalsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\approvals"),
    [string[]]$ServiceNames = @("WireTechCRM-Web", "WireTechCRM-Scheduler"),
    [switch]$ConfirmRestore,
    [switch]$SkipServiceCheck
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$BackupPath = [IO.Path]::GetFullPath($BackupPath)
$pgRestore = Join-Path $PgBin "pg_restore.exe"
if (-not (Test-Path -LiteralPath $pgRestore -PathType Leaf)) { throw "pg_restore.exe not found: $pgRestore" }
if (-not (Test-Path -LiteralPath $BackupPath -PathType Container)) { throw "Backup not found: $BackupPath" }

if (-not $SkipServiceCheck) {
    $running = @($ServiceNames | ForEach-Object { Get-Service -Name $_ -ErrorAction SilentlyContinue } | Where-Object Status -eq "Running")
    if ($running.Count -gt 0) { throw "Stop services before restore: $($running.Name -join ', ')" }
}
if (-not $ConfirmRestore) {
    $answer = Read-Host "This OVERWRITES the database and files. Type RESTORE"
    if ($answer -cne "RESTORE") { throw "Restore cancelled" }
}

$required = @("database.dump", "attachments.zip", "avatars.zip", "metadata.json")
foreach ($file in $required) {
    if (-not (Test-Path -LiteralPath (Join-Path $BackupPath $file) -PathType Leaf)) { throw "Backup is missing $file" }
}
$metadata = Get-Content -LiteralPath (Join-Path $BackupPath "metadata.json") -Raw | ConvertFrom-Json
if ($metadata.schemaVersion -notin @(1, 2)) { throw "Unsupported metadata version: $($metadata.schemaVersion)" }

$checksumFiles = @("database.dump", "attachments.zip", "avatars.zip")
if ($metadata.schemaVersion -ge 2) {
    if (-not (Test-Path -LiteralPath (Join-Path $BackupPath "approvals.zip") -PathType Leaf)) {
        throw "Backup is missing approvals.zip"
    }
    $checksumFiles += "approvals.zip"
}
foreach ($file in $checksumFiles) {
    $actual = (Get-FileHash -LiteralPath (Join-Path $BackupPath $file) -Algorithm SHA256).Hash
    $expected = $metadata.files.PSObject.Properties[$file].Value.sha256
    if ($actual -ne $expected) { throw "SHA-256 mismatch: $file" }
}

$staging = Join-Path ([IO.Path]::GetTempPath()) "wiretech-restore-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $staging | Out-Null
$oldPaths = @()
try {
    $attachmentsStage = Join-Path $staging "attachments"
    $avatarsStage = Join-Path $staging "avatars"
    Expand-Archive -LiteralPath (Join-Path $BackupPath "attachments.zip") -DestinationPath $attachmentsStage
    Expand-Archive -LiteralPath (Join-Path $BackupPath "avatars.zip") -DestinationPath $avatarsStage
    $attachmentsSource = Get-ChildItem -LiteralPath $attachmentsStage -Directory | Select-Object -First 1
    $avatarsSource = Get-ChildItem -LiteralPath $avatarsStage -Directory | Select-Object -First 1
    if (-not $attachmentsSource -or -not $avatarsSource) { throw "Invalid data archive structure" }

    $approvalsSource = $null
    if (Test-Path -LiteralPath (Join-Path $BackupPath "approvals.zip") -PathType Leaf) {
        $approvalsStage = Join-Path $staging "approvals"
        Expand-Archive -LiteralPath (Join-Path $BackupPath "approvals.zip") -DestinationPath $approvalsStage
        $approvalsSource = Get-ChildItem -LiteralPath $approvalsStage -Directory | Select-Object -First 1
        if (-not $approvalsSource) { throw "Invalid approvals archive structure" }
    }

    $env:PGCONNECT_TIMEOUT = "10"
    & $pgRestore --host=$DatabaseHost --port=$DatabasePort --username=$DatabaseUser `
        --dbname=$DatabaseName --no-password --exit-on-error --clean --if-exists `
        --no-owner --no-privileges (Join-Path $BackupPath "database.dump")
    if ($LASTEXITCODE -ne 0) { throw "pg_restore failed with exit code $LASTEXITCODE" }

    $pairs = @(
        @{ Source = $attachmentsSource.FullName; Target = [IO.Path]::GetFullPath($AttachmentsPath) },
        @{ Source = $avatarsSource.FullName; Target = [IO.Path]::GetFullPath($AvatarsPath) }
    )
    if ($approvalsSource) {
        $pairs += @{ Source = $approvalsSource.FullName; Target = [IO.Path]::GetFullPath($ApprovalsPath) }
    }
    foreach ($pair in $pairs) {
        $parent = Split-Path -Parent $pair.Target
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
        if (Test-Path -LiteralPath $pair.Target) {
            $old = "$($pair.Target).pre-restore-$(Get-Date -Format 'yyyyMMddHHmmss')"
            Move-Item -LiteralPath $pair.Target -Destination $old
            $oldPaths += $old
        }
        Move-Item -LiteralPath $pair.Source -Destination $pair.Target
    }
    Write-Host "Restore complete. Previous directories: $($oldPaths -join ', ')" -ForegroundColor Green
    exit 0
}
catch {
    Write-Error "Restore failed: $($_.Exception.Message). Database may be partial; do not start services before verification."
    exit 1
}
finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue }
}
