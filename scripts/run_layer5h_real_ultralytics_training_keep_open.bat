@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "PRODUCT_PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PRODUCT_PY%" set "PRODUCT_PY=python"

if "%~1"=="" (
  echo Usage:
  echo   run_layer5h_real_ultralytics_training_keep_open.bat "D:\path\to\AnnotationProject" [epochs]
  echo.
  echo The separate .venv-training environment must be ready first.
  pause
  exit /b 2
)
set "EPOCHS=%~2"
if "%EPOCHS%"=="" set "EPOCHS=20"

echo Automation Studio / Koyori Layer 5H REAL Ultralytics Training
echo ==============================================================================
echo Project: %~1
echo Epochs: %EPOCHS%
echo Base architecture: yolo26n.yaml ^(train from scratch; no pretrained .pt required^)
echo Smoke isolation: workers=0, AMP=OFF, torch.compile=OFF, pretrained=OFF.
echo Runtime model approval remains DRAFT after training.
echo.

"%PRODUCT_PY%" -m automation_studio.layer5h_real_ultralytics_training "%~1" --epochs %EPOCHS% --base-model yolo26n.yaml --device 0 --workers 0
if errorlevel 1 goto :fail

echo.
echo [OK] Real local training completed and produced a DRAFT ModelResource candidate.
pause
exit /b 0

:fail
echo.
echo [FAILED] Real local Ultralytics training did not complete.
pause
exit /b 1
