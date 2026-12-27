@echo off
setlocal EnableExtensions
if not "%~1"=="" (
  call "%~dp0run_n1_a4_trial_keep_open.bat" --corridor %*
  exit /b
)
choice /c SHR /n /m "[S] Scout training   [H] Heavy cold start   [R] Random doors "
set "N4_MODE=%ERRORLEVEL%"
if "%N4_MODE%"=="0" exit /b 1
set "AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH=%~dp0..\runs\n4-corridor-windows-memory\fixed.json"
set "N4_HOST_ARGUMENT="
if "%N4_MODE%"=="3" (
  set "AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH=%~dp0..\runs\n4-corridor-windows-memory\variable-%RANDOM%-%RANDOM%.json"
  set "N4_HOST_ARGUMENT=--variable-doors"
) else if "%N4_MODE%"=="2" (
  set "N4_HOST_ARGUMENT=--heavy-alt"
)
if not exist "%~dp0..\.venv\Scripts\python.exe" (
  echo [ERROR] Koyori's .venv was not found. Run setup_qt_keep_open.bat first.
  pause
  exit /b 2
)
echo Strategy Memory: %AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH%
start "Koyori N-4 Workbench" /D "%~dp0.." "%~dp0..\.venv\Scripts\python.exe" -B -m automation_studio.ui_qt.app --project "%~dp0..\examples\n4_corridor_layout_trial.blueprint_v2.json"
call "%~dp0run_n1_a4_trial_keep_open.bat" --corridor %N4_HOST_ARGUMENT%
