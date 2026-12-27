@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY=%CD%\config\phase11c_live_local_qwen_goal_model_provider_registry.json"

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo Automation Studio / Koyori Phase 18B Live Local Advisor Gate - Bounded Typed Correction Hotfix4
echo =============================================================================================
echo [INFO] No physical desktop input is issued by this launcher.
echo [INFO] If the local Ollama API is not already reachable, this launcher will start the already-installed Ollama backend with "ollama serve" and wait boundedly for readiness.
echo [INFO] It never installs Ollama and never downloads/pulls a model automatically.
echo [INFO] Normal Self-Authoring is forced to a bounded unresolved result first.
echo [INFO] Exactly one bounded provider-host Advisor consultation is made; if the model violates the typed response contract, the same isolated worker may use at most one correction turn.
echo [INFO] Hotfix4 never normalizes malformed model output: one bounded correction turn is allowed, then the strict parent Typed Advisor boundary validates again fail-closed.
echo [INFO] Qwen is advisory-only: no Blueprint mutation, RuntimePlan, Runner, input, shell, tools or Strategy Memory authority.
echo [INFO] Advice returns as untrusted typed context to the SAME Phase16 replanner, then normal Saved Blueprint v2 / compiler / canonical unique Runner.
echo [INFO] The validation planner is deterministic so this gate isolates the real local Advisor boundary rather than retesting free-form planning variance.
echo.

if not exist "%AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%" goto :missing_registry

if not exist "tools\phase18b_ensure_local_ollama.py" goto :missing_bootstrap

echo [1/6] Ensuring local Ollama backend...
"%PY%" tools\phase18b_ensure_local_ollama.py --wait-seconds 20
if errorlevel 1 goto :ollama_start_failed

echo.
echo [2/6] Phase 18B local Advisor readiness...
"%PY%" -m automation_studio.phase18b_live_local_advisor_gate --check
if errorlevel 1 goto :readiness_failed

echo.
echo [3/6] Running one live local Qwen typed Advisor consultation...
"%PY%" -m automation_studio.phase18b_live_local_advisor_gate
if errorlevel 1 goto :live_failed

echo.
echo [4/6] Running Phase18B focused gate plus Phase18A/Phase16/Resident adjacency guards...
"%PY%" -m pytest -q ^
  tests\test_phase18b_local_ollama_bootstrap.py ^
  tests\test_phase18b_live_local_advisor_gate.py ^
  tests\test_phase18a_typed_advisor_escalation_and_advisory_replanning.py ^
  tests\test_phase16c_bounded_capability_gap_replanning.py ^
  tests\test_phase16d_generalized_multi_stage_self_authoring_product_gate.py ^
  tests\test_phase16e_resident_generalized_multi_stage_goal_product_closure.py ^
  tests\test_phase15d_resident_request_goal_inbox.py ^
  tests\test_resident_product_r5b_vision_consultation_conversation.py ^
  tests\test_resident_product_r5c_grounded_consultation_quality.py
if errorlevel 1 goto :focused_failed

echo.
echo [5/6] Running Phase11C bounded provider-host adjacency in a fresh pytest process...
"%PY%" -m pytest -q tests\test_v4332_phase11c_bounded_goal_model_provider_host.py
if errorlevel 1 goto :focused_failed

echo.
echo [6/6] Architecture guard...
"%PY%" -m automation_studio.architecture_guard
if errorlevel 1 goto :focused_failed

echo.
echo [OK] Ollama lifecycle: the launcher only starts it when the API is unreachable and intentionally leaves it running for later local-model use.

echo.
echo [OK] Phase 18B live local Advisor gate passed.
echo [OK] Real local Qwen advised once through the bounded host; Koyori revalidated/replanned and completed through the canonical unique Runner.
echo [INFO] Report: runs\latest\phase18b_live_local_advisor\phase18b_live_local_advisor_report.json
pause
exit /b 0

:missing_registry
echo [BLOCKED] Bundled local provider registry missing:
echo           %AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY%
pause
exit /b 3

:missing_bootstrap
echo [BLOCKED] Ollama bootstrap helper missing:
echo           tools\phase18b_ensure_local_ollama.py
pause
exit /b 3

:ollama_start_failed
echo.
echo [BLOCKED] Ollama API is unreachable and automatic backend start failed.
echo [INFO] Confirm Ollama is installed. No installer or model download is performed automatically.
pause
exit /b 2

:readiness_failed
echo.
echo [BLOCKED] Local Advisor readiness failed after Ollama startup.
echo [INFO] Most commonly this now means qwen2.5:7b-instruct is not installed/registered, rather than Ollama simply being closed.
pause
exit /b 2

:live_failed
echo.
echo [FAIL] Phase 18B live local Advisor consultation failed.
echo Upload runs\latest\phase18b_live_local_advisor\phase18b_live_local_advisor_report.json for diagnosis.
pause
exit /b 1

:focused_failed
echo.
echo [FAIL] Phase 18B focused/adjacency gate failed.
pause
exit /b 1
