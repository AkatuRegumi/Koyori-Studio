@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "TRAINING_PY=%AUTOMATION_STUDIO_TRAINING_PYTHON%"
if "%TRAINING_PY%"=="" set "TRAINING_PY=%CD%\.venv-training\Scripts\python.exe"
set "POLARS_VERSION=1.42.1"

echo Automation Studio / Koyori Layer 5H Polars Training Dependency Repair
echo ==============================================================================
echo Training Python: %TRAINING_PY%
echo Polars pin: %POLARS_VERSION%
echo This repairs only the isolated .venv-training dependency stack.
echo Torch/CUDA packages are not reinstalled.
echo.

if not exist "%TRAINING_PY%" (
  echo [FAILED] Training Python was not found.
  pause
  exit /b 2
)

"%TRAINING_PY%" -m pip uninstall -y polars polars-runtime-32 >nul 2>nul
"%TRAINING_PY%" -m pip install "polars==%POLARS_VERSION%"
if errorlevel 1 goto :fail

"%TRAINING_PY%" -m pip check
if errorlevel 1 goto :fail

"%TRAINING_PY%" -c "import json, os, platform, struct, polars as pl, torch, ultralytics; pl.DataFrame({'probe':[1]}).write_csv(); print(json.dumps({'polars':pl.__version__,'ultralytics':ultralytics.__version__,'torch':torch.__version__,'platform_machine':platform.machine(),'pointer_bits':struct.calcsize('P')*8,'processor_architecture':os.environ.get('PROCESSOR_ARCHITECTURE',''),'cuda_available':torch.cuda.is_available(),'device_name':torch.cuda.get_device_name(0) if torch.cuda.is_available() else ''}, ensure_ascii=False, indent=2))"
if errorlevel 1 goto :fail

echo.
echo [OK] Isolated training Polars dependency is runtime-importable.
echo Run check_layer5h_real_training_environment_keep_open.bat next.
pause
exit /b 0

:fail
echo.
echo [FAILED] Polars training dependency repair did not complete.
pause
exit /b 1
