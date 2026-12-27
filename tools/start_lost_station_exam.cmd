@echo off
cd /d "%~dp0.."
".venv\Scripts\python.exe" -B -m tools.lost_station_exam
if errorlevel 1 pause
