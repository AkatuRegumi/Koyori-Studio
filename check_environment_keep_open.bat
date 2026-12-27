@echo off
setlocal EnableExtensions
cd /d "%~dp0"
echo.
echo ============================================================
echo  Automation Studio Environment Check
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
echo [STEP] check environment
%PYTHON_EXE% -m tools.check_environment
if errorlevel 1 goto fail
echo.
echo [OK] environment check finished.
goto end
:fail
echo.
echo [WARN] environment check found missing required dependency or failed.
echo        Use the install command printed above, then run this check again.
:end
echo.
pause
endlocal
