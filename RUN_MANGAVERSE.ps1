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
  - The first start sets everything up: it offers to install what is missing (Python 3.11, Node.js, Tesseract,
    with winget, the installer of Windows), makes the app's own Python folder (.venv), installs the packages, and
    offers the OCR languages, the comic line reader and the offline voice. Nothing is installed without a yes.
  - -Yes answers every question with yes; -SkipInstall asks and installs nothing.
#>
[CmdletBinding()]
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$BindHost = "127.0.0.1",
    [int]$StartupTimeoutSec = 60,
    [switch]$NoBrowser,
    [switch]$SkipInstall,
    [switch]$Yes,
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
$BoundParameters = $PSBoundParameters

function Write-Info($msg)  { Write-Host "[MangaVerse] $msg" -ForegroundColor Cyan }
function Write-Ok($msg)    { Write-Host "[MangaVerse] $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "[MangaVerse] $msg" -ForegroundColor Yellow }
function Write-Err($msg)   { Write-Host "[MangaVerse] $msg" -ForegroundColor Red }

function Confirm-Yes([string]$question) {
    if ($Yes) { return $true }
    try { $a = Read-Host "[MangaVerse] $question [Y/n]" } catch { return $false }   # nobody can answer here
    if ($null -eq $a) { return $false }                                                      # (the same, without an error)
    return ($a.Trim() -match '^(y|yes)?$')
}

# One free program from the Windows package manager. winget checks the file's SHA-256;
# Windows itself asks for permission where the program needs it.
function Install-Program([string]$id, [string]$name, [string]$link) {
    if ($SkipInstall) { return $false }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Write-Warn2 "$name is missing. Install it from $link, then start again."
        return $false
    }
    if (-not (Confirm-Yes "$name is missing. Install it now from its publisher (winget: $id)?")) { return $false }
    & winget install --id $id --exact --source winget --accept-source-agreements --accept-package-agreements | Out-Host
    # Programs installed a moment ago are found without a new window.
    $env:Path = (@($env:Path) + @([Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User")) | Where-Object { $_ }) -join ";"
    return $true
}

# What was installed last, told by the files that list it: an update installs what is new by itself.
function Get-ListHash([string[]]$files) {
    # Not Get-FileHash: Windows PowerShell does not find it when it is started from a PowerShell 7 window.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    return (($files | ForEach-Object { [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($_))) -replace "-", "" }) -join "-")
}
function Test-Stamp([string]$stamp, [string]$hash) {
    return ((Test-Path -LiteralPath $stamp) -and ((Get-Content -LiteralPath $stamp -Raw).Trim() -eq $hash))
}

function Find-Python311 {
    try { $p = & py -3.11 -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { return "$p".Trim() } } catch { }
    foreach ($c in @((Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"), (Join-Path $env:ProgramFiles "Python311\python.exe"))) {
        if (Test-Path -LiteralPath $c) { return $c }
    }
    return $null
}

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

# After the program files changed the launcher itself may be another one: it starts anew.
function Restart-Launcher {
    $again = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $PSCommandPath)
    foreach ($k in $BoundParameters.Keys) {
        $v = $BoundParameters[$k]
        if ($v -is [switch]) { if ($v) { $again += "-$k" } } else { $again += @("-$k", "$v") }
    }
    & (Get-Process -Id $PID).Path @again
    exit $LASTEXITCODE
}

# A version that was just put in place and does not start is taken back (backend/updater.py).
# In any other case this does nothing and the message above it stands.
function Undo-FailedUpdate {
    if (-not (Test-Path -LiteralPath $VenvPython)) { return }
    & $VenvPython -m backend.updater --failed | Out-Host
    if ($LASTEXITCODE -eq 10) { Restart-Launcher }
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

# A version fetched in Settings -> Updates is put in place now, while the app does not run.
if ((Test-Path -LiteralPath $VenvPython) -and (Test-PortFree $BackendPort)) {
    & $VenvPython -m backend.updater --before-start | Out-Host
    if ($LASTEXITCODE -eq 10) { Restart-Launcher }
}

# A window opened before Node.js was installed does not know it yet.
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    $env:Path = (@($env:Path) + @([Environment]::GetEnvironmentVariable("Path", "Machine"), [Environment]::GetEnvironmentVariable("Path", "User")) | Where-Object { $_ }) -join ";"
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { [void](Install-Program "OpenJS.NodeJS.22" "Node.js 22" "https://nodejs.org") }
foreach ($tool in @("node", "npm")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Write-Err "$tool was not found. Install Node.js 22 or newer from https://nodejs.org, then start again."; exit 1 }
}
if (-not (Test-Path $VenvPython)) {
    if ($SkipInstall) { Write-Err "The app's own Python folder (.venv) is missing and -SkipInstall is set."; exit 1 }
    $py = Find-Python311
    if (-not $py) { [void](Install-Program "Python.Python.3.11" "Python 3.11" "https://www.python.org/downloads/windows/"); $py = Find-Python311 }
    if (-not $py) { Write-Err "Python 3.11 (64-bit) was not found. Install it from https://www.python.org/downloads/windows/, then start again."; exit 1 }
    Write-Info "First start: making the app's own Python folder (.venv)..."
    & $py -m venv (Join-Path $ProjectRoot ".venv") | Out-Host
    if (-not (Test-Path $VenvPython)) { Write-Err "The Python folder could not be made (see above)."; exit 1 }
}

# Confirm venv Python version 3.11
$pyVer = & $VenvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($pyVer -notmatch '^3\.11') { Write-Warn2 "venv Python is $pyVer (expected 3.11.x); continuing." }

# Python packages: on the first start, and again only when an update changed the list.
$reqFile = Join-Path $ProjectRoot "backend\requirements.txt"
$reqStamp = Join-Path $ProjectRoot ".venv\mangaverse-packages.txt"
$reqHash = Get-ListHash @($reqFile, (Join-Path $ProjectRoot "backend\requirements-tested.txt"))
if (-not $SkipInstall -and -not (Test-Stamp $reqStamp $reqHash)) {
    Write-Info "Installing the Python packages (the first time this takes a few minutes)..."
    & $VenvPython -m pip install --disable-pip-version-check -r $reqFile | Out-Host
    if ($LASTEXITCODE -eq 0) { Set-Content -LiteralPath $reqStamp -Value $reqHash -Encoding ASCII }
    else { Write-Warn2 "Not every Python package could be installed (see above). Check the internet connection; the next start tries again." }
}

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
    Undo-FailedUpdate
    exit 1
}
Write-Ok "Backend import OK (from $ProjectRoot)"
# Where this person's library is (told in base64: any letters in the user name are safe).
if (($importOut -join "`n") -notmatch 'MVDIRS (\S+) (\S+)') { Write-Err "The app did not say where its data folder is."; exit 1 }
$DataDir = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[1]))
$LogDir  = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[2]))
Write-Info "Your library: $DataDir"

# Text recognition: Tesseract, a Microsoft library that a new Windows may lack, and the parts that
# are not in the source (OCR languages, line reader, voice). The app also works without them.
if (-not $SkipInstall) {
    & $VenvPython -c "import sys; from backend.config import find_tesseract; sys.exit(0 if find_tesseract() else 3)"
    if ($LASTEXITCODE -eq 3) { [void](Install-Program "UB-Mannheim.TesseractOCR" "Tesseract 5, the free program that reads the text in pictures," "https://github.com/UB-Mannheim/tesseract/wiki") }
    if (-not (Test-Path -LiteralPath (Join-Path $env:SystemRoot "System32\msvcp140.dll"))) {
        [void](Install-Program "Microsoft.VCRedist.2015+.x64" "The Microsoft Visual C++ Redistributable, needed by the line reader and the offline voice," "https://aka.ms/vs/17/release/vc_redist.x64.exe")
    }
    $partArgs = @("-m", "backend.parts", "--ask-once")
    if ($Yes) { $partArgs += "--yes" }
    & $VenvPython @partArgs
    if ($LASTEXITCODE -ne 0) { Write-Warn2 "Not every part could be fetched (see above); the app starts without it." }
}

# Frontend deps: on the first start, and again only when an update changed the list.
$npmStamp = Join-Path $FrontendDir "node_modules\.mangaverse-packages.txt"
$npmHash = Get-ListHash @((Join-Path $FrontendDir "package-lock.json"))
$npmThere = Test-Path (Join-Path $FrontendDir "node_modules")
if (-not $npmThere -or (-not $SkipInstall -and -not (Test-Stamp $npmStamp $npmHash))) {
    if ($SkipInstall) { Write-Err "frontend\node_modules missing and -SkipInstall set."; exit 1 }
    Write-Info "Installing frontend dependencies (npm ci)..."
    Push-Location $FrontendDir
    try { & npm ci --prefer-offline; $npmOk = ($LASTEXITCODE -eq 0) } finally { Pop-Location }
    if (-not $npmOk) { Write-Err "The frontend parts could not be installed (see above). Check the internet connection and start again."; Undo-FailedUpdate; exit 1 }
    Set-Content -LiteralPath $npmStamp -Value $npmHash -Encoding ASCII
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
    Undo-FailedUpdate
    exit 1
}

& $VenvPython -m backend.updater --started | Out-Host   # (a version on trial: it runs, so it stays)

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
