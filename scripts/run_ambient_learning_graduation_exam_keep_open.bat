@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori Ambient Learning Graduation Exam
echo ================================================================================================================
echo [INFO] G2 acceptance: deferred AL1 live idle/allowlist gate + three independent Ambient sessions + recurrence + human review + AL2 realization + existing canonical verification/admission.
echo [INFO] Examiner owns only a harmless external target and read-only aggregate Resident status reads.
echo [INFO] Examiner never starts/stops Ambient Learning, submits grounding/review/admission, authors a Blueprint, invokes Runner, or sends Koyori input.
echo [INFO] HOTFIX8: stage-aware resume preserves exact approved Ambient DR4 and exact matching HD12B arm; no counter-delta replay requirement.
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: %PY%
  pause
  exit /b 1
)

echo [INFO] Preflight 1/3: AL1 + AL2 product closure...
"%PY%" -m pytest -q tests\test_al1_ambient_learning_product_surface.py tests\test_al2_ambient_realization_bridge.py tests\test_koyori_desktop_shell_c_grounding_review.py
if errorlevel 1 goto :preflight_fail

echo [INFO] Preflight 2/3: existing DR4/DR5 + HD12 verification/admission compatibility...
"%PY%" -m pytest -q tests\test_dr4_human_review_correction_provenance.py tests\test_dr5_canonical_verification_admission_integration.py tests\test_hd12b_resident_learned_capability_grounding_verification.py
if errorlevel 1 goto :preflight_fail

echo [INFO] Preflight 3/3: independent Ambient Graduation examiner + architecture guards...
"%PY%" -m pytest -q tests\test_ambient_learning_graduation_exam.py tests\test_v4334_release_contract.py tests\test_release_contract_version_decoupling_guard.py
if errorlevel 1 goto :preflight_fail
echo.
echo [INFO] Starting interactive independent Ambient Learning Graduation exam...
"%PY%" tools\ambient_learning_graduation_exam.py --project-root "%CD%" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo [FAIL] AMBIENT LEARNING GRADUATION EXAM FAILED. exit=%RC%
  pause
  exit /b %RC%
)

echo [OK] AMBIENT LEARNING GRADUATION EXAM PASSED
echo [NEXT] Run one Full Local Regression to seal the AL chapter.
pause
exit /b 0

:preflight_fail
echo.
echo [FAIL] Ambient Graduation preflight failed
pause
exit /b 1
