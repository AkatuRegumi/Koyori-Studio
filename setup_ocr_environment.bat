@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" tools\setup_ocr_environment.py
set "CODE=%ERRORLEVEL%"
echo.
echo OCR environment setup finished with exit code %CODE%.
pause
exit /b %CODE%
