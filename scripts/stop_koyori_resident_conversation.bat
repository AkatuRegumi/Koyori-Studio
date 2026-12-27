@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident Conversation Stop
echo ======================================================
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: "%PY%"
  exit /b 1
)
"%PY%" -m automation_studio.resident_conversation_window --request-stop
if errorlevel 1 exit /b %ERRORLEVEL%
"%PY%" -m automation_studio.resident_conversation_window --wait-stopped --wait-timeout-s 8 >nul
if errorlevel 1 (
  echo [FAIL] Koyori Resident Conversation did not confirm STOPPED.
  exit /b 1
)
echo [OK] Koyori Resident Conversation STOPPED.
exit /b 0
