@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

title Automation Studio Optional Input Compatibility - pynput

echo Automation Studio / Koyori - Optional Input Compatibility
echo ==========================================================
echo This installs pynput into the project-local .venv only.
echo It is used by the explicit pynput OutputTransport compatibility routes,
echo including current_foreground_pynput verify-only semantic parity testing.
echo.
echo It does NOT replace the default input backend and does NOT create fallback.
echo.

set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
  echo [ERROR] Project virtual environment not found:
  echo         %PYTHON_EXE%
  echo [INFO] Run the normal project setup first.
  goto :fail
)

echo [STEP] Installing pynput into project .venv...
"%PYTHON_EXE%" -m pip install pynput
if errorlevel 1 goto :fail

echo.
echo [VERIFY] Importing pynput...
"%PYTHON_EXE%" -c "import pynput; print('[OK] pynput import succeeded')"
if errorlevel 1 goto :fail

echo.
echo [SUCCESS] pynput compatibility dependency is ready for bound/current-foreground backends.
echo [NEXT] Restart Resident / Gameplay Trial, then Refresh I/O.
pause
exit /b 0

:fail
echo.
echo [FAILED] pynput compatibility dependency setup failed.
pause
exit /b 1
