@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0.."

echo Automation Studio / Koyori V4.340.0 LWX6 Hotfix15 Learning Workflow Section Closure / Normal-user Acceptance
echo ================================================================================================================
echo [INFO] LWX6 closes the Learning Workflow UX chapter with exact-subject, exact-lineage acceptance over existing LWX1 durable facts.
echo [INFO] The Windows graduation uses one fresh Human Demonstration target as the real shared-workflow end-to-end path; sealed AL1+AL2+G2 Ambient evidence is inherited without duplicate live re-graduation.
echo [INFO] The examiner never Grounds, authors/reviews a Blueprint, Arms/Runs verification, admits a capability, invokes Runner, or sends product input.
echo [INFO] After this graduation passes, run exactly one Full Local Regression sealing gate before CP1.
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: %PY%
  pause
  exit /b 1
)

echo [INFO] Gate 1/7: LWX6 exact-subject acceptance + Hotfix1-Hotfix15 closure repairs + release contract...
"%PY%" -m pytest -q tests\test_lwx6_learning_workflow_section_closure.py tests\test_lwx6_hotfix1_pending_review_coexistence.py tests\test_lwx6_hotfix2_fresh_pending_visibility.py tests\test_lwx6_hotfix3_per_source_pending_truncation.py tests\test_lwx6_hotfix4_viewport_and_manual_recurrence.py tests\test_v4340_release_contract.py tests\test_v4340_lwx6_hotfix1_release_contract.py tests\test_v4340_lwx6_hotfix2_release_contract.py tests\test_v4340_lwx6_hotfix3_release_contract.py tests\test_v4340_lwx6_hotfix4_release_contract.py tests\test_lwx6_hotfix5_workflow_evidence_summary_contract.py tests\test_v4340_lwx6_hotfix5_release_contract.py tests\test_lwx6_hotfix6_disposable_acceptance_workspace.py tests\test_v4340_lwx6_hotfix6_release_contract.py tests\test_lwx6_hotfix7_manual_grounded_support_closure.py tests\test_v4340_lwx6_hotfix7_release_contract.py tests\test_lwx6_hotfix8_behavior_signature_alignment_and_cleanup.py tests\test_v4340_lwx6_hotfix8_release_contract.py tests\test_lwx6_hotfix9_candidate_source_provenance.py tests\test_lwx6_hotfix9_final_source_set_freeze.py tests\test_v4340_lwx6_hotfix9_release_contract.py tests\test_lwx6_hotfix10_sealed_ambient_evidence_reuse.py tests\test_v4340_lwx6_hotfix10_release_contract.py tests\test_lwx6_hotfix11_manual_completion_control_input_boundary.py tests\test_v4340_lwx6_hotfix11_release_contract.py tests\test_dr2_demonstration_generic_primitive_mapping.py tests\test_v4340_lwx6_hotfix12_release_contract.py tests\test_lwx6_hotfix13_retryable_restart_gate.py tests\test_v4340_lwx6_hotfix13_release_contract.py tests\test_lwx6_windows_section_closure_launcher_encoding.py tests\test_lwx6_hotfix14_durable_verification_checkpoint.py tests\test_v4340_lwx6_hotfix14_release_contract.py tests\test_lwx6_hotfix15_verification_total_and_live_salvage.py tests\test_v4340_lwx6_hotfix15_release_contract.py
if errorlevel 1 goto :fail

echo [INFO] Gate 2/7: LWX1-LWX5 workflow projection/UI/form/orchestration/resume continuity...
"%PY%" -m pytest -q tests\test_lwx1_learning_workflow_projection.py tests\test_lwx2_learning_workflow_ui_model.py tests\test_lwx3_deterministic_prefill_structured_forms.py tests\test_lwx4_safe_mechanical_workflow_orchestration.py tests\test_lwx5_restart_resume_mutation_clarity.py
if errorlevel 1 goto :fail

echo [INFO] Gate 3/7: DR3/DR4/DR5 + HD12B/HD12C/HD10E authority adjacency remains unchanged...
"%PY%" -m pytest -q tests\test_dr3_product_reachable_normal_blueprint_draft_materialization.py tests\test_dr4_human_review_correction_provenance.py tests\test_dr5_canonical_verification_admission_integration.py tests\test_hd12b_resident_learned_capability_grounding_verification.py tests\test_hd12c_resident_learned_capability_admission_installation.py
if errorlevel 1 goto :fail

echo [INFO] Gate 4/7: normal Learning Workflow primary entry + Manual/Ambient product surface compatibility...
"%PY%" -m pytest -q tests\test_koyori_desktop_shell_a.py tests\test_koyori_desktop_shell_b_hotfix1_live_learning_feedback.py tests\test_koyori_desktop_shell_b_manual_learning.py tests\test_koyori_desktop_shell_c_grounding_review.py tests\test_koyori_desktop_shell_human_demonstration_graduation_control_suite.py tests\test_al2_ambient_realization_bridge.py
if errorlevel 1 goto :fail

echo [INFO] Gate 5/7: current identity, historical release forward-compat, version decoupling, immutable historical docs...
"%PY%" -m pytest -q tests\test_v4335_release_contract.py tests\test_v4336_release_contract.py tests\test_v4337_release_contract.py tests\test_v4338_release_contract.py tests\test_v4339_release_contract.py tests\test_current_project_status_identity_shape.py tests\test_release_contract_version_decoupling_guard.py tests\test_release_document_temporal_classification.py
if errorlevel 1 goto :fail

echo [INFO] Gate 6/7: changed Python compile sanity...
"%PY%" -m py_compile automation_studio\app_version.py automation_studio\current_release.py automation_studio\manual_learning_control_input.py automation_studio\human_demonstration_recording_session.py automation_studio\resident_learning_orchestration.py automation_studio\human_demonstration_primitive_mapper.py automation_studio\learning_workflow_acceptance.py automation_studio\learning_workflow_orchestration.py automation_studio\disposable_product_workspace.py automation_studio\koyori_desktop_shell.py automation_studio\koyori_desktop_shell_controller.py automation_studio\learning_workflow_ui_model.py tools\learning_workflow_ux_acceptance_target.py automation_studio\resident_learned_capability_grounding_verification.py automation_studio\learning_workflow_projection.py tools\learning_workflow_ux_graduation_exam.py tools\learning_workflow_ux_isolated_session.py tests\test_lwx6_learning_workflow_section_closure.py tests\test_lwx6_hotfix7_manual_grounded_support_closure.py tests\test_v4340_lwx6_hotfix7_release_contract.py tests\test_lwx6_hotfix8_behavior_signature_alignment_and_cleanup.py tests\test_v4340_lwx6_hotfix8_release_contract.py tests\test_lwx6_hotfix9_candidate_source_provenance.py tests\test_lwx6_hotfix9_final_source_set_freeze.py tests\test_v4340_lwx6_hotfix9_release_contract.py tests\test_lwx6_hotfix10_sealed_ambient_evidence_reuse.py tests\test_v4340_lwx6_hotfix10_release_contract.py tests\test_lwx6_hotfix11_manual_completion_control_input_boundary.py tests\test_v4340_lwx6_hotfix11_release_contract.py tests\test_dr2_demonstration_generic_primitive_mapping.py tests\test_v4340_lwx6_hotfix12_release_contract.py tests\test_lwx6_hotfix13_retryable_restart_gate.py tests\test_v4340_lwx6_hotfix13_release_contract.py tests\test_lwx6_windows_section_closure_launcher_encoding.py tests\test_lwx6_hotfix14_durable_verification_checkpoint.py tests\test_v4340_lwx6_hotfix14_release_contract.py tools\learning_workflow_ux_live_salvage.py tests\test_lwx6_hotfix15_verification_total_and_live_salvage.py tests\test_v4340_lwx6_hotfix15_release_contract.py tests\test_v4340_release_contract.py
if errorlevel 1 goto :fail

echo.
echo [INFO] Gate 7/7: WINDOWS NORMAL-USER GRADUATION.
echo [INFO] Gate 7 starts a fresh disposable normal-product workspace; normal learned data is not reused or mutated.
echo [INFO] If your normal Desktop Shell is open, the isolated-session launcher will ask you to close only the shell; the normal Resident/data stay untouched.
echo [INFO] The isolated workspace remains durable across the required fresh restart, then is deleted after PASS/FAIL.
echo [INFO] This gate follows the product-reported Manual recurrence batch size across THREE behavior-signature-aligned independently Grounded Manual cohorts, then completes Candidate Grounding, DR3/DR4, restart/resume, two explicit canonical verification runs, and Admission through the normal shared Learning Workflow. Ambient acquisition/GR2/realization is not duplicated here because AL1+AL2+G2 Ambient Graduation is already sealed; Gate 1/4 keeps its LWX projection/routing compatibility under regression.
echo [INFO] Use the Learning Control Center primary Learning Workflow tab; Inspector pages are only routed destinations.
echo.
"%PY%" tools\learning_workflow_ux_isolated_session.py --project-root "%CD%"
if errorlevel 1 goto :fail

echo.
echo [OK] V4.340.0 LWX6 Hotfix15 source gates + disposable normal-user graduation passed.
echo [NEXT] Run ONE sealing Full Local Regression now:
echo        .\local_regression_latest_keep_open.bat
echo [NEXT] Only after that Full Local Regression PASS is LWX SEALED; then continue to CP1 Koyori Activity Ledger.
pause
exit /b 0

:fail
echo.
echo [FAIL] V4.340.0 LWX6 Hotfix15 section closure did not pass. Do NOT run the sealing Full Local Regression and do NOT start CP1 yet.
pause
exit /b 1
