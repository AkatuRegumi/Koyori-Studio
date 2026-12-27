@echo off
REM Automation Studio local regression keep-open wrapper v2.21.0
setlocal EnableExtensions
cd /d "%~dp0.."
call "%~dp0local_regression_latest.bat" %*
set "RC=%ERRORLEVEL%"
echo.
echo Local regression finished with exit code %RC%.
echo Press any key to close this window...
pause >nul
exit /b %RC%
