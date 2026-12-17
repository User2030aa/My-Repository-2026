param([switch]$Supervise,[switch]$OfflineMedia)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$py = $null
$prefixArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" 2>$null
    if ($LASTEXITCODE -eq 0) { $py = "py"; $prefixArgs = @("-3.12") }
}
if (!$py -and (Get-Command python -ErrorAction SilentlyContinue)) {
    & python -c "import sys; assert sys.version_info[:2] == (3,12)" 2>$null
    if ($LASTEXITCODE -eq 0) { $py = "python" }
}
if (!$py) { throw "Python 3.12 is required; no runtime was installed automatically." }
& $py @prefixArgs -B v7_local.py --self-test
if ($LASTEXITCODE -ne 0) { throw "V8 self-test failed." }
$runArgs = @("-B","v7_local.py","--port","18765","--local-claude","--resume-local",(Join-Path $env:LOCALAPPDATA "AskClaude8\synthetic-staging"))
if ($OfflineMedia) { $runArgs += "--offline-media" }
$restartDelays = @(5,15,45)
$attempt = 0
do {
    & $py @prefixArgs @runArgs
    $code = $LASTEXITCODE
    # Exit normally, or on port conflict. Never terminate another service.
    if (!$Supervise -or $code -eq 0 -or $code -eq 2 -or $attempt -ge $restartDelays.Count) { break }
    Start-Sleep -Seconds $restartDelays[$attempt]
    $attempt++
} while ($true)
exit $code
