@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident Conversation
echo ================================================
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: "%PY%"
  pause
  exit /b 1
)
"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
  echo [FAIL] PySide6 is required for Resident Conversation. Run setup_qt_keep_open.bat first.
  pause
  exit /b 1
)
"%PY%" -m automation_studio.resident_conversation_window %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo [OK] Koyori Resident Conversation exited cleanly.
) else (
  echo [FAIL] Koyori Resident Conversation exited with code %RC%.
)
pause
exit /b %RC%
