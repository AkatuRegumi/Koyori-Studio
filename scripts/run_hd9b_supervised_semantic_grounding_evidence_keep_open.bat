@echo off
setlocal
cd /d "%~dp0.."

echo Automation Studio / Koyori HD9B Supervised Semantic Grounding Evidence
echo ====================================================================================================
echo [INFO] HD9A exact-signature recurrence cores are accepted as grounding-review candidates only.
echo [INFO] HD9B may record explicit HUMAN-authored semantic words bound to an exact HD9A projection/core/signature.
echo [INFO] Human words are evidence, NOT verified semantic truth; HD9B never invents or model-infers labels/effects.
echo [INFO] Every stable core must be explicitly grounded, rejected, or deferred; within-Episode member ambiguity stays unresolved.
echo [INFO] No causal attribution, typed semantic effect/precondition truth, Capability boundary/candidate, Registry, Blueprint, RuntimePlan, Runner, Capture, or input authority.
echo.

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [INFO] Running HD9B focused source gate over the accepted HD1-HD9A chain...
"%PY%" -m pytest -q ^
  tests/test_hd9b_supervised_semantic_grounding_evidence.py ^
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
  echo [FAIL] HD9B focused source gate failed
  pause
  exit /b 1
)

if "%~1"=="" goto SOURCE_ONLY

echo.
echo [INFO] Focused source gate passed. Preparing or consuming explicit supervised human semantic-grounding review...
"%PY%" tools\hd9b_human_demonstration_supervised_semantic_grounding_evidence.py --project-root . %*
if errorlevel 1 (
  echo.
  echo [FAIL] HD9B supervised semantic grounding evidence step failed
  pause
  exit /b 1
)

goto DONE

:SOURCE_ONLY
echo.
echo [OK] HD9B focused source gate passed.
echo [INFO] No committed HD9A projection was requested.
echo [INFO] Prepare the latest REAL grounding review with:
echo        --report runs\latest\hd9a_stable_recurrence_core_evidence\latest_report.json

echo.
echo [INFO] After editing the generated review template and setting human_review_completed=true, rerun with:
echo        --report runs\latest\hd9a_stable_recurrence_core_evidence\latest_report.json --review runs\latest\hd9b_supervised_semantic_grounding_evidence\latest_review_template.json

:DONE
echo.
echo [OK] HD9B supervised semantic grounding evidence gate passed
pause
endlocal
