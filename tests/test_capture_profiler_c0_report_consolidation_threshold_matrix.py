from __future__ import annotations

import json
from pathlib import Path

from automation_studio.capture_benchmark_profiler import REQUIRED_STAGE_NAMES
from automation_studio.capture_profiler_c0_report_consolidation_threshold_matrix import (
    CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT,
    CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_SCHEMA,
    render_capture_profiler_c0_report_consolidation_threshold_matrix,
    run_capture_profiler_c0_report_consolidation_threshold_matrix,
    validate_capture_profiler_c0_report_consolidation_threshold_matrix,
    write_capture_profiler_c0_report_consolidation_threshold_matrix,
)


def _payload() -> dict:
    payload = run_capture_profiler_c0_report_consolidation_threshold_matrix(self_test=True, iterations=3, seed=20260616)
    ok, errors = validate_capture_profiler_c0_report_consolidation_threshold_matrix(payload)
    assert ok, errors
    return payload


def test_capture_profiler_c0_report_consolidation_validates_renders_and_writes(tmp_path: Path) -> None:
    payload = _payload()
    assert payload["schema_version"] == CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_SCHEMA
    assert payload["contract"] == CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "capture_profiler_c0_report_consolidation_threshold_matrix_verified"
    rendered = render_capture_profiler_c0_report_consolidation_threshold_matrix(payload)
    assert "Baseline consolidation" in rendered
    assert "Threshold descriptors" in rendered
    json_path, text_path = write_capture_profiler_c0_report_consolidation_threshold_matrix(payload, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["contract"] == CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT
    assert "Case rollups" in text_path.read_text(encoding="utf-8")


def test_stage_baseline_matrix_consolidates_synthetic_cases_only() -> None:
    payload = _payload()
    summary = payload["stage_baseline_summary"]
    assert summary["cases"] >= 2
    assert summary["stage_names"] == len(REQUIRED_STAGE_NAMES)
    assert summary["baselines"] >= 2 * len(REQUIRED_STAGE_NAMES)
    assert summary["counts_positive"] == summary["baselines"]
    assert summary["nonnegative"] == summary["baselines"]
    assert summary["metadata_only"] == summary["baselines"]
    assert summary["real_capture"] == 0
    assert summary["threshold_enforced"] == 0


def test_threshold_descriptors_are_declared_but_not_enforced_or_release_blocking() -> None:
    payload = _payload()
    summary = payload["threshold_descriptor_summary"]
    assert summary["descriptors"] == len(REQUIRED_STAGE_NAMES)
    assert summary["declared"] == summary["descriptors"]
    assert summary["unit_ms"] == summary["descriptors"]
    assert summary["enforcement_enabled"] == 0
    assert summary["release_blocking"] == 0
    assert summary["real_capture_threshold_enabled"] == 0


def test_case_rollups_are_complete_and_metadata_only() -> None:
    payload = _payload()
    summary = payload["case_rollup_summary"]
    assert summary["cases"] >= 2
    assert summary["all_cases_stage_complete"] == summary["cases"]
    assert summary["all_cases_counts_positive"] == summary["cases"]
    assert summary["all_cases_nonnegative"] == summary["cases"]
    assert summary["metadata_only"] == summary["cases"]
    assert summary["real_capture"] == 0


def test_runner_isolation_and_top_level_safety_flags_remain_false() -> None:
    payload = _payload()
    runner = payload["runner_isolation_summary"]
    assert runner["passed"] == runner["checks"]
    assert runner["legacy_runner_modified"] == 0
    assert runner["runtime_plan_changed"] == 0
    assert runner["runner_v2_changed"] == 0
    assert runner["detection_bus_changed"] == 0
    assert runner["scene_state_updated"] == 0
    assert runner["runner_hotpath_wired"] == 0
    assert runner["runtime_semantics_changed"] == 0
    for key in (
        "threshold_enforcement_enabled",
        "release_blocking_thresholds_enabled",
        "real_capture_performed",
        "real_input",
        "native_capture_host_spawned",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "frame_payload_attached",
        "runner_hotpath_wired",
        "runtime_semantics_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "legacy_runner_modified",
        "detection_bus_changed",
        "scene_state_updated",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False


def test_blocked_attempts_stop_threshold_enforcement_real_capture_runner_ui_and_input() -> None:
    payload = _payload()
    blocked = payload["blocked_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    assert blocked["threshold_enforcement_enabled"] == 0
    assert blocked["release_blocking_thresholds_enabled"] == 0
    assert blocked["real_capture_performed"] == 0
    assert blocked["native_capture_host_spawned"] == 0
    assert blocked["wgc_backend_enabled"] == 0
    assert blocked["dxgi_backend_enabled"] == 0
    assert blocked["gpu_resource_held"] == 0
    assert blocked["runner_hotpath_wired"] == 0
    assert blocked["detection_bus_changed"] == 0
    assert blocked["scene_state_updated"] == 0
    assert blocked["real_input"] == 0
    assert blocked["qimage_created"] == 0
    assert blocked["qpixmap_created"] == 0
    assert blocked["ui_panel_added"] == 0
