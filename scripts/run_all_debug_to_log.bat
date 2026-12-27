@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
if not exist runs\latest mkdir runs\latest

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
pause
exit /b 1

:py_ok
%PYTHON_EXE% main.py debug-run --log runs\latest\v4191_debug_run.log
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo [ERROR] command failed with code %RC%: %PYTHON_EXE% main.py debug-run --log runs\latest\v4191_debug_run.log
  pause
  exit /b %RC%
)

echo [DONE] Debug run finished. Open runs\latest\v4191_debug_run.log if needed.
pause
exit /b 0
