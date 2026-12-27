@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

set "PYTHON_BIN=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_BIN=.venv\Scripts\python.exe"

echo Automation Studio / Koyori R5D Native GPU Active Transition Gate
echo ========================================================================
echo Focused source proof first, then clean native WGC/DXGI builds, then the
echo real Resident CRUISE -^> ACTIVE_WINDOW -^> CRUISE -^> ACTIVE_DESKTOP gate.
echo The test uses normal Saved Blueprints, CanonicalApplicationRunService and
echo the existing unique Runner. No test-specific product Runner is used.
echo.

set "PYTHONPATH=%CD%"
"%PYTHON_BIN%" -m pytest -q ^
  tests\test_resident_product_r5d_native_gpu_active_transition.py ^
  tests\test_phase15e_resident_environment_observation_context.py ^
  tests\test_g5_backend_neutral_gpu_observer.py ^
  tests\test_native_wgc_gpu_surface_lease_retention.py
if errorlevel 1 goto :fail

call "%~dp0build_native_wgc_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

call "%~dp0build_native_dxgi_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

"%PYTHON_BIN%" -m automation_studio.resident_native_gpu_active_transition_r5d ^
  --real-live --check --print ^
  --output-dir "runs\latest\r5d_native_gpu_active_transition"
if errorlevel 1 goto :fail

echo.
echo [OK] R5D Resident Native GPU active transition validation passed.
pause
exit /b 0

:fail
echo.
echo [FAILED] R5D Resident Native GPU active transition validation did not complete.
pause
exit /b 1
