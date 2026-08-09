@echo off
REM Prefer the .vbs launcher (no console flash). This .bat is a fallback.
cd /d "%~dp0"
if exist "dist\CryptoTrader.exe" (
  start "" "dist\CryptoTrader.exe"
  exit /b 0
)
if exist "Launch CryptoTrader.vbs" (
  wscript.exe //nologo "Launch CryptoTrader.vbs"
  exit /b 0
)

cd /d "%~dp0..\.."
if exist ".venv-win\Scripts\pythonw.exe" (
  start "" ".venv-win\Scripts\pythonw.exe" "desktop\windows\crypto_trader.py"
) else if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "desktop\windows\crypto_trader.py"
) else if exist ".venv\Scripts\python.exe" (
  start "" ".venv\Scripts\python.exe" "desktop\windows\crypto_trader.py"
) else (
  start "" pythonw "desktop\windows\crypto_trader.py"
)
