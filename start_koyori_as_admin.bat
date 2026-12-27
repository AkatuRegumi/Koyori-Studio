@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo Automation Studio / Koyori - Explicit Administrator Home / Project Hub Start
echo =====================================================================================================
echo [INFO] This entry intentionally requests Windows UAC elevation.
echo [INFO] The normal start_koyori.bat remains non-elevating.

set "KOYORI_ROOT=%CD%"
set "PYW=%CD%\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
    echo [FAIL] Project windowless Python not found: "%PYW%"
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; Start-Process -FilePath $env:PYW -ArgumentList @('-m','automation_studio.koyori_desktop_shell') -WorkingDirectory $env:KOYORI_ROOT -Verb RunAs"
if errorlevel 1 (
    echo [FAIL] Administrator Koyori Desktop Shell launch failed or UAC was cancelled.
    pause
    exit /b 1
)

echo [OK] Administrator Koyori Home / Project Hub launch requested.
exit /b 0
