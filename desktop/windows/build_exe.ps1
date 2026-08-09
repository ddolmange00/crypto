param(
  [switch]$Bootstrap,
  [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$venv = Join-Path $root ".venv-win"
$python = Join-Path $venv "Scripts\python.exe"

if ($Bootstrap -and -not (Test-Path -LiteralPath $python)) {
  if (-not $PythonExe) {
    $candidate = Get-Command python -ErrorAction SilentlyContinue
    if ($candidate) { $PythonExe = $candidate.Source }
  }
  if (-not $PythonExe) {
    throw "Python 3.11+ 경로가 필요합니다. -PythonExe C:\\path\\to\\python.exe 를 지정하세요."
  }
  & $PythonExe -m venv $venv
  if ($LASTEXITCODE -ne 0) { throw "Windows venv 생성 실패: $LASTEXITCODE" }
}

if (-not (Test-Path -LiteralPath $python)) {
  throw ".venv-win 이 없습니다. -Bootstrap -PythonExe <python.exe> 로 한 번 준비하세요."
}

if ($Bootstrap) {
  & $python -m pip install --upgrade pip
  if ($LASTEXITCODE -ne 0) { throw "pip 업그레이드 실패: $LASTEXITCODE" }
  & $python -m pip install -e "${root}[desktop,windows-build]"
  if ($LASTEXITCODE -ne 0) { throw "Windows 앱 의존성 설치 실패: $LASTEXITCODE" }
}

$dist = Join-Path $PSScriptRoot "dist"
$work = Join-Path $PSScriptRoot "build"
$spec = Join-Path $PSScriptRoot "CryptoTrader.spec"
& $python -m PyInstaller --noconfirm --clean --distpath $dist --workpath $work $spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 빌드 실패: $LASTEXITCODE" }

$exe = Join-Path $dist "CryptoTrader.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "빌드 산출물 없음: $exe" }

$smoke = Join-Path $dist "self-test.json"
if (Test-Path -LiteralPath $smoke) { Remove-Item -LiteralPath $smoke -Force }
$smokeProcess = Start-Process -FilePath $exe -ArgumentList @("--self-test-file", $smoke) -WindowStyle Hidden -Wait -PassThru
$smokeExit = $smokeProcess.ExitCode
if (-not (Test-Path -LiteralPath $smoke)) { throw "EXE self-test 결과 없음" }
$report = Get-Content -LiteralPath $smoke -Raw -Encoding UTF8 | ConvertFrom-Json
if ($smokeExit -ne 0 -or -not $report.ok) {
  throw "EXE self-test 실패: $(Get-Content -LiteralPath $smoke -Raw -Encoding UTF8)"
}

Write-Output "BUILD_OK $exe"
Write-Output "SELF_TEST_OK model=$($report.llm.model) python=$($report.python_version)"
