@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions EnableDelayedExpansion
REM Child tools can exit with negative signed Windows NTSTATUS (e.g. 0xC0000005).
REM Always require exit code exactly zero; IF ERRORLEVEL 1 misses such crashes.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM Automation Studio local regression helper v2.28.0
REM Flat command flow: no label-based command subroutine.
REM Usage:
REM   local_regression_latest.bat
REM   local_regression_latest.bat quick
REM   local_regression_latest.bat parallel-experimental [workers]
REM   local_regression_latest.bat resume-after-pytest [workers]

set "PY=.venv\Scripts\python.exe"
set "LOGDIR=runs\latest"
set "MODE=%~1"
set "PARALLEL_WORKERS=%~2"
set "CURRENT=INITIALIZE"
set "PARALLEL_EXPERIMENTAL=0"
set "RESUME_AFTER_PYTEST=0"
set "LOG=%LOGDIR%\local_regression_latest.log"
set "TIMING_FILE=%LOGDIR%\local_regression_timing.tsv"

if /I "%MODE%"=="parallel-experimental" (
    set "PARALLEL_EXPERIMENTAL=1"
    if "%PARALLEL_WORKERS%"=="" set "PARALLEL_WORKERS=8"
    if /I not "%PARALLEL_WORKERS%"=="4" if /I not "%PARALLEL_WORKERS%"=="8" if /I not "%PARALLEL_WORKERS%"=="12" if /I not "%PARALLEL_WORKERS%"=="16" if /I not "%PARALLEL_WORKERS%"=="24" if /I not "%PARALLEL_WORKERS%"=="auto" (
        echo [WARN] Unsupported parallel worker value "%PARALLEL_WORKERS%"; using 8.
        set "PARALLEL_WORKERS=8"
    )
    set "LOG=%LOGDIR%\local_regression_parallel_latest.log"
    set "TIMING_FILE=%LOGDIR%\local_regression_parallel_timing.tsv"
)
if /I "%MODE%"=="resume-after-pytest" (
    set "RESUME_AFTER_PYTEST=1"
    if "%PARALLEL_WORKERS%"=="" set "PARALLEL_WORKERS=24"
    set "LOG=%LOGDIR%\local_regression_resume_after_pytest.log"
    set "TIMING_FILE=%LOGDIR%\local_regression_resume_after_pytest_timing.tsv"
)
if "%PARALLEL_WORKERS%"=="" set "PARALLEL_WORKERS=8"

if not exist "%LOGDIR%" mkdir "%LOGDIR%"
if exist "%TIMING_FILE%" del "%TIMING_FILE%" >nul 2>&1

echo Automation Studio local regression v2.28.0 > "%LOG%"
echo Workdir=%CD%>> "%LOG%"
echo Started=!DATE! !TIME!>> "%LOG%"
echo Mode=%MODE%>> "%LOG%"
echo Parallel experimental=%PARALLEL_EXPERIMENTAL%>> "%LOG%"
echo Parallel workers=%PARALLEL_WORKERS%>> "%LOG%"
echo Timing file=%TIMING_FILE%>> "%LOG%"
echo.>> "%LOG%"
echo section	event	date	time> "%TIMING_FILE%"

if not exist "%PY%" (
    echo [FAILED] Python not found: %PY%
    echo [FAILED] Python not found: %PY%>> "%LOG%"
    exit /b 1
)

if "!RESUME_AFTER_PYTEST!"=="1" goto RESUME_AFTER_PYTEST

echo.
echo === REGRESSION_PREFLIGHT ===
echo === REGRESSION_PREFLIGHT ===>> "%LOG%"
echo [INFO] targeted stale project pytest cleanup uses PID-scoped process-tree termination only.
echo [INFO] targeted stale project pytest cleanup uses PID-scoped process-tree termination only.>> "%LOG%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "tools\cleanup_stale_regression_pytest.ps1" -ProjectRoot "%CD%" -MinAgeMinutes 30 >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" (
    echo [WARN] targeted stale pytest cleanup could not complete; continuing without broad process termination.
    echo [WARN] targeted stale pytest cleanup could not complete; continuing without broad process termination.>> "%LOG%"
)
echo Command: "%PY%" -m automation_studio.regression_bytecode_hygiene --root .>> "%LOG%"
"%PY%" -m automation_studio.regression_bytecode_hygiene --root . >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" (
    set "CURRENT=REGRESSION_PREFLIGHT"
    goto FAILED
)

echo.
echo === APP_VERSION ===
echo === APP_VERSION ===>> "%LOG%"
echo [TIMING_START] APP_VERSION !DATE! !TIME!>> "%LOG%"
echo APP_VERSION	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py version>> "%LOG%"
set "CURRENT=APP_VERSION"
"%PY%" main.py version >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] APP_VERSION
echo [OK] APP_VERSION>> "%LOG%"
echo [TIMING_FINISH] APP_VERSION !DATE! !TIME!>> "%LOG%"
echo APP_VERSION	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"

if /I "%MODE%"=="quick" goto QUICK_CHECKS

echo.
echo === COMPILEALL ===
echo === COMPILEALL ===>> "%LOG%"
echo [TIMING_START] COMPILEALL !DATE! !TIME!>> "%LOG%"
echo COMPILEALL	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" -m compileall automation_studio tests main.py>> "%LOG%"
set "CURRENT=COMPILEALL"
"%PY%" -m compileall automation_studio tests main.py >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] COMPILEALL
echo [OK] COMPILEALL>> "%LOG%"
echo [TIMING_FINISH] COMPILEALL !DATE! !TIME!>> "%LOG%"
echo COMPILEALL	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"

echo.
echo === PYTEST ===
echo === PYTEST ===>> "%LOG%"
echo [TIMING_START] PYTEST !DATE! !TIME!>> "%LOG%"
echo PYTEST	START	!DATE!	!TIME!>> "%TIMING_FILE%"
set "CURRENT=PYTEST"
set "PYTEST_HARD_TIMEOUT_SECONDS=10800"
set "PYTEST_INACTIVITY_TIMEOUT_SECONDS=1200"
set "PYTEST_BASE_CMD=%PY% -m pytest -q --durations=80 --durations-min=0.5"
set "PYTEST_SERIAL_ONLY_PATTERNS=tests/test_v*_release_contract.py;tests/test_first_readonly_real_smoke_*.py;tests/test_detection_bus_monitor_wait_event_*.py;tests/test_v*_action_request_*_dryrun.py;tests/test_*marker*.py;tests/test_*living_doc*.py;tests/test_*regression_hotfix.py;tests/test_problem_resolution_policy_guard.py;tests/test_release_metadata_api.py;tests/test_v4534_hotfix*_overlay_workbench_invalid_layout_contract.py;tests/test_v4233_unified_perception_product.py;tests/test_v4234_generic_observer_profile.py;tests/test_v4235_generic_patch_observer.py;tests/test_v4236_generic_scalar_measurement_observer.py;tests/test_v4237_resolved_evidence_provenance_gate.py;tests/test_v4238_declarative_multi_source_fusion.py;tests/test_v4239_resolved_evidence_scene_state_closure.py;tests/test_v4240_bounded_correlated_perception_telemetry.py;tests/test_v4241_current_product_readonly_profiler.py;tests/test_v4242_explicit_wgc_readonly_product_bridge.py;tests/test_v4243_same_product_capture_ab_profiler.py"
set "PYTEST_PLAN_DIR=%LOGDIR%\regression_parallel_safety_discovery"
set "PYTEST_PLAN=%PYTEST_PLAN_DIR%\regression_plan.json"
set "PYTEST_PARALLEL_ACTIVE=0"
if /I "%MODE%"=="parallel-experimental" (
    "%PY%" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('xdist') else 1)" >nul 2>&1
    if not "!ERRORLEVEL!"=="0" (
        echo [WARN] pytest-xdist is not installed; falling back to watchdog-bounded serial pytest.
        echo [WARN] pytest-xdist is not installed; falling back to watchdog-bounded serial pytest.>> "%LOG%"
    ) else (
        set "PYTEST_PARALLEL_ACTIVE=1"
    )
)
if "!PYTEST_PARALLEL_ACTIVE!"=="1" (
    echo [INFO] conservative parallel policy: only REGRESSION_META.parallel_safe=True files may enter xdist.
    echo [INFO] conservative parallel policy: only REGRESSION_META.parallel_safe=True files may enter xdist.>> "%LOG%"
    echo [INFO] every unclassified file remains in the serial execution manifest.
    echo [INFO] every unclassified file remains in the serial execution manifest.>> "%LOG%"
    echo Command: "%PY%" -m automation_studio.regression_parallel_safety_discovery --patterns "!PYTEST_SERIAL_ONLY_PATTERNS!" --output-dir "!PYTEST_PLAN_DIR!" --check --print>> "%LOG%"
    "%PY%" -m automation_studio.regression_parallel_safety_discovery --patterns "!PYTEST_SERIAL_ONLY_PATTERNS!" --output-dir "!PYTEST_PLAN_DIR!" --check --print >> "%LOG%" 2>&1
    if not "!ERRORLEVEL!"=="0" (
        set "LAST_RC=!ERRORLEVEL!"
        echo [TIMING_FINISH] PYTEST !DATE! !TIME!>> "%LOG%"
        echo PYTEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"
        goto FAILED
    )
    set "CURRENT=PYTEST_EXPLICIT_PARALLEL_SAFE"
    echo Command: "%PY%" -m automation_studio.regression_pytest_plan_runner --plan "!PYTEST_PLAN!" --bucket parallel --workers !PARALLEL_WORKERS! --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-root "%LOGDIR%\pytest_progress" -- --durations=80 --durations-min=0.5>> "%LOG%"
    "%PY%" -m automation_studio.regression_pytest_plan_runner --plan "!PYTEST_PLAN!" --bucket parallel --workers !PARALLEL_WORKERS! --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-root "%LOGDIR%\pytest_progress" -- --durations=80 --durations-min=0.5 >> "%LOG%" 2>&1
    if not "!ERRORLEVEL!"=="0" (
        set "LAST_RC=!ERRORLEVEL!"
        echo [TIMING_FINISH] PYTEST !DATE! !TIME!>> "%LOG%"
        echo PYTEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"
        goto FAILED
    )
    set "CURRENT=PYTEST_SERIAL_DEFAULT"
    echo Command: "%PY%" -m automation_studio.regression_pytest_plan_runner --plan "!PYTEST_PLAN!" --bucket serial --workers !PARALLEL_WORKERS! --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-root "%LOGDIR%\pytest_progress" -- --durations=80 --durations-min=0.5>> "%LOG%"
    "%PY%" -m automation_studio.regression_pytest_plan_runner --plan "!PYTEST_PLAN!" --bucket serial --workers !PARALLEL_WORKERS! --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-root "%LOGDIR%\pytest_progress" -- --durations=80 --durations-min=0.5 >> "%LOG%" 2>&1
    if not "!ERRORLEVEL!"=="0" (
        set "LAST_RC=!ERRORLEVEL!"
        echo [TIMING_FINISH] PYTEST !DATE! !TIME!>> "%LOG%"
        echo PYTEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"
        goto FAILED
    )
) else (
    set "CURRENT=PYTEST_SERIAL_WATCHDOG"
    echo Command: "%PY%" -m automation_studio.regression_pytest_watchdog --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-dir "%LOGDIR%\pytest_progress\serial_full" --label pytest_serial_full -- "%PY%" -m pytest -q -p automation_studio.regression_pytest_progress_plugin --durations=80 --durations-min=0.5>> "%LOG%"
    "%PY%" -m automation_studio.regression_pytest_watchdog --hard-timeout-seconds !PYTEST_HARD_TIMEOUT_SECONDS! --inactivity-timeout-seconds !PYTEST_INACTIVITY_TIMEOUT_SECONDS! --progress-dir "%LOGDIR%\pytest_progress\serial_full" --label pytest_serial_full -- "%PY%" -m pytest -q -p automation_studio.regression_pytest_progress_plugin --durations=80 --durations-min=0.5 >> "%LOG%" 2>&1
    if not "!ERRORLEVEL!"=="0" (
        set "LAST_RC=!ERRORLEVEL!"
        echo [TIMING_FINISH] PYTEST !DATE! !TIME!>> "%LOG%"
        echo PYTEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"
        goto FAILED
    )
)
set "CURRENT=PYTEST"
echo [OK] PYTEST
echo [OK] PYTEST>> "%LOG%"
echo [TIMING_FINISH] PYTEST !DATE! !TIME!>> "%LOG%"
echo PYTEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"

:AFTER_PYTEST
echo.
:QUICK_CHECKS
echo === RUNTIME_CONTRACT ===
echo === RUNTIME_CONTRACT ===>> "%LOG%"
echo [TIMING_START] RUNTIME_CONTRACT !DATE! !TIME!>> "%LOG%"
echo RUNTIME_CONTRACT	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py runtime-contract --check>> "%LOG%"
set "CURRENT=RUNTIME_CONTRACT"
"%PY%" main.py runtime-contract --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] RUNTIME_CONTRACT
echo [OK] RUNTIME_CONTRACT>> "%LOG%"
echo [TIMING_FINISH] RUNTIME_CONTRACT !DATE! !TIME!>> "%LOG%"
echo RUNTIME_CONTRACT	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === ARCHITECTURE_GUARD ===
echo === ARCHITECTURE_GUARD ===>> "%LOG%"
echo [TIMING_START] ARCHITECTURE_GUARD !DATE! !TIME!>> "%LOG%"
echo ARCHITECTURE_GUARD	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py architecture-guard --root .>> "%LOG%"
set "CURRENT=ARCHITECTURE_GUARD"
"%PY%" main.py architecture-guard --root . >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] ARCHITECTURE_GUARD
echo [OK] ARCHITECTURE_GUARD>> "%LOG%"
echo [TIMING_FINISH] ARCHITECTURE_GUARD !DATE! !TIME!>> "%LOG%"
echo ARCHITECTURE_GUARD	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === SMOKE_TEST ===
echo === SMOKE_TEST ===>> "%LOG%"
echo [TIMING_START] SMOKE_TEST !DATE! !TIME!>> "%LOG%"
echo SMOKE_TEST	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" tests\smoke_test.py>> "%LOG%"
set "CURRENT=SMOKE_TEST"
"%PY%" tests\smoke_test.py >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] SMOKE_TEST
echo [OK] SMOKE_TEST>> "%LOG%"
echo [TIMING_FINISH] SMOKE_TEST !DATE! !TIME!>> "%LOG%"
echo SMOKE_TEST	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === DEBUG_RUN ===
echo === DEBUG_RUN ===>> "%LOG%"
echo [TIMING_START] DEBUG_RUN !DATE! !TIME!>> "%LOG%"
echo DEBUG_RUN	START	!DATE!	!TIME!>> "%TIMING_FILE%"
if /I "%MODE%"=="parallel-experimental" (
    echo [INFO] DEBUG_RUN remains serial-only in parallel-experimental mode until per-worker examples/runs isolation is proven.
    echo [INFO] DEBUG_RUN remains serial-only in parallel-experimental mode until per-worker examples/runs isolation is proven.>> "%LOG%"
)
echo Command: "%PY%" main.py debug-run --log runs\latest\local_debug_run.log>> "%LOG%"
set "CURRENT=DEBUG_RUN"
"%PY%" main.py debug-run --log runs\latest\local_debug_run.log >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] DEBUG_RUN
echo [OK] DEBUG_RUN>> "%LOG%"
echo [TIMING_FINISH] DEBUG_RUN !DATE! !TIME!>> "%LOG%"
echo DEBUG_RUN	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === DEBUG_ARTIFACTS ===
echo === DEBUG_ARTIFACTS ===>> "%LOG%"
echo [TIMING_START] DEBUG_ARTIFACTS !DATE! !TIME!>> "%LOG%"
echo DEBUG_ARTIFACTS	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py debug-artifacts --check>> "%LOG%"
set "CURRENT=DEBUG_ARTIFACTS"
"%PY%" main.py debug-artifacts --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] DEBUG_ARTIFACTS
echo [OK] DEBUG_ARTIFACTS>> "%LOG%"
echo [TIMING_FINISH] DEBUG_ARTIFACTS !DATE! !TIME!>> "%LOG%"
echo DEBUG_ARTIFACTS	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === RUN_REPORT ===
echo === RUN_REPORT ===>> "%LOG%"
echo [TIMING_START] RUN_REPORT !DATE! !TIME!>> "%LOG%"
echo RUN_REPORT	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py run-report --check>> "%LOG%"
set "CURRENT=RUN_REPORT"
"%PY%" main.py run-report --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] RUN_REPORT
echo [OK] RUN_REPORT>> "%LOG%"
echo [TIMING_FINISH] RUN_REPORT !DATE! !TIME!>> "%LOG%"
echo RUN_REPORT	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === DEBUG_SURFACE_SUMMARY ===
echo === DEBUG_SURFACE_SUMMARY ===>> "%LOG%"
echo [TIMING_START] DEBUG_SURFACE_SUMMARY !DATE! !TIME!>> "%LOG%"
echo DEBUG_SURFACE_SUMMARY	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py debug-surface-summary --check>> "%LOG%"
set "CURRENT=DEBUG_SURFACE_SUMMARY"
"%PY%" main.py debug-surface-summary --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] DEBUG_SURFACE_SUMMARY
echo [OK] DEBUG_SURFACE_SUMMARY>> "%LOG%"
echo [TIMING_FINISH] DEBUG_SURFACE_SUMMARY !DATE! !TIME!>> "%LOG%"
echo DEBUG_SURFACE_SUMMARY	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === UI_DEBUG_SURFACE ===
echo === UI_DEBUG_SURFACE ===>> "%LOG%"
echo [TIMING_START] UI_DEBUG_SURFACE !DATE! !TIME!>> "%LOG%"
echo UI_DEBUG_SURFACE	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py ui-debug-surface --check>> "%LOG%"
set "CURRENT=UI_DEBUG_SURFACE"
"%PY%" main.py ui-debug-surface --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] UI_DEBUG_SURFACE
echo [OK] UI_DEBUG_SURFACE>> "%LOG%"
echo [TIMING_FINISH] UI_DEBUG_SURFACE !DATE! !TIME!>> "%LOG%"
echo UI_DEBUG_SURFACE	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === WATCHER_MONITOR_REPORT ===
echo === WATCHER_MONITOR_REPORT ===>> "%LOG%"
echo [TIMING_START] WATCHER_MONITOR_REPORT !DATE! !TIME!>> "%LOG%"
echo WATCHER_MONITOR_REPORT	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py watcher-monitor-report --seed-demo --check --print>> "%LOG%"
set "CURRENT=WATCHER_MONITOR_REPORT"
"%PY%" main.py watcher-monitor-report --seed-demo --check --print >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] WATCHER_MONITOR_REPORT
echo [OK] WATCHER_MONITOR_REPORT>> "%LOG%"
echo [TIMING_FINISH] WATCHER_MONITOR_REPORT !DATE! !TIME!>> "%LOG%"
echo WATCHER_MONITOR_REPORT	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === RESOURCE_AUDIT ===
echo === RESOURCE_AUDIT ===>> "%LOG%"
echo [TIMING_START] RESOURCE_AUDIT !DATE! !TIME!>> "%LOG%"
echo RESOURCE_AUDIT	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py resource-audit --check>> "%LOG%"
set "CURRENT=RESOURCE_AUDIT"
"%PY%" main.py resource-audit --check >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] RESOURCE_AUDIT
echo [OK] RESOURCE_AUDIT>> "%LOG%"
echo [TIMING_FINISH] RESOURCE_AUDIT !DATE! !TIME!>> "%LOG%"
echo RESOURCE_AUDIT	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"


echo === PROJECT_BUNDLE ===
echo === PROJECT_BUNDLE ===>> "%LOG%"
echo [TIMING_START] PROJECT_BUNDLE !DATE! !TIME!>> "%LOG%"
echo PROJECT_BUNDLE	START	!DATE!	!TIME!>> "%TIMING_FILE%"
echo Command: "%PY%" main.py project-bundle --self-test>> "%LOG%"
set "CURRENT=PROJECT_BUNDLE"
"%PY%" main.py project-bundle --self-test >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] PROJECT_BUNDLE
echo [OK] PROJECT_BUNDLE>> "%LOG%"
echo [TIMING_FINISH] PROJECT_BUNDLE !DATE! !TIME!>> "%LOG%"
echo PROJECT_BUNDLE	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"

echo.
echo === DEBUG_COVERAGE ===
echo === DEBUG_COVERAGE ===>> "%LOG%"
echo [TIMING_START] DEBUG_COVERAGE !DATE! !TIME!>> "%LOG%"
echo DEBUG_COVERAGE	START	!DATE!	!TIME!>> "%TIMING_FILE%"
if /I "%MODE%"=="parallel-experimental" (
    echo [INFO] DEBUG_COVERAGE remains serial-only in parallel-experimental mode; it verifies one shared execution log and preserves command/success/meta markers.
    echo [INFO] DEBUG_COVERAGE remains serial-only in parallel-experimental mode; it verifies one shared execution log and preserves command/success/meta markers.>> "%LOG%"
)
echo Command: "%PY%" main.py debug-coverage --check --execution-log runs\latest\local_debug_run.log>> "%LOG%"
set "CURRENT=DEBUG_COVERAGE"
"%PY%" main.py debug-coverage --check --execution-log runs\latest\local_debug_run.log >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] DEBUG_COVERAGE
echo [OK] DEBUG_COVERAGE>> "%LOG%"
echo [TIMING_FINISH] DEBUG_COVERAGE !DATE! !TIME!>> "%LOG%"
echo DEBUG_COVERAGE	FINISH	!DATE!	!TIME!>> "%TIMING_FILE%"

:DONE
echo.>> "%LOG%"
echo === TIMING_SUMMARY ===>> "%LOG%"
echo === TIMING_SUMMARY ===
"%PY%" main.py local-regression-timing-summary --timing-file "%TIMING_FILE%" --top 20 >> "%LOG%" 2>&1
"%PY%" main.py local-regression-timing-summary --timing-file "%TIMING_FILE%" --top 10
echo.
if "!RESUME_AFTER_PYTEST!"=="1" (
    echo [OK] Local regression continuation passed
    echo [OK] Local regression continuation passed>> "%LOG%"
) else (
    echo [OK] Local regression passed
    echo [OK] Local regression passed>> "%LOG%"
)
echo Finished=!DATE! !TIME!>> "%LOG%"
echo Log: %LOG%
exit /b 0

:RESUME_AFTER_PYTEST
echo.
echo === RESUME_AFTER_PYTEST_PREFLIGHT ===
echo === RESUME_AFTER_PYTEST_PREFLIGHT ===>> "%LOG%"
set "CURRENT=RESUME_AFTER_PYTEST_PREFLIGHT"
echo [INFO] resume-after-pytest does not trust mutable pytest lastfailed cache.
echo [INFO] resume-after-pytest does not trust mutable pytest lastfailed cache.>> "%LOG%"
echo [INFO] Exact failed nodeids are recovered only from a preserved completed Full Local Regression log.
echo [INFO] Exact failed nodeids are recovered only from a preserved completed Full Local Regression log.>> "%LOG%"
goto RESUME_AFTER_PYTEST_RECOVER_LOG

:RESUME_AFTER_PYTEST_RECOVER_LOG
echo.
echo === PYTEST_REPAIR_EVIDENCE_RECOVERY ===
echo === PYTEST_REPAIR_EVIDENCE_RECOVERY ===>> "%LOG%"
echo [INFO] The pytest cache is intentionally ignored because focused repair runs can leave stale or broad lastfailed entries.
echo [INFO] The pytest cache is intentionally ignored because focused repair runs can leave stale or broad lastfailed entries.>> "%LOG%"
echo [INFO] This mode refuses to fall back to the full suite.
echo [INFO] This mode refuses to fall back to the full suite.>> "%LOG%"
echo [INFO] Recovering exact failed nodeids only from a preserved completed Full Local Regression log.
echo [INFO] Recovering exact failed nodeids only from a preserved completed Full Local Regression log.>> "%LOG%"
set "CURRENT=PYTEST_REPAIR_EVIDENCE_RECOVERY"
echo Command: "%PY%" -m automation_studio.regression_pytest_repair_resume --python "%PY%">> "%LOG%"
"%PY%" -m automation_studio.regression_pytest_repair_resume --python "%PY%" >> "%LOG%" 2>&1
if not "!ERRORLEVEL!"=="0" goto FAILED
echo [OK] PYTEST_REPAIR_EVIDENCE_RECOVERY
echo [OK] PYTEST_REPAIR_EVIDENCE_RECOVERY>> "%LOG%"
goto AFTER_PYTEST

:FAILED
if "!LAST_RC!"=="" set "LAST_RC=!ERRORLEVEL!"
if "!LAST_RC!"=="0" set "LAST_RC=1"
set "RC=!LAST_RC!"
echo.>> "%LOG%"
echo === TIMING_SUMMARY_PARTIAL ===>> "%LOG%"
echo === TIMING_SUMMARY_PARTIAL ===
"%PY%" main.py local-regression-timing-summary --timing-file "%TIMING_FILE%" --top 20 >> "%LOG%" 2>&1
"%PY%" main.py local-regression-timing-summary --timing-file "%TIMING_FILE%" --top 10
echo.
echo [FAILED] !CURRENT! exit=!RC!
echo [FAILED] !CURRENT! exit=!RC!>> "%LOG%"
echo [FAILED] Local regression stopped exit=!RC!
echo [FAILED] Local regression stopped exit=!RC!>> "%LOG%"
echo Finished=!DATE! !TIME!>> "%LOG%"
echo Check log: %LOG%
exit /b !RC!
