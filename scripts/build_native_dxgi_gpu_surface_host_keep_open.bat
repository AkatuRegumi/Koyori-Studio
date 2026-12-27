@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

echo Automation Studio Native DXGI GPU Surface Host Clean Build V2
echo ============================================================

set "SRC=%CD%\native\capture_host_dxgi_gpu"
set "CORE=%CD%\native\gpu_observer_core"
set "BUILD=!SRC!\build"
set "TARGET=automation_capture_host_dxgi_gpu"
set "HOST=!SRC!\bin\Release\automation_capture_host_dxgi_gpu.exe"
set "SAFE_VS=C:\VSBuildTools2022"

rem Prefer a real MSVC toolchain directly.  This avoids inheriting a stale or
rem malformed CMAKE_GENERATOR_INSTANCE from the parent shell/CMake cache.
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
set "VSINSTALL="
if exist "!VSWHERE!" for /f "usebackq delims=" %%I in (`"!VSWHERE!" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do if not defined VSINSTALL set "VSINSTALL=%%I"
if not defined VSINSTALL if exist "!SAFE_VS!\VC\Auxiliary\Build\vcvars64.bat" set "VSINSTALL=!SAFE_VS!"

call :find_vcvars
if defined VCVARS64 goto :build_msvc

set "CMAKE_EXE="
for /f "delims=" %%C in ('where cmake.exe 2^>nul') do if not defined CMAKE_EXE set "CMAKE_EXE=%%C"
if not defined CMAKE_EXE if defined VSINSTALL if exist "!VSINSTALL!\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe" set "CMAKE_EXE=!VSINSTALL!\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
if not defined CMAKE_EXE if exist "!SAFE_VS!\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe" set "CMAKE_EXE=!SAFE_VS!\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
if not defined CMAKE_EXE if exist "%ProgramFiles%\CMake\bin\cmake.exe" set "CMAKE_EXE=%ProgramFiles%\CMake\bin\cmake.exe"
if not defined CMAKE_EXE if exist "%ProgramFiles(x86)%\CMake\bin\cmake.exe" set "CMAKE_EXE=%ProgramFiles(x86)%\CMake\bin\cmake.exe"
if defined CMAKE_EXE goto :build_cmake

echo [ERROR] Neither an MSVC C++ toolchain nor CMake was found.
echo [INFO] Expected safe Build Tools path: !SAFE_VS!
goto :fail

:build_msvc
echo [INFO] Build route: direct MSVC
echo [INFO] Environment: !VCVARS64!
call "!VCVARS64!" >nul
if errorlevel 1 goto :fail
where cl.exe >nul 2>nul
if errorlevel 1 (
  echo [ERROR] vcvars64 completed, but cl.exe is unavailable.
  goto :fail
)

set "DIRECT_BUILD=!BUILD!\direct_msvc_release"
if exist "!DIRECT_BUILD!" rmdir /s /q "!DIRECT_BUILD!"
mkdir "!DIRECT_BUILD!" >nul 2>nul
if not exist "!SRC!\bin\Release" mkdir "!SRC!\bin\Release" >nul 2>nul
if exist "!HOST!" del /q "!HOST!"

pushd "!DIRECT_BUILD!"
cl.exe /nologo /std:c++20 /O2 /EHsc /utf-8 /W4 /permissive- ^
  /DUNICODE /D_UNICODE /DWIN32_LEAN_AND_MEAN /DNOMINMAX ^
  /I"!CORE!" ^
  "!SRC!\main.cpp" "!CORE!\gpu_color_observer_core.cpp" ^
  /Fe:"!HOST!" ^
  /link d3d11.lib d3dcompiler.lib dxgi.lib windowsapp.lib runtimeobject.lib ole32.lib user32.lib
set "BUILD_RC=!ERRORLEVEL!"
popd
if not "!BUILD_RC!"=="0" goto :fail
goto :verify

:build_cmake
echo [INFO] Build route: CMake fallback
echo [INFO] CMake: !CMAKE_EXE!
rem Explicitly scrub inherited generator selection and stale instance state.
set "CMAKE_GENERATOR="
set "CMAKE_GENERATOR_PLATFORM="
set "CMAKE_GENERATOR_TOOLSET="
set "CMAKE_GENERATOR_INSTANCE="
if exist "!BUILD!" rmdir /s /q "!BUILD!"
"!CMAKE_EXE!" -S "!SRC!" -B "!BUILD!" -G "Visual Studio 17 2022" -A x64
if errorlevel 1 goto :fail
if exist "!HOST!" del /q "!HOST!"
"!CMAKE_EXE!" --build "!BUILD!" --config Release --target "!TARGET!" --clean-first --parallel
if errorlevel 1 goto :fail
goto :verify

:find_vcvars
set "VCVARS64="
if defined VSINSTALL if exist "!VSINSTALL!\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS64=!VSINSTALL!\VC\Auxiliary\Build\vcvars64.bat"
if defined VCVARS64 exit /b 0
if exist "!SAFE_VS!\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS64=!SAFE_VS!\VC\Auxiliary\Build\vcvars64.bat"
if defined VCVARS64 exit /b 0
for %%V in (
  "%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
  "%ProgramFiles%\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
  "%ProgramFiles%\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"
  "%ProgramFiles(x86)%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
) do if not defined VCVARS64 if exist "%%~V" set "VCVARS64=%%~V"
exit /b 0

:verify
if not exist "!HOST!" (
  echo [ERROR] Build completed without expected host: !HOST!
  goto :fail
)
echo [OK] Native DXGI host built:
echo !HOST!
exit /b 0

:fail
echo.
echo [FAILED] Native DXGI host build did not complete.
pause
exit /b 1
