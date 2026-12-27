@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident State HUD Background Start
echo ==============================================================
set "PY=%~dp0..\.venv\Scripts\python.exe"
set "PYW=%~dp0..\.venv\Scripts\pythonw.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: "%PY%"
  exit /b 1
)
if not exist "%PYW%" (
  echo [FAIL] Project pythonw not found: "%PYW%"
  exit /b 1
)
"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
  echo [FAIL] PySide6 is required for the Resident HUD. Run setup_qt_keep_open.bat first.
  exit /b 1
)
start "Koyori Resident HUD" /b "%PYW%" -m automation_studio.resident_status_hud %*
"%PY%" -m automation_studio.resident_status_hud --wait-running --wait-timeout-s 8 >nul
if errorlevel 1 (
  echo [FAIL] Koyori Resident HUD did not reach RUNNING.
  exit /b 1
)
echo [OK] Koyori Resident State HUD is RUNNING.
echo [INFO] The HUD is read-only, always-on-top, semi-transparent, and mouse click-through by default.
echo [INFO] Use stop_koyori_resident_hud.bat to close only the HUD.
exit /b 0
