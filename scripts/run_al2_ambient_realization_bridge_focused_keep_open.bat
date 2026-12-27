@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori AL2 Ambient Realization Bridge + Explicit Human Primitive Correction
echo ================================================================================================================
echo [INFO] Focused validator only. This BAT does NOT start Ambient Learning, capture a target, execute a Blueprint,
echo [INFO] submit RuntimePlan, run the Runner, dispatch input, or admit a learned capability.
echo [INFO] It validates pure-Ambient GR2 provenance -^> source-neutral realization candidate -^> explicit human
echo [INFO] primitive correction -^> existing NodeSpec/ParamSpec mapping -^> NORMAL Saved Blueprint draft -^> existing DR4 review.
echo [INFO] Ambient never infers causal keyboard/mouse input from visual state transitions.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

".venv\Scripts\python.exe" -m pytest -q ^
  tests\test_al2_ambient_realization_bridge.py ^
  tests\test_gr2_ambient_pattern_human_review_bridge.py ^
  tests\test_hd9c_supervised_typed_semantic_transition_proposal.py ^
  tests\test_hd12a_resident_learned_capability_lifecycle.py ^
  tests\test_hd12b_resident_learned_capability_grounding_verification.py ^
  tests\test_dr1_action_realization_seam.py ^
  tests\test_dr2_demonstration_generic_primitive_mapping.py ^
  tests\test_dr4_human_review_correction_provenance.py ^
  tests\test_hd12bc_resident_local_control_cli_product_surface.py ^
  tests\test_hd12c_release_contract.py ^
  tests\test_hd12b_release_contract.py ^
  tests\test_al1_ambient_learning_product_surface.py ^
  tests\test_v4334_release_contract.py ^
  tests\test_current_project_status_identity_shape.py ^
  tests\test_release_contract_version_decoupling_guard.py
if errorlevel 1 (
  echo.
  echo [FAIL] AL2 Ambient Realization focused validation failed.
  pause
  exit /b 1
)

echo.
echo [OK] AL2 Ambient Realization focused validation passed.
echo [NEXT] Run run_ambient_learning_graduation_exam_keep_open.bat for the combined deferred AL1 live gate + G2 product acceptance.
echo [NEXT] G2 is the first live gate for this candidate; one Full Local Regression is due only after G2 passes.
pause
exit /b 0
