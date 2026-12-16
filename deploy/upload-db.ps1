<#
.SYNOPSIS
  Copy screener.db to the server: consistent snapshot first, then scp.

.EXAMPLE
  powershell -File deploy\upload-db.ps1 -Server ubuntu@203.0.113.7 -Key $env:USERPROFILE\.ssh\oracle.key

  Uses Python's sqlite3 backup API, so it is safe while the app or the daily
  refresh is running (a raw file copy of a live WAL database can be torn).
  Needs about 3.3 GB of free space in -TempDir. Run the upload with the
  server's `worker` stopped if you are replacing a database already in use.
#>
param(
    [Parameter(Mandatory = $true)][string]$Server,     # user@host
    [Parameter(Mandatory = $true)][string]$Key,        # path to the ssh private key
    [string]$Db = "",                                  # default: <repo>\screener.db
    [string]$RemoteDir = "/srv/us-screener/data",
    [string]$TempDir = $env:TEMP
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
if (-not $Db) { $Db = Join-Path $repo "screener.db" }
if (-not (Test-Path $Db)) { throw "Database not found: $Db" }
if (-not (Test-Path $Key)) { throw "SSH key not found: $Key" }

$work = Join-Path $TempDir ("screener-upload-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$copy = Join-Path $work "screener.db"
try {
    Write-Host "Snapshotting $Db ..."
    $py = @'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=60)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.execute("PRAGMA journal_mode=WAL")
print(dst.execute("PRAGMA integrity_check").fetchone()[0])
dst.close(); src.close()
'@
    $out = $py | python - $Db $copy
    if ($LASTEXITCODE -ne 0 -or ($out | Select-Object -Last 1) -ne "ok") { throw "Snapshot failed: $out" }
    $mb = [math]::Round((Get-Item $copy).Length / 1MB)
    Write-Host "Snapshot ok ($mb MB). Uploading to ${Server}:$RemoteDir ..."
    & scp -i $Key -o StrictHostKeyChecking=accept-new $copy "${Server}:$RemoteDir/screener.db.uploading"
    if ($LASTEXITCODE -ne 0) { throw "scp failed" }
    & ssh -i $Key $Server "mv $RemoteDir/screener.db.uploading $RemoteDir/screener.db && rm -f $RemoteDir/screener.db-wal $RemoteDir/screener.db-shm"
    if ($LASTEXITCODE -ne 0) { throw "could not move the file into place" }
    Write-Host "Done. On the server run: sudo chown 10001:10001 $RemoteDir/screener.db"
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
