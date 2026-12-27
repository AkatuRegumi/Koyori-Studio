@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "CANDIDATE_ROOT=examples\visual_target_click_product_closure_v4332_hotfix9\root.blueprint_v2.json"
set "TARGET_REPORT=runs\latest\visual_target_click_product_surface_ground_truth.json"
set "TARGET_TITLE=Automation Studio Visual Target Click Closure Surface"

rem Qt tests use the headless platform only during the focused pytest stage.
rem The real external surface and the product UI must use the native Windows platform.
set "QT_QPA_PLATFORM=offscreen"

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo Automation Studio V4.332.0 Hotfix9 - Visual Target Click Product Closure Candidate Hotfix3
echo ======================================================================================

echo [1/5] Compile/import sanity
"%PY%" -m compileall -q ^
  automation_studio\canonical_application_run_service.py ^
  automation_studio\visual_target_click_product_surface.py ^
  automation_studio\visual_target_click_module_authoring.py ^
  automation_studio\dependency_closed_blueprint_clipboard.py ^
  automation_studio\selected_graph_subblueprint_authoring.py
if errorlevel 1 goto :failed

echo [2/5] Focused authoring, hierarchy, budget and candidate tests
"%PY%" -m pytest -q ^
  tests\test_visual_target_click_product_closure_candidate.py ^
  tests\test_v4332_hotfix8_saved_blueprint_live_execution_resolution.py ^
  tests\test_visual_target_click_composite_authoring.py ^
  tests\test_visual_target_click_composite_authoring_qt.py ^
  tests\test_dependency_closed_blueprint_clipboard.py ^
  tests\test_dependency_closed_blueprint_clipboard_qt.py ^
  tests\test_selected_graph_subblueprint_authoring.py ^
  tests\test_selected_graph_subblueprint_authoring_qt.py ^
  tests\test_hierarchical_typed_resource_composition.py ^
  tests\test_hierarchical_typed_resource_composition_qt.py ^
  tests\test_hierarchical_execution_budget_and_cycle_closure.py
if errorlevel 1 goto :failed

rem PySide6/Qt no longer bundles a fonts directory. The offscreen test plugin may print
rem a non-fatal QFontDatabase warning; normal Windows GUI runs use system fonts.
set "QT_QPA_PLATFORM="

echo [3/5] Architecture guards
"%PY%" -c "from automation_studio.architecture_guard import guard_source_tree; r=guard_source_tree('.'); print('[OK] architecture guard passed' if r.ok else '\n'.join(i.format() for i in r.issues)); raise SystemExit(0 if r.ok else 1)"
if errorlevel 1 goto :failed
"%PY%" -m automation_studio.release_contract_version_decoupling_guard
if errorlevel 1 goto :failed

echo [4/5] Launch and verify one clean external pixel-only target surface
if not exist "runs\latest" mkdir "runs\latest"

rem Multiple surfaces with the same exact WindowBinding would correctly fail closed as ambiguous.
rem Stop here instead of launching a duplicate and producing a misleading materialization failure.
"%PY%" -c "from automation_studio.services.window_service import WindowService; title='%TARGET_TITLE%'; matches=[w for w in WindowService().list_windows(include_noise=True) if w.title == title]; print('[OK] no stale target surface is open' if not matches else '[ERROR] close the existing target surface before retrying: count=' + str(len(matches))); raise SystemExit(0 if not matches else 2)"
if errorlevel 1 goto :stale_target

if exist "%TARGET_REPORT%" del /q "%TARGET_REPORT%"
start "Visual Target Click Closure Surface" "%PY%" -m automation_studio.visual_target_click_product_surface --report "%TARGET_REPORT%"

rem Wait for the same generic WindowBinding resolver used by product materialization.
rem This prevents the user from reaching Run before the HWND/client geometry is actually ready.
"%PY%" -c "from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window; from automation_studio.services.window_service import WindowService; from automation_studio.capture_source_registry import resolve_window_target; title='%TARGET_TITLE%'; wait_for_toy_window(title, 15.0); info=resolve_window_target(WindowService(), {'title_match': {'mode': 'exact', 'value': title}, 'window_class': '', 'process_executable': 'python.exe'}); print('[OK] target surface ready: ' + info.title + ' ' + info.hwnd_hex + ' client=' + str(info.client_rect.width) + 'x' + str(info.client_rect.height))"
if errorlevel 1 goto :target_failed

if not exist "%TARGET_REPORT%" (
  echo [ERROR] Target surface window exists but its ground-truth file was not initialized.
  goto :target_failed
)

echo [5/5] Launch the normal product UI with the exact Saved Blueprint root
if not exist "%CANDIDATE_ROOT%" (
  echo [ERROR] Candidate root is missing: %CANDIDATE_ROOT%
  goto :failed
)
start "Automation Studio Visual Target Click Product Gate" "%PY%" -m automation_studio.ui_qt.app --project "%CANDIDATE_ROOT%"

echo.
echo [OK] Focused validation passed.
echo [OK] The exact target surface was resolved through the production WindowBinding rules.
echo [OK] A new Automation Studio window was launched with this explicit active document:
echo      %CANDIDATE_ROOT%
echo.
echo [IMPORTANT] Use the newly launched window titled:
echo             Automation Studio V4.332.0 - Visual Target Click Product Closure

echo [NEXT] Enable real test mode in that window and use its normal Qt Run button.
echo [EXPECT] The external surface reaches 2 / 2 and turns cyan.
echo [EVIDENCE] Upload the run diagnostics plus:
echo            %TARGET_REPORT%
goto :end

:stale_target
echo.
echo [FAILED] An older Visual Target Click Closure Surface is still open.
echo Close every window titled "%TARGET_TITLE%" and run this BAT again.
goto :end

:target_failed
echo.
echo [FAILED] The external target did not become a uniquely resolvable native window.
echo Do not press Run. Close any partial target window and retry this BAT.
goto :end

:failed
echo.
echo [FAILED] Visual Target Click Product Closure focused validation failed.

:end
pause
endlocal
