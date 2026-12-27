# V4.100.0 Current Release Markers
# - current_baseline=V4.100.0
# - last_updated_version=V4.100.0
# - previous_baseline=V4.99.3 sealed by user-side parallel local regression
# - first_readonly_real_smoke_v4100_readonly_artifact_metadata_replay_loop_milestone_projection_output=True
# - v4100_readonly_artifact_metadata_replay_loop_milestone_projection_output_ready=True
# - current_safety_domain=readonly_artifact_metadata_replay_loop_milestone_projection_output
# - focused_version_budget_used=1/1
# - primary_state_delta=materialize_offline_readonly_replay_packet_projection_from_v4993_readonly_replay_candidate_and_close_v488_v499_milestone
# - metadata_only=True
# - readonly_replay_candidate_source_consumed=True
# - replay_packet_projection_declared=True
# - replay_packet_projection_written=True
# - replay_packet_ready=True
# - readonly_artifact_metadata_replay_loop_milestone_closed=True
# - v488_to_v499_readonly_artifact_metadata_replay_loop_milestone_closed=True
# - next_boundary_decision_declared=True
# - recommended_next_phase=V4.101.0 artifact replay packet to replay SceneState dry-run output candidate
# - screenshot_artifact_created=False
# - image_artifact_created=False
# - pixels_read=False
# - native_host_started=False
# - capture_host_started=False
# - wgc_dxgi_enabled=False
# - framelease_acquired=False
# - model_inference=False
# - live_framebus_publish=False
# - live_detectionbus_publish=False
# - scenestate_live_write=False
# - runner_hotpath_wired=False
# - real_input=False
# - requires_full_regression_now=True

# V4.49.3 Regression Performance Governance Addendum

Status: infra-only / validation-only addendum.  
APP_VERSION remains V4.49.3.  
Runtime / Runner / Blueprint v2 / RuntimePlan / NodeSpec / live-boundary behavior are unchanged.

## Purpose

The default full local regression remains the authoritative validation path. This addendum keeps the serial path intact while adding observability and an optional experimental parallel tier so the project can use high-core-count machines without weakening regression coverage.

The V4.49.3 timing summary showed the dominant sections were:

```text
PYTEST:        ~895s
DEBUG_RUN:     ~616s
DEBUG_COVERAGE:~523s
```

This addendum targets those sections without skipping tests, xfail-ing failures, suppressing assertions, or deleting DEBUG_COVERAGE.

## Serial full regression remains authoritative

Run the normal regression exactly as before:

```bat
local_regression_latest.bat
```

It still writes:

```text
runs/latest/local_regression_latest.log
runs/latest/local_regression_timing.tsv
```

It still runs the default serial pytest tier, DEBUG_RUN, DEBUG_COVERAGE, and the existing guards. The only serial-path additions are timing and slow-test profiling.

## Timing summary

`local_regression_latest.bat` records `START` / `FINISH` rows for each major section and prints a summary at the end:

```text
=== TIMING_SUMMARY ===
Local Regression Timing Summary
Top slow sections
Completed sections
```

Failure paths emit a partial timing summary before exiting.

## PYTEST parallel experimental tier

Run:

```bat
run_local_regression_parallel_experimental.bat
run_local_regression_parallel_experimental.bat 4
run_local_regression_parallel_experimental.bat 8
run_local_regression_parallel_experimental.bat 12
run_local_regression_parallel_experimental.bat 16
run_local_regression_parallel_experimental.bat auto
```

This delegates to:

```bat
local_regression_latest.bat parallel-experimental [workers]
```

It writes separate experimental artifacts:

```text
runs/latest/local_regression_parallel_latest.log
runs/latest/local_regression_parallel_timing.tsv
```

If `pytest-xdist` is available, pytest runs as:

```bat
python -m pytest -q -n <workers> --dist=loadfile --durations=80 --durations-min=0.5
```

If `pytest-xdist` is missing, the script prints a clear warning and falls back to serial pytest with the same slow-test profiling. The recommended first experimental worker values are 8 or 12 rather than maxing out all 13900K threads immediately.

## DEBUG_RUN parallel readiness

`main.py debug-run` now records per-command timing markers in the execution log:

```text
[TIMING_START] debug-step label='...'
[TIMING_FINISH] debug-step label='...' duration_ms=...
Debug run timing summary
```

`main.py regression-parallel-readiness` reads those timings and reports. The default serial full regression does not need to run this extra readiness report; the parallel experimental tier runs it after the serial DEBUG_RUN step:

```text
serial-only steps
parallel-candidate steps
top slow debug steps
workers requested / effective
```

Current status: DEBUG_RUN remains serial-only in the experimental full-regression tier because many steps share `examples/`, `runs/latest/`, and the single canonical execution log. A future parallel DEBUG_RUN may only be enabled after the demo commands are isolated into per-worker temp projects/output directories while preserving command-line, success marker, and meta-check verification.

## DEBUG_COVERAGE profiling and optimization

`debug-coverage --check --execution-log ...` now prints an execution-log timing summary when timing markers are present.

The checker keeps the same command and marker assertions, but it now normalizes the large execution log once and reuses that normalized text for command lookups. This is a performance optimization only; it does not remove any required command, success marker, normal/self-check count, or meta-check verification.

Current status: DEBUG_COVERAGE remains serial-only because it verifies one shared execution log and must preserve command line / success marker / meta-check marker checks. A future parallel coverage tier is blocked until there are independent per-worker logs and a deterministic merge verifier.

## Safety rules

- No skip / xfail / weakened assertions.
- No replacement of default full local regression.
- No Runtime / Runner / Blueprint v2 / RuntimePlan / NodeSpec changes.
- No live FrameBus / DetectionBus / SceneState / TargetLock / BehaviorTrace promotion.
- No Capture / NativeHost / WGC / DXGI / model inference / real input.
- If parallel mode exposes shared-state, order-dependent, or flaky behavior, fix isolation or mark that group serial-only. Do not bypass failures.

## V4.50.2 parallel experimental hotfix addendum

The first user-side `parallel-experimental` run with `pytest-xdist` installed exposed three non-xdist-safe groups and one historical living-doc assertion issue.

Root-cause handling:

```text
1. V4.50.1 living-doc assertion
   - Old test required the exact historical heading '# V4.50.1 Current Release Markers'.
   - Fixed to remain version-family durable while still checking the V4.50.1 marker payload.

2. Known serial-only pytest groups
   - tests/test_v4502_release_contract.py
   - tests/test_first_readonly_real_smoke_scenestate_entity_priority_dryrun.py
   - tests/test_detection_bus_monitor_wait_event_shadow_route_safety.py
   These are excluded from the xdist subset and run immediately afterward in a serial-only pytest subset.
   This is not a bypass: they still run and remain authoritative.

3. PYTEST failure timing / exit-code preservation
   - PYTEST now writes a FINISH timing row before failing.
   - The original PYTEST exit code is preserved before timing-summary commands run.
```

Parallel experimental remains optional. Default serial full local regression remains the authority.

## V4.50.2 parallel experimental hotfix addendum 2

The second user-side `parallel-experimental` run reduced the failure set but exposed three more xdist-unsafe files:

```text
tests/test_detection_bus_monitor_wait_event_controlled_route_feature_flag.py
tests/test_first_readonly_real_smoke_action_request_review_gate_dryrun.py
tests/test_first_readonly_real_smoke_framebus_shadow_snapshot_preview_surface_ui_adapter_contract.py
```

Root-cause handling:

```text
1. Expanded the serial-only pytest subset manifest.
2. Excluded these files from the xdist subset.
3. Kept them in the post-parallel serial pytest subset, so their assertions still run.
4. Fixed failure reporting to print a non-empty preserved exit code after timing-summary commands.
```

This remains validation-infra only. It does not change APP_VERSION, Runtime, Runner, Blueprint v2, RuntimePlan, NodeSpec, live boundary, Capture, model inference, or real input behavior.


## V4.50.2 Parallel Experimental Hotfix 3

Validation-infra-only update: after the third xdist probe, `tests/test_v43716_release_contract.py` and `tests/test_detection_bus_monitor_wait_event_dynamic_query_claim_ui_contract.py` were added to the parallel experimental serial-only pytest manifest. They remain fully executed after the xdist subset; no assertions are weakened and default serial full local regression remains authoritative.


## V4.50.2 Parallel Experimental Hotfix 4

Validation-infra-only update: after the fourth xdist probe, `tests/test_v4443_release_contract.py` and `tests/test_v43719_release_contract.py` were added to the parallel experimental serial-only pytest manifest. The default serial full local regression already passed and remains the authority. These tests are not skipped, xfailed, suppressed, or weakened; they are excluded from the xdist subset and executed in the post-parallel serial-only subset.

## V4.50.2 Parallel Experimental Hotfix 5

Validation-infra-only update: after the fifth xdist probe, `tests/test_v43911_release_contract.py` and `tests/test_v4401_release_contract.py` were added to the parallel experimental serial-only pytest manifest. The default serial full local regression already passed and remains the authority. These tests are not skipped, xfailed, suppressed, or weakened; they are excluded from the xdist subset and executed in the post-parallel serial-only subset.


### V4.50.2 Parallel Experimental Hotfix 6

Validation-infra-only update: after repeated xdist probes kept exposing new source-chain/order-dependent failures, the optional parallel experimental pytest tier switched from a whack-a-mole file list to a conservative pattern-based serial-only manifest. The xdist subset now ignores `tests/test_v*_release_contract.py`, `tests/test_first_readonly_real_smoke_*.py`, and `tests/test_detection_bus_monitor_wait_event_*.py`; those tests are then expanded and executed by `automation_studio.regression_parallel_pytest_serial` in the post-parallel serial-only subset. No assertions are weakened and default serial full local regression remains authoritative.
