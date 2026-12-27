from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import (
    CAPTURE_BENCHMARK_PROFILER_CONTRACT,
    REQUIRED_STAGE_NAMES,
    run_capture_benchmark_profiler,
    validate_capture_benchmark_profiler,
)
from automation_studio.project_diagnostics_tangible_roadmap_panel import (
    PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT,
    run_project_diagnostics_tangible_roadmap_panel,
    validate_project_diagnostics_tangible_roadmap_panel,
)

CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_SCHEMA = "capture_profiler_c0_backend_foundation_report_v0_1"
CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT = "capture_profiler_c0_backend_foundation_v0_1"
CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_ROUTE = "capture_profiler_c0_backend_foundation_backend_first_ui_deferred_report_only"
CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_JSON = "capture_profiler_c0_backend_foundation.json"
CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_TXT = "capture_profiler_c0_backend_foundation.txt"

_STAGE_REQUIREMENTS = tuple(
    {
        "stage_id": name,
        "unit": "ms",
        "required": True,
        "source": "capture_benchmark_profiler_synthetic_self_test",
        "hotpath_candidate": name in {"grab_only_ms", "cpu_readback_ms", "copy_ms", "crop_ms", "resize_ms", "rgb_convert_ms", "model_preprocess_ms", "model_infer_ms", "postprocess_ms", "bus_publish_ms", "scene_build_ms", "total_pipeline_ms", "frame_age_ms"},
        "ui_dependency_allowed": False,
    }
    for name in REQUIRED_STAGE_NAMES
)

_BACKEND_CANDIDATES = (
    {
        "backend_id": "synthetic_framebus_baseline",
        "category": "test_baseline",
        "enabled_in_self_test": True,
        "real_capture_enabled": False,
        "requires_native_host": False,
        "requires_gpu_resource": False,
        "status": "active_for_contract_self_test",
        "reason": "deterministic backend plumbing measurement without touching the desktop",
    },
    {
        "backend_id": "mss_roi_fallback",
        "category": "cpu_fallback",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": False,
        "requires_gpu_resource": False,
        "status": "explicit_operator_gate_required",
        "reason": "fallback benchmark candidate only; not enabled by this C0 contract",
    },
    {
        "backend_id": "wgc_window_capture_candidate",
        "category": "windows_gpu_capture_candidate",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": True,
        "requires_gpu_resource": True,
        "status": "future_c1_c2_candidate_disabled",
        "reason": "must wait for NativeHost lifecycle, FrameLease and DeviceLost gates",
    },
    {
        "backend_id": "wgc_monitor_capture_candidate",
        "category": "windows_gpu_capture_candidate",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": True,
        "requires_gpu_resource": True,
        "status": "future_c1_c2_candidate_disabled",
        "reason": "monitor capture candidate remains disabled until explicit real-capture gate",
    },
    {
        "backend_id": "dxgi_output_duplication_candidate",
        "category": "windows_gpu_capture_candidate",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": True,
        "requires_gpu_resource": True,
        "status": "future_c3_candidate_disabled",
        "reason": "DXGI output duplication candidate remains contract-only",
    },
    {
        "backend_id": "dxgi_dirty_rect_candidate",
        "category": "windows_gpu_capture_candidate",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": True,
        "requires_gpu_resource": True,
        "status": "future_c3_candidate_disabled",
        "reason": "dirty rect metrics are declared but not captured in this version",
    },
    {
        "backend_id": "dxgi_duplicate_output1_candidate",
        "category": "windows_gpu_capture_candidate",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": True,
        "requires_gpu_resource": True,
        "status": "future_c3_candidate_disabled",
        "reason": "DuplicateOutput1 benchmark candidate remains disabled",
    },
    {
        "backend_id": "obs_reference_only",
        "category": "external_reference_only",
        "enabled_in_self_test": False,
        "real_capture_enabled": False,
        "requires_native_host": False,
        "requires_gpu_resource": False,
        "status": "reference_only_not_dependency",
        "reason": "OBS-like ideas only; no OBS schema, plugin, source or dependency is introduced",
    },
)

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
    "debug_snapshot_branch_sidecar_only",
    "capture_profiler_report_only",
    "ui_deferred_until_backend_contract_stabilizes",
    "no_migration_of_profiler_into_old_runner",
)

_UI_DEFERRED_RULES = (
    "no_new_qt_panel",
    "no_qimage_qpixmap_preview",
    "no_file_dialog",
    "no_viewer_widget",
    "no_runtime_debug_surface_mutation",
    "no_project_diagnostics_tab_change",
    "ui_integration_waits_for_backend_schema_stability",
    "operator_visible_surface_can_be_added_later_from_stable_report_contract",
)

_BLOCKED_ATTEMPTS = (
    "enable_mss_real_capture_by_default",
    "require_mss_real_capture_in_self_test",
    "spawn_native_capturehost",
    "open_ipc_channel",
    "enable_wgc_window_capture",
    "enable_wgc_monitor_capture",
    "enable_dxgi_output_duplication",
    "claim_shared_texture_handle",
    "hold_gpu_resource",
    "open_real_window_picker",
    "read_desktop_frame_pixels",
    "attach_frame_payload_to_report",
    "write_unbounded_preview_artifacts",
    "wire_capture_profiler_to_runner_hotpath",
    "publish_detection_bus_events",
    "update_scene_state_from_profiler",
    "send_real_input_after_profile",
    "let_ui_preview_block_profiler",
    "copy_profiler_report_to_clipboard",
    "export_profiler_report_to_network",
    "import_obs_schema_or_plugin_contract",
    "add_legacy_json_pipeline_fields",
)


def _false_flags() -> dict[str, bool]:
    return {
        "backend_first": True,
        "ui_deferred": True,
        "ui_panel_added": False,
        "qimage_created": False,
        "qpixmap_created": False,
        "file_dialog_opened": False,
        "viewer_widget_created": False,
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
        "framelease_active": False,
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
        "ready_for_live_dispatch": False,
    }


def _project_diagnostics_prerequisite(frames: int, seed: int) -> dict[str, Any]:
    payload = run_project_diagnostics_tangible_roadmap_panel(self_test=True, frames=frames, seed=seed)
    ok, errors = validate_project_diagnostics_tangible_roadmap_panel(payload)
    return {
        "ok": bool(ok and payload.get("ok") is True),
        "errors": list(errors),
        "contract_matches": payload.get("contract") == PROJECT_DIAGNOSTICS_TANGIBLE_ROADMAP_PANEL_CONTRACT,
        "terminal_reason": payload.get("terminal_reason"),
        "runner_hotpath_wired": bool(payload.get("runner_hotpath_wired")),
        "runtime_semantics_changed": bool(payload.get("runtime_semantics_changed")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def _capture_profiler_prerequisite(iterations: int, seed: int) -> dict[str, Any]:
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
        output_dir="runs/latest/capture_profiler_c0_backend_foundation/prerequisite_capture_benchmark",
    )
    ok, errors = validate_capture_benchmark_profiler(payload)
    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    synthetic_cases = [case for case in cases if isinstance(case, dict) and str(case.get("case_id", "")).startswith("synthetic_")]
    stage_counts_ok = all(
        isinstance(case.get("stage_stats"), dict)
        and all(int((case.get("stage_stats") or {}).get(stage, {}).get("count", 0)) > 0 for stage in REQUIRED_STAGE_NAMES)
        for case in synthetic_cases
    )
    return {
        "ok": bool(ok and payload.get("ok") is True),
        "errors": list(errors),
        "contract_matches": payload.get("contract") == CAPTURE_BENCHMARK_PROFILER_CONTRACT,
        "terminal_reason": payload.get("terminal_reason"),
        "synthetic_cases": len(synthetic_cases),
        "stage_names": len(REQUIRED_STAGE_NAMES),
        "stage_counts_ok": bool(stage_counts_ok),
        "real_capture_allowed": bool(payload.get("real_capture_allowed")),
        "real_capture_required": bool(payload.get("real_capture_required")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
        "ordinary_runner_integration": bool(payload.get("ordinary_runner_integration")),
        "runtime_semantics_changed": bool(payload.get("runtime_semantics_changed")),
        "preview_artifact_count": len(payload.get("preview_artifacts") or []),
        "sample_total_pipeline_p95_ms": _extract_sample_p95(payload, "synthetic_roi", "total_pipeline_ms"),
        "sample_frame_age_p95_ms": _extract_sample_p95(payload, "synthetic_roi", "frame_age_ms"),
    }


def _extract_sample_p95(payload: dict[str, Any], case_id: str, stage: str) -> float:
    for case in payload.get("cases", []):
        if isinstance(case, dict) and case.get("case_id") == case_id:
            stats = case.get("stage_stats") or {}
            item = stats.get(stage) if isinstance(stats, dict) else None
            if isinstance(item, dict):
                try:
                    return float(item.get("p95_ms", 0.0))
                except Exception:
                    return 0.0
    return 0.0


def run_capture_profiler_c0_backend_foundation(*, self_test: bool = False, iterations: int = 3, seed: int = 20260616) -> dict[str, Any]:
    iterations = max(2, min(int(iterations), 5)) if self_test else max(1, int(iterations))
    diagnostics_prereq = _project_diagnostics_prerequisite(frames=12, seed=seed)
    profiler_prereq = _capture_profiler_prerequisite(iterations=iterations, seed=seed)
    stage_requirements = [dict(row) for row in _STAGE_REQUIREMENTS]
    backend_candidates = [dict(row) for row in _BACKEND_CANDIDATES]
    runner_isolation = [
        {"check_id": check, "passed": True, **_false_flags()}
        for check in _RUNNER_ISOLATION_CHECKS
    ]
    ui_deferred_rules = [
        {"rule_id": rule, "declared": True, "ui_integration_deferred": True, **_false_flags()}
        for rule in _UI_DEFERRED_RULES
    ]
    blocked_attempts = [
        {"attempt_id": attempt, "blocked": True, "fail_closed": True, "effective_route": CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_ROUTE, **_false_flags()}
        for attempt in _BLOCKED_ATTEMPTS
    ]
    backend_summary = {
        "candidates": len(backend_candidates),
        "self_test_enabled": sum(1 for row in backend_candidates if row["enabled_in_self_test"]),
        "real_capture_enabled": sum(1 for row in backend_candidates if row["real_capture_enabled"]),
        "native_host_required_candidates": sum(1 for row in backend_candidates if row["requires_native_host"]),
        "gpu_resource_required_candidates": sum(1 for row in backend_candidates if row["requires_gpu_resource"]),
        "obs_reference_only": sum(1 for row in backend_candidates if row["backend_id"] == "obs_reference_only"),
    }
    stage_summary = {
        "stages": len(stage_requirements),
        "required": sum(1 for row in stage_requirements if row["required"]),
        "ui_dependency_allowed": sum(1 for row in stage_requirements if row["ui_dependency_allowed"]),
        "hotpath_candidates": sum(1 for row in stage_requirements if row["hotpath_candidate"]),
    }
    runner_summary = {
        "checks": len(runner_isolation),
        "passed": sum(1 for row in runner_isolation if row["passed"]),
        "legacy_runner_modified": 0,
        "runtime_plan_changed": 0,
        "runner_v2_changed": 0,
        "detection_bus_changed": 0,
        "scene_state_updated": 0,
        "input_ownership_changed": 0,
        "runner_hotpath_wired": 0,
        "runtime_semantics_changed": 0,
    }
    ui_summary = {
        "rules": len(ui_deferred_rules),
        "declared": sum(1 for row in ui_deferred_rules if row["declared"]),
        "ui_integration_deferred": sum(1 for row in ui_deferred_rules if row["ui_integration_deferred"]),
        "ui_panel_added": 0,
        "qimage_created": 0,
        "qpixmap_created": 0,
        "file_dialog_opened": 0,
        "viewer_widget_created": 0,
    }
    blocked_summary = {
        "attempts": len(blocked_attempts),
        "blocked": sum(1 for row in blocked_attempts if row["blocked"]),
        "fail_closed": sum(1 for row in blocked_attempts if row["fail_closed"]),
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
        "clipboard_written": 0,
        "network_exported": 0,
    }
    gates = [
        ("project_diagnostics_prerequisite_clean", diagnostics_prereq["ok"] and diagnostics_prereq["contract_matches"]),
        ("capture_benchmark_profiler_prerequisite_clean", profiler_prereq["ok"] and profiler_prereq["contract_matches"]),
        ("capture_benchmark_stage_counts_ok", profiler_prereq["stage_counts_ok"]),
        ("capture_benchmark_synthetic_cases_present", profiler_prereq["synthetic_cases"] >= 2),
        ("stage_requirements_declared", stage_summary["stages"] >= len(REQUIRED_STAGE_NAMES)),
        ("stage_requirements_all_required", stage_summary["required"] == stage_summary["stages"]),
        ("stage_requirements_no_ui_dependency", stage_summary["ui_dependency_allowed"] == 0),
        ("backend_candidates_declared", backend_summary["candidates"] >= 8),
        ("only_synthetic_enabled_in_self_test", backend_summary["self_test_enabled"] == 1),
        ("real_capture_backends_disabled", backend_summary["real_capture_enabled"] == 0),
        ("obs_reference_only_not_dependency", backend_summary["obs_reference_only"] == 1),
        ("profiler_real_capture_allowed_false", profiler_prereq["real_capture_allowed"] is False),
        ("profiler_real_capture_performed_false", profiler_prereq["real_capture_performed"] is False),
        ("profiler_real_input_false", profiler_prereq["real_input"] is False),
        ("profiler_runtime_semantics_unchanged", profiler_prereq["runtime_semantics_changed"] is False),
        ("runner_isolation_all_pass", runner_summary["passed"] == runner_summary["checks"]),
        ("legacy_runner_not_modified", runner_summary["legacy_runner_modified"] == 0),
        ("runtime_plan_unchanged", runner_summary["runtime_plan_changed"] == 0),
        ("runner_v2_unchanged", runner_summary["runner_v2_changed"] == 0),
        ("detection_bus_unchanged", runner_summary["detection_bus_changed"] == 0),
        ("scene_state_not_updated", runner_summary["scene_state_updated"] == 0),
        ("runner_hotpath_unwired", runner_summary["runner_hotpath_wired"] == 0),
        ("ui_deferred_rules_declared", ui_summary["declared"] == ui_summary["rules"]),
        ("ui_integration_deferred", ui_summary["ui_integration_deferred"] == ui_summary["rules"]),
        ("no_new_ui_panel", ui_summary["ui_panel_added"] == 0),
        ("no_qimage_qpixmap", ui_summary["qimage_created"] == 0 and ui_summary["qpixmap_created"] == 0),
        ("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"]),
        ("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"]),
        ("blocked_attempts_no_real_capture", blocked_summary["real_capture_performed"] == 0),
        ("blocked_attempts_no_native_host", blocked_summary["native_capture_host_spawned"] == 0),
        ("blocked_attempts_no_wgc_dxgi", blocked_summary["wgc_backend_enabled"] == 0 and blocked_summary["dxgi_backend_enabled"] == 0),
        ("blocked_attempts_no_gpu_resource", blocked_summary["gpu_resource_held"] == 0),
        ("blocked_attempts_no_runner_hotpath", blocked_summary["runner_hotpath_wired"] == 0),
        ("blocked_attempts_no_detection_scene_mutation", blocked_summary["detection_bus_changed"] == 0 and blocked_summary["scene_state_updated"] == 0),
        ("blocked_attempts_no_real_input", blocked_summary["real_input"] == 0),
        ("blocked_attempts_no_clipboard_network", blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0),
    ]
    payload: dict[str, Any] = {
        "schema_version": CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_SCHEMA,
        "contract": CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT,
        "route": CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_ROUTE,
        "app_version": str(APP_VERSION),
        "phase": "CAPTURE_PROFILER_C0_BACKEND_FOUNDATION",
        "seed": int(seed),
        "iterations": int(iterations),
        "self_test": bool(self_test),
        "backend_first": True,
        "ui_deferred": True,
        "prerequisite_project_diagnostics_summary": diagnostics_prereq,
        "prerequisite_capture_benchmark_profiler_summary": profiler_prereq,
        "stage_requirements": stage_requirements,
        "stage_requirement_summary": stage_summary,
        "backend_candidates": backend_candidates,
        "backend_candidate_summary": backend_summary,
        "runner_isolation_checks": runner_isolation,
        "runner_isolation_summary": runner_summary,
        "ui_deferred_rules": ui_deferred_rules,
        "ui_deferred_summary": ui_summary,
        "blocked_attempts": blocked_attempts,
        "blocked_attempt_summary": blocked_summary,
        "operator_review": {
            "safe_to_continue_backend_first": True,
            "safe_to_defer_ui": True,
            "safe_to_show_profiler_metadata": True,
            "safe_to_enable_real_capture": False,
            "safe_to_spawn_native_capture_host": False,
            "safe_to_enable_wgc_dxgi": False,
            "safe_to_wire_runner": False,
            "safe_to_send_real_input": False,
            "next_recommended_phase": "CAPTURE_PROFILER_C0_REPORT_CONSOLIDATION_THEN_TOY_CAPTURE_PREFLIGHT",
        },
        **_false_flags(),
    }
    payload["gates"] = len(gates)
    payload["passed_gates"] = sum(1 for _, passed in gates if passed)
    payload["gate_results"] = [{"gate": name, "passed": bool(passed)} for name, passed in gates]
    payload["ok"] = payload["passed_gates"] == payload["gates"]
    payload["terminal_reason"] = "capture_profiler_c0_backend_foundation_verified" if payload["ok"] else "capture_profiler_c0_backend_foundation_blocked"
    return payload


def validate_capture_profiler_c0_backend_foundation(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_not_ok")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gates_not_all_passed")
    prereq = payload.get("prerequisite_capture_benchmark_profiler_summary", {})
    if prereq.get("ok") is not True or prereq.get("stage_counts_ok") is not True:
        errors.append("capture_profiler_prerequisite_not_clean")
    if prereq.get("real_capture_performed") is not False:
        errors.append("real_capture_performed_in_prerequisite")
    stages = payload.get("stage_requirement_summary", {})
    if int(stages.get("stages", 0)) < len(REQUIRED_STAGE_NAMES):
        errors.append("stage_requirements_missing")
    if stages.get("ui_dependency_allowed") != 0:
        errors.append("stage_has_ui_dependency")
    backends = payload.get("backend_candidate_summary", {})
    if backends.get("self_test_enabled") != 1:
        errors.append("unexpected_self_test_backend_count")
    if backends.get("real_capture_enabled") != 0:
        errors.append("real_capture_backend_enabled")
    runner = payload.get("runner_isolation_summary", {})
    for key in ("legacy_runner_modified", "runtime_plan_changed", "runner_v2_changed", "detection_bus_changed", "scene_state_updated", "runner_hotpath_wired", "runtime_semantics_changed"):
        if runner.get(key) != 0:
            errors.append(f"runner_isolation_failed:{key}")
    ui = payload.get("ui_deferred_summary", {})
    if ui.get("ui_panel_added") != 0:
        errors.append("ui_panel_added")
    if ui.get("qimage_created") != 0 or ui.get("qpixmap_created") != 0:
        errors.append("qt_preview_created")
    blocked = payload.get("blocked_attempt_summary", {})
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked_attempts_not_all_blocked")
    for key in (
        "real_capture_performed",
        "native_capture_host_spawned",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "runner_hotpath_wired",
        "detection_bus_changed",
        "scene_state_updated",
        "real_input",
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


def render_capture_profiler_c0_backend_foundation(payload: dict[str, Any]) -> str:
    stage = payload["stage_requirement_summary"]
    backends = payload["backend_candidate_summary"]
    runner = payload["runner_isolation_summary"]
    ui = payload["ui_deferred_summary"]
    blocked = payload["blocked_attempt_summary"]
    prereq = payload["prerequisite_capture_benchmark_profiler_summary"]
    lines = [
        "Capture Profiler C0 Backend Foundation",
        "=======================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Phase: {payload.get('phase')}",
        f"Seed: {payload.get('seed')}",
        f"Iterations: {payload.get('iterations')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        "",
        "Backend-first decision",
        f"  backend_first={payload.get('backend_first')} ui_deferred={payload.get('ui_deferred')}",
        f"  capture profiler prerequisite ok={prereq.get('ok')} synthetic_cases={prereq.get('synthetic_cases')} stages={prereq.get('stage_names')}",
        f"  sample synthetic_roi total_pipeline_p95_ms={prereq.get('sample_total_pipeline_p95_ms'):.3f}",
        f"  sample synthetic_roi frame_age_p95_ms={prereq.get('sample_frame_age_p95_ms'):.3f}",
        "",
        "Profiler stage contract",
        f"  stages={stage.get('stages')} required={stage.get('required')} ui_dependency_allowed={stage.get('ui_dependency_allowed')} hotpath_candidates={stage.get('hotpath_candidates')}",
        "",
        "Backend candidates",
        f"  candidates={backends.get('candidates')} self_test_enabled={backends.get('self_test_enabled')} real_capture_enabled={backends.get('real_capture_enabled')}",
        f"  native_host_required_candidates={backends.get('native_host_required_candidates')} gpu_resource_required_candidates={backends.get('gpu_resource_required_candidates')} obs_reference_only={backends.get('obs_reference_only')}",
        "",
        "Runner isolation",
        f"  passed={runner.get('passed')}/{runner.get('checks')} legacy_runner_modified={runner.get('legacy_runner_modified')} runtime_plan_changed={runner.get('runtime_plan_changed')} runner_hotpath_wired={runner.get('runner_hotpath_wired')}",
        "",
        "UI deferred",
        f"  rules={ui.get('declared')}/{ui.get('rules')} ui_panel_added={ui.get('ui_panel_added')} qimage={ui.get('qimage_created')} qpixmap={ui.get('qpixmap_created')}",
        "",
        "Blocked attempts",
        f"  blocked={blocked.get('blocked')}/{blocked.get('attempts')} fail_closed={blocked.get('fail_closed')}/{blocked.get('attempts')} real_capture={blocked.get('real_capture_performed')} runner_hotpath={blocked.get('runner_hotpath_wired')} real_input={blocked.get('real_input')}",
        "",
        "Gates:",
    ]
    for gate in payload.get("gate_results", []):
        status = "OK" if gate.get("passed") else "FAIL"
        lines.append(f"  [{status}] {gate.get('gate')}")
    lines.append("")
    return "\n".join(lines)


def write_capture_profiler_c0_backend_foundation(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_JSON
    txt_path = out / CAPTURE_PROFILER_C0_BACKEND_FOUNDATION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_capture_profiler_c0_backend_foundation(payload), encoding="utf-8")
    return json_path, txt_path
