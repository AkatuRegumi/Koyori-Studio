@echo off
setlocal EnableExtensions

REM Optional experimental local regression tier.
REM Usage:
REM   run_local_regression_parallel_experimental.bat
REM   run_local_regression_parallel_experimental.bat 8
REM   run_local_regression_parallel_experimental.bat 12
REM   run_local_regression_parallel_experimental.bat 16
REM   run_local_regression_parallel_experimental.bat 24
REM   run_local_regression_parallel_experimental.bat auto
REM
REM This does not replace the default authoritative full local regression.
REM It writes separate experimental artifacts:
REM   runs\latest\local_regression_parallel_latest.log
REM   runs\latest\local_regression_parallel_timing.tsv
REM
REM Default experimental worker count is 8 to avoid overloading Windows I/O.

set "WORKERS=%~1"
if "%WORKERS%"=="" set "WORKERS=8"

call "%~dp0local_regression_latest.bat" parallel-experimental %WORKERS%
exit /b %ERRORLEVEL%
