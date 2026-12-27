@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -B -m tools.goal_switch_exam
if errorlevel 1 pause
