from __future__ import annotations

from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
    YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
)
from automation_studio.yolo_watcher_monitor_stability import (
    YOLO_WATCHER_MONITOR_STABILITY_MATRIX,
    run_yolo_watcher_monitor_stability_matrix,
    validate_yolo_watcher_monitor_stability,
)


def test_yolo_watcher_monitor_stability_matrix_passes() -> None:
    result = run_yolo_watcher_monitor_stability_matrix(cycles=12)
    assert result.ok is True
    assert validate_yolo_watcher_monitor_stability(result) == []
    assert result.contract == YOLO_WATCHER_MONITOR_STABILITY_MATRIX
    assert len(result.scenarios) == 10
    assert result.thread_delta == 0
    payload = result.to_dict()
    assert payload["runtime_contract"] == YOLO_WATCHER_MONITOR_STABILITY_CONTRACT
    assert payload["diagnostics_schema"] == YOLO_RUNTIME_DIAGNOSTICS_SCHEMA
    assert {item.name for item in result.scenarios} == {
        "runtime_gate_preflight_explained",
        "watcher_gate_preflight_explained",
        "model_path_preflight_explained",
        "hit_diagnostics_contract",
        "miss_diagnostics_are_explicit",
        "backend_failure_recovers_within_run",
        "backend_exception_isolated_and_recoverable",
        "cooperative_multi_poll_diagnostics_bounded",
        "stop_cancel_timeout_cleanup",
        "read_only_no_thread_or_input_expansion",
    }
