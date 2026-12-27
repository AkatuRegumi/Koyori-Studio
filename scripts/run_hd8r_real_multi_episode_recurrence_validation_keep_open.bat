@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori HD8R REAL Multi-Episode Recurrence Evidence Validation
echo ==============================================================================================
echo [INFO] HD8A-HD8C focused evidence contracts are accepted. HD8R is their first REAL independent multi-Episode gate.
echo [INFO] The launcher asks for three separate supervised HD5 human demonstrations, then reuses the accepted HD6 -^> HD7 -^> HD8A -^> HD8B -^> HD8C tools.
echo [INFO] Repeat the same broad demonstration intent each time but vary timing and mouse path naturally; do NOT copy an Episode or only change its id.
echo [INFO] REAL recurrence evidence must be observed, but recurrence is NOT semantic identity, causal meaning, Capability truth, or Registry truth.
echo [INFO] HD8R creates no Capture/input authority and no second Runner: no semantic naming, causal attribution, Capability candidate, Registry, Blueprint, RuntimePlan, Runner, or input dispatch.
echo [INFO] Recovery: pass --resume-hd8b-report ^<committed report^> to reuse the exact three already-recorded Episodes after a downstream HD8C failure.
echo.

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [INFO] Running HD8R harness boundary and accepted HD8 focused source gate...
"%PY%" -m pytest -q ^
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
  echo [FAIL] HD8R focused source gate failed
  pause
  exit /b 1
)

echo.
echo [OK] HD8R focused source gate passed. Starting REAL independent multi-Episode validation now...
"%PY%" tools\hd8r_real_multi_episode_recurrence_validation.py --project-root . --episode-count 3 %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo [FAIL] HD8R REAL multi-Episode recurrence validation did not pass. exit=%RC%
  echo [INFO] A no-recurrence result is evidence, not permission to weaken HD8A/HD8B/HD8C semantics.
  pause
  exit /b %RC%
)

echo.
echo [OK] HD8R REAL multi-Episode recurrence evidence validation passed
pause
endlocal
