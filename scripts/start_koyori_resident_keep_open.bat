@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio - Koyori Resident Product Process
echo ==============================================================
echo [INFO] Foreground Resident product entry. Press Ctrl+C for orderly shutdown.
echo [INFO] State directory defaults to .\resident_state unless AUTOMATION_STUDIO_RESIDENT_STATE_DIR is configured.
echo [INFO] Read-only virtual desktop context is enabled at low frequency by default.
echo.

set "PY=%~dp0..\.venv\Scripts\python.exe"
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

"%PY%" -m automation_studio.resident_product_process --observation-mode LOW_FREQUENCY --observation-blueprint "%CONTEXT_BLUEPRINT%" --observation-interval-ms 1000 %*
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
    echo [OK] Koyori Resident stopped cleanly.
) else (
    echo [FAIL] Koyori Resident exited with code %RC%.
)
pause
exit /b %RC%
