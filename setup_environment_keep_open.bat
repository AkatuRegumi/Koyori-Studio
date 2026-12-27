@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo ============================================================
echo  Automation Studio project environment bootstrap
echo  Python: 3.11.x / project-local .venv / pinned dependencies
echo  Workdir: %CD%
echo ============================================================
echo.

set "BASE_PY="

where py >nul 2>nul
if not errorlevel 1 (
  for /f "delims=" %%P in ('py -3.11 -c "import sys; print(sys.executable)" 2^>nul') do set "BASE_PY=%%P"
)

if not defined BASE_PY (
  if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
    set "BASE_PY=%LocalAppData%\Programs\Python\Python311\python.exe"
  )
)

if not defined BASE_PY (
  where python >nul 2>nul
  if not errorlevel 1 (
    for /f "delims=" %%P in ('python -c "import sys; print(sys.executable if sys.version_info[:2] == (3, 11) else '')" 2^>nul') do set "BASE_PY=%%P"
  )
)

if not defined BASE_PY goto python_missing
goto python_ready

:python_missing
echo [WARN] Python 3.11 was not found.
where winget >nul 2>nul
if errorlevel 1 (
  echo [ERROR] winget is unavailable. Install official Python 3.11 x64, then run this file again.
  goto fail
)

echo [INFO] Installing official Python 3.11 for the current user with winget.
winget install --id Python.Python.3.11 -e --scope user --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto fail

if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
  set "BASE_PY=%LocalAppData%\Programs\Python\Python311\python.exe"
)
if not defined BASE_PY (
  echo [ERROR] Python installation completed but python.exe was not found.
  echo Close this window and run setup_environment.bat again.
  goto fail
)

:python_ready
echo [INFO] Base Python: %BASE_PY%
"%BASE_PY%" --version
if errorlevel 1 goto fail

if not exist "tools\bootstrap_environment.py" (
  echo [ERROR] tools\bootstrap_environment.py is missing.
  goto fail
)
if not exist "requirements_qt.txt" (
  echo [ERROR] requirements_qt.txt is missing.
  goto fail
)

"%BASE_PY%" tools\bootstrap_environment.py --venv .venv --requirements requirements_qt.txt --recreate-invalid
if errorlevel 1 goto fail

echo.
echo [OK] Environment setup and verification completed.
goto end

:fail
echo.
echo [FAILED] Environment setup did not complete. Review the error above.

:end
echo.
pause
endlocal
