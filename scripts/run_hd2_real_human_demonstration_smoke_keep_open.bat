@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori HD2 First REAL Human Demonstration Recording Smoke
echo ==================================================================================
echo [INFO] REAL HUMAN INPUT smoke. This launcher does NOT generate keyboard or mouse input.
echo [INFO] A harmless external target window is created; HD2 is explicitly armed only for that target HWND.
echo [INFO] The smoke validates target-window filtering, real keyboard/mouse observation, fresh before/during/after SceneState, and HD1 commit.
echo [INFO] It does NOT segment, induce, promote, materialize, execute a RuntimePlan, or dispatch input.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Project Python environment not found: .venv\Scripts\python.exe
  pause
  exit /b 1
)

echo [INFO] Running non-interactive smoke-harness boundary preflight...
".venv\Scripts\python.exe" -m pytest -q tests\test_hd2_real_human_demonstration_smoke_foundation.py
if errorlevel 1 (
  echo.
  echo [FAIL] HD2 real-smoke harness preflight failed
  pause
  exit /b 1
)
echo.

".venv\Scripts\python.exe" tools\hd2_real_human_demonstration_smoke.py --project-root "%CD%"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [FAIL] HD2 first REAL human demonstration smoke did not pass. exit=%RC%
  pause
  exit /b %RC%
)

echo [OK] HD2 first REAL human demonstration smoke passed
pause
endlocal
