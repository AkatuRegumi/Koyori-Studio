@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

echo Automation Studio G4 Native DXGI GPU Surface
echo ============================================================

call "%~dp0build_native_dxgi_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [INFO] Running the deterministic two-Saved-Blueprint product gate...
"%PY%" -m automation_studio.native_dxgi_gpu_surface_g4 --self-test --check --print --output-dir runs/latest/g4_native_dxgi_gpu_surface/deterministic
if errorlevel 1 goto :fail

echo [INFO] Running the real Windows DXGI Output Duplication gate...
"%PY%" -m automation_studio.native_dxgi_gpu_surface_g4 --real-output --check --print --output-dir runs/latest/g4_native_dxgi_gpu_surface/real_windows
if errorlevel 1 goto :fail

echo.
echo [OK] G4 real native DXGI GPU surface validation passed.
exit /b 0

:fail
echo.
echo [FAILED] G4 native DXGI GPU surface validation failed.
pause
exit /b 1
