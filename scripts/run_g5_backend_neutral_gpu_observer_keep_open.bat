@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

echo Automation Studio G5 Backend-Neutral GPU Observer Live Product Gate
echo ========================================================================
echo This clean-builds both native capture hosts, validates the two Saved
echo Blueprint resource paths, then runs the real read-only WGC and DXGI gate.
echo No keyboard or mouse input is authorized by this test.
echo.

call "%~dp0build_native_wgc_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

call "%~dp0build_native_dxgi_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

python -m automation_studio.native_gpu_observer_g5 --self-test --check --print --output-dir "runs\latest\g5_backend_neutral_gpu_observer\deterministic"
if errorlevel 1 goto :fail

python -m automation_studio.native_gpu_observer_g5 --real-live --check --print --output-dir "runs\latest\g5_backend_neutral_gpu_observer\real_windows"
if errorlevel 1 goto :fail

echo.
echo [OK] G5 backend-neutral GPU observer live product validation passed.
pause
exit /b 0

:fail
echo.
echo [FAILED] G5 backend-neutral GPU observer validation did not complete.
pause
exit /b 1
