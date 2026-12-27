@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo Automation Studio / Koyori Unified Desktop Start
echo ==============================================================

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PYW%" (
    echo [FAIL] Project windowless Python not found: "%PYW%"
    echo [INFO] Run the project environment setup first. Global Python fallback is intentionally disabled.
    pause
    exit /b 1
)
if not exist "%PY%" (
    echo [FAIL] Project Python environment not found: "%PY%"
    pause
    exit /b 1
)

"%PY%" -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo [FAIL] PySide6 is not available in the project environment.
    echo [INFO] Run setup_qt_keep_open.bat first.
    pause
    exit /b 1
)

echo [INFO] Starting Koyori Home / Project Hub in the existing detachable Desktop Shell.
echo [INFO] The shell will attach to an existing Resident or start the existing canonical Resident product process.
start "" "%PYW%" -m automation_studio.koyori_desktop_shell
if errorlevel 1 (
    echo [FAIL] Failed to request Koyori Desktop Shell launch.
    pause
    exit /b 1
)

echo [OK] Koyori Home / Project Hub launch requested.
echo [INFO] Use the system-tray Koyori icon to reopen the shell after closing the window.
exit /b 0
