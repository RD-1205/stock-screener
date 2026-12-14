# One-time local setup for the user database (accounts, watchlists, paper trading).
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_userdb.ps1
#
# Creates a login role `screener_app` that owns only two databases,
# screener_users (the app) and screener_users_test (the tests), so the app
# never connects as the postgres superuser. The role's password is generated
# here and written straight into .env as DATABASE_URL / TEST_DATABASE_URL;
# it is never printed. psql asks once for the postgres superuser password.
# Safe to run again: anything that already exists is left as it is.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root ".env"

$psql = (Get-Command psql.exe -ErrorAction SilentlyContinue).Source
if (-not $psql) {
    $psql = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $psql) { Write-Error "psql.exe not found: install PostgreSQL or add its bin folder to PATH." }

$existing = if (Test-Path $envFile) { Get-Content $envFile } else { @() }
$line = $existing | Where-Object { $_ -match '^\s*DATABASE_URL\s*=' } | Select-Object -First 1
if ($line) {
    if ($line -notmatch 'postgresql://screener_app:([^@]+)@') {
        Write-Error ".env already has a DATABASE_URL that isn't for screener_app; not touching it."
    }
    $pw = $Matches[1]
    Write-Host "Using the screener_app password already in .env."
} else {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $pw = [Convert]::ToBase64String($bytes).Replace('+', 'A').Replace('/', 'B').TrimEnd('=')
    Add-Content -Path $envFile -Encoding utf8 -Value @(
        "",
        "# User database (accounts, watchlists, paper trading) -- scripts/setup_userdb.ps1",
        "DATABASE_URL=postgresql://screener_app:$pw@localhost:5432/screener_users",
        "TEST_DATABASE_URL=postgresql://screener_app:$pw@localhost:5432/screener_users_test"
    )
    Write-Host "Generated a password for screener_app and saved it to .env."
}

$sql = @'
SELECT format('CREATE ROLE screener_app LOGIN PASSWORD %L', :'pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'screener_app') \gexec
SELECT 'CREATE DATABASE screener_users OWNER screener_app'
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'screener_users') \gexec
SELECT 'CREATE DATABASE screener_users_test OWNER screener_app'
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'screener_users_test') \gexec
REVOKE CONNECT ON DATABASE screener_users FROM PUBLIC;
REVOKE CONNECT ON DATABASE screener_users_test FROM PUBLIC;
'@
$tmp = New-TemporaryFile
try {
    Set-Content -Path $tmp -Value $sql -Encoding ascii
    Write-Host "Connecting as postgres (enter the postgres password you chose when installing PostgreSQL)..."
    & $psql -h localhost -U postgres -d postgres -v ON_ERROR_STOP=1 -v "pw=$pw" -q -f $tmp
    if ($LASTEXITCODE -ne 0) { Write-Error "psql failed (exit $LASTEXITCODE)." }
} finally {
    Remove-Item $tmp -Force -ErrorAction SilentlyContinue
}
Write-Host "Done: role screener_app, databases screener_users and screener_users_test."
