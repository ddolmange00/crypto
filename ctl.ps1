# CRYPTO_PROJECT Windows ops entry — same role as ./ctl on macOS/Linux.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if ($env:CRYPTO_OPS_PYTHON) {
    $Py = $env:CRYPTO_OPS_PYTHON
} elseif (Test-Path (Join-Path $Root ".venv-win\Scripts\python.exe")) {
    $Py = Join-Path $Root ".venv-win\Scripts\python.exe"
} elseif (Test-Path (Join-Path $Root ".venv\Scripts\python.exe")) {
    $Py = Join-Path $Root ".venv\Scripts\python.exe"
} else {
    $Py = "python"
}

& $Py -X utf8 (Join-Path $Root "scripts\ops\crypto_ctl.py") @args
exit $LASTEXITCODE
