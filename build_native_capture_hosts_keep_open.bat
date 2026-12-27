@echo off
setlocal EnableExtensions
cd /d "%~dp0"

title Automation Studio Native Capture Hosts Builder

echo Automation Studio / Koyori - Native Capture Hosts Builder
echo =========================================================
echo This builds the two GPU capture hosts used by Product CaptureTransport:
echo   1. Native WGC GPU Surface Host
echo   2. Native DXGI GPU Surface Host
echo.
echo Existing per-host build scripts remain the source of build/toolchain truth.
echo This wrapper only runs them in sequence and verifies both product binaries.
echo.

set "WGC_HOST=%CD%\native\capture_host_wgc_gpu\bin\Release\automation_capture_host_wgc_gpu.exe"
set "DXGI_HOST=%CD%\native\capture_host_dxgi_gpu\bin\Release\automation_capture_host_dxgi_gpu.exe"

echo [1/2] Building Native WGC GPU Surface Host...
call "%CD%\scripts\build_native_wgc_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

echo.
echo [2/2] Building Native DXGI GPU Surface Host...
call "%CD%\scripts\build_native_dxgi_gpu_surface_host_keep_open.bat"
if errorlevel 1 goto :fail

echo.
echo [VERIFY] Product host binaries...
if not exist "%WGC_HOST%" (
  echo [ERROR] Missing WGC GPU host after build:
  echo         %WGC_HOST%
  goto :fail
)
if not exist "%DXGI_HOST%" (
  echo [ERROR] Missing DXGI GPU host after build:
  echo         %DXGI_HOST%
  goto :fail
)

echo [OK] WGC GPU host:
echo      %WGC_HOST%
echo [OK] DXGI GPU host:
echo      %DXGI_HOST%
echo.
echo [SUCCESS] Native GPU capture hosts are ready.
echo [NEXT] Restart Blueprint Workbench and re-run:
echo        Run ^> Screenshot Test... ^> WGC GPU / DXGI GPU
pause
exit /b 0

:fail
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" set "RC=1"
echo.
echo [FAILED] Native capture host preparation failed.
echo [INFO] If the output says MSVC/CMake is missing, run:
echo        scripts\install_g2_native_build_toolchain_keep_open.bat
pause
exit /b %RC%
