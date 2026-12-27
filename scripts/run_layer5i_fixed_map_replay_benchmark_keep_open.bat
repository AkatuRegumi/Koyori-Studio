@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

if "%~1"=="" (
  echo Usage:
  echo   run_layer5i_fixed_map_replay_benchmark_keep_open.bat "D:\path\to\AnnotationProject" [max_frames]
  echo.
  pause
  exit /b 2
)

set "PROJECT_ROOT=%~1"
set "MAX_FRAMES=%~2"
if "%MAX_FRAMES%"=="" set "MAX_FRAMES=0"
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

echo Automation Studio / Koyori Layer 5I Fixed Map Replay Benchmark
echo ===============================================================================
echo Project: %PROJECT_ROOT%
echo Model: latest completed DRAFT ModelResource under runs\latest\layer5h_real_training
echo Threshold comparison: 0.01 vs 0.25 using one inference pass per frame
echo Max frames: %MAX_FRAMES% ^(0 = all^)
echo Truth: reviewed AnnotationProject annotations only; no mutation / no promotion.
echo.

"%PYTHON_EXE%" -m pytest -q tests/test_layer5i_fixed_map_replay_benchmark.py
if errorlevel 1 goto :failed

"%PYTHON_EXE%" -m automation_studio.layer5i_real_fixed_map_replay_benchmark "%PROJECT_ROOT%" --confidence 0.01 --confidence 0.25 --max-frames %MAX_FRAMES%
if errorlevel 1 goto :failed

echo.
echo [OK] Layer 5I fixed-map replay benchmark focused gate passed.
echo Report: runs\latest\layer5i_fixed_map_replay_benchmark\report.json
echo.
pause
exit /b 0

:failed
echo.
echo [FAILED] Layer 5I fixed-map replay benchmark did not complete.
echo.
pause
exit /b 1
