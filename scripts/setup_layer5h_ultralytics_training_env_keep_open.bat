@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "BASE_PY=%CD%\.venv\Scripts\python.exe"
if not exist "%BASE_PY%" set "BASE_PY=python"
set "TRAINING_ENV=%CD%\.venv-training"
set "TRAINING_PY=%TRAINING_ENV%\Scripts\python.exe"
set "TORCH_INDEX_URL=%AUTOMATION_STUDIO_TORCH_INDEX_URL%"
set "TORCH_BUILD=cpu"
set "POLARS_VERSION=1.42.1"

where nvidia-smi >nul 2>nul
if not errorlevel 1 (
  set "TORCH_BUILD=cu126"
  if "%TORCH_INDEX_URL%"=="" set "TORCH_INDEX_URL=https://download.pytorch.org/whl/cu126"
) else (
  if "%TORCH_INDEX_URL%"=="" set "TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu"
)

echo Automation Studio / Koyori OPTIONAL Ultralytics Training Environment Setup
echo ==============================================================================
echo This is separate from the product .venv and may download large Torch packages.
echo It is NOT run by regression or focused gates.
echo.
echo Torch build target: %TORCH_BUILD%
echo Torch wheel index: %TORCH_INDEX_URL%
if "%TORCH_BUILD%"=="cu126" (
  echo NVIDIA driver detected by nvidia-smi. Installing CUDA-enabled PyTorch wheels.
  nvidia-smi --query-gpu=name,driver_version --format=csv,noheader
) else (
  echo [WARN] nvidia-smi was not found. CPU-only PyTorch will be installed.
  echo        Real Layer 5H training with the default device=0 will remain unavailable.
)
echo.

if not exist "%TRAINING_PY%" (
  "%BASE_PY%" -m venv "%TRAINING_ENV%"
  if errorlevel 1 goto :fail
)

"%TRAINING_PY%" -m pip install --upgrade pip
if errorlevel 1 goto :fail

rem Always replace any stale CPU/GPU Torch mix with a matched wheel pair from one official index.
"%TRAINING_PY%" -m pip uninstall -y torch torchvision torchaudio >nul 2>nul
"%TRAINING_PY%" -m pip install --upgrade "torch==2.13.0" "torchvision==0.28.0" --index-url "%TORCH_INDEX_URL%"
if errorlevel 1 goto :fail

rem Install Ultralytics after Torch so pip reuses the already-satisfied explicit Torch build.
"%TRAINING_PY%" -m pip install --upgrade "ultralytics==8.4.104"
if errorlevel 1 goto :fail

rem Ultralytics uses Polars while serializing training results. Pin a tested non-yanked
rem Polars pair instead of allowing a moving latest runtime into the isolated trainer.
"%TRAINING_PY%" -m pip install --upgrade --force-reinstall "polars==%POLARS_VERSION%"
if errorlevel 1 goto :fail

"%TRAINING_PY%" -m pip check
if errorlevel 1 goto :fail

"%TRAINING_PY%" -c "import json, os, platform, struct, torch, ultralytics, polars as pl; pl.DataFrame({'probe':[1]}).write_csv(); print(json.dumps({'ultralytics':ultralytics.__version__,'torch':torch.__version__,'torch_cuda_runtime':torch.version.cuda,'polars':pl.__version__,'platform_machine':platform.machine(),'pointer_bits':struct.calcsize('P')*8,'processor_architecture':os.environ.get('PROCESSOR_ARCHITECTURE',''),'cuda_available':torch.cuda.is_available(),'cuda_device_count':torch.cuda.device_count(),'device_name':torch.cuda.get_device_name(0) if torch.cuda.is_available() else ''}, ensure_ascii=False, indent=2))"
if errorlevel 1 goto :dependency_fail

if "%TORCH_BUILD%"=="cu126" (
  "%TRAINING_PY%" -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 3)"
  if errorlevel 1 goto :gpu_fail
)

echo.
echo [OK] Optional training environment created.
echo Run check_layer5h_real_training_environment_keep_open.bat next.
pause
exit /b 0

:dependency_fail
echo.
echo [FAILED] The isolated training dependency stack is installed but not runtime-importable.
echo Polars is required by Ultralytics when saving training results.
echo Rerun this setup script; do not copy packages into the product .venv.
pause
exit /b 5

:gpu_fail
echo.
echo [FAILED] NVIDIA was detected, but the installed PyTorch build cannot access CUDA.
echo Check the NVIDIA driver, then rerun this setup script.
pause
exit /b 3

:fail
echo.
echo [FAILED] Optional training environment setup did not complete.
pause
exit /b 1
