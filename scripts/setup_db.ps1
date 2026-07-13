[CmdletBinding()]
param(
    [string]$PgBin = "C:\Program Files\PostgreSQL\16\bin",
    [string]$DatabaseHost = "127.0.0.1",
    [int]$DatabasePort = 5432,
    [string]$AdminUser = "postgres",
    [string]$DatabaseName = "wiretech_crm",
    [string]$ApplicationRole = "wiretech"
)

$ErrorActionPreference = "Stop"
if ($DatabaseName -notmatch '^[A-Za-z_][A-Za-z0-9_]{0,62}$') { throw "Invalid database name" }
if ($ApplicationRole -notmatch '^[A-Za-z_][A-Za-z0-9_]{0,62}$') { throw "Invalid role name" }
$psql = Join-Path $PgBin "psql.exe"
$createdb = Join-Path $PgBin "createdb.exe"
foreach ($tool in @($psql, $createdb)) {
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { throw "PostgreSQL tool not found: $tool" }
}

$securePassword = Read-Host "Password for role $ApplicationRole (hidden)" -AsSecureString
$password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
)
if ([string]::IsNullOrWhiteSpace($password)) { throw "Password cannot be empty" }

try {
    $roleIdentifier = '"' + $ApplicationRole.Replace('"', '""') + '"'
    $passwordLiteral = "'" + $password.Replace("'", "''") + "'"
    $roleLiteral = "'" + $ApplicationRole.Replace("'", "''") + "'"
    $sql = @'
DO $wiretech$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {0}) THEN
    EXECUTE 'CREATE ROLE {1} LOGIN PASSWORD ' || quote_literal({2});
  ELSE
    EXECUTE 'ALTER ROLE {1} LOGIN PASSWORD ' || quote_literal({2});
  END IF;
END
$wiretech$;
'@ -f $roleLiteral, $roleIdentifier, $passwordLiteral
    $sql | & $psql --host=$DatabaseHost --port=$DatabasePort --username=$AdminUser `
        --dbname=postgres --set=ON_ERROR_STOP=1
    if ($LASTEXITCODE -ne 0) { throw "Failed to create or update role" }

    $dbLiteral = "'" + $DatabaseName.Replace("'", "''") + "'"
    $exists = & $psql --host=$DatabaseHost --port=$DatabasePort --username=$AdminUser `
        --dbname=postgres --tuples-only --no-align --set=ON_ERROR_STOP=1 `
        --command="SELECT 1 FROM pg_database WHERE datname=$dbLiteral"
    if ($LASTEXITCODE -ne 0) { throw "Failed to query database" }
    if (($exists | Out-String).Trim() -ne "1") {
        & $createdb --host=$DatabaseHost --port=$DatabasePort --username=$AdminUser `
            --owner=$ApplicationRole $DatabaseName
        if ($LASTEXITCODE -ne 0) { throw "Failed to create database" }
    }
    Write-Host "Role and database are ready. pg_hba.conf was not changed; keep scram-sha-256." -ForegroundColor Green
    Write-Host "Add the URL with a percent-encoded password to the protected .env manually."
}
finally {
    $password = $null
    $securePassword.Dispose()
}
