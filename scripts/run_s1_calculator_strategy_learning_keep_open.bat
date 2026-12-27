@echo off
setlocal
cd /d "%~dp0.."
set "ACTION=%~1"
if not defined ACTION set "ACTION=start"
if /I "%ACTION%"=="--help" goto :usage
if /I "%ACTION%"=="start" goto :configure
if /I "%ACTION%"=="status" goto :configure
if /I "%ACTION%"=="stop" goto :configure
goto :usage

:configure
set "SESSION_DIR=%~2"
if not defined SESSION_DIR set "SESSION_DIR=runs\s1-calculator-live"
set "BLUEPRINT=examples\s1_calculator_strategy_learning\calculator_strategy_learning.blueprint_v2.json"
if /I "%ACTION%"=="start" (
  powershell.exe -NoProfile -Command "Start-Process -FilePath calc.exe -ErrorAction Stop"
  if errorlevel 1 goto :failed
)
call "%~dp0run_phase10d_durable_strategy_restart_product_gate_keep_open.bat" "%ACTION%" "%SESSION_DIR%" "%BLUEPRINT%"
set "RESULT=%ERRORLEVEL%"
echo Read examples\s1_calculator_strategy_learning\README.md.
echo Calculator state preparation is manual. This launcher never runs a Blueprint or authorizes input.
pause
exit /b %RESULT%

:failed
echo [FAILED] Calculator could not be opened. No input or Blueprint was executed.
pause
exit /b 1

:usage
echo Usage: %~nx0 [start^|status^|stop] [session-directory]
echo Default session: runs\s1-calculator-live
echo Reuse the same session for restart. Existing memory is retained.
echo Start opens Calculator, the existing Resident and normal Koyori UI only.
if /I "%ACTION%"=="--help" exit /b 0
exit /b 2
