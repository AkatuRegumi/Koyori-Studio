@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul 2>&1

set "PY=%~dp0..\.venv\Scripts\python.exe"

 echo Automation Studio Phase 14A - Self-Authoring UI Readiness Workbench
 echo ============================================================================

if not exist "%PY%" (
  echo [FAILED] Project virtual environment not found: %PY%
  echo [ACTION] Run setup_environment_keep_open.bat first.
  goto :fail
)

"%PY%" -c "import pytest" >nul 2>&1
if errorlevel 1 (
  echo [FAILED] pytest is missing from the project virtual environment.
  echo [ACTION] Run setup_environment_keep_open.bat to repair the project environment.
  goto :fail
)

echo [1/3] Phase 14A readiness + Qt workbench integration
"%PY%" -m pytest -q ^
  tests/test_phase14a_self_authoring_ui_readiness_workbench.py ^
  tests/test_v4283_final_workbench_shell_legacy_default_route_retirement.py ^
  tests/test_deterministic_workbench_layout_qt_smoke.py
if errorlevel 1 goto :fail

echo [2/3] Sealed self-authoring / learning adjacent contracts
"%PY%" -m pytest -q ^
  tests/test_phase12c_blueprint_draft_materialization.py ^
  tests/test_phase13b_behavior_reliability_promotion_policy.py ^
  tests/test_phase13c_reusable_behavior_asset_promotion.py ^
  tests/test_phase13d_learned_behavior_reuse_product_gate.py
if errorlevel 1 goto :fail

echo [3/3] Architecture guard
"%PY%" main.py architecture-guard --root .
if errorlevel 1 goto :fail

echo.
echo [OK] Phase 14A focused validation passed
pause
exit /b 0

:fail
echo.
echo [FAILED] Phase 14A focused validation failed
pause
exit /b 1
