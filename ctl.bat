@echo off
setlocal
cd /d "%~dp0"

if defined CRYPTO_OPS_PYTHON (
  set "PY=%CRYPTO_OPS_PYTHON%"
) else if exist ".venv-win\Scripts\python.exe" (
  set "PY=.venv-win\Scripts\python.exe"
) else if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

"%PY%" -X utf8 "%~dp0scripts\ops\crypto_ctl.py" %*
exit /b %ERRORLEVEL%
