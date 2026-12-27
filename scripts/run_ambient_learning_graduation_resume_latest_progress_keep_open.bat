@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori Ambient Learning Graduation Resume Latest Durable Progress
echo ================================================================================================================
echo [INFO] Reuses only examiner-proven Ambient recurrence + exact grounded GR2 receipt, then preserves exact durable approved DR4 / matching HD12B arm when present.
echo [INFO] No Ambient session, grounding, review, Blueprint, Runner, input, verification, or admission action is synthesized by this BAT.
echo.
call "%~dp0run_ambient_learning_graduation_exam_keep_open.bat" --resume-latest-progress %*
exit /b %ERRORLEVEL%
