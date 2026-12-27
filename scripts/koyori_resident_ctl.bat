@echo off
setlocal
cd /d "%~dp0.."

set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [FAIL] Project Python environment not found: "%PY%"
    echo [INFO] Global Python fallback is intentionally disabled.
    pause
    exit /b 1
)

"%PY%" -m automation_studio.resident_local_control_cli %*
exit /b %ERRORLEVEL%
