param([ValidateRange(1,65535)][int]$Port = 18765)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.12 v7_local.py --self-test
    if ($LASTEXITCODE -ne 0) { throw "V7 self-test failed" }
    & py -3.12 v7_local.py --port $Port
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python v7_local.py --self-test
    if ($LASTEXITCODE -ne 0) { throw "V7 self-test failed" }
    & python v7_local.py --port $Port
} else {
    throw "Python 3.12 is required."
}
exit $LASTEXITCODE
