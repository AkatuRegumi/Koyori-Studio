@echo off
setlocal
cd /d "%~dp0.."
set "PY=%~dp0..\.venv\Scripts\python.exe"

echo Automation Studio Phase 14B - Goal Authoring UI Product Workflow
echo ==============================================================================

if not exist "%PY%" (
  echo [FAILED] Project virtual environment not found: %PY%
  echo [ACTION] Run setup_environment_keep_open.bat first.
  pause
  exit /b 1
)

"%PY%" -m pytest --version >nul 2>nul
if errorlevel 1 (
  echo [FAILED] pytest is missing from the project virtual environment: %PY%
  echo [ACTION] Repair the project .venv before continuing.
  pause
  exit /b 1
)

echo [1/4] Phase 14B Goal authoring service + Qt workbench integration
"%PY%" -m pytest -q tests/test_phase14b_goal_authoring_ui_product_workflow.py tests/test_phase14a_self_authoring_ui_readiness_workbench.py
if errorlevel 1 goto :failed

echo [2/4] Sealed self-authoring / reuse adjacent contracts
"%PY%" -m pytest -q tests/test_phase12b_capability_discovery_composition_proposal.py tests/test_phase12c_blueprint_draft_materialization.py tests/test_phase13c_reusable_behavior_asset_promotion.py tests/test_phase13d_learned_behavior_reuse_product_gate.py
if errorlevel 1 goto :failed

echo [3/4] Document / canonical authoring integration
"%PY%" -m pytest -q tests/test_blueprint_document_model.py tests/test_v4304_canonical_subblueprint_instance.py tests/test_v4309_canonical_authoring_contract_closure.py
if errorlevel 1 goto :failed

echo [4/4] Architecture guard
"%PY%" main.py architecture-guard
if errorlevel 1 goto :failed

echo.
echo [OK] Phase 14B focused validation passed
pause
exit /b 0

:failed
echo.
echo [FAILED] Phase 14B focused validation failed
pause
exit /b 1
