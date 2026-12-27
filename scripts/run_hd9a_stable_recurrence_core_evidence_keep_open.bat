@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori HD9A Stable Recurrence Core Evidence
echo ================================================================================================
echo [INFO] HD8 cross-Episode alignment / recurrence evidence is accepted. HD9A prepares the first compact exact-signature recurrence cores for supervised semantic grounding review.
echo [INFO] A core requires the same bounded HD7 transition-support signature in at least three independent Episodes and exact cross-Episode pair evidence.
echo [INFO] Multiple same-signature hypotheses inside one Episode remain explicit alternatives; HD9A does not pick a hidden identity.
echo [INFO] Compatible-only or mixed-signature recurrence remains residual evidence and is never promoted into a stable core.
echo [INFO] Signature recurrence is NOT semantic identity. No semantic naming/effect, causal attribution, Capability boundary/candidate, Registry, Blueprint, RuntimePlan, Runner, Capture, or input authority.
echo.

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [INFO] Running HD9A focused source gate over the accepted HD1-HD8R chain...
"%PY%" -m pytest -q ^
  tests/test_hd9a_stable_recurrence_core_evidence.py ^
  tests/test_hd8r_real_multi_episode_recurrence_validation.py ^
  tests/test_hd8c_cross_episode_recurrence_consolidation_evidence.py ^
  tests/test_hd8b_cross_episode_recurrent_pattern_evidence.py ^
  tests/test_hd8_cross_episode_alignment_evidence.py ^
  tests/test_hd7_semantic_transition_hypothesis.py ^
  tests/test_hd6_human_demonstration_segment_visual_transition_evidence.py ^
  tests/test_hd5_human_demonstration_visual_anchor_evidence.py ^
  tests/test_hd5_real_visual_anchor_evidence_smoke_foundation.py ^
  tests/test_hd4_human_demonstration_segment_transition_evidence.py ^
  tests/test_hd3_demonstration_episode_segmentation.py ^
  tests/test_hd1_human_demonstration_episode_evidence.py ^
  tests/test_hd2_supervised_human_demonstration_recording_session.py ^
  tests/test_current_project_status_identity_shape.py ^
  tests/test_v4332_release_contract.py

if errorlevel 1 (
  echo.
  echo [FAIL] HD9A focused source gate failed
  pause
  exit /b 1
)

if "%~1"=="" goto SOURCE_ONLY

echo.
echo [INFO] Focused source gate passed. Projecting one committed HD8C report into HD9A stable recurrence-core evidence...
"%PY%" tools\hd9a_human_demonstration_stable_recurrence_core_evidence.py --project-root . %*
if errorlevel 1 (
  echo.
  echo [FAIL] HD9A explicit stable recurrence-core projection failed
  pause
  exit /b 1
)

goto DONE

:SOURCE_ONLY
echo.
echo [OK] HD9A focused source gate passed.
echo [INFO] No committed HD8C projection was requested.
echo [INFO] To project the latest real HD8C evidence, run: --report runs\latest\hd8c_cross_episode_recurrence_consolidation_evidence\latest_report.json

:DONE
echo.
echo [OK] HD9A stable recurrence-core evidence gate passed
pause
endlocal
