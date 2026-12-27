@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori Product Window Target Binding Consolidation - WB6
echo ========================================================================================
echo [INFO] Focused validator only. No real desktop input, process launch, Human Demonstration evidence submission, Graduation approval, or automatic Blueprint migration is issued by this BAT.
echo [INFO] Validates explicit one-way legacy Blueprint WindowBinding migration, compatibility-only legacy authoring, new product target_role defaults, migrated Semantic Observation asset, no hidden bidirectional target aliasing, and WB1-WB5/legacy Capture/Input compatibility.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

".venv\Scripts\python.exe" -m pytest -q ^
  tests\test_product_window_target_binding_wb6.py ^
  tests\test_product_window_target_binding_wb5.py ^
  tests\test_product_window_target_binding_wb4.py ^
  tests\test_product_window_target_binding_wb3.py ^
  tests\test_product_window_target_binding_wb2.py ^
  tests\test_product_window_target_binding_wb1.py ^
  tests\test_koyori_desktop_shell_a.py ^
  tests\test_koyori_desktop_shell_b_manual_learning.py ^
  tests\test_koyori_desktop_shell_b_hotfix1_live_learning_feedback.py ^
  tests\test_koyori_desktop_shell_c_grounding_review.py ^
  tests\test_koyori_desktop_shell_human_demonstration_graduation_control_suite.py ^
  tests\test_semantic_observation_product_binding.py ^
  tests\test_maintenance_perception_composition_and_negative_evidence.py ^
  tests\test_maintenance_unknown_freshness_contract.py ^
  tests\test_hd12b_resident_learned_capability_grounding_verification.py ^
  tests\test_phase15e_resident_environment_observation_context.py ^
  tests\test_phase15a_canonical_sequential_run_safety_foundation.py ^
  tests\test_hd12bc_resident_local_control_cli_product_surface.py ^
  tests\test_v4246_generic_capture_source_window_binding.py ^
  tests\test_v4249_generic_input_product.py ^
  tests\test_v4250_external_bounded_input.py ^
  tests\test_v4315_p10_authorable_verified_action_product_path.py ^
  tests\test_v4316_p1a_canonical_bound_target_real_closure.py ^
  tests\test_v4332_hotfix5_formal_resource_authoring_closure.py ^
  tests\test_v4332_hotfix6_guided_formal_resource_authoring.py ^
  tests\test_v4332_hotfix8_saved_blueprint_live_execution_resolution.py ^
  tests\test_v4332_hotfix9_formal_resource_stable_identity_and_reference_closure.py
if errorlevel 1 (
  echo.
  echo [FAIL] Product Window Target Binding WB6 focused validation failed.
  pause
  exit /b 1
)

echo.
echo [OK] Product Window Target Binding WB6 focused validation passed.
echo [NEXT] Keep Human Demonstration Graduation paused. Continue to WB7 two-application / relaunch / ambiguity product validation before returning to semantic CLOSED-state proof and HD12B.
pause
exit /b 0
