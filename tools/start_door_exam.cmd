@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -B -m tools.door_exam
pause
