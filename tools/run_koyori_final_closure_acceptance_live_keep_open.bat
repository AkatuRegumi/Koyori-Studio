@echo off
setlocal EnableExtensions
cd /d "%~dp0\.."
set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] Project .venv Python not found.
  pause
  exit /b 2
)

echo Koyori - Final Product Closure Acceptance Live Exam
echo [IMPORTANT] Keep the normal Resident product process healthy before continuing.
echo [IMPORTANT] Use ordinary Conversation / guided review surfaces only; do not enter internal ids, paths or JSON.
echo [PREFLIGHT] Checking the normal Resident typed control plane...
call "%~dp0..\scripts\koyori_resident_ctl.bat" health >nul 2>nul
if errorlevel 1 (
  echo [BLOCKED] Koyori Resident product process is not RUNNING or its typed control endpoint is unavailable.
  echo [ACTION] In another terminal, start the normal Resident first:
  echo          .\scripts\start_koyori_resident_background.bat
  echo [ACTION] Then open ordinary Conversation when the live exam asks you to teach/reuse:
  echo          .\scripts\start_koyori_resident_conversation_keep_open.bat
  echo [INFO] No closure evidence was consumed; this is a prerequisite block before the examiner starts.
  pause
  exit /b 3
)
echo [OK] Resident typed control plane is healthy.
"%PYTHON%" -B tools\koyori_final_closure_acceptance_exam.py
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo [ERROR] Final live acceptance failed: %RC%.
  pause
  exit /b %RC%
)
echo [OK] Final live acceptance completed.
pause
exit /b 0
