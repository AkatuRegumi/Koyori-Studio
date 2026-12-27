@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -B -m tools.rescue_deck_exam
if errorlevel 1 pause
