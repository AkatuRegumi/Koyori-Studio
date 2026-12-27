@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori Product Bounded Foreground Activation - REAL Windows Validation
echo ========================================================================================
echo [INFO] This validator launches/closes two self-owned local Win32 windows and changes foreground focus only.
echo [INFO] It does NOT send keyboard or mouse input, does NOT touch Human Demonstration evidence/Arm/Admission, and does NOT launch arbitrary external applications.
echo [INFO] Validates the shared product foreground activation helper against a background target HWND with an unrelated foreground fixture.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

set "PY=.venv\Scripts\python.exe"
echo [INFO] Running fixture ABI/ctypes compatibility source gate...
%PY% -m pytest -q tests\test_product_foreground_activation_fixture_compatibility.py tests\test_windows_foreground_activation_product.py
if errorlevel 1 (
  echo.
  echo [FAIL] Product bounded foreground activation fixture/source gate failed.
  pause
  exit /b 1
)
echo [OK] Fixture/source gate passed. Starting REAL self-owned two-window validation...
echo.
%PY% tools\product_foreground_activation_real_validation.py
if errorlevel 1 (
  echo.
  echo [FAIL] Product bounded foreground activation REAL validation failed.
  pause
  exit /b 1
)

echo.
echo [OK] Product bounded foreground activation REAL validation passed.
echo [NEXT] Keep the Graduation Arm unchanged. Reconfirm fresh CLOSED state, then submit the existing HD12B canonical verification exactly once.
pause
exit /b 0
