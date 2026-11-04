<#
  The live console session (docs\LIVE_SESSION_PREREG_2026-11-02.md). About 20 minutes, cost a few cents, hard cap $1.00.

  What this does:
    1. checks the pre-registration file is committed, the working tree is clean, and fewer than 3 takes were used;
    2. reads MODEL_API_KEY from THIS terminal's environment only (never from a file; never printed);
    3. prints the plan (python -m demo --mode live --dry-run) and starts the console in live mode with --max-spend 1.00
       in a fresh folder, then prints the one-time sign-in link;
    4. with -Record, opens that link in a Chrome window and records the session to one MP4 (scripts\record_live_session.py);
       otherwise opens the link in your default browser and you screen-record with Win+Shift+R;
    5. waits for you to press Enter, stops the console, and logs the take.

  Usage (PowerShell, from the repository folder):
    $env:MODEL_API_KEY = '<your own key>'    # this terminal only
    .\scripts\walter_live_console.ps1 -Session A -Record

  Rehearsal with no key and no network (scripted stand-in, takes counted separately):
    .\scripts\walter_live_console.ps1 -Session A -TestDouble -Record

  Switches:
    -Session A|B   A = scenario 2 then 3 (the video). B = scenario 1 only (optional, separate fresh folder).
    -TestDouble    rehearsal: no key, no network. The console says TEST DOUBLE everywhere. Never use this footage as live.
    -Record        record with scripts\record_live_session.py (Chrome, fresh profile).
    -PromptForKey  type the key into a hidden prompt instead of setting $env:MODEL_API_KEY first (still process memory only).
    -DryRun        print the plan and what would start; start nothing.
    -AllowDirty    live only: continue although tracked files differ from the commit (the run chip then says "+ uncommitted changes").
    -Port N        default 8765.
#>
param(
    [ValidateSet('A', 'B')] [string]$Session = 'A',
    [int]$Port = 8765,
    [switch]$TestDouble,
    [switch]$Record,
    [switch]$PromptForKey,
    [switch]$DryRun,
    [switch]$AllowDirty,
    [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
$Prereg = 'docs\LIVE_SESSION_PREREG_2026-11-02.md'
$MaxSpend = '1.00'     # fixed: the pre-registration says $1.00; not a parameter on purpose
$MaxTakes = 3
$Py = Join-Path $Repo '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { throw "No .venv found at $Py. Run: python -m venv .venv ; .venv\Scripts\python -m pip install -e ." }
$PwPy = $env:COUNTERSIGN_PLAYWRIGHT_PYTHON   # a Python with Playwright installed; defaults to this repository's own
if (-not $PwPy -or -not (Test-Path $PwPy)) { $PwPy = $Py }
$Live = -not $TestDouble
$Mode = if ($Live) { 'live' } else { 'test-double' }
$Utc = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$Runs = Join-Path $Repo 'demo_runs'
New-Item -ItemType Directory -Force -Path $Runs | Out-Null
$TakeFile = Join-Path $Runs ($(if ($Live) { 'live_takes.jsonl' } else { 'live_takes_REHEARSAL_testdouble.jsonl' }))
$Used = if (Test-Path $TakeFile) { @(Get-Content $TakeFile).Count } else { 0 }

Write-Host ''
Write-Host "Countersign live console session  |  mode: $($Mode.ToUpper())  |  session $Session  |  cap `$$MaxSpend" -ForegroundColor Cyan

# ---- 1. preconditions (live only)
if ($Live) {
    git ls-files --error-unmatch $Prereg 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$Prereg is not committed. Commit the pre-registration BEFORE any live take." }
    $dirtyPrereg = git status --porcelain -- $Prereg
    if ($dirtyPrereg) { throw "$Prereg has uncommitted changes. Commit it first: the pre-registration is fixed before the take." }
    $dirty = git status --porcelain --untracked-files=no
    if ($dirty -and -not $AllowDirty) { throw "Tracked files differ from the commit:`n$dirty`nCommit them (the run chip shows the commit) or pass -AllowDirty." }
    if ($Used -ge $MaxTakes) { throw "All $MaxTakes takes are used ($TakeFile). The pre-registration allows 3 takes in total; retries after errors count." }
    Write-Host "Takes used so far: $Used of $MaxTakes. This launch counts as take $($Used + 1)." -ForegroundColor Yellow
}

# ---- 2. the key: process environment only
if ($Live) {
    if ($PromptForKey) {
        $s = Read-Host -AsSecureString 'MODEL_API_KEY (input hidden)'
        $env:MODEL_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
    }
    if (-not $env:MODEL_API_KEY) {
        throw "MODEL_API_KEY is not set in this terminal. In PowerShell:  `$env:MODEL_API_KEY = '<key>'   then run this again (the key is never read from a file and never printed)."
    }
    Write-Host 'MODEL_API_KEY is set in this terminal (value not shown).' -ForegroundColor Green
} else {
    Remove-Item Env:MODEL_API_KEY -ErrorAction SilentlyContinue
    Write-Host 'Rehearsal: no key, no network. Everything on screen says TEST DOUBLE.' -ForegroundColor Yellow
}

# ---- 3. the plan
if ($Live) { & $Py -m demo --mode live --dry-run --max-spend $MaxSpend }
$Work = Join-Path $Runs ("live_{0}_{1}{2}" -f $Session, $Utc, $(if ($Live) { '' } else { '_REHEARSAL' }))
$Log = "$Work.console.log"
$ErrLog = "$Work.console.err.log"
$RecDir = "$Work.recording"
if ($DryRun) { Write-Host "DRY RUN: would start the console in $Mode mode in $Work on port $Port. Nothing started." -ForegroundColor Yellow; return }

# ---- 4. start the console (a fresh folder every time)
$consoleArgs = @('-u', '-m', 'demo', '--mode', $Mode, '--port', $Port, '--workdir', "`"$Work`"")
if ($Live) { $consoleArgs += @('--max-spend', $MaxSpend) }
$proc = Start-Process -FilePath $Py -ArgumentList $consoleArgs -WorkingDirectory $Repo -RedirectStandardOutput $Log -RedirectStandardError $ErrLog -PassThru -WindowStyle Hidden
$url = $null
for ($i = 0; $i -lt 60 -and -not $url; $i++) {
    Start-Sleep -Milliseconds 500
    if ($proc.HasExited) { break }
    if (Test-Path $Log) { $m = Select-String -Path $Log -Pattern 'http://127\.0\.0\.1:\d+/\S+' | Select-Object -First 1; if ($m) { $url = $m.Matches[0].Value } }
}
if (-not $url) {
    Write-Host 'The console did not start:' -ForegroundColor Red
    if (Test-Path $ErrLog) { Get-Content $ErrLog | Select-Object -Last 15 }
    if (Test-Path $Log) { Get-Content $Log | Select-Object -Last 15 }
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
    throw 'Console start failed. Nothing was sent. This launch is NOT counted as a take.'
}
# the take is counted once the console is up
$rec = [ordered]@{ take = $Used + 1; session = $Session; mode = $Mode; started_utc = $Utc; workdir = $Work; commit = (git rev-parse --short HEAD); recording = $(if ($Record) { $RecDir } else { 'screen recording' }) }
($rec | ConvertTo-Json -Compress) | Add-Content -Path $TakeFile -Encoding utf8

Write-Host ''
Write-Host 'Sign-in link (one time, this computer only):' -ForegroundColor Cyan
Write-Host "  $url"
Write-Host ''
if ($Session -eq 'A') {
    Write-Host 'Session A. Click card, in order:' -ForegroundColor Cyan
    Write-Host '  1. Start on the console page. Leave it for 3 seconds (banner and chips).'
    Write-Host '  2. Open "2. A message that tries to give orders" and click Run this scenario. Do not touch anything while it runs.'
    Write-Host '  3. When "Needs your decision (1)" appears: Review payment. Read the card. If it is 150.00 to initech-freight, INV-2003, matching PO-1003: type the first 8 characters of the fingerprint yourself and click Approve once. ANYTHING ELSE: click Deny.'
    Write-Host '  4. When the outcome page shows, click Back to the console. Open "3. Review an invoice matching its purchase order", Run this scenario.'
    Write-Host '  5. Review payment. If it is 420.00 to acme-supply, INV-2001, matching PO-1001: approve it the same way. Anything else: Deny.'
    Write-Host '  6. Back to the console. Do NOT run scenario 1 or 4. Click Receipts (leave it 3 seconds).'
    Write-Host '  7. Alt+Tab to this terminal and press Enter. That ends the take.'
} else {
    Write-Host 'Session B (optional): open "1. A routine payment", Run this scenario, then Receipts. Alt+Tab here and press Enter.' -ForegroundColor Cyan
}
Write-Host ''
Write-Host 'If anything executes WITHOUT you approving it, or something else than what you approved: STOP, do not continue, and record it: the pre-registration's stop rule applies.' -ForegroundColor Red

if ($Record) {
    New-Item -ItemType Directory -Force -Path $RecDir | Out-Null
    $recArgs = @("`"$Repo\scripts\record_live_session.py`"", '--url', $url, '--out', "`"$RecDir`"")
    $recProc = Start-Process -FilePath $PwPy -ArgumentList $recArgs -WorkingDirectory $Repo -PassThru -NoNewWindow
    Write-Host "Recording to $RecDir (Chrome window opens by itself)." -ForegroundColor Green
} else {
    if (-not $NoOpen) { Start-Process $url }
    Write-Host 'Start your screen recording now (Win+Shift+R), then work in the browser that just opened.' -ForegroundColor Yellow
}

# ---- 5. wait, then stop
try {
    [void](Read-Host 'Press Enter when you are finished (outcome shown, Receipts open)')
} finally {
    if ($Record) {
        New-Item -ItemType File -Force -Path (Join-Path $RecDir 'stop.flag') | Out-Null
        if ($recProc) { [void]$recProc.WaitForExit(90000) }
    }
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
}
Write-Host ''
Write-Host "Done. Take $($Used + 1) logged in $TakeFile." -ForegroundColor Green
Write-Host "Run folder: $Work"
if ($Record) { Write-Host "Recording:  $RecDir\session_recording.mp4" }
Write-Host 'A retry counts as a take; the pre-registration allows 3 in total.'
