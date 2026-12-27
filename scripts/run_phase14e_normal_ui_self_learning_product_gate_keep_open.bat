@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY=%~dp0..\.venv\Scripts\python.exe"
set "TARGET_REPORT=runs\latest\phase14e_self_learning_surface_report.json"
set "WORKING_SEED=runs\latest\phase14e_ui_environment_seed.blueprint_v2.json"
set "TRAINING_BLUEPRINT=runs\latest\phase14e_ui_self_authored_training.blueprint_v2.json"
set "REUSE_BLUEPRINT=runs\latest\phase14e_ui_learned_reuse_parent.blueprint_v2.json"
set "PREP_REPORT=runs\latest\phase14e_normal_ui_self_learning_preparation.json"
set "VERIFY_REPORT=runs\latest\phase14e_normal_ui_self_learning_verification.json"
set "TARGET_TITLE=Automation Studio Phase 14E Normal UI Self-Learning Surface"
set "AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY=%CD%\config\phase11c_live_local_qwen_goal_model_provider_registry.json"
set "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT=%CD%\runs\latest\phase14e_behavior_learning"
set "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT=%CD%\runs\latest\phase14e_learned_library"

if not exist "%PY%" (
  echo [FAILED] Project virtual environment not found: %PY%
  echo [ACTION] Run setup_environment_keep_open.bat first.
  pause
  exit /b 1
)
"%PY%" -m pytest --version >nul 2>&1
if errorlevel 1 (
  echo [FAILED] pytest is missing from the project virtual environment.
  echo [ACTION] Repair the project .venv; do not fall back to system Python.
  pause
  exit /b 1
)

set "QT_QPA_PLATFORM=offscreen"
echo Automation Studio Phase 14E - Normal UI End-to-End Self-Learning Product Gate
echo =================================================================================
echo.
echo [1/5] Phase 14A/B/C/D/E UI workflow focused validation
"%PY%" -m pytest -q ^
  tests\test_phase14a_self_authoring_ui_readiness_workbench.py ^
  tests\test_phase14b_goal_authoring_ui_product_workflow.py ^
  tests\test_phase14c_environment_seed_ui_product_closure.py ^
  tests\test_phase14d_learning_promotion_ui_and_learned_library.py ^
  tests\test_phase14e_normal_ui_self_learning_product_gate.py
if errorlevel 1 goto :failed

echo [2/5] Sealed self-authoring / learning / reuse adjacent contracts
"%PY%" -m pytest -q ^
  tests\test_phase12b_capability_discovery_composition_proposal.py ^
  tests\test_phase12c_blueprint_draft_materialization.py ^
  tests\test_v4332_phase12d_real_self_authoring_product_gate.py ^
  tests\test_phase13a_behavior_learning_evidence.py ^
  tests\test_phase13b_behavior_reliability_promotion_policy.py ^
  tests\test_phase13c_reusable_behavior_asset_promotion.py ^
  tests\test_phase13d_learned_behavior_reuse_product_gate.py
if errorlevel 1 goto :failed

echo [3/5] Document / canonical authoring integration
"%PY%" -m pytest -q tests\test_blueprint_document_model.py tests\test_v4304_canonical_subblueprint_instance.py tests\test_v4309_canonical_authoring_contract_closure.py
if errorlevel 1 goto :failed

echo [4/5] Architecture guard
"%PY%" main.py architecture-guard
if errorlevel 1 goto :failed

set "QT_QPA_PLATFORM="
echo [5/5] Local Qwen / WGC / final UI gate readiness
if not exist "%AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%" goto :missing_registry
if not exist "native\capture_host_wgc_gpu\bin\Release\automation_capture_host_wgc_gpu.exe" goto :native_missing
"%PY%" -m automation_studio.phase14e_normal_ui_self_learning_product_gate --check
if errorlevel 1 goto :readiness_failed

if not exist "runs\latest" mkdir "runs\latest"
"%PY%" -c "from automation_studio.services.window_service import WindowService; title=r'%TARGET_TITLE%'; m=[w for w in WindowService().list_windows(include_noise=True) if w.title==title]; print('[OK] no stale Phase 14E surface is open' if not m else '[ERROR] close stale Phase 14E surface: count='+str(len(m))); raise SystemExit(0 if not m else 2)"
if errorlevel 1 goto :stale_target

for %%F in ("%TARGET_REPORT%" "%WORKING_SEED%" "%TRAINING_BLUEPRINT%" "%REUSE_BLUEPRINT%" "%PREP_REPORT%" "%VERIFY_REPORT%") do if exist %%F del /q %%F
if exist "%AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT%" rmdir /s /q "%AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT%"
if exist "%AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT%" rmdir /s /q "%AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT%"

"%PY%" -m automation_studio.phase14e_normal_ui_self_learning_product_gate --prepare
if errorlevel 1 goto :prepare_failed

start "Phase 14E Self-Learning Surface" "%PY%" -m automation_studio.phase14e_self_learning_surface --report "%TARGET_REPORT%"
"%PY%" -c "from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window; from automation_studio.services.window_service import WindowService; from automation_studio.capture_source_registry import resolve_window_target; title=r'%TARGET_TITLE%'; wait_for_toy_window(title,15.0); info=resolve_window_target(WindowService(), {'title_match': {'mode':'exact','value':title}, 'window_class':'', 'process_executable':'python.exe'}); print('[OK] Phase 14E target ready: '+info.title+' '+info.hwnd_hex+' client='+str(info.client_rect.width)+'x'+str(info.client_rect.height))"
if errorlevel 1 goto :target_failed
if not exist "%TARGET_REPORT%" goto :target_failed

start "Automation Studio Phase 14E Normal UI Gate" "%PY%" -m automation_studio.ui_qt.app --project "%WORKING_SEED%"

echo.
"%PY%" -m automation_studio.phase14e_normal_ui_self_learning_product_gate --manual
goto :end

:missing_registry
echo [BLOCKED] Local Qwen provider registry missing: %AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%
goto :end
:native_missing
echo [BLOCKED] Native WGC host missing. Build the existing native host first.
goto :end
:readiness_failed
echo [BLOCKED] Phase 14E readiness failed. Confirm Ollama qwen2.5:7b-instruct and native WGC.
goto :end
:stale_target
echo [BLOCKED] A stale Phase 14E target surface is already open. Close it and retry.
goto :end
:prepare_failed
echo [FAILED] Phase 14E gate preparation failed. No UI run should be attempted.
goto :end
:target_failed
echo [BLOCKED] Phase 14E target did not become uniquely resolvable.
goto :end
:failed
set "QT_QPA_PLATFORM="
echo.
echo [FAILED] Phase 14E focused validation failed. Do not start the live gate.
:end
echo.
pause
endlocal
