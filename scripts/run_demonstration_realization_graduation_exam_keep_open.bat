@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori Demonstration Realization Graduation Exam
echo ================================================================================================================
echo [INFO] Independent DR chapter acceptance. Examiner owns only a harmless external target and aggregate status reads.
echo [INFO] Scene A must use NORMAL Koyori surfaces: human demo -^> grounding -^> DR3 draft -^> DR4 approve -^> DR5 existing HD12B -^> existing HD10E.
echo [INFO] Examiner never authors/reviews/arms/submits/admit/runs anything for Koyori.
echo [INFO] Restart + changed-layout semantic reuse + negative already-satisfied no-op are required.
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: %PY%
  pause
  exit /b 1
)

echo [INFO] Preflight 1/4: DR1 + DR2...
"%PY%" -m pytest -q tests\test_dr1_action_realization_seam.py tests\test_dr2_demonstration_generic_primitive_mapping.py
if errorlevel 1 goto :preflight_fail

echo [INFO] Preflight 2/4: DR3 + DR4...
"%PY%" -m pytest -q tests\test_dr3_product_reachable_normal_blueprint_draft_materialization.py tests\test_dr4_human_review_correction_provenance.py
if errorlevel 1 goto :preflight_fail

echo [INFO] Preflight 3/4: DR5 integration...
"%PY%" -m pytest -q tests\test_dr5_canonical_verification_admission_integration.py
if errorlevel 1 goto :preflight_fail

echo [INFO] Preflight 4/4: independent DR Graduation examiner...
"%PY%" -m pytest -q tests\test_demonstration_realization_graduation_exam.py
if errorlevel 1 goto :preflight_fail

echo.
echo [INFO] Starting interactive independent DR Graduation exam...
"%PY%" tools\demonstration_realization_graduation_exam.py --project-root "%CD%" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [FAIL] DEMONSTRATION REALIZATION GRADUATION EXAM FAILED. exit=%RC%
  pause
  exit /b %RC%
)

echo [OK] DEMONSTRATION REALIZATION GRADUATION EXAM PASSED
pause
exit /b 0

:preflight_fail
echo.
echo [FAIL] DR Graduation preflight failed
pause
exit /b 1
