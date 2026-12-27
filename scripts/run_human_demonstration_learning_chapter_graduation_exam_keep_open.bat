@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori Human Demonstration Learning Chapter Graduation Exam
echo ================================================================================================================
echo [INFO] Independent chapter acceptance. The examiner owns only a harmless external Win32 target and after-the-fact checks.
echo [INFO] The examiner does NOT submit demonstrations, HD packets/IDs, grounding/review/admission decisions, fresh goals, Saved Blueprints, RuntimePlans, Runner work, or input.
echo [INFO] Scene A: normal human teaching + normal explicit grounding/verification/admission into LearnedBehaviorLibrary.
echo [INFO] Restart gate: Resident process identity must change while durable learned Library membership survives.
echo [INFO] Scene B: changed-layout/visual target; a fresh ordinary Goal must reuse the learned capability through the normal SA1/SA2/SC4/canonical path.
echo [INFO] Negative lookalike: precondition/applicability is already satisfied; the learned action must NOT execute.
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [FAIL] Project Python environment not found: %PY%
  pause
  exit /b 1
)

echo [INFO] Running examiner-only focused preflight...
"%PY%" -m pytest -q tests\test_human_demonstration_learning_chapter_graduation_exam.py
if errorlevel 1 (
  echo.
  echo [FAIL] Graduation-exam preflight failed
  pause
  exit /b 1
)

echo.
echo [INFO] Starting interactive independent graduation exam...
"%PY%" tools\human_demonstration_learning_chapter_graduation_exam.py --project-root "%CD%"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [FAIL] HUMAN DEMONSTRATION LEARNING CHAPTER GRADUATION EXAM FAILED. exit=%RC%
  pause
  exit /b %RC%
)

echo [OK] HUMAN DEMONSTRATION LEARNING CHAPTER GRADUATION EXAM PASSED
pause
endlocal
