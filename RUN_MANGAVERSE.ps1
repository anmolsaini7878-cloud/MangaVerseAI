<#
.SYNOPSIS
  MangaVerse AI launcher. Starts the FastAPI backend + Vite/React frontend,
  opens your browser, verifies startup, and shuts down child processes cleanly.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1

.EXAMPLE
  # Let phones/tablets on the same Wi-Fi open the app (pairing PIN required).
  powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1 -Lan

.NOTES
  - The program stays in its own folder; your library, settings and logs are in your own data folder
    (Windows: %LOCALAPPDATA%\MangaVerseAI). No global config changes. No security changes.
  - Starts without any key or account. No paid APIs, no Ollama/local LLM.
  - Requires: Python 3.11 venv (.venv), Node.js + npm, local Tesseract 5.x (optional for OCR).
#>
[CmdletBinding()]
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$BindHost = "127.0.0.1",
    [int]$StartupTimeoutSec = 60,
    [switch]$NoBrowser,
    [switch]$SkipInstall,
    # Optional private LAN access for phones/tablets. Also enabled automatically
    # when "Allow devices on my Wi-Fi" is switched on in Settings -> Devices.
    # The backend ALWAYS stays on 127.0.0.1; only the web app is exposed and
    # every non-local request must come from a paired device.
    [switch]$Lan,
    # Vite 8 refuses to start a second dev server for the same project. Opt in
    # only when you deliberately want a parallel dev server on another port.
    [switch]$BypassDevServerLock
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$BackendProc  = $null
$FrontendProc = $null
$OriginalLocation = $null

function Write-Info($msg)  { Write-Host "[MangaVerse] $msg" -ForegroundColor Cyan }
function Write-Ok($msg)    { Write-Host "[MangaVerse] $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "[MangaVerse] $msg" -ForegroundColor Yellow }
function Write-Err($msg)   { Write-Host "[MangaVerse] $msg" -ForegroundColor Red }

function Test-PortFree([int]$port) {
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($BindHost), $port)
        $listener.Start(); $listener.Stop(); return $true
    } catch { return $false }
}

function Stop-Tree($proc, $name) {
    if ($null -eq $proc) { return }
    try {
        if (-not $proc.HasExited) {
            Write-Info "Stopping $name (PID $($proc.Id))..."
            # taskkill /T kills child processes (e.g. npm/node grandchildren). No security changes.
            & taskkill.exe /PID $proc.Id /T /F 2>$null | Out-Null
        }
    } catch { Write-Warn2 "Could not stop $name cleanly: $($_.Exception.Message)" }
    try { $proc.WaitForExit(5000) | Out-Null } catch { }
}

function Cleanup {
    Stop-Tree $FrontendProc "frontend"
    Stop-Tree $BackendProc  "backend"
}

# ---------------- resolve the project from THIS script ----------------------
# $PSScriptRoot is the directory that contains this .ps1 file, so the launcher
# works no matter which directory PowerShell was started in (e.g. the user's
# home folder). Never trust the caller's current directory.
$ProjectRoot = if ($PSScriptRoot) {
    $PSScriptRoot
} elseif ($MyInvocation.MyCommand.Path) {
    Split-Path -Parent $MyInvocation.MyCommand.Path
} else {
    ""
}

if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    Write-Err "Cannot determine the project root from this script's own location."
    Write-Err "Run it as a file: powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1"
    exit 1
}
if (-not (Test-Path -LiteralPath $ProjectRoot)) {
    Write-Err "Project root not found: $ProjectRoot"
    exit 1
}
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path.TrimEnd([char]'\')
$OriginalLocation = (Get-Location).Path

# Everything below assumes the project root as the working directory: the
# `backend` package import and `frontend/`.
Set-Location -LiteralPath $ProjectRoot

$VenvPython  = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $ProjectRoot "frontend"
$BackendUrl  = "http://${BindHost}:${BackendPort}"
$FrontendUrl = "http://${BindHost}:${FrontendPort}"

# ---------------- preflight checks (fail honestly, don't touch security) ----
Write-Info "MangaVerse AI launcher starting..."
Write-Info "Project root: $ProjectRoot"
Write-Info "Working directory: $(Get-Location)"
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot "backend\main.py"))) {
    Write-Err "backend\main.py not found under $ProjectRoot; this script must sit in the project root."
    exit 1
}

foreach ($tool in @("node", "npm")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Write-Err "$tool was not found. Install Node.js 22 or newer from https://nodejs.org, then open a new PowerShell window and start again."; exit 1 }
}
if (-not (Test-Path $VenvPython)) { 
    Write-Err "First start: the app's own Python folder (.venv) does not exist yet. Run these two lines once, then start again:"
    Write-Err "  py -3.11 -m venv `"$ProjectRoot\.venv`""
    Write-Err "  & `"$VenvPython`" -m pip install -r `"$ProjectRoot\backend\requirements.txt`""
    Write-Err "If 'py -3.11' is not known, install Python 3.11 from https://www.python.org first."
    exit 1
 }

# Confirm venv Python version 3.11
$pyVer = & $VenvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($pyVer -notmatch '^3\.11') { Write-Warn2 "venv Python is $pyVer (expected 3.11.x); continuing." }

# Backend import smoke check (catches missing deps honestly; does NOT require PyMuPDF).
# Executed with the project root as the working directory so the `backend`
# package is importable even when the user launched this script from elsewhere.
$importOk = $false
$importOut = $null
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # keep native stderr from aborting the check
Push-Location -LiteralPath $ProjectRoot
try {
    $importOut = & $VenvPython -c "from backend.main import app; from backend.config import DATA_DIR, LOG_DIR; import base64; print('MVDIRS ' + ' '.join(base64.b64encode(str(p).encode()).decode() for p in (DATA_DIR, LOG_DIR)))" 2>&1
    $importOk = ($LASTEXITCODE -eq 0)
} catch {
    $importOut = $_.Exception.Message
} finally {
    Pop-Location
    $ErrorActionPreference = $prevEap
}
if (-not $importOk) {
    Write-Err "Backend import check failed from $ProjectRoot (the 'backend' package could not be imported)."
    if ($importOut) { Write-Err (($importOut | Out-String).Trim()) }
    if (($importOut | Out-String) -match "No module named '([^']+)'") {
        Write-Err "The Python package '$($Matches[1])' is missing. Run this line once, then start again:"
        Write-Err "  & `"$VenvPython`" -m pip install -r `"$ProjectRoot\backend\requirements.txt`""
    }
    exit 1
}
Write-Ok "Backend import OK (from $ProjectRoot)"
# Where this person's library is (told in base64: any letters in the user name are safe).
if (($importOut -join "`n") -notmatch 'MVDIRS (\S+) (\S+)') { Write-Err "The app did not say where its data folder is."; exit 1 }
$DataDir = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[1]))
$LogDir  = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[2]))
Write-Info "Your library: $DataDir"

# Frontend deps
if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    if ($SkipInstall) { Write-Err "frontend\node_modules missing and -SkipInstall set."; exit 1 }
    Write-Info "Installing frontend dependencies (npm ci)..."
    Push-Location $FrontendDir
    try { & npm ci; $npmOk = ($LASTEXITCODE -eq 0) } finally { Pop-Location }
    if (-not $npmOk) { Write-Err "The frontend parts could not be installed (see above). Check the internet connection and start again."; exit 1 }
}

# Ports
if (-not (Test-PortFree $BackendPort)) { Write-Err "Port $BackendPort is already in use. MangaVerse AI may already be running: look at $FrontendUrl. If another program uses it, start with -BackendPort <another number>."; exit 1 }
if (-not (Test-PortFree $FrontendPort)) { Write-Err "Port $FrontendPort is already in use. MangaVerse AI may already be running: look at $FrontendUrl. If another program uses it, start with -FrontendPort <another number>."; exit 1 }

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Keep the previous run's logs (backend.previous.log, ...) so a restart does not
# erase the evidence of an earlier failure. Only one older generation is kept.
foreach ($name in @("backend.log", "backend.err.log", "frontend.log", "frontend.err.log")) {
    $cur = Join-Path $LogDir $name
    if ((Test-Path $cur) -and ((Get-Item $cur).Length -gt 0)) {
        try { Move-Item -Force $cur (Join-Path $LogDir ($name -replace '\.log$', '.previous.log')) } catch { }
    }
}

# ---------------- start backend ----------------
Write-Info "Starting backend on $BackendUrl ..."
$backendOut = Join-Path $LogDir "backend.log"
$backendErr = Join-Path $LogDir "backend.err.log"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

$BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", $BindHost, "--port", "$BackendPort") `
    -WorkingDirectory $ProjectRoot `
    -PassThru -NoNewWindow `
    -RedirectStandardOutput $backendOut -RedirectStandardError $backendErr
$null = $BackendProc.Handle   # without this Windows PowerShell forgets the exit code

# ---------------- start frontend ----------------
Write-Info "Starting frontend on $FrontendUrl ..."
$frontendOut = Join-Path $LogDir "frontend.log"
$frontendErr = Join-Path $LogDir "frontend.err.log"
$viteBin = Join-Path $FrontendDir "node_modules\vite\bin\vite.js"
if (-not (Test-Path $viteBin)) { Write-Err "Vite not found at $viteBin."; Cleanup; exit 1 }

# LAN mode: explicit -Lan switch, or the in-app setting stored in lan.json of the data folder.
$LanMode = [bool]$Lan
$lanFile = Join-Path $DataDir "lan.json"
if (-not $LanMode -and (Test-Path -LiteralPath $lanFile)) {
    try { $LanMode = [bool]((Get-Content -LiteralPath $lanFile -Raw | ConvertFrom-Json).enabled) } catch { $LanMode = $false }
}
$ViteHost = if ($LanMode) { "0.0.0.0" } else { $BindHost }
# The Vite /api proxy forwards to this port on 127.0.0.1 (see frontendite.config.ts).
$env:MANGAVERSE_BACKEND_PORT = "$BackendPort"

$viteArgs = @("`"$viteBin`"", "--host", $ViteHost, "--port", "$FrontendPort", "--strictPort")
if ($LanMode) {
    # LAN mode NEVER exposes the Vite dev server (source files, HMR, module
    # transforms) to the Wi-Fi. It serves the production build with
    # `vite preview`, which has the same /api proxy (see vite.config.ts).
    $distIndex = Join-Path $FrontendDir "dist\index.html"
    $needBuild = -not (Test-Path -LiteralPath $distIndex)
    if (-not $needBuild) {
        $builtAt = (Get-Item -LiteralPath $distIndex).LastWriteTimeUtc
        $srcItems = @(Get-ChildItem -LiteralPath (Join-Path $FrontendDir "src"), (Join-Path $FrontendDir "public") -Recurse -File -ErrorAction SilentlyContinue) +
                    @(Get-Item -LiteralPath (Join-Path $FrontendDir "index.html"), (Join-Path $FrontendDir "vite.config.ts"), (Join-Path $FrontendDir "package.json") -ErrorAction SilentlyContinue)
        $needBuild = [bool]($srcItems | Where-Object { $_.LastWriteTimeUtc -gt $builtAt } | Select-Object -First 1)
    }
    if ($needBuild) {
        Write-Info "LAN mode: building the production frontend (one time; about a minute)..."
        Push-Location -LiteralPath $FrontendDir
        $prevEap2 = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        try { & node "$viteBin" build *> (Join-Path $LogDir "frontend.build.log"); $buildOk = ($LASTEXITCODE -eq 0) }
        finally { $ErrorActionPreference = $prevEap2; Pop-Location }
        if (-not $buildOk) { Write-Err "Production build failed; see $LogDir\frontend.build.log. LAN mode was NOT started."; Cleanup; exit 1 }
        Write-Ok "Production build ready."
    } else {
        Write-Info "LAN mode: production build is up to date."
    }
    $viteArgs = @("`"$viteBin`"", "preview", "--host", $ViteHost, "--port", "$FrontendPort", "--strictPort")
} elseif ($BypassDevServerLock) {
    Write-Warn2 "BypassDevServerLock enabled: allowing a second Vite dev server for this project."
    $viteArgs += "--bypass-lock"
}

$FrontendProc = Start-Process -FilePath (Get-Command node).Source `
    -ArgumentList $viteArgs `
    -WorkingDirectory $FrontendDir `
    -PassThru -NoNewWindow `
    -RedirectStandardOutput $frontendOut -RedirectStandardError $frontendErr
$null = $FrontendProc.Handle

# ---------------- wait for readiness + detect startup errors ---------------
function Wait-Ready([string]$name, [string]$url, [System.Diagnostics.Process]$proc, [string]$errLog, [int]$timeoutSec) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($proc.HasExited) {
            $err = if (Test-Path $errLog) { Get-Content $errLog -Raw -ErrorAction SilentlyContinue } else { "" }
            throw "$name process exited early (code $($proc.ExitCode)). Log tail:`n$err"
        }
        try {
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 -Method GET
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) { return $true }
        } catch { Start-Sleep -Milliseconds 400 }
    }
    throw "$name did not become ready at $url within $timeoutSec seconds."
}

try {
    [void](Wait-Ready "backend" "$BackendUrl/api/health" $BackendProc $backendErr $StartupTimeoutSec)
    Write-Ok "Backend healthy at $BackendUrl/api/health"
    [void](Wait-Ready "frontend" "$FrontendUrl" $FrontendProc $frontendErr $StartupTimeoutSec)
    Write-Ok "Frontend ready at $FrontendUrl"
} catch {
    Write-Err $_.Exception.Message
    Write-Err "Backend log: $backendOut / $backendErr"
    Write-Err "Frontend log: $frontendOut / $frontendErr"
    Cleanup
    exit 1
}

# ---------------- open browser ----------------
if (-not $NoBrowser) {
    try { Start-Process $FrontendUrl } catch { Write-Warn2 "Could not auto-open browser; open $FrontendUrl manually." }
}

Write-Ok "MangaVerse AI is running."
Write-Host "  Frontend: $FrontendUrl"
Write-Host "  Backend : $BackendUrl  (health: $BackendUrl/api/health; local only)"
Write-Host "  Logs    : $LogDir"
if ($LanMode) {
    $lanIps = @()
    try {
        $lanIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object { $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -and $_.AddressState -eq 'Preferred' } |
            Select-Object -ExpandProperty IPAddress
    } catch { }
    Write-Host ""
    Write-Warn2 "LAN mode is ON: devices on your Wi-Fi can open the app (pairing PIN required)."
    foreach ($ip in $lanIps) { Write-Host "  Phone/tablet URL: http://${ip}:${FrontendPort}" -ForegroundColor Green }
    if (-not $lanIps) { Write-Warn2 "Could not detect a private IPv4 address. Check that you are on Wi-Fi/Ethernet." }
    Write-Host "  The pairing PIN is shown in the app on THIS computer: Settings -> Devices."
    Write-Host "  If the phone cannot connect: Settings -> Devices -> How to connect your phone or tablet."
}
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow

# ---------------- run + clean shutdown ----------------
$Stopped = $false
try {
    while ($true) {
        if ($BackendProc.HasExited) { Write-Err "The backend stopped by itself (code $($BackendProc.ExitCode)). What happened: $backendErr"; $Stopped = $true; break }
        if ($FrontendProc.HasExited) { Write-Err "The frontend stopped by itself (code $($FrontendProc.ExitCode)). What happened: $frontendErr"; $Stopped = $true; break }
        Start-Sleep -Seconds 1
    }
} finally {
    Cleanup
    try {
        if ($OriginalLocation) { Set-Location -LiteralPath $OriginalLocation }
    } catch { }
    Write-Info "Shutdown complete. No child processes left running."
}
if ($Stopped) { exit 1 }
