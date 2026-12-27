@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

echo Automation Studio / Koyori - Explicit Administrator Qt Shell
echo =====================================================================================================
echo [INFO] This entry intentionally requests Windows UAC elevation.
echo [INFO] Use it when the bound target runs at a higher Windows integrity level.
echo [INFO] No automatic elevation is performed by the normal launcher.

set "KOYORI_ROOT=%CD%"
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
  echo [ERROR] Project .venv Python not found: "%PYTHON_EXE%"
  pause
  exit /b 2
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; Start-Process -FilePath $env:PYTHON_EXE -ArgumentList @('-m','automation_studio.ui_qt.app') -WorkingDirectory $env:KOYORI_ROOT -Verb RunAs -Wait"
if errorlevel 1 (
  echo.
  echo [ERROR] Administrator Qt Shell launch failed or UAC was cancelled.
  pause
  exit /b 1
)

echo.
echo [OK] Administrator Qt Shell exited normally.
pause
exit /b 0
