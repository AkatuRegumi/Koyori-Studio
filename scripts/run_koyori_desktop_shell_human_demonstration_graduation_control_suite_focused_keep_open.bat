@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori Desktop Shell Human Demonstration Graduation Control Suite
echo =========================================================================================
echo [INFO] Focused validator only. No demonstration, grounding, admission, Blueprint run, or input is submitted by this BAT.
echo [INFO] This validates the detachable human product surface, existing HD12 product ingress, semantic reuse, and version-decoupling guards.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

".venv\Scripts\python.exe" -m pytest -q tests\test_koyori_desktop_shell_human_demonstration_graduation_control_suite.py tests\test_koyori_desktop_shell_a.py tests\test_koyori_desktop_shell_b_manual_learning.py tests\test_koyori_desktop_shell_b_hotfix1_live_learning_feedback.py tests\test_koyori_desktop_shell_c_grounding_review.py tests\test_ls2_resident_learning_orchestration.py tests\test_ls3_learning_evidence_projection_orchestration.py tests\test_human_demonstration_learning_chapter_graduation_exam.py tests\test_gr1_grounding_review_product_ingress.py tests\test_hd12a_resident_learned_capability_lifecycle.py tests\test_hd12b_resident_learned_capability_grounding_verification.py tests\test_hd12c_resident_learned_capability_admission_installation.py tests\test_sa1_cognition_semantic_composition_activation.py tests\test_sa2_semantic_composition_cognition_final_admission.py tests\test_sc4_proposal_existing_composition_product_closure.py tests\test_graduation_hotfix8_preverification_authoring_contract.py tests\test_graduation_hotfix9_launcher_and_shutdown_fallback.py
if errorlevel 1 (
  echo.
  echo [FAIL] Koyori Human Demonstration Graduation Control Suite focused validation failed.
  pause
  exit /b 1
)

echo.
echo [OK] Koyori Human Demonstration Graduation Control Suite focused validation passed.
echo [NEXT] Exit the old Desktop Shell from tray, start Koyori once, then rerun the Graduation Exam from Scene A.
pause
exit /b 0
