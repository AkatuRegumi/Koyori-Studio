@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -B -m tools.rl_base_live_exam
if errorlevel 1 pause
