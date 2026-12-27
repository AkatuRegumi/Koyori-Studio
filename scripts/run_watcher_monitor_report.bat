@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
set "PYTHON_EXE=.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" set "PYTHON_EXE=python"

if not exist runs\latest mkdir runs\latest

%PYTHON_EXE% main.py watcher-monitor-report --seed-demo --check --print
exit /b %ERRORLEVEL%
