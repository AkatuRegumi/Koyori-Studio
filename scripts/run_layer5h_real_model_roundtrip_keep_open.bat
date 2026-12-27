@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

if "%~1"=="" goto :usage
set "PROJECT_ROOT=%~1"

echo Automation Studio / Koyori Layer 5H RC2 REAL Model Round-trip Smoke
echo ==============================================================================
echo Project: %PROJECT_ROOT%
echo Model: latest completed DRAFT ModelResource under runs\latest\layer5h_real_training
echo Inference: isolated .venv-training worker; confidence=0.01; no truth mutation.
echo.
"%PYTHON_EXE%" -m automation_studio.layer5h_real_model_roundtrip "%PROJECT_ROOT%" --confidence 0.01
set RC=%ERRORLEVEL%
echo.
if "%RC%"=="0" (
  echo [OK] Real model round-trip smoke passed.
) else (
  echo [FAILED] Real model round-trip smoke failed.
)
pause
exit /b %RC%

:usage
echo Usage:
echo   %~nx0 "D:\path\to\AnnotationProject"
echo.
echo Uses the latest completed training job from runs\latest\layer5h_real_training.
pause
exit /b 2
