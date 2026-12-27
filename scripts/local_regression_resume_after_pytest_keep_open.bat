@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
call "%~dp0local_regression_latest.bat" resume-after-pytest %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] Local regression continuation passed
) else (
    echo [FAILED] Local regression continuation exit=%RC%
)
echo Log: runs\latest\local_regression_resume_after_pytest.log
echo.
echo Press any key to close this window...
pause >nul
exit /b %RC%
