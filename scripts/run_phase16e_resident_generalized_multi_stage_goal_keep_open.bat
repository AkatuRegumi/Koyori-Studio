@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY=%CD%\config\phase11c_live_local_qwen_goal_model_provider_registry.json"

set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

echo Automation Studio / Koyori Phase 16E Resident Generalized Multi-stage Goal Gate
echo ==============================================================================
echo Focused source proof first, then local Ollama/Qwen readiness, then the real
echo Resident CRUISE -^> explicit GENERALIZED_MULTI_STAGE Goal -^> Saved Blueprint
echo -^> ResidentApplicationHost -^> CanonicalApplicationRunService -^> unique Runner
echo -^> terminal cleanup -^> fresh CRUISE resume product gate.
echo No model output becomes RuntimePlan and no test-specific Runner is used.
echo.

if not exist "%AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%" goto :missing_registry

"%PYTHON_EXE%" -m compileall -q automation_studio provider_workers
if errorlevel 1 goto :fail

"%PYTHON_EXE%" -m pytest -q ^
  tests/test_phase16e_resident_generalized_multi_stage_goal_product_closure.py ^
  tests/test_phase16e_local_qwen_multistage_provider_worker.py ^
  tests/test_phase16d_generalized_multi_stage_self_authoring_product_gate.py ^
  tests/test_phase15d_resident_request_goal_inbox.py ^
  tests/test_resident_product_r5d_native_gpu_active_transition.py ^
  tests/test_phase15e_resident_environment_observation_context.py ^
  tests/test_v4332_phase11c_live_local_qwen_goal_model_gate.py
if errorlevel 1 goto :fail

echo.
echo [READINESS] Local Ollama/Qwen and bounded provider registry...
"%PYTHON_EXE%" -m automation_studio.phase16e_resident_generalized_multi_stage_goal_gate --check --print
if errorlevel 1 goto :readiness_fail

echo.
echo [LIVE] Running real Resident generalized multi-stage Goal closure through local Qwen...
"%PYTHON_EXE%" -m automation_studio.phase16e_resident_generalized_multi_stage_goal_gate --real-live --print
if errorlevel 1 goto :fail

echo.
echo [OK] Phase 16E Resident Generalized Multi-stage Goal product validation passed.
echo Report: runs\latest\phase16e_resident_generalized_multi_stage_goal\phase16e_resident_generalized_multi_stage_goal_gate.json
pause
exit /b 0

:missing_registry
echo [BLOCKED] Bundled local provider registry was not found.
echo Expected: %AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%
pause
exit /b 3

:readiness_fail
echo.
echo [BLOCKED] Phase 16E local Ollama/Qwen readiness did not pass.
echo Confirm Ollama is running and qwen2.5:7b-instruct is installed.
pause
exit /b 3

:fail
echo.
echo [FAILED] Phase 16E Resident Generalized Multi-stage Goal validation did not complete.
echo Upload runs\latest\phase16e_resident_generalized_multi_stage_goal\phase16e_resident_generalized_multi_stage_goal_gate.json for diagnosis.
pause
exit /b 1
