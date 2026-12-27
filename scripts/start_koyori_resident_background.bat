@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident Background Start
echo ==============================================================
set "PYW=%~dp0..\.venv\Scripts\pythonw.exe"
set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PYW%" (
    echo [FAIL] Project windowless Python not found: "%PYW%"
    echo [INFO] Global Python fallback is intentionally disabled.
    pause
    exit /b 1
)
if not exist "%PY%" (
    echo [FAIL] Project Python environment not found: "%PY%"
    echo [INFO] Global Python fallback is intentionally disabled.
    pause
    exit /b 1
)

set "CONTEXT_BLUEPRINT=%~dp0..\examples\koyori_resident_virtual_desktop_context.blueprint_v2.json"
if not exist "%CONTEXT_BLUEPRINT%" (
    echo [FAIL] Resident context Blueprint not found: "%CONTEXT_BLUEPRINT%"
    pause
    exit /b 1
)

start "" "%PYW%" -m automation_studio.resident_product_process --observation-mode LOW_FREQUENCY --observation-blueprint "%CONTEXT_BLUEPRINT%" --observation-interval-ms 1000 %*
if errorlevel 1 (
    echo [FAIL] Failed to request Koyori Resident background launch.
    pause
    exit /b 1
)

"%PY%" -m automation_studio.resident_product_process --wait-running --wait-timeout-s 8 --observation-mode LOW_FREQUENCY --observation-blueprint "%CONTEXT_BLUEPRINT%" --observation-interval-ms 1000 %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo [FAIL] Koyori Resident launch was requested but RUNNING state was not confirmed. exit=%RC%
    pause
    exit /b %RC%
)

echo [OK] Koyori Resident background RUNNING state confirmed.
echo [INFO] Single-instance admission inside the Resident process prevents a second live host.
echo [INFO] Read-only virtual desktop context is enabled at low frequency by default.
echo [INFO] Local control plane is available through koyori_resident_ctl.bat; stop_koyori_resident.bat uses the same typed IPC.
exit /b 0
