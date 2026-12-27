@echo off
chcp 65001 >nul 2>&1
REM Automation Studio Local Torture Suite keep-open wrapper v0.1
setlocal EnableExtensions
cd /d "%~dp0.."
call "%~dp0local_torture_test.bat" %*
set "RC=%ERRORLEVEL%"
echo.
echo Local torture test finished with exit code %RC%.
echo Press any key to close this window...
pause >nul
exit /b %RC%
