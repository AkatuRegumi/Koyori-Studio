@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori HD5 First REAL Supervised Visual-Anchor Evidence Smoke
echo ====================================================================================
echo [INFO] REAL HUMAN INPUT smoke. This launcher does NOT generate keyboard or mouse input.
echo [INFO] HD5 reuses the existing Resident observation/capture lifetime and records one durable paired visual artifact per fresh SceneState anchor.
echo [INFO] It proves exact SceneState/frame identity and durable provenance only; pixels are NOT semantic state or capability truth.
echo [INFO] No second capture producer, capability induction, Registry mutation, Blueprint, RuntimePlan, Runner, or input dispatch.
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [FAIL] Project Python environment not found: .venv\Scripts\python.exe
  pause
  exit /b 1
)

echo [INFO] Running HD5 non-interactive foundation gate...
".venv\Scripts\python.exe" -m pytest -q ^
  tests\test_hd5_human_demonstration_visual_anchor_evidence.py ^
  tests\test_hd5_real_visual_anchor_evidence_smoke_foundation.py ^
  tests\test_hd2_supervised_human_demonstration_recording_session.py ^
  tests\test_hd2_real_human_demonstration_smoke_foundation.py ^
  tests\test_hd4_human_demonstration_segment_transition_evidence.py ^
  tests\test_current_project_status_identity_shape.py ^
  tests\test_v4332_release_contract.py
if errorlevel 1 (
  echo.
  echo [FAIL] HD5 visual-anchor foundation gate failed
  pause
  exit /b 1
)

echo.
".venv\Scripts\python.exe" tools\hd5_real_visual_anchor_evidence_smoke.py --project-root "%CD%"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
  echo [FAIL] HD5 first REAL visual-anchor evidence smoke did not pass. exit=%RC%
  pause
  exit /b %RC%
)

echo [OK] HD5 first REAL visual-anchor evidence smoke passed
pause
endlocal
