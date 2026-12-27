@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "TRAINING_PY=%AUTOMATION_STUDIO_TRAINING_PYTHON%"
if "%TRAINING_PY%"=="" set "TRAINING_PY=%CD%\.venv-training\Scripts\python.exe"

echo Automation Studio / Koyori Layer 5H Real Training Environment Check
echo ==============================================================================
echo Training Python: %TRAINING_PY%
echo.
if not exist "%TRAINING_PY%" (
  echo [PENDING] Separate training Python environment not found.
  echo This does not affect the deterministic Layer 5H product gate.
  echo Expected default: .venv-training\Scripts\python.exe
  pause
  exit /b 2
)

echo NVIDIA driver visibility:
where nvidia-smi >nul 2>nul
if errorlevel 1 (
  echo   nvidia-smi: NOT FOUND
) else (
  nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
)
echo.

"%TRAINING_PY%" -c "import json, os, platform, struct, torch, ultralytics, polars as pl; pl.DataFrame({'probe':[1]}).write_csv(); print(json.dumps({'ultralytics':ultralytics.__version__,'torch':torch.__version__,'torch_cuda_runtime':torch.version.cuda,'polars':pl.__version__,'platform_machine':platform.machine(),'pointer_bits':struct.calcsize('P')*8,'processor_architecture':os.environ.get('PROCESSOR_ARCHITECTURE',''),'processor_architew6432':os.environ.get('PROCESSOR_ARCHITEW6432',''),'cuda_available':torch.cuda.is_available(),'cuda_device_count':torch.cuda.device_count(),'device_name':torch.cuda.get_device_name(0) if torch.cuda.is_available() else ''}, ensure_ascii=False, indent=2))"
if errorlevel 1 (
  echo.
  echo [PENDING] Ultralytics/Torch/Polars training environment is not runtime-importable.
  echo Rerun setup_layer5h_ultralytics_training_env_keep_open.bat to repair the isolated dependency stack.
  pause
  exit /b 2
)

"%TRAINING_PY%" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 4)"
if errorlevel 1 (
  echo.
  echo [PENDING] Torch is importable but CUDA is unavailable in this training environment.
  echo The default Layer 5H real training command uses device=0 and is NOT GPU-ready yet.
  echo Rerun setup_layer5h_ultralytics_training_env_keep_open.bat to install the explicit CUDA wheel.
  pause
  exit /b 4
)

echo.
echo [OK] Real local Ultralytics training environment is GPU-ready.
pause
exit /b 0
