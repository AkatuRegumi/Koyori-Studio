@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident Conversation Background Start
echo =================================================================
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
  echo [FAIL] PySide6 is required for Resident Conversation. Run setup_qt_keep_open.bat first.
  exit /b 1
)
start "Koyori Resident Conversation" /b "%PYW%" -m automation_studio.resident_conversation_window %*
"%PY%" -m automation_studio.resident_conversation_window --wait-running --wait-timeout-s 8 >nul
if errorlevel 1 (
  echo [FAIL] Koyori Resident Conversation did not reach RUNNING.
  exit /b 1
)
echo [OK] Koyori Resident Conversation is RUNNING.
echo [INFO] This surface is consultation-only; answers have no execution authority.
exit /b 0
