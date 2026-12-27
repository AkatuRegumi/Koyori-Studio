@echo off
setlocal
cd /d "%~dp0"

echo Automation Studio - Koyori Resident Orderly Stop
echo ==============================================================
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [FAIL] Project Python environment not found: "%PY%"
    echo [INFO] Global Python fallback is intentionally disabled.
    pause
    exit /b 1
)

"%PY%" -m automation_studio.resident_local_control_cli %* shutdown --wait --wait-timeout-s 10 --fallback-lifecycle-request
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo [FAIL] Koyori Resident orderly shutdown was not confirmed through the local control plane. exit=%RC%
    pause
    exit /b %RC%
)

echo [OK] Koyori Resident orderly shutdown confirmed through local control IPC.
exit /b 0
