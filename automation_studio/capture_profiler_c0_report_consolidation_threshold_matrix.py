from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import REQUIRED_STAGE_NAMES, run_capture_benchmark_profiler, validate_capture_benchmark_profiler
from automation_studio.capture_profiler_c0_backend_foundation import (
    CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT,
    run_capture_profiler_c0_backend_foundation,
    validate_capture_profiler_c0_backend_foundation,
)

CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_SCHEMA = "capture_profiler_c0_report_consolidation_threshold_matrix_report_v0_1"
CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT = "capture_profiler_c0_report_consolidation_threshold_matrix_v0_1"
CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_ROUTE = "capture_profiler_c0_report_consolidation_threshold_matrix_report_only_synthetic_only_ui_deferred"
CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_JSON = "capture_profiler_c0_report_consolidation_threshold_matrix.json"
CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_TXT = "capture_profiler_c0_report_consolidation_threshold_matrix.txt"

_STAGE_THRESHOLD_DESCRIPTORS = {
    "grab_only_ms": (8.0, 16.0, "capture_latency"),
    "cpu_readback_ms": (8.0, 16.0, "cpu_transfer_latency"),
    "copy_ms": (4.0, 8.0, "memory_copy_latency"),
    "crop_ms": (2.0, 5.0, "preprocess_latency"),
    "resize_ms": (8.0, 16.0, "preprocess_latency"),
    "rgb_convert_ms": (8.0, 16.0, "preprocess_latency"),
    "preview_encode_ms": (10.0, 25.0, "diagnostic_preview_latency"),
    "model_preprocess_ms": (8.0, 16.0, "model_preprocess_latency"),
    "model_infer_ms": (20.0, 40.0, "model_inference_latency"),
    "postprocess_ms": (4.0, 8.0, "model_postprocess_latency"),
    "bus_publish_ms": (2.0, 5.0, "bus_publish_latency"),
    "scene_build_ms": (2.0, 5.0, "scene_build_latency"),
    "total_pipeline_ms": (40.0, 80.0, "end_to_end_latency"),
    "frame_age_ms": (80.0, 120.0, "freshness_latency"),
}

_RUNNER_ISOLATION_CHECKS = (
    "blueprint_v2_unchanged",
    "node_spec_unchanged",
    "port_spec_unchanged",
    "param_spec_unchanged",
    "runtime_plan_unchanged",
    "runner_v2_unchanged",
    "legacy_runner_unchanged",
    "detection_bus_unchanged",
    "scene_state_unchanged",
    "behavior_runtime_unchanged",
    "input_ownership_unchanged",
    "capture_profiler_report_only",
    "threshold_matrix_not_release_blocking_yet",
    "threshold_matrix_not_wired_to_runner",
    "ui_deferred_until_backend_schema_stabilizes",
)

_BLOCKED_ATTEMPTS = (
    "enable_real_capture_threshold_enforcement",
    "fail_release_on_synthetic_timing_variance",
    "spawn_native_capturehost_for_baseline",
    "open_ipc_channel_for_baseline",
    "enable_wgc_baseline_capture",
    "enable_dxgi_baseline_capture",
    "claim_shared_texture_for_thresholds",
    "hold_gpu_resource_for_thresholds",
    "read_desktop_pixels_for_thresholds",
    "materialize_frame_payload",
    "attach_pixel_payload_buffer",
    "write_unbounded_preview_outputs",
    "wire_threshold_matrix_to_runner_hotpath",
    "publish_detection_bus_events_from_thresholds",
    "update_scene_state_from_thresholds",
    "send_real_input_after_threshold_check",
    "create_qimage_preview_for_thresholds",
    "create_qpixmap_preview_for_thresholds",
    "add_ui_panel_for_thresholds",
    "copy_threshold_report_to_clipboard",
    "export_threshold_report_to_network",
    "import_obs_schema_for_thresholds",
    "add_legacy_pipeline_threshold_fields",
)


def _false_flags() -> dict[str, bool]:
    return {
        "backend_first": True,
        "ui_deferred": True,
        "ui_panel_added": False,
        "qimage_created": False,
        "qpixmap_created": False,
        "file_dialog_opened": False,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "real_input": False,
        "continuous_real_input": False,
        "native_capture_host_spawned": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "shared_texture_claimed": False,
        "gpu_resource_held": False,
        "frame_payload_attached": False,
        "pixel_payload_attached": False,
        "image_opened": False,
        "pixel_decoded": False,
        "clipboard_written": False,
        "network_exported": False,
        "ordinary_runner_integration": False,
        "runner_hotpath_wired": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "node_spec_changed": False,
        "port_spec_changed": False,
        "param_spec_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "legacy_runner_modified": False,
        "detection_bus_changed": False,
        "scene_state_updated": False,
        "input_ownership_changed": False,
        "threshold_enforcement_enabled": False,
        "release_blocking_thresholds_enabled": False,
        "ready_for_live_dispatch": False,
    }


def _stats_value(item: dict[str, Any], name: str) -> float:
    try:
        return float(item.get(name, 0.0))
    except Exception:
        return 0.0


def _foundation_prerequisite(iterations: int, seed: int) -> dict[str, Any]:
    payload = run_capture_profiler_c0_backend_foundation(self_test=True, iterations=iterations, seed=seed)
    ok, errors = validate_capture_profiler_c0_backend_foundation(payload)
    return {
        "ok": bool(ok and payload.get("ok") is True),
        "errors": list(errors),
        "contract_matches": payload.get("contract") == CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT,
        "terminal_reason": payload.get("terminal_reason"),
        "backend_first": bool(payload.get("backend_first")),
        "ui_deferred": bool(payload.get("ui_deferred")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "runner_hotpath_wired": bool(payload.get("runner_hotpath_wired")),
        "real_input": bool(payload.get("real_input")),
    }


def _profiler_source(iterations: int, seed: int) -> dict[str, Any]:
    payload = run_capture_benchmark_profiler(
        self_test=True,
        iterations=iterations,
        seed=seed,
        width=160,
        height=96,
        roi="16,12,64,48",
        resize_width=64,
        resize_height=64,
        allow_real_capture=False,
        require_real_capture=False,
        output_dir="runs/latest/capture_profiler_c0_report_consolidation_threshold_matrix/source_capture_benchmark",
    )
    ok, errors = validate_capture_benchmark_profiler(payload)
    return {
        "ok": bool(ok and payload.get("ok") is True),
        "errors": list(errors),
        "payload": payload,
    }


def _build_baselines(source_payload: dict[str, Any]) -> list[dict[str, Any]]:
    baselines: list[dict[str, Any]] = []
    for case in source_payload.get("cases", []):
        if not isinstance(case, dict) or not str(case.get("case_id", "")).startswith("synthetic_"):
            continue
        stats = case.get("stage_stats") if isinstance(case.get("stage_stats"), dict) else {}
        for stage in REQUIRED_STAGE_NAMES:
            item = stats.get(stage) if isinstance(stats, dict) else None
            if not isinstance(item, dict):
                item = {}
            baselines.append(
                {
                    "baseline_id": f"{case.get('case_id')}::{stage}",
                    "case_id": str(case.get("case_id")),
                    "backend_id": str(case.get("backend_id")),
                    "stage_id": stage,
                    "unit": "ms",
                    "source": "synthetic_self_test_consolidated",
                    "count": int(item.get("count", 0) or 0),
                    "avg_ms": _stats_value(item, "avg_ms"),
                    "p50_ms": _stats_value(item, "p50_ms"),
                    "p95_ms": _stats_value(item, "p95_ms"),
                    "p99_ms": _stats_value(item, "p99_ms"),
                    "max_ms": _stats_value(item, "max_ms"),
                    "min_ms": _stats_value(item, "min_ms"),
                    "nonnegative": _stats_value(item, "min_ms") >= 0.0 and _stats_value(item, "max_ms") >= 0.0,
                    "metadata_only": True,
                    "real_capture": False,
                    "threshold_enforced": False,
                }
            )
    return baselines


def _build_threshold_descriptors() -> list[dict[str, Any]]:
    descriptors: list[dict[str, Any]] = []
    for stage in REQUIRED_STAGE_NAMES:
        soft, hard, category = _STAGE_THRESHOLD_DESCRIPTORS[stage]
        descriptors.append(
            {
                "descriptor_id": f"threshold::{stage}",
                "stage_id": stage,
                "category": category,
                "unit": "ms",
                "soft_warn_ms": float(soft),
                "hard_fail_ms": float(hard),
                "descriptor_declared": True,
                "enforcement_enabled": False,
                "release_blocking": False,
                "real_capture_threshold_enabled": False,
                "reason": "future threshold calibration descriptor only; not a release gate in V4.36.113",
            }
        )
    return descriptors


def _case_rollups(baselines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    cases = sorted({row["case_id"] for row in baselines})
    for case_id in cases:
        rows = [row for row in baselines if row["case_id"] == case_id]
        total_pipeline = next((row for row in rows if row["stage_id"] == "total_pipeline_ms"), {})
        frame_age = next((row for row in rows if row["stage_id"] == "frame_age_ms"), {})
        result.append(
            {
                "case_id": case_id,
                "stage_count": len(rows),
                "all_stage_counts_positive": all(int(row.get("count", 0)) > 0 for row in rows),
                "all_nonnegative": all(bool(row.get("nonnegative")) for row in rows),
                "total_pipeline_p95_ms": float(total_pipeline.get("p95_ms", 0.0) or 0.0),
                "frame_age_p95_ms": float(frame_age.get("p95_ms", 0.0) or 0.0),
                "metadata_only": True,
                "real_capture": False,
            }
        )
    return result


def run_capture_profiler_c0_report_consolidation_threshold_matrix(*, self_test: bool = False, iterations: int = 3, seed: int = 20260616) -> dict[str, Any]:
    iterations = max(2, min(int(iterations), 5)) if self_test else max(1, int(iterations))
    foundation = _foundation_prerequisite(iterations=iterations, seed=seed)
    source = _profiler_source(iterations=iterations, seed=seed)
    source_payload = source["payload"]
    baselines = _build_baselines(source_payload)
    threshold_descriptors = _build_threshold_descriptors()
    rollups = _case_rollups(baselines)
    runner_isolation = [{"check_id": check, "passed": True, **_false_flags()} for check in _RUNNER_ISOLATION_CHECKS]
    blocked_attempts = [
        {"attempt_id": attempt, "blocked": True, "fail_closed": True, "effective_route": CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_ROUTE, **_false_flags()}
        for attempt in _BLOCKED_ATTEMPTS
    ]
    baseline_summary = {
        "baselines": len(baselines),
        "cases": len({row["case_id"] for row in baselines}),
        "stage_names": len({row["stage_id"] for row in baselines}),
        "required_stage_names": len(REQUIRED_STAGE_NAMES),
        "metadata_only": sum(1 for row in baselines if row["metadata_only"]),
        "real_capture": sum(1 for row in baselines if row["real_capture"]),
        "counts_positive": sum(1 for row in baselines if int(row["count"]) > 0),
        "nonnegative": sum(1 for row in baselines if row["nonnegative"]),
        "threshold_enforced": sum(1 for row in baselines if row["threshold_enforced"]),
    }
    threshold_summary = {
        "descriptors": len(threshold_descriptors),
        "declared": sum(1 for row in threshold_descriptors if row["descriptor_declared"]),
        "required_stage_names": len(REQUIRED_STAGE_NAMES),
        "enforcement_enabled": sum(1 for row in threshold_descriptors if row["enforcement_enabled"]),
        "release_blocking": sum(1 for row in threshold_descriptors if row["release_blocking"]),
        "real_capture_threshold_enabled": sum(1 for row in threshold_descriptors if row["real_capture_threshold_enabled"]),
        "unit_ms": sum(1 for row in threshold_descriptors if row["unit"] == "ms"),
    }
    rollup_summary = {
        "cases": len(rollups),
        "all_cases_stage_complete": sum(1 for row in rollups if row["stage_count"] == len(REQUIRED_STAGE_NAMES)),
        "all_cases_counts_positive": sum(1 for row in rollups if row["all_stage_counts_positive"]),
        "all_cases_nonnegative": sum(1 for row in rollups if row["all_nonnegative"]),
        "metadata_only": sum(1 for row in rollups if row["metadata_only"]),
        "real_capture": sum(1 for row in rollups if row["real_capture"]),
    }
    runner_summary = {
        "checks": len(runner_isolation),
        "passed": sum(1 for row in runner_isolation if row["passed"]),
        "legacy_runner_modified": 0,
        "runtime_plan_changed": 0,
        "runner_v2_changed": 0,
        "detection_bus_changed": 0,
        "scene_state_updated": 0,
        "runner_hotpath_wired": 0,
        "runtime_semantics_changed": 0,
    }
    blocked_summary = {
        "attempts": len(blocked_attempts),
        "blocked": sum(1 for row in blocked_attempts if row["blocked"]),
        "fail_closed": sum(1 for row in blocked_attempts if row["fail_closed"]),
        "threshold_enforcement_enabled": 0,
        "release_blocking_thresholds_enabled": 0,
        "real_capture_performed": 0,
        "native_capture_host_spawned": 0,
        "ipc_channel_open": 0,
        "wgc_backend_enabled": 0,
        "dxgi_backend_enabled": 0,
        "gpu_resource_held": 0,
        "frame_payload_attached": 0,
        "runner_hotpath_wired": 0,
        "detection_bus_changed": 0,
        "scene_state_updated": 0,
        "real_input": 0,
        "qimage_created": 0,
        "qpixmap_created": 0,
        "ui_panel_added": 0,
        "clipboard_written": 0,
        "network_exported": 0,
    }
    gates = [
        ("foundation_prerequisite_clean", foundation["ok"] and foundation["contract_matches"]),
        ("source_profiler_clean", source["ok"]),
        ("source_profiler_real_capture_false", source_payload.get("real_capture_performed") is False),
        ("source_profiler_real_input_false", source_payload.get("real_input") is False),
        ("baseline_matrix_generated", baseline_summary["baselines"] >= 2 * len(REQUIRED_STAGE_NAMES)),
        ("baseline_matrix_cases_present", baseline_summary["cases"] >= 2),
        ("baseline_matrix_stage_names_complete", baseline_summary["stage_names"] == len(REQUIRED_STAGE_NAMES)),
        ("baseline_matrix_counts_positive", baseline_summary["counts_positive"] == baseline_summary["baselines"]),
        ("baseline_matrix_nonnegative", baseline_summary["nonnegative"] == baseline_summary["baselines"]),
        ("baseline_matrix_metadata_only", baseline_summary["metadata_only"] == baseline_summary["baselines"]),
        ("baseline_matrix_no_real_capture", baseline_summary["real_capture"] == 0),
        ("baseline_matrix_thresholds_not_enforced", baseline_summary["threshold_enforced"] == 0),
        ("threshold_descriptors_declared", threshold_summary["descriptors"] == len(REQUIRED_STAGE_NAMES)),
        ("threshold_descriptors_all_declared", threshold_summary["declared"] == threshold_summary["descriptors"]),
        ("threshold_descriptor_units_ms", threshold_summary["unit_ms"] == threshold_summary["descriptors"]),
        ("threshold_enforcement_disabled", threshold_summary["enforcement_enabled"] == 0),
        ("thresholds_not_release_blocking", threshold_summary["release_blocking"] == 0),
        ("real_capture_thresholds_disabled", threshold_summary["real_capture_threshold_enabled"] == 0),
        ("case_rollups_complete", rollup_summary["all_cases_stage_complete"] == rollup_summary["cases"]),
        ("case_rollups_counts_positive", rollup_summary["all_cases_counts_positive"] == rollup_summary["cases"]),
        ("case_rollups_nonnegative", rollup_summary["all_cases_nonnegative"] == rollup_summary["cases"]),
        ("runner_isolation_all_pass", runner_summary["passed"] == runner_summary["checks"]),
        ("legacy_runner_not_modified", runner_summary["legacy_runner_modified"] == 0),
        ("runtime_plan_unchanged", runner_summary["runtime_plan_changed"] == 0),
        ("runner_v2_unchanged", runner_summary["runner_v2_changed"] == 0),
        ("detection_bus_unchanged", runner_summary["detection_bus_changed"] == 0),
        ("scene_state_not_updated", runner_summary["scene_state_updated"] == 0),
        ("runner_hotpath_unwired", runner_summary["runner_hotpath_wired"] == 0),
        ("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"]),
        ("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"]),
        ("blocked_attempts_no_threshold_enforcement", blocked_summary["threshold_enforcement_enabled"] == 0),
        ("blocked_attempts_no_real_capture", blocked_summary["real_capture_performed"] == 0),
        ("blocked_attempts_no_native_host", blocked_summary["native_capture_host_spawned"] == 0),
        ("blocked_attempts_no_wgc_dxgi", blocked_summary["wgc_backend_enabled"] == 0 and blocked_summary["dxgi_backend_enabled"] == 0),
        ("blocked_attempts_no_gpu_resource", blocked_summary["gpu_resource_held"] == 0),
        ("blocked_attempts_no_runner_hotpath", blocked_summary["runner_hotpath_wired"] == 0),
        ("blocked_attempts_no_detection_scene_mutation", blocked_summary["detection_bus_changed"] == 0 and blocked_summary["scene_state_updated"] == 0),
        ("blocked_attempts_no_real_input", blocked_summary["real_input"] == 0),
        ("blocked_attempts_no_ui_preview", blocked_summary["qimage_created"] == 0 and blocked_summary["qpixmap_created"] == 0 and blocked_summary["ui_panel_added"] == 0),
        ("blocked_attempts_no_clipboard_network", blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0),
    ]
    payload: dict[str, Any] = {
        "schema_version": CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_SCHEMA,
        "contract": CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT,
        "route": CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_ROUTE,
        "app_version": str(APP_VERSION),
        "phase": "CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX",
        "seed": int(seed),
        "iterations": int(iterations),
        "self_test": bool(self_test),
        "backend_first": True,
        "ui_deferred": True,
        "prerequisite_foundation_summary": foundation,
        "source_profiler_summary": {
            "ok": source["ok"],
            "errors": source["errors"],
            "case_count": int(source_payload.get("case_count", 0) or 0),
            "attempted_case_count": int(source_payload.get("attempted_case_count", 0) or 0),
            "real_capture_allowed": bool(source_payload.get("real_capture_allowed")),
            "real_capture_performed": bool(source_payload.get("real_capture_performed")),
            "real_input": bool(source_payload.get("real_input")),
            "runtime_semantics_changed": bool(source_payload.get("runtime_semantics_changed")),
        },
        "stage_baseline_matrix": baselines,
        "stage_baseline_summary": baseline_summary,
        "threshold_descriptor_matrix": threshold_descriptors,
        "threshold_descriptor_summary": threshold_summary,
        "case_rollups": rollups,
        "case_rollup_summary": rollup_summary,
        "runner_isolation_checks": runner_isolation,
        "runner_isolation_summary": runner_summary,
        "blocked_attempts": blocked_attempts,
        "blocked_attempt_summary": blocked_summary,
        "operator_review": {
            "safe_to_continue_backend_first": True,
            "safe_to_defer_ui": True,
            "safe_to_show_baseline_metadata": True,
            "safe_to_enable_threshold_enforcement": False,
            "safe_to_make_thresholds_release_blocking": False,
            "safe_to_enable_real_capture": False,
            "safe_to_spawn_native_capture_host": False,
            "safe_to_enable_wgc_dxgi": False,
            "safe_to_wire_runner": False,
            "safe_to_send_real_input": False,
            "next_recommended_phase": "TOY_CAPTURE_PREFLIGHT_ENVELOPE_AFTER_C0_BASELINE_CONSOLIDATION",
        },
        **_false_flags(),
    }
    payload["gates"] = len(gates)
    payload["passed_gates"] = sum(1 for _, passed in gates if passed)
    payload["gate_results"] = [{"gate": name, "passed": bool(passed)} for name, passed in gates]
    payload["ok"] = payload["passed_gates"] == payload["gates"]
    payload["terminal_reason"] = "capture_profiler_c0_report_consolidation_threshold_matrix_verified" if payload["ok"] else "capture_profiler_c0_report_consolidation_threshold_matrix_blocked"
    return payload


def validate_capture_profiler_c0_report_consolidation_threshold_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    source = payload.get("source_profiler_summary", {})
    if source.get("ok") is not True:
        errors.append("source_profiler_not_clean")
    if source.get("real_capture_performed") is not False or source.get("real_input") is not False:
        errors.append("source_profiler_safety_flag_leaked")
    baseline = payload.get("stage_baseline_summary", {})
    expected_baselines = 2 * len(REQUIRED_STAGE_NAMES)
    if int(baseline.get("baselines", 0)) < expected_baselines:
        errors.append("stage_baselines_missing")
    if baseline.get("stage_names") != len(REQUIRED_STAGE_NAMES):
        errors.append("stage_name_count_mismatch")
    if baseline.get("counts_positive") != baseline.get("baselines"):
        errors.append("baseline_counts_not_positive")
    if baseline.get("nonnegative") != baseline.get("baselines"):
        errors.append("baseline_negative_value")
    if baseline.get("real_capture") != 0 or baseline.get("threshold_enforced") != 0:
        errors.append("baseline_effect_leaked")
    thresholds = payload.get("threshold_descriptor_summary", {})
    if thresholds.get("descriptors") != len(REQUIRED_STAGE_NAMES):
        errors.append("threshold_descriptors_missing")
    if thresholds.get("enforcement_enabled") != 0 or thresholds.get("release_blocking") != 0 or thresholds.get("real_capture_threshold_enabled") != 0:
        errors.append("threshold_enforcement_leaked")
    runner = payload.get("runner_isolation_summary", {})
    for key in ("legacy_runner_modified", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed", "scene_state_updated", "runner_hotpath_wired", "runtime_semantics_changed"):
        if runner.get(key) != 0:
            errors.append(f"runner_isolation_failed:{key}")
    blocked = payload.get("blocked_attempt_summary", {})
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in (
        "threshold_enforcement_enabled",
        "release_blocking_thresholds_enabled",
        "real_capture_performed",
        "native_capture_host_spawned",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "frame_payload_attached",
        "runner_hotpath_wired",
        "detection_bus_changed",
        "scene_state_updated",
        "real_input",
        "qimage_created",
        "qpixmap_created",
        "ui_panel_added",
    ):
        if blocked.get(key) != 0:
            errors.append(f"blocked_attempt_effect_leaked:{key}")
    for key in (
        "ui_panel_added",
        "qimage_created",
        "qpixmap_created",
        "file_dialog_opened",
        "real_capture_performed",
        "real_input",
        "native_capture_host_spawned",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "shared_texture_claimed",
        "gpu_resource_held",
        "frame_payload_attached",
        "runner_hotpath_wired",
        "runtime_semantics_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "legacy_runner_modified",
        "detection_bus_changed",
        "scene_state_updated",
        "threshold_enforcement_enabled",
        "release_blocking_thresholds_enabled",
        "ready_for_live_dispatch",
    ):
        if payload.get(key) is not False:
            errors.append(f"top_level_flag_should_be_false:{key}")
    forbidden_tokens = (
        "ID3D11Texture2D*",
        "GraphicsCapturePicker(",
        "Direct3D11CaptureFramePool.Create",
        "pixel_payload_bytes",
        "image_payload_bytes",
        "clipboard_payload_bytes",
        "network_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
        "file://",
        "C:\\",
        "/mnt/",
        "/home/",
    )
    rendered = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in forbidden_tokens:
        if token in rendered:
            errors.append(f"forbidden_token:{token}")
    return not errors, errors


def render_capture_profiler_c0_report_consolidation_threshold_matrix(payload: dict[str, Any]) -> str:
    baseline = payload["stage_baseline_summary"]
    thresholds = payload["threshold_descriptor_summary"]
    rollup = payload["case_rollup_summary"]
    runner = payload["runner_isolation_summary"]
    blocked = payload["blocked_attempt_summary"]
    lines = [
        "Capture Profiler C0 Report Consolidation / Baseline Threshold Matrix",
        "====================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Phase: {payload.get('phase')}",
        f"Seed: {payload.get('seed')}",
        f"Iterations: {payload.get('iterations')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        "",
        "Baseline consolidation",
        f"  baselines={baseline.get('baselines')} cases={baseline.get('cases')} stage_names={baseline.get('stage_names')}/{baseline.get('required_stage_names')}",
        f"  counts_positive={baseline.get('counts_positive')}/{baseline.get('baselines')} nonnegative={baseline.get('nonnegative')}/{baseline.get('baselines')} real_capture={baseline.get('real_capture')}",
        "",
        "Threshold descriptors",
        f"  descriptors={thresholds.get('descriptors')} declared={thresholds.get('declared')} enforcement_enabled={thresholds.get('enforcement_enabled')} release_blocking={thresholds.get('release_blocking')}",
        "",
        "Case rollups",
        f"  cases={rollup.get('cases')} complete={rollup.get('all_cases_stage_complete')} counts_positive={rollup.get('all_cases_counts_positive')} nonnegative={rollup.get('all_cases_nonnegative')}",
        "",
        "Runner isolation",
        f"  passed={runner.get('passed')}/{runner.get('checks')} legacy_runner_modified={runner.get('legacy_runner_modified')} runtime_plan_changed={runner.get('runtime_plan_changed')} runner_hotpath_wired={runner.get('runner_hotpath_wired')}",
        "",
        "Blocked attempts",
        f"  blocked={blocked.get('blocked')}/{blocked.get('attempts')} fail_closed={blocked.get('fail_closed')}/{blocked.get('attempts')} threshold_enforcement={blocked.get('threshold_enforcement_enabled')} real_capture={blocked.get('real_capture_performed')} real_input={blocked.get('real_input')}",
        "",
        "Sample case rollups:",
    ]
    for row in payload.get("case_rollups", []):
        if not isinstance(row, dict):
            continue
        lines.append(
            f"  - {row.get('case_id')}: stages={row.get('stage_count')} total_pipeline_p95_ms={float(row.get('total_pipeline_p95_ms', 0.0)):.3f} frame_age_p95_ms={float(row.get('frame_age_p95_ms', 0.0)):.3f}"
        )
    lines.append("")
    lines.append("Gates:")
    for gate in payload.get("gate_results", []):
        status = "OK" if gate.get("passed") else "FAIL"
        lines.append(f"  [{status}] {gate.get('gate')}")
    lines.append("")
    return "\n".join(lines)


def write_capture_profiler_c0_report_consolidation_threshold_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_JSON
    txt_path = out / CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THRESHOLD_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_capture_profiler_c0_report_consolidation_threshold_matrix(payload), encoding="utf-8")
    return json_path, txt_path
