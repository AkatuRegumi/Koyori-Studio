@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ACTION=%~1"
if not defined ACTION set "ACTION=start"
if /I "%ACTION%"=="--help" goto :usage
if /I "%ACTION%"=="start" goto :configure
if /I "%ACTION%"=="status" goto :configure
if /I "%ACTION%"=="stop" goto :configure
goto :usage

:configure
set "SESSION_DIR=%~2"
if not defined SESSION_DIR set "SESSION_DIR=runs\s1-windows-live"
for %%I in ("%SESSION_DIR%") do set "SESSION_DIR=%%~fI"
set "AUTOMATION_STUDIO_DATA_ROOT=%SESSION_DIR%\data"
set "AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH=%AUTOMATION_STUDIO_DATA_ROOT%\strategy_memory\verified_strategy_memory_v1.json"
set "AUTOMATION_STUDIO_STRATEGY_MEMORY_ROOT=%AUTOMATION_STUDIO_DATA_ROOT%\strategy_memory"
set "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_PATH=%AUTOMATION_STUDIO_DATA_ROOT%\behavior_learning\behavior_learning_evidence_v1.json"
set "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT=%AUTOMATION_STUDIO_DATA_ROOT%\behavior_learning"
set "AUTOMATION_STUDIO_RESIDENT_STATE_DIR=%SESSION_DIR%\resident"
set "AUTOMATION_STUDIO_RUN_OUTPUT_DIR=%SESSION_DIR%\reports"
set "BLUEPRINT=%~3"
set "LAUNCH_ARENA="
if not defined BLUEPRINT (
  set "BLUEPRINT=examples\phase10_visual_strategy_live_product_gate_v4332\visual_strategy_live_product_gate.blueprint_v2.json"
  set "LAUNCH_ARENA=1"
)
set "TARGET_TITLE=Automation Studio Phase 10 Live Strategy Arena"
set "NATIVE_HOST=native\capture_host_wgc_gpu\bin\Release\automation_capture_host_wgc_gpu.exe"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
  set "GUI_PY=.venv\Scripts\pythonw.exe"
) else (
  set "PY=python"
  set "GUI_PY=pythonw"
)
for /f %%I in ('%PY% -B -c "import uuid; print(uuid.uuid4().hex)"') do set "EVIDENCE_ID=%%I"
if not defined EVIDENCE_ID goto :failed
set "EVIDENCE_DIR=%SESSION_DIR%\evidence\%EVIDENCE_ID%"
mkdir "%EVIDENCE_DIR%"
if errorlevel 1 goto :failed
echo Koyori S1 supervised Windows acceptance preparation
echo Session: %SESSION_DIR%
echo Evidence: %EVIDENCE_DIR%
echo Memory: %AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH%
echo Reports: %AUTOMATION_STUDIO_RUN_OUTPUT_DIR%
echo Existing memory and evidence are retained. No reset operation is provided.
if /I "%ACTION%"=="stop" goto :stop
if /I "%ACTION%"=="status" goto :status

:start
if not exist "%BLUEPRINT%" goto :failed
if not defined LAUNCH_ARENA goto :start_resident
if not exist "%NATIVE_HOST%" (
  echo [BLOCKED] Native WGC host missing: %NATIVE_HOST%
  goto :failed
)
rem WindowBinding requires one uniquely identifiable target. Do not duplicate it.
"%PY%" -B -c "from automation_studio.services.window_service import WindowService; matches=[w for w in WindowService().list_windows(include_noise=True) if w.title == '%TARGET_TITLE%']; print('[OK] target title available' if not matches else '[BLOCKED] close the existing Phase 10 target before starting this session'); raise SystemExit(0 if not matches else 2)"
if errorlevel 1 goto :failed
:start_resident
rem The existing single-instance Resident owns its lifecycle. This helper does
rem not infer a restart: compare the recorded PID/host_epoch after explicit stop.
set "KOYORI_S1_RESIDENT_LAUNCH_PY=%PY%"
set "KOYORI_S1_LAUNCH_EVIDENCE_DIR=%EVIDENCE_DIR%"
powershell.exe -NoProfile -Command "Start-Process -WindowStyle Hidden -FilePath (Get-Command $env:KOYORI_S1_RESIDENT_LAUNCH_PY -CommandType Application).Source -ArgumentList @('-B','-m','automation_studio.resident_product_process','--state-dir',([char]34 + $env:AUTOMATION_STUDIO_RESIDENT_STATE_DIR + [char]34)) -RedirectStandardOutput (Join-Path $env:KOYORI_S1_LAUNCH_EVIDENCE_DIR 'resident-process.txt') -RedirectStandardError (Join-Path $env:KOYORI_S1_LAUNCH_EVIDENCE_DIR 'resident-error.txt')"
if errorlevel 1 goto :failed
"%PY%" -B -m automation_studio.resident_product_process --state-dir "%AUTOMATION_STUDIO_RESIDENT_STATE_DIR%" --wait-running > "%EVIDENCE_DIR%\resident-running.txt" 2>&1
if errorlevel 1 goto :failed
type "%EVIDENCE_DIR%\resident-running.txt"
if not defined LAUNCH_ARENA goto :product_ui
start "Koyori S1 target" "%PY%" -B -m automation_studio.phase10_visual_strategy_live_surface --report "%EVIDENCE_DIR%\surface.json"
"%PY%" -B -c "from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window; from automation_studio.services.window_service import WindowService; from automation_studio.capture_source_registry import resolve_window_target; wait_for_toy_window('%TARGET_TITLE%', 15.0); info=resolve_window_target(WindowService(), {'title_match': {'mode': 'exact', 'value': '%TARGET_TITLE%'}, 'window_class': '', 'process_executable': 'python.exe'}); print('[OK] target ready: ' + info.hwnd_hex)"
if errorlevel 1 goto :failed
:product_ui
start "Koyori S1 product UI" "%GUI_PY%" -B -m automation_studio.ui_qt.app --project "%BLUEPRINT%"
echo [READY] No Blueprint has been run and no real input has been authorized.
echo In the UI authorize one live-input run, click Run once, then turn input OFF.
echo Saved Blueprint: %BLUEPRINT%
goto :status

:stop
echo Close this session's product UI and target window before requesting stop.
call :repository_status
if errorlevel 1 goto :failed
"%PY%" -B -m automation_studio.resident_local_control_cli --state-dir "%AUTOMATION_STUDIO_RESIDENT_STATE_DIR%" health > "%EVIDENCE_DIR%\resident-before-stop.json" 2>&1
"%PY%" -B -m automation_studio.resident_local_control_cli --state-dir "%AUTOMATION_STUDIO_RESIDENT_STATE_DIR%" shutdown --wait > "%EVIDENCE_DIR%\resident-stop.txt" 2>&1
if errorlevel 1 goto :failed
type "%EVIDENCE_DIR%\resident-stop.txt"
echo [STOPPED] Only this session's Resident received an orderly shutdown request.
goto :done

:status
call :repository_status
if errorlevel 1 goto :failed
"%PY%" -B -m automation_studio.resident_local_control_cli --state-dir "%AUTOMATION_STUDIO_RESIDENT_STATE_DIR%" health > "%EVIDENCE_DIR%\resident-health.json" 2>&1
if errorlevel 1 goto :failed
"%PY%" -B -c "import json,os; from pathlib import Path; p=Path(os.environ['EVIDENCE_DIR'])/'resident-health.json'; d=json.loads(p.read_text(encoding='utf-8'))['result']; h=d['host']; print('[Resident] pid='+str(d['process_id'])+' host_epoch='+str(h['host_epoch'])+' active_run='+str(h['active_run_id'])); print('[RAW HEALTH] '+str(p))"
if errorlevel 1 goto :failed
goto :done

:repository_status
"%PY%" -B -m automation_studio.strategy_memory_repository_tool status --path "%AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH%" > "%EVIDENCE_DIR%\repository.json" 2>&1
if errorlevel 1 exit /b 1
type "%EVIDENCE_DIR%\repository.json"
exit /b 0

:done
echo Evidence retained: %EVIDENCE_DIR%
echo Reuse this exact session for restart:
if defined LAUNCH_ARENA (
  echo   %~nx0 stop "%SESSION_DIR%"
  echo   %~nx0 start "%SESSION_DIR%"
  echo   %~nx0 status "%SESSION_DIR%"
) else (
  echo   %~nx0 stop "%SESSION_DIR%" "%BLUEPRINT%"
  echo   %~nx0 start "%SESSION_DIR%" "%BLUEPRINT%"
  echo   %~nx0 status "%SESSION_DIR%" "%BLUEPRINT%"
)
exit /b 0

:failed
echo [FAILED] See the command output and retained evidence: %EVIDENCE_DIR%
echo No data was reset. Close any windows started by this attempt before retrying.
exit /b 1

:usage
echo Usage: %~nx0 [start^|status^|stop] [session-directory] [saved-blueprint]
echo Default: start "%CD%\runs\s1-windows-live"
echo For a new experiment choose a new directory; for restart reuse the same one.
echo With saved-blueprint, prepare its external target separately; no Arena is created.
echo This helper only launches existing product entry points and records status.
if /I "%ACTION%"=="--help" exit /b 0
exit /b 2
