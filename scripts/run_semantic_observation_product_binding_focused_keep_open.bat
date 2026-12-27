@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori Semantic Observation Product Binding
echo ================================================================================
echo [INFO] Focused validator only. No real desktop input, Canonical Blueprint execution, HD evidence submission, or Graduation Exam action is issued by this BAT.
echo [INFO] Validates normal Saved Blueprint semantic declaration, Resident read-only materialization, provenance-bearing SceneState, armed pre-input fail-closed admission, and detachable Shell configuration surface.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

".venv\Scripts\python.exe" -m pytest -q ^
  tests\test_semantic_observation_product_binding.py ^
  tests\test_maintenance_perception_composition_and_negative_evidence.py ^
  tests\test_maintenance_unknown_freshness_contract.py ^
  tests\test_hd12b_resident_learned_capability_grounding_verification.py ^
  tests\test_phase15e_resident_environment_observation_context.py ^
  tests\test_phase15a_canonical_sequential_run_safety_foundation.py ^
  tests\test_koyori_desktop_shell_human_demonstration_graduation_control_suite.py ^
  tests\test_hd12bc_resident_local_control_cli_product_surface.py
if errorlevel 1 (
  echo.
  echo [FAIL] Semantic Observation Product Binding focused validation failed.
  pause
  exit /b 1
)

echo.
echo [OK] Semantic Observation Product Binding focused validation passed.
echo [NEXT] Keep HD12B real Graduation paused until the packaged candidate is installed and a fresh SceneState is inspected from the explicitly selected semantic Observation Saved Blueprint.
pause
exit /b 0
