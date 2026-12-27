@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "PYTHON_EXE=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

if "%~1"=="" goto :usage
"%PYTHON_EXE%" -m automation_studio.layer5h_real_model_roundtrip_review "%~1"
set RC=%ERRORLEVEL%
pause
exit /b %RC%

:usage
echo Usage:
echo   %~nx0 "D:\path\to\AnnotationProject"
echo.
echo Loads the latest completed DRAFT ModelResource from Layer 5H and opens the existing Layer 5E review UI.
pause
exit /b 2
