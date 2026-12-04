# Nightly data refresh: runs `screener.cli refresh` (prices for every ticker
# via yfinance -> snapshot -> mood gauge -> SEC filings check -> normalize ->
# snapshot), the same pipeline the app runs at startup. Replaces
# daily_price_ingest.ps1, which only spent EODHD's 20-requests/day quota and
# so could never keep 800+ tickers current.
#
# Run manually with:  powershell -File scripts\daily_refresh.ps1
#
# The task runs a copy at  %USERPROFILE%\.us-screener\daily_refresh.ps1
# NOT under %LOCALAPPDATA%: the old job's copy was written there from inside
# a desktop app packaged as MSIX, so Windows silently
# redirected the write into the app's private LocalCache folder. Task
# Scheduler looked at the real path, found nothing, and failed every night
# after 2026-09-22 with 0xFFFD0000 (powershell -File: script not found).
# Redeploy after editing this file with:
#   Copy-Item scripts\daily_refresh.ps1 "$env:USERPROFILE\.us-screener\" -Force
# No edits are needed after copying: $root falls back to the repo path when
# the script is not sitting inside the repo.
#
# The task's action must launch PowerShell through a headless console:
#   conhost.exe --headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%USERPROFILE%\.us-screener\daily_refresh.ps1"
# not `powershell.exe -WindowStyle Hidden`. Windows 11 hands a new console
# window to Windows Terminal, which closed it within seconds of starting:
# 15 of 29 starts between 2026-11-29 and 2026-12-03 died with 0xC000013A
# (console closed) before Python ran, and the log shows only their "=====" line.
#
# The log is written next to that copy, at
#   %USERPROFILE%\.us-screener\logs\daily_refresh.log
# because the old job's only log lived inside the repo, so when the task
# could not reach the repo there was no record that it had run at all.

$ErrorActionPreference = "Continue"

$here = Split-Path -Parent $PSScriptRoot
if (Test-Path (Join-Path $here "screener\cli.py")) {
    $root = $here
} else {
    $root = Join-Path $env:USERPROFILE "OneDrive\Desktop\projects\us-screener"
}

$logDir = Join-Path $env:USERPROFILE ".us-screener\logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$log = Join-Path $logDir "daily_refresh.log"

function Write-Log($text) {
    $text | Out-File -Append -FilePath $log -Encoding utf8
}

# The task fires every hour, not once at 05:00: the laptop is usually asleep
# then, and Task Scheduler's "run when available" catch-up proved unreliable
# (2026-11-27 it was awake for ten hours and never ran). Each hourly start
# exits here, silently, once today's refresh and push have both succeeded.
$marker = Join-Path $env:USERPROFILE ".us-screener\last_success.txt"
# "Today" is the UTC date, because GitHub buckets contributions by UTC day.
# With a local date, a 20:00 Toronto run (01:00 UTC next day) followed by a
# 00:30 run would put two commits on one UTC day and leave the other empty.
$today = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd')
if ((Test-Path $marker) -and ((Get-Content $marker -Raw).Trim() -eq $today)) { exit 0 }

Write-Log "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ====="

# Resolve python from PATH first so a Python upgrade doesn't silently break
# the job; the hardcoded path is only a fallback.
$python = (Get-Command python.exe -ErrorAction SilentlyContinue |
           Where-Object { $_.Source -notmatch 'WindowsApps' } |
           Select-Object -First 1).Source
if (-not $python) {
    $python = Join-Path $env:LOCALAPPDATA "Python\pythoncore-3.14-64\python.exe"
}

try {
    Set-Location $root -ErrorAction Stop
} catch {
    Write-Log "cannot reach repo at ${root}: $_"
    exit 1
}

# yfinance prints a "possibly delisted" block per dead ticker on stderr;
# keep only the pipeline's own summary lines so the log stays readable.
$output = & $python -m screener.cli refresh 2>&1 | ForEach-Object { "$_" }
$code = $LASTEXITCODE
$summary = $output | Where-Object { $_ -match '^\s*(prices|snapshot|sentiment|filings|normalize)\b' -or $_ -match 'Traceback|Error' }
Write-Log (($summary | Out-String).TrimEnd())
Write-Log "refresh exit code: $code"

# Publish docs/DATA-STATUS.md to main. This uses a separate clone at
# %USERPROFILE%\.us-screener\repo (set up once with `git clone --branch main`
# and repo-local user.name/user.email), never the OneDrive working checkout,
# so whatever branch or uncommitted work is open there is never touched.
# Only that one file is ever staged. Runs even when the refresh failed: the
# status file then records the failure, which is the point of publishing it.
$clone = Join-Path $env:USERPROFILE ".us-screener\repo"
if (Test-Path (Join-Path $clone ".git")) {
    $git = { param([string[]]$a) & git -C $clone @a 2>&1 | ForEach-Object { "$_" } }
    $pull = & $git @("pull", "--ff-only", "--quiet", "origin", "main")
    if ($LASTEXITCODE -ne 0) {
        Write-Log "status: pull failed, not committing: $(($pull | Out-String).Trim())"
    } else {
        $day = & $python scripts\data_status.py --db screener.db --log $log `
            --out (Join-Path $clone "docs\DATA-STATUS.md") 2>&1 | Select-Object -Last 1
        & $git @("add", "docs/DATA-STATUS.md") | Out-Null
        & $git @("diff", "--cached", "--quiet") | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Log "status: unchanged, nothing to commit"
            if ($code -eq 0) { $today | Out-File -FilePath $marker -Encoding ascii }
        } else {
            $msg = "Data status ${today}: prices through $day"
            if ($code -ne 0) { $msg += " (refresh failed, exit $code)" }
            & $git @("commit", "--quiet", "-m", $msg) | Out-Null
            $push = & $git @("push", "--quiet", "origin", "main")
            if ($LASTEXITCODE -eq 0) {
                Write-Log "status: pushed -- $msg"
                if ($code -eq 0) { $today | Out-File -FilePath $marker -Encoding ascii }
            }
            else { Write-Log "status: push failed: $(($push | Out-String).Trim())" }
        }
    }
} else {
    Write-Log "status: no clone at $clone, skipped"
}

Write-Log ""
exit $code
