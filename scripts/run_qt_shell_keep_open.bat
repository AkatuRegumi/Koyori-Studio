@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
echo.
echo ============================================================
echo  Automation Studio V4.12.9.2 Qt Chinese Shell
echo  Workdir: %CD%
echo ============================================================
echo.

set "PYTHON_EXE="
if exist ".venv\Scripts\python.exe" (
  set "PYTHON_EXE=.venv\Scripts\python.exe"
  goto py_ok
)
where py >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=py -3"
  goto py_ok
)
where python >nul 2>nul
if not errorlevel 1 (
  set "PYTHON_EXE=python"
  goto py_ok
)
echo [ERROR] Python was not found.
goto end
:py_ok
echo [INFO] PYTHON_EXE=%PYTHON_EXE%
%PYTHON_EXE% --version
if errorlevel 1 goto end

echo.
echo [STEP] start Qt Shell
%PYTHON_EXE% -m automation_studio.ui_qt.app
if errorlevel 1 goto fail
goto end
:fail
echo.
echo [ERROR] Qt Shell failed. If PySide6 is missing, run setup_qt_keep_open.bat.
:end
echo.
pause
endlocal
