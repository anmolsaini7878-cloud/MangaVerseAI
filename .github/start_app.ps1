# For the workflows: starts and stops the app the way a person does, with the launcher.
function Start-App([string]$log, [string[]]$more = @("-Yes")) {
  $p = Start-Process powershell -ArgumentList (@("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ".\RUN_MANGAVERSE.ps1", "-NoBrowser") + $more) -PassThru -NoNewWindow -RedirectStandardOutput $log -RedirectStandardError "$log.err"
  for ($i = 0; $i -lt 1500; $i++) {
    if ((Test-Path $log) -and (Select-String -Path $log -SimpleMatch "MangaVerse AI is running" -Quiet)) { return $p }
    if ($p.HasExited) { break }
    Start-Sleep 1
  }
  Get-Content $log, "$log.err" -Tail 80 | Out-Host; throw "The app did not start"
}
function Stop-App($p) { taskkill /PID $p.Id /T /F | Out-Null; Start-Sleep 3 }
function Show-Log([string]$log) { Get-Content $log | Select-String -NotMatch "Collecting|Downloading|MB of about|Using cached|eta 0:00|^\s*[-\\|/]?\s*$|%$|MB / " | Out-Host }
function Assert-Ok([string]$what) { if ($LASTEXITCODE) { throw "$what failed" } }
