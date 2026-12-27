@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul 2>&1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PY=%~dp0..\.venv\Scripts\python.exe"
set "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT=%CD%\runs\latest\phase14e_behavior_learning"
set "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT=%CD%\runs\latest\phase14e_learned_library"

if not exist "%PY%" (
  echo [FAILED] Project virtual environment not found: %PY%
  pause
  exit /b 1
)

echo Automation Studio Phase 14E - Normal UI Self-Learning Product Gate Verification
echo ==============================================================================
"%PY%" -m automation_studio.phase14e_normal_ui_self_learning_product_gate --verify
if errorlevel 1 goto :failed

echo.
echo [OK] Phase 14E normal-UI self-learning product gate passed.
echo The normal UI completed Goal authoring -^> real runs -^> learning -^> explicit Promotion -^> indexed reuse -^> normal Qt/unique Runner.
goto :end

:failed
echo.
echo [FAILED] Phase 14E verification did not pass. Keep runs\latest artifacts for diagnosis.
:end
echo.
pause
endlocal
