@echo off
setlocal
cd /d "%~dp0.."
chcp 65001 >nul

echo Automation Studio / Koyori Product Window Target Binding Consolidation - WB7
echo ========================================================================================
echo [INFO] Final chapter product validator. This BAT WILL launch/close self-owned local Win32 App A/App B windows and perform real read-only MSS window capture.
echo [INFO] It does NOT send real mouse/keyboard input, does NOT submit Human Demonstration evidence, does NOT approve Graduation, and does NOT launch arbitrary external applications.
echo [INFO] Validates bind A ^> capture A; foreground B ^> still capture A; close A ^> unavailable/no capture/no input; relaunch A ^> same durable profile/new HWND/new generation; second indistinguishable A ^> ambiguity fail-closed.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Missing project .venv\Scripts\python.exe
  pause
  exit /b 2
)

set "PY=.venv\Scripts\python.exe"

%PY% -m pytest -q ^
  tests\test_product_window_target_binding_wb7.py ^
  tests\test_product_window_target_binding_wb7_windows_fixture_hotfix.py ^
  tests\test_product_window_target_binding_titleless_visible_selection.py ^
  tests\test_product_window_target_binding_wb6.py ^
  tests\test_product_window_target_binding_wb5.py ^
  tests\test_product_window_target_binding_wb4.py ^
  tests\test_cognition_recovery_multihop_product_closure.py ^
  tests\test_product_window_target_binding_wb3.py ^
  tests\test_product_window_target_binding_wb2.py ^
  tests\test_product_window_target_binding_wb1.py ^
  tests\test_semantic_observation_product_binding.py ^
  tests\test_maintenance_perception_composition_and_negative_evidence.py ^
  tests\test_maintenance_unknown_freshness_contract.py ^
  tests\test_phase15e_resident_environment_observation_context.py ^
  tests\test_v4246_generic_capture_source_window_binding.py ^
  tests\test_v4249_generic_input_product.py ^
  tests\test_v4250_external_bounded_input.py ^
  tests\test_v4315_p10_authorable_verified_action_product_path.py ^
  tests\test_v4316_p1a_canonical_bound_target_real_closure.py
if errorlevel 1 (
  echo.
  echo [FAIL] Product Window Target Binding WB7 source/focused validation failed.
  pause
  exit /b 1
)

echo.
echo [INFO] Source gate passed. Starting real Windows two-application product validation...
%PY% tools\product_window_target_binding_wb7_real_product_validation.py
if errorlevel 1 (
  echo.
  echo [FAIL] Product Window Target Binding WB7 real product validation failed.
  echo [INFO] Report: runs\latest\product_window_target_binding_wb7\latest_report.json
  pause
  exit /b 1
)

echo.
%PY% -c "from automation_studio.architecture_guard import guard_source_tree; r=guard_source_tree('.'); print('[OK] architecture guard passed' if r.ok else '\n'.join(i.format() for i in r.issues)); raise SystemExit(0 if r.ok else 1)"
if errorlevel 1 (
  echo.
  echo [FAIL] Architecture guard failed after WB7 product validation.
  pause
  exit /b 1
)

echo.
echo [OK] Product Window Target Binding WB7 real product validation passed.
echo [INFO] Human Demonstration Graduation remains paused; this BAT did not touch the current Arm or HD evidence.
echo [NEXT] Run Full Local Regression to seal the Product Window Target Binding Consolidation chapter. After regression PASS, return to fresh semantic CLOSED-state proof against the correct bound target, then resume HD12B.
pause
exit /b 0
