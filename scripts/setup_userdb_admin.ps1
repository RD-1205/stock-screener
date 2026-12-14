# Use this instead of setup_userdb.ps1 when you don't know the postgres password.
# Run in an *Administrator* PowerShell, from the us-screener folder:
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_userdb_admin.ps1
#
# What it does, and undoes:
#   1. backs up pg_hba.conf, then adds two lines at the top that let the
#      `postgres` user sign in from this machine (127.0.0.1 / ::1) without a
#      password -- nothing from the network, no other user;
#   2. restarts PostgreSQL, runs setup_userdb.ps1 (role + databases + .env);
#   3. asks you to choose a new postgres password and sets it;
#   4. puts the original pg_hba.conf back and restarts PostgreSQL again,
#      even if a step above failed.

$ErrorActionPreference = "Stop"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Error "Open PowerShell with 'Run as administrator' and run this again." }

$svc = Get-CimInstance Win32_Service | Where-Object { $_.Name -like "postgresql*" } | Select-Object -First 1
if (-not $svc) { Write-Error "No PostgreSQL service found." }
if ($svc.PathName -notmatch '-D\s+"([^"]+)"') { Write-Error "Couldn't find the data folder in: $($svc.PathName)" }
$data = $Matches[1]
$hba = Join-Path $data "pg_hba.conf"
$backup = "$hba.before-screener-setup"
$psql = Join-Path (Split-Path -Parent (($svc.PathName -split '"')[1])) "psql.exe"

Copy-Item $hba $backup -Force
try {
    $trust = @(
        "# TEMPORARY (scripts\setup_userdb_admin.ps1) -- removed when the script finishes",
        "host all postgres 127.0.0.1/32 trust",
        "host all postgres ::1/128 trust"
    )
    Set-Content -Path $hba -Value ($trust + (Get-Content $backup)) -Encoding ascii
    Restart-Service $svc.Name
    Start-Sleep -Seconds 3

    & (Join-Path $PSScriptRoot "setup_userdb.ps1")

    Write-Host ""
    $p1 = Read-Host "Choose a new password for the postgres superuser" -AsSecureString
    $p2 = Read-Host "Type it again" -AsSecureString
    $plain1 = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($p1))
    $plain2 = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($p2))
    if ($plain1 -ne $plain2 -or $plain1.Length -lt 8) {
        Write-Warning "Passwords didn't match or were under 8 characters; postgres password left unchanged."
    } else {
        $tmp = New-TemporaryFile
        try {
            Set-Content -Path $tmp -Encoding ascii -Value "ALTER USER postgres PASSWORD :'pw';"
            & $psql -h localhost -U postgres -d postgres -v ON_ERROR_STOP=1 -v "pw=$plain1" -q -f $tmp
            if ($LASTEXITCODE -eq 0) { Write-Host "postgres password changed. Keep it somewhere safe." }
        } finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
    $plain1 = $null; $plain2 = $null
} finally {
    Copy-Item $backup $hba -Force
    Remove-Item $backup -Force
    Restart-Service $svc.Name
    Write-Host "Restored the original pg_hba.conf and restarted PostgreSQL."
}
