[CmdletBinding()]
param(
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$DatabaseHost = "127.0.0.1",
    [int]$DatabasePort = 5432,
    [string]$DatabaseName = "wiretech_crm",
    [string]$DatabaseUser = "wiretech",
    [string]$AttachmentsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\attachments"),
    [string]$AvatarsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\avatars"),
    [string]$ApprovalsPath = (Join-Path (Split-Path -Parent $PSScriptRoot) "data\approvals"),
    [string]$BackupRoot = (Join-Path (Split-Path -Parent $PSScriptRoot) "backups"),
    [ValidateRange(1, 3650)]
    [int]$RetentionDays = 30
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$pgDump = Join-Path $PgBin "pg_dump.exe"
if (-not (Test-Path -LiteralPath $pgDump -PathType Leaf)) { throw "pg_dump.exe не найден: $pgDump" }
foreach ($path in @($AttachmentsPath, $AvatarsPath, $ApprovalsPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $path | Out-Null
    }
}

$BackupRoot = [IO.Path]::GetFullPath($BackupRoot)
New-Item -ItemType Directory -Force -Path $BackupRoot | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$final = Join-Path $BackupRoot "wiretech-$stamp"
$staging = Join-Path $BackupRoot ".tmp-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $staging | Out-Null

try {
    $dump = Join-Path $staging "database.dump"
    $env:PGCONNECT_TIMEOUT = "10"
    & $pgDump --host=$DatabaseHost --port=$DatabasePort --username=$DatabaseUser `
        --dbname=$DatabaseName --format=custom --no-password --file=$dump
    if ($LASTEXITCODE -ne 0) { throw "pg_dump завершился с кодом $LASTEXITCODE" }

    Compress-Archive -LiteralPath $AttachmentsPath -DestinationPath (Join-Path $staging "attachments.zip") -CompressionLevel Optimal
    Compress-Archive -LiteralPath $AvatarsPath -DestinationPath (Join-Path $staging "avatars.zip") -CompressionLevel Optimal
    Compress-Archive -LiteralPath $ApprovalsPath -DestinationPath (Join-Path $staging "approvals.zip") -CompressionLevel Optimal

    $files = @("database.dump", "attachments.zip", "avatars.zip", "approvals.zip")
    $metadata = [ordered]@{
        schemaVersion = 2
        createdAtUtc = (Get-Date).ToUniversalTime().ToString("o")
        database = @{ host = $DatabaseHost; port = $DatabasePort; name = $DatabaseName; user = $DatabaseUser; format = "pg_dump-Fc" }
        source = @{
            attachments = [IO.Path]::GetFullPath($AttachmentsPath)
            avatars = [IO.Path]::GetFullPath($AvatarsPath)
            approvals = [IO.Path]::GetFullPath($ApprovalsPath)
        }
        pgDumpVersion = (& $pgDump --version)
        files = @{}
    }
    foreach ($file in $files) {
        $item = Get-Item -LiteralPath (Join-Path $staging $file)
        $metadata.files[$file] = @{ bytes = $item.Length; sha256 = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash }
    }
    $metadata | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $staging "metadata.json") -Encoding UTF8
    Move-Item -LiteralPath $staging -Destination $final

    $cutoff = (Get-Date).AddDays(-$RetentionDays)
    Get-ChildItem -LiteralPath $BackupRoot -Directory -Filter "wiretech-*" |
        Where-Object { $_.LastWriteTime -lt $cutoff -and $_.FullName -ne $final } |
        Remove-Item -Recurse -Force
    Write-Host "Backup создан: $final" -ForegroundColor Green
    exit 0
}
catch {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue }
    Write-Error "Backup не создан: $($_.Exception.Message)"
    exit 1
}
