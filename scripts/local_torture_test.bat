@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0.."

REM Automation Studio Local Torture Suite v0.1
REM Usage:
REM   local_torture_test.bat quick [seed]
REM   local_torture_test.bat full [seed]
REM   local_torture_test.bat soak [seed]
REM   local_torture_test.bat ui|runtime|fault|smoke [seed]

set "PY=.venv\Scripts\python.exe"
set "PROFILE=%~1"
set "SEED=%~2"
set "QT_ARGS="

if not exist "%PY%" (
    echo [FAILED] Python not found: %PY%
    exit /b 1
)

if not defined PROFILE (
    echo.
    echo Automation Studio Local Torture Suite
    echo ======================================
    echo 1. Quick  - 日常压力测试，约 3-15 分钟
    echo 2. Full   - 完整压力测试，约 20-90 分钟
    echo 3. Soak   - 通宵耐久测试，约 4-12 小时
    echo 4. UI     - Qt 工作区 Monkey Test
    echo 5. Runtime- RuntimePlan 重复运行压力
    echo 6. Fault  - 故障注入矩阵
    echo 7. Smoke  - 快速验证测试套件入口
    echo.
    set /p "CHOICE=请选择 [1-7，默认 1]: "
    if not defined CHOICE set "CHOICE=1"
    if "!CHOICE!"=="1" set "PROFILE=quick"
    if "!CHOICE!"=="2" set "PROFILE=full"
    if "!CHOICE!"=="3" set "PROFILE=soak"
    if "!CHOICE!"=="4" set "PROFILE=ui"
    if "!CHOICE!"=="5" set "PROFILE=runtime"
    if "!CHOICE!"=="6" set "PROFILE=fault"
    if "!CHOICE!"=="7" set "PROFILE=smoke"
    if not defined PROFILE (
        echo [WARN] 无效选项：!CHOICE!，已回退到 Quick。
        set "PROFILE=quick"
    )
)

if not defined SEED set "SEED=20260614"
if /I "%PROFILE%"=="quick" set "QT_ARGS=--require-qt"
if /I "%PROFILE%"=="full" set "QT_ARGS=--require-qt"
if /I "%PROFILE%"=="soak" set "QT_ARGS=--require-qt"
if /I "%PROFILE%"=="ui" set "QT_ARGS=--require-qt"
if /I "%PROFILE%"=="runtime" set "QT_ARGS=--no-qt"
if /I "%PROFILE%"=="fault" set "QT_ARGS=--no-qt"
if /I "%PROFILE%"=="smoke" set "QT_ARGS=--no-qt"

set "OUT=runs\latest\torture"
if not exist "%OUT%" mkdir "%OUT%"

echo.
echo [INFO] PYTHON_EXE=%PY%
"%PY%" --version
echo [INFO] PROFILE=%PROFILE%
echo [INFO] SEED=%SEED%
echo [INFO] OUTPUT=%OUT%
echo.
echo [STEP] start Local Torture Suite
"%PY%" -m automation_studio.torture_suite --profile "%PROFILE%" --seed "%SEED%" %QT_ARGS% --check --print --output-dir "%OUT%"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo [FAILED] Local Torture Suite exit=%RC%
    echo Replay with the same seed: local_torture_test.bat %PROFILE% %SEED%
    exit /b %RC%
)

echo.
echo [OK] Local Torture Suite passed
 echo Report: %OUT%\torture_test_report.txt
 echo Replay seed: %SEED%
exit /b 0
