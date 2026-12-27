@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

title Automation Studio G2 Native Build Toolchain Installer Portable Path

echo Automation Studio G2 Native Build Toolchain Installer Portable Path
echo ============================================================
echo This installer installs or repairs:
echo   - Visual Studio 2022 Build Tools
echo   - Desktop development with C++
echo   - MSVC v143 x64/x86 tools
echo   - CMake tools for Windows
echo   - Windows SDK
echo.
echo [INFO] Default installation path supports spaces and can be overridden.
echo.

fltmc >nul 2>nul
if not errorlevel 1 goto :elevated

echo [INFO] Administrator permission is required. Requesting UAC...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -WorkingDirectory '%~dp0..' -Verb RunAs"
exit /b 0

:elevated
set "ROOT=%~dp0..\"
set "TOOL_TEMP=%TEMP%\automation_studio_g2_toolchain_v6"
set "VSBOOTSTRAPPER=!TOOL_TEMP!\vs_BuildTools.exe"
if not defined VS_DEFAULT_INSTALL set "VS_DEFAULT_INSTALL=%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools"
set "VS_INSTALL=!VS_DEFAULT_INSTALL!"
set "VS_EXE=!VSBOOTSTRAPPER!"
set "VSWORKLOAD=Microsoft.VisualStudio.Workload.VCTools"
set "VSCOMPONENT=Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
set "VSCMAKE=Microsoft.VisualStudio.Component.VC.CMake.Project"
set "VCVARS64=!VS_INSTALL!\VC\Auxiliary\Build\vcvars64.bat"
set "VSCMAKE_EXE=!VS_INSTALL!\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"

if not exist "!TOOL_TEMP!" mkdir "!TOOL_TEMP!" >nul 2>nul

if exist "!VCVARS64!" if exist "!VSCMAKE_EXE!" goto :toolchain_present

call :download_bootstrapper
if errorlevel 1 goto :fail

echo [INFO] Installing or repairing Visual Studio 2022 Build Tools...
echo [INFO] This can take several minutes.
echo [INFO] Install path: !VS_INSTALL!
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $args=@('--wait','--passive','--norestart','--installPath',$env:VS_DEFAULT_INSTALL,'--add',$env:VSWORKLOAD,'--add',$env:VSCOMPONENT,'--add',$env:VSCMAKE,'--includeRecommended'); ^& $env:VS_EXE @args; exit $LASTEXITCODE"
set "VS_RC=!ERRORLEVEL!"

echo [INFO] Visual Studio installer exit code: !VS_RC!
if "!VS_RC!"=="1641" goto :reboot_required
if "!VS_RC!"=="3010" goto :reboot_required
if not "!VS_RC!"=="0" (
  echo [ERROR] Visual Studio Build Tools installation or repair failed.
  echo [INFO] Check Visual Studio setup logs under: %TEMP%\dd_*.log
  goto :fail
)

:toolchain_present
if not exist "!VCVARS64!" (
  echo [ERROR] MSVC environment script was not found:
  echo         !VCVARS64!
  goto :fail
)
if not exist "!VSCMAKE_EXE!" (
  echo [ERROR] Visual Studio CMake was not found:
  echo         !VSCMAKE_EXE!
  goto :fail
)

echo [OK] MSVC found:
echo      !VCVARS64!
echo [OK] CMake found:
echo      !VSCMAKE_EXE!
"!VSCMAKE_EXE!" --version
if errorlevel 1 goto :fail

if not exist "!ROOT!build_native_capture_hosts_keep_open.bat" (
  echo.
  echo [OK] Toolchain is ready.
  echo [INFO] Move this BAT to the Automation Studio project root, then run:
  echo        build_native_capture_hosts_keep_open.bat
  goto :success
)

echo.
echo [INFO] Building both Native GPU Capture Hosts...
call "!ROOT!build_native_capture_hosts_keep_open.bat"
if errorlevel 1 (
  echo [ERROR] Toolchain installation succeeded, but native capture host build failed.
  goto :fail
)

echo.
echo [OK] Toolchain and both native GPU capture hosts are ready.
goto :success

:download_bootstrapper
echo [INFO] Downloading the official Visual Studio 2022 Build Tools bootstrapper...
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri 'https://aka.ms/vs/17/release/vs_BuildTools.exe' -OutFile '%VSBOOTSTRAPPER%'"
if errorlevel 1 exit /b 1
if not exist "!VSBOOTSTRAPPER!" exit /b 1
exit /b 0

:reboot_required
echo.
echo [REBOOT REQUIRED] Installation succeeded, but Windows must restart.
echo After restarting, run this same BAT again.
pause
exit /b 0

:success
echo.
echo [SUCCESS] G2 native build environment is ready.
pause
exit /b 0

:fail
echo.
echo [FAILED] G2 native build environment installation did not complete.
pause
exit /b 1
