@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident State HUD Stop
echo ====================================================
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: "%PY%"
  exit /b 1
)
"%PY%" -m automation_studio.resident_status_hud --request-stop
if errorlevel 1 exit /b %ERRORLEVEL%
"%PY%" -m automation_studio.resident_status_hud --wait-stopped --wait-timeout-s 8 >nul
if errorlevel 1 (
  echo [FAIL] Koyori Resident HUD did not confirm STOPPED.
  exit /b 1
)
echo [OK] Koyori Resident State HUD STOPPED.
exit /b 0
