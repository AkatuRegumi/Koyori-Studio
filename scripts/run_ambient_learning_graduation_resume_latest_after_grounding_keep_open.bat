@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori Ambient Learning Graduation Resume After Grounding
echo ================================================================================================================
echo [INFO] Reuses only a prior examiner-proven three-session recurrence whose exact Ambient GR2 request already has a grounded durable receipt.
echo [INFO] No Ambient session, grounding, review, Blueprint, Runner, input, verification, or admission action is synthesized by this BAT.
echo.
call "%~dp0run_ambient_learning_graduation_exam_keep_open.bat" --resume-latest-after-grounding %*
exit /b %ERRORLEVEL%
