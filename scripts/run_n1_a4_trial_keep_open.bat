@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -m tools.n1_a4_dungeon_host %*
) else (
  echo [ERROR] Koyori's .venv was not found. Run setup_qt_keep_open.bat first.
)
if errorlevel 1 echo [ERROR] Dungeon Trial exited with an error.
pause
endlocal
