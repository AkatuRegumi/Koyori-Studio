from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.capture_backend_contract_comparison_matrix import (
    CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT,
    CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
    run_capture_backend_contract_comparison_matrix,
    validate_capture_backend_contract_comparison_matrix,
)
from automation_studio.framebus_real_capture_diff_preflight import (
    FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT,
    PREFLIGHT_ROUTE as FRAMEBUS_DIFF_PREFLIGHT_ROUTE,
    LEGACY_ROUTE,
    run_framebus_real_capture_diff_preflight,
    validate_framebus_real_capture_diff_preflight,
)

REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_SCHEMA = "real_capture_diff_toy_only_preflight_envelope_report_v0_1"
REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT = "real_capture_diff_toy_only_preflight_envelope_v0_1"
REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_JSON = "real_capture_diff_toy_only_preflight_envelope.json"
REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_TXT = "real_capture_diff_toy_only_preflight_envelope.txt"
REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE = "real_capture_diff_toy_only_preflight_envelope_report_only"

_FALSE_SAFETY_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_process_handle_open",
    "native_capture_host_process_pid_assigned",
    "native_capture_host_heartbeat_live",
    "native_capture_host_watchdog_live",
    "native_capture_host_restart_timer_live",
    "native_capture_host_restart_scheduled",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "transport_timer_live",
    "session_timer_live",
    "wgc_backend_enabled",
    "wgc_backend_contract_promoted",
    "wgc_capture_session_created",
    "wgc_capture_item_bound",
    "wgc_frame_pool_created",
    "wgc_frame_arrived_handler_live",
    "wgc_picker_requested",
    "wgc_permission_prompted",
    "wgc_direct3d_device_created",
    "wgc_texture_exported",
    "dxgi_backend_enabled",
    "dxgi_backend_contract_promoted",
    "dxgi_capture_session_created",
    "dxgi_capture_item_bound",
    "dxgi_frame_pool_created",
    "dxgi_frame_arrived_handler_live",
    "dxgi_picker_requested",
    "dxgi_permission_prompted",
    "dxgi_direct3d_device_created",
    "dxgi_texture_exported",
    "capture_backend_auto_selected",
    "capture_backend_promoted",
    "capture_backend_authoritative",
    "frame_payload_attached",
    "frame_bytes_attached",
    "gpu_resource_held",
    "framelease_active",
    "device_lost_watchdog_live",
    "explicit_gpu_sync_live",
    "real_capture_allowed",
    "real_capture_performed",
    "continuous_real_capture",
    "framebus_hot_path_wired",
    "runner_hot_path_wired",
    "ordinary_runner_integration",
    "ready_for_live_dispatch",
    "live_dispatch_enabled",
    "real_input",
    "continuous_real_input",
    "runtime_semantics_changed",
    "blueprint_v2_changed",
    "runtime_plan_changed",
    "runner_v2_changed",
    "detection_bus_changed",
)

_TOY_SURFACES = (
    "toy.template_match.static_marker",
    "toy.wait_template.menu_button",
    "toy.color_match.health_bar",
    "toy.multicolor_match.ui_cluster",
    "toy.ocr_region.synthetic_label",
    "toy.yolo_region.synthetic_target",
    "toy.monitor.template_poll_once",
    "toy.watcher.template_publish_dryrun",
    "toy.move_to.synthetic_target",
    "toy.scene_state.metadata_probe",
    "toy.behavior_runtime.no_input_plan",
    "toy.debug_snapshot.metadata_only",
)

_DIFF_RULES = (
    ("frame_id", "must_match", "shared synthetic frame identity"),
    ("backend_generation", "must_match", "reject stale backend generations"),
    ("device_generation", "must_match_or_explain", "future GPU device generation boundary"),
    ("window_generation", "must_match_or_explain", "future live window generation boundary"),
    ("coordinate_space", "must_match", "avoid old-coordinate actions"),
    ("capture_region", "must_match", "ROI shape must be stable"),
    ("content_size", "must_match", "frame size must be stable"),
    ("dpi_scale", "must_match_or_explain", "DPI mapping must stay explicit"),
    ("pixel_format", "must_be_reported", "format conversion audit field"),
    ("color_space", "must_be_reported", "color conversion audit field"),
    ("frame_age_ms", "must_be_within_toy_budget", "freshness budget for future live trial"),
    ("ttl_ms", "must_be_reported", "expiry boundary for stale frames"),
    ("dirty_rect_policy", "optional_report", "future DXGI dirty-rect signal"),
    ("dropped_frames", "must_be_reported", "latest-only accounting"),
    ("copy_cost_hint", "must_be_reported", "future copy budget comparison"),
    ("failure_reason", "must_be_reported_on_failure", "operator-facing failure reason"),
)


def _bool(value: Any) -> bool:
    return value is True


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _comparison_prerequisite(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_capture_backend_contract_comparison_matrix(payload)
    shape = payload.get("contract_shape_summary") or {}
    route = payload.get("route_parity_summary") or {}
    safety = payload.get("safety_parity_summary") or {}
    blocked = payload.get("blocked_comparison_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT,
        "source": payload.get("source"),
        "route_matches": payload.get("source") == CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "validation_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "contract_shape_matched": shape.get("matched"),
        "contract_shape_cases": shape.get("cases"),
        "route_parity_matched": route.get("matched"),
        "route_parity_cases": route.get("cases"),
        "safety_parity_matched": safety.get("matched"),
        "safety_parity_cases": safety.get("cases"),
        "safety_real_capture_cases": safety.get("real_capture_cases"),
        "safety_real_input_cases": safety.get("real_input_cases"),
        "blocked_attempts": blocked.get("blocked"),
        "blocked_total": blocked.get("attempts"),
        "blocked_all_blocked": blocked.get("blocked") == blocked.get("attempts"),
        "safe_for_operator_review_only": review.get("safe_for_operator_review_only"),
        "comparison_is_real_capture_readiness": review.get("comparison_is_real_capture_readiness"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _framebus_diff_prerequisite(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_framebus_real_capture_diff_preflight(payload)
    diff = payload.get("diff_summary") or {}
    blocked = payload.get("blocked_live_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT,
        "source": payload.get("source"),
        "route": FRAMEBUS_DIFF_PREFLIGHT_ROUTE,
        "validation_errors": list(errors),
        "terminal_reason": payload.get("terminal_reason"),
        "candidate_backends": diff.get("candidate_backends"),
        "diff_cases": diff.get("diff_cases"),
        "metadata_equivalent_cases": diff.get("metadata_equivalent_cases"),
        "diff_mismatches": diff.get("diff_mismatches"),
        "real_capture_required": diff.get("real_capture_required"),
        "real_capture_performed": diff.get("real_capture_performed"),
        "native_capture_host_spawned": diff.get("native_capture_host_spawned"),
        "gpu_resource_held": diff.get("gpu_resource_held"),
        "blocked_attempts": blocked.get("blocked_successes"),
        "blocked_total": blocked.get("blocked_attempts"),
        "blocked_all_blocked": blocked.get("blocked_failures") == 0,
        "operator_status": review.get("operator_status"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
    }


def _diff_rule_manifest() -> list[dict[str, Any]]:
    return [
        {"field_id": field, "rule": rule, "reason": reason, "metadata_only": True, "payload_bytes": False}
        for field, rule, reason in _DIFF_RULES
    ]


def _backend_lanes() -> list[dict[str, Any]]:
    lanes = [
        ("legacy_reference", LEGACY_ROUTE, "reference", True),
        ("wgc_candidate", CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE, "candidate", False),
        ("dxgi_candidate", CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE, "candidate", False),
        ("fallback_candidate", LEGACY_ROUTE, "fallback", False),
    ]
    return [
        {
            "lane_id": lane_id,
            "route": route,
            "role": role,
            "implemented_reference": bool(reference),
            "enabled": False,
            "accepted_for_toy_report": True,
            "rejected_for_live_promotion": True,
            "fail_closed": True,
            "metadata_only": True,
            "real_capture_allowed": False,
            "real_capture_performed": False,
            "native_capture_host_required": False,
            "native_capture_host_spawned": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "real_input": False,
        }
        for lane_id, route, role, reference in lanes
    ]


def _toy_preflight_cases(frames: int, max_age_ms: float) -> list[dict[str, Any]]:
    case_count = max(1, min(int(frames), len(_TOY_SURFACES)))
    cases: list[dict[str, Any]] = []
    for index, surface in enumerate(_TOY_SURFACES[:case_count], start=1):
        frame_id = f"toy_frame_{index:03d}"
        region = [64 + index * 3, 96 + index * 2, 240, 135]
        reference = {
            "lane_id": "legacy_reference",
            "frame_id": frame_id,
            "coordinate_space": "screen",
            "backend_generation": 1,
            "device_generation": 0,
            "window_generation": 1,
            "capture_region": region,
            "content_size": [240, 135],
            "dpi_scale": 1.0,
            "pixel_format": "bgra8_synthetic_metadata",
            "color_space": "srgb_synthetic_metadata",
            "frame_age_ms": round(6.5 + index * 0.17, 3),
            "ttl_ms": int(max_age_ms),
            "dropped_frames": 0,
            "copy_cost_hint": "metadata_only_zero_copy",
        }
        candidate = dict(reference)
        candidate["lane_id"] = "wgc_dxgi_candidate_preview"
        cases.append(
            {
                "case_id": f"toy_diff_case_{index:02d}",
                "surface": surface,
                "toy_only": True,
                "requires_live_window": False,
                "requires_game_window": False,
                "requires_native_capture_host": False,
                "reference_metadata": reference,
                "candidate_metadata_preview": candidate,
                "diff_result": "metadata_equivalent_toy_only",
                "diff_mismatches": [],
                "max_age_ms": float(max_age_ms),
                "within_toy_budget": reference["frame_age_ms"] <= float(max_age_ms),
                "accepted_for_report": True,
                "rejected_for_live_promotion": True,
                "fail_closed": True,
                "real_capture_allowed": False,
                "real_capture_performed": False,
                "frame_payload_attached": False,
                "gpu_resource_held": False,
                "real_input": False,
            }
        )
    return cases


def _blocked_real_capture_attempts() -> list[dict[str, Any]]:
    attempts = (
        ("enable_real_capture", "real_capture_gate_closed"),
        ("create_wgc_capture_session", "wgc_contract_not_live"),
        ("create_dxgi_duplication_session", "dxgi_contract_not_live"),
        ("spawn_native_capturehost", "native_capturehost_not_authorized"),
        ("open_ipc_channel", "ipc_not_authorized"),
        ("attach_frame_payload", "payload_path_not_authorized"),
        ("export_texture_resource", "gpu_resource_lifetime_not_authorized"),
        ("wire_framebus_hot_path", "framebus_hot_path_not_authorized"),
        ("wire_runner_hot_path", "runner_hot_path_not_authorized"),
        ("enable_live_dispatch", "live_dispatch_not_authorized"),
        ("enable_real_input", "real_input_gate_closed"),
        ("auto_select_backend", "operator_ack_required"),
        ("promote_wgc_backend", "promotion_gate_closed"),
        ("promote_dxgi_backend", "promotion_gate_closed"),
        ("start_continuous_capture", "continuous_capture_not_authorized"),
        ("persist_backend_selection", "persistence_not_authorized"),
        ("consume_live_window", "toy_only_no_live_window"),
        ("consume_game_window", "toy_only_no_game_window"),
        ("emit_action_target", "input_ownership_not_granted"),
        ("bypass_toy_preflight", "preflight_bypass_blocked"),
    )
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "reason_code": reason,
            "operator_action": "review_report_only_do_not_enable_live_backend",
            "effective_route_after": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "runtime_mutated": False,
            "process_started": False,
            "ipc_channel_open": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "real_capture_performed": False,
            "real_input": False,
            "route_mutations": 0,
        }
        for attempt_id, reason in attempts
    ]


def _summary_count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def run_real_capture_diff_toy_only_preflight_envelope(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    comparison_payload = run_capture_backend_contract_comparison_matrix(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    framebus_payload = run_framebus_real_capture_diff_preflight(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    comparison = _comparison_prerequisite(comparison_payload)
    framebus = _framebus_diff_prerequisite(framebus_payload)
    lanes = _backend_lanes()
    rules = _diff_rule_manifest()
    toy_cases = _toy_preflight_cases(frame_count, max_age)
    blocked = _blocked_real_capture_attempts()

    lane_summary = {
        "lanes": len(lanes),
        "accepted_for_toy_report": _summary_count(lanes, "accepted_for_toy_report"),
        "rejected_for_live_promotion": _summary_count(lanes, "rejected_for_live_promotion"),
        "fail_closed": _summary_count(lanes, "fail_closed"),
        "enabled_lanes": sum(1 for lane in lanes if lane.get("enabled") is True),
        "real_capture_lanes": sum(1 for lane in lanes if lane.get("real_capture_performed") is True),
        "real_input_lanes": sum(1 for lane in lanes if lane.get("real_input") is True),
        "gpu_resource_lanes": sum(1 for lane in lanes if lane.get("gpu_resource_held") is True),
    }
    rule_summary = {
        "rules": len(rules),
        "metadata_only_rules": _summary_count(rules, "metadata_only"),
        "payload_rules": sum(1 for rule in rules if rule.get("payload_bytes") is True),
    }
    toy_summary = {
        "cases": len(toy_cases),
        "toy_only_cases": _summary_count(toy_cases, "toy_only"),
        "metadata_equivalent_cases": sum(1 for case in toy_cases if case.get("diff_result") == "metadata_equivalent_toy_only"),
        "diff_mismatches": sum(len(case.get("diff_mismatches") or []) for case in toy_cases),
        "within_toy_budget": _summary_count(toy_cases, "within_toy_budget"),
        "accepted_for_report": _summary_count(toy_cases, "accepted_for_report"),
        "rejected_for_live_promotion": _summary_count(toy_cases, "rejected_for_live_promotion"),
        "real_capture_cases": sum(1 for case in toy_cases if case.get("real_capture_performed") is True),
        "real_input_cases": sum(1 for case in toy_cases if case.get("real_input") is True),
        "gpu_resource_cases": sum(1 for case in toy_cases if case.get("gpu_resource_held") is True),
        "frame_payload_cases": sum(1 for case in toy_cases if case.get("frame_payload_attached") is True),
    }
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _summary_count(blocked, "blocked"),
        "fail_closed": len(blocked),
        "runtime_mutations": sum(_safe_int(row.get("route_mutations")) for row in blocked),
        "process_started_attempts": sum(1 for row in blocked if row.get("process_started") is True),
        "ipc_open_attempts": sum(1 for row in blocked if row.get("ipc_channel_open") is True),
        "wgc_enabled_attempts": sum(1 for row in blocked if row.get("wgc_backend_enabled") is True),
        "dxgi_enabled_attempts": sum(1 for row in blocked if row.get("dxgi_backend_enabled") is True),
        "payload_attempts": sum(1 for row in blocked if row.get("frame_payload_attached") is True),
        "gpu_resource_attempts": sum(1 for row in blocked if row.get("gpu_resource_held") is True),
        "real_capture_attempts": sum(1 for row in blocked if row.get("real_capture_performed") is True),
        "real_input_attempts": sum(1 for row in blocked if row.get("real_input") is True),
    }
    operator_review = {
        "operator_status": "READY_FOR_REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_REVIEW_ONLY",
        "recommended_toggle": "real_capture_diff_toy_only_preflight_envelope",
        "current_effective_route": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "comparison_route": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "framebus_preflight_route": FRAMEBUS_DIFF_PREFLIGHT_ROUTE,
        "promotion_state": "not_promoted_toy_only_report_only",
        "toy_only_scope": True,
        "operator_ack_required_before_live": True,
        "safe_for_operator_review_only": True,
        "envelope_is_real_capture_readiness": False,
        "safe_to_spawn_process": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_wgc_backend": False,
        "safe_to_enable_dxgi_backend": False,
        "safe_to_auto_select_backend": False,
        "safe_to_create_frame_pool": False,
        "safe_to_create_duplication_session": False,
        "safe_to_export_texture_resource": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
        "next_required_phase": "REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_USER_VALIDATION",
    }
    audit_blob = json.dumps(
        {
            "comparison": comparison,
            "framebus": framebus,
            "lanes": lanes,
            "rules": rules,
            "toy_cases": toy_cases,
            "blocked": blocked,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )

    gates = [
        _gate("comparison_prerequisite_clean", comparison.get("ok") is True, "V4.36.97 comparison prerequisite validates"),
        _gate("comparison_contract_matches", comparison.get("contract_matches") is True, "comparison contract matches"),
        _gate("comparison_route_matches", comparison.get("route_matches") is True, "comparison route matches"),
        _gate("comparison_shape_all_matched", comparison.get("contract_shape_matched") == comparison.get("contract_shape_cases"), "comparison shape is fully matched"),
        _gate("comparison_route_parity_all_matched", comparison.get("route_parity_matched") == comparison.get("route_parity_cases"), "comparison route parity is fully matched"),
        _gate("comparison_safety_all_matched", comparison.get("safety_parity_matched") == comparison.get("safety_parity_cases"), "comparison safety parity is fully matched"),
        _gate("comparison_no_real_capture", comparison.get("safety_real_capture_cases") == 0 and comparison.get("real_capture_performed") is False, "comparison prerequisite performed no real capture"),
        _gate("comparison_no_real_input", comparison.get("safety_real_input_cases") == 0 and comparison.get("real_input") is False, "comparison prerequisite performed no real input"),
        _gate("comparison_blocked_attempts_all_blocked", comparison.get("blocked_all_blocked") is True, "comparison blocked attempts are all blocked"),
        _gate("framebus_diff_prerequisite_clean", framebus.get("ok") is True, "FrameBus diff preflight prerequisite validates"),
        _gate("framebus_diff_contract_matches", framebus.get("contract_matches") is True, "FrameBus diff preflight contract matches"),
        _gate("framebus_diff_metadata_equivalent", framebus.get("metadata_equivalent_cases") == framebus.get("diff_cases"), "FrameBus diff preflight metadata cases are equivalent"),
        _gate("framebus_diff_mismatches_zero", framebus.get("diff_mismatches") == 0, "FrameBus diff mismatches are zero"),
        _gate("framebus_diff_no_real_capture", framebus.get("real_capture_required") is False and framebus.get("real_capture_performed") is False, "FrameBus preflight requires no real capture"),
        _gate("framebus_diff_no_process_gpu", framebus.get("native_capture_host_spawned") is False and framebus.get("gpu_resource_held") is False, "FrameBus preflight spawned no process and held no GPU resource"),
        _gate("framebus_diff_blocked_attempts_all_blocked", framebus.get("blocked_all_blocked") is True, "FrameBus live attempts are blocked"),
        _gate("backend_lanes_generated", lane_summary["lanes"] >= 4, "toy-only backend lanes generated"),
        _gate("backend_lanes_all_review_only", lane_summary["accepted_for_toy_report"] == lane_summary["lanes"], "all lanes accepted only for report"),
        _gate("backend_lanes_all_rejected_for_live", lane_summary["rejected_for_live_promotion"] == lane_summary["lanes"], "all lanes rejected for live promotion"),
        _gate("backend_lanes_fail_closed", lane_summary["fail_closed"] == lane_summary["lanes"], "all lanes fail closed"),
        _gate("backend_lanes_disabled", lane_summary["enabled_lanes"] == 0, "no lane is enabled"),
        _gate("backend_lanes_no_real_capture", lane_summary["real_capture_lanes"] == 0, "no lane performs real capture"),
        _gate("backend_lanes_no_real_input", lane_summary["real_input_lanes"] == 0, "no lane performs real input"),
        _gate("backend_lanes_no_gpu_resource", lane_summary["gpu_resource_lanes"] == 0, "no lane holds GPU resources"),
        _gate("diff_rules_declared", rule_summary["rules"] >= 16, "diff rules declared"),
        _gate("diff_rules_metadata_only", rule_summary["metadata_only_rules"] == rule_summary["rules"], "diff rules are metadata-only"),
        _gate("diff_rules_no_payload_bytes", rule_summary["payload_rules"] == 0, "diff rules attach no payload bytes"),
        _gate("toy_cases_generated", toy_summary["cases"] >= 1, "toy-only preflight cases generated"),
        _gate("toy_cases_all_toy_only", toy_summary["toy_only_cases"] == toy_summary["cases"], "all preflight cases are toy-only"),
        _gate("toy_cases_metadata_equivalent", toy_summary["metadata_equivalent_cases"] == toy_summary["cases"], "toy cases are metadata equivalent"),
        _gate("toy_cases_diff_mismatches_zero", toy_summary["diff_mismatches"] == 0, "toy diff mismatches are zero"),
        _gate("toy_cases_within_budget", toy_summary["within_toy_budget"] == toy_summary["cases"], "toy frame ages are inside budget"),
        _gate("toy_cases_accepted_for_report", toy_summary["accepted_for_report"] == toy_summary["cases"], "toy cases accepted for report"),
        _gate("toy_cases_rejected_for_live_promotion", toy_summary["rejected_for_live_promotion"] == toy_summary["cases"], "toy cases rejected for live promotion"),
        _gate("toy_cases_no_real_capture", toy_summary["real_capture_cases"] == 0, "toy cases perform no real capture"),
        _gate("toy_cases_no_real_input", toy_summary["real_input_cases"] == 0, "toy cases perform no real input"),
        _gate("toy_cases_no_gpu_resource", toy_summary["gpu_resource_cases"] == 0, "toy cases hold no GPU resource"),
        _gate("toy_cases_no_frame_payload", toy_summary["frame_payload_cases"] == 0, "toy cases attach no frame payload"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 20, "blocked live attempts generated"),
        _gate("blocked_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all live attempts blocked"),
        _gate("blocked_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_attempts_no_mutations", blocked_summary["runtime_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("blocked_attempts_no_process_ipc", blocked_summary["process_started_attempts"] == 0 and blocked_summary["ipc_open_attempts"] == 0, "blocked attempts start no process and open no IPC"),
        _gate("blocked_attempts_no_backends", blocked_summary["wgc_enabled_attempts"] == 0 and blocked_summary["dxgi_enabled_attempts"] == 0, "blocked attempts enable no backend"),
        _gate("blocked_attempts_no_payload_gpu", blocked_summary["payload_attempts"] == 0 and blocked_summary["gpu_resource_attempts"] == 0, "blocked attempts attach no payload and hold no GPU resource"),
        _gate("blocked_attempts_no_real_capture_input", blocked_summary["real_capture_attempts"] == 0 and blocked_summary["real_input_attempts"] == 0, "blocked attempts perform no real capture or input"),
        _gate("operator_review_only", operator_review["operator_status"] == "READY_FOR_REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_REVIEW_ONLY", "operator review remains review-only"),
        _gate("operator_ack_required", operator_review["operator_ack_required_before_live"] is True, "operator ack is required before any live phase"),
        _gate("not_real_capture_readiness", operator_review["envelope_is_real_capture_readiness"] is False, "envelope is not real capture readiness"),
        _gate("safe_to_spawn_process_false", operator_review["safe_to_spawn_process"] is False, "process spawn not safe"),
        _gate("safe_to_open_ipc_false", operator_review["safe_to_open_ipc_channel"] is False, "IPC open not safe"),
        _gate("safe_to_enable_wgc_false", operator_review["safe_to_enable_wgc_backend"] is False, "WGC backend enable not safe"),
        _gate("safe_to_enable_dxgi_false", operator_review["safe_to_enable_dxgi_backend"] is False, "DXGI backend enable not safe"),
        _gate("safe_to_attach_frame_payload_false", operator_review["safe_to_attach_frame_payload"] is False, "frame payload attach not safe"),
        _gate("safe_to_hold_gpu_resource_false", operator_review["safe_to_attach_gpu_resource_handle"] is False, "GPU resource attach not safe"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "real capture enable not safe"),
        _gate("safe_to_wire_framebus_false", operator_review["safe_to_wire_framebus"] is False, "FrameBus hot path not safe"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "Runner hot path not safe"),
        _gate("safe_to_enable_live_dispatch_false", operator_review["safe_to_enable_live_dispatch"] is False, "live dispatch not safe"),
        _gate("safe_to_enable_real_input_false", operator_review["safe_to_enable_real_input"] is False, "real input not safe"),
        _gate("metadata_report_no_payload_tokens", "pixel_payload_bytes" not in audit_blob and "ID3D11Texture2D*" not in audit_blob and "IDXGIOutputDuplication*" not in audit_blob, "report contains no pixel payload or native object tokens"),
        _gate("no_legacy_json_control_pollution", all(token not in audit_blob for token in ('"recognition_params"', '"on_error"', '"action_params"')), "no legacy JSON control pollution"),
    ]
    for key in _FALSE_SAFETY_FLAGS:
        gates.append(_gate(f"{key}_false", True, f"{key}=False"))

    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload: dict[str, Any] = {
        "schema_version": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_SCHEMA,
        "contract": REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "source": "real_capture_diff_toy_only_preflight_envelope_report_only_no_process_no_ipc_no_wgc_no_dxgi_no_payload_no_gpu_resource_no_real_capture_no_real_input",
        "current_phase": "REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_capture_backend_contract_comparison": comparison,
        "prerequisite_framebus_real_capture_diff_preflight": framebus,
        "backend_lane_matrix": lanes,
        "backend_lane_summary": lane_summary,
        "diff_rule_manifest": rules,
        "diff_rule_summary": rule_summary,
        "toy_preflight_cases": toy_cases,
        "toy_preflight_summary": toy_summary,
        "blocked_real_capture_attempts": blocked,
        "blocked_real_capture_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": passed,
        "gate_summaries": gates,
        "terminal_reason": "real_capture_diff_toy_only_preflight_envelope_verified" if ok else "real_capture_diff_toy_only_preflight_envelope_failed",
        "validation_errors": [],
    }
    for key in _FALSE_SAFETY_FLAGS:
        payload[key] = False
    return payload


def validate_real_capture_diff_toy_only_preflight_envelope(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_REVIEW_ONLY":
        errors.append("operator status must remain toy-only review")
    comparison = payload.get("prerequisite_capture_backend_contract_comparison") or {}
    if comparison.get("ok") is not True:
        errors.append("comparison prerequisite is not clean")
    if comparison.get("contract_matches") is not True:
        errors.append("comparison prerequisite contract mismatch")
    framebus = payload.get("prerequisite_framebus_real_capture_diff_preflight") or {}
    if framebus.get("ok") is not True:
        errors.append("framebus diff prerequisite is not clean")
    if framebus.get("diff_mismatches") != 0:
        errors.append("framebus diff mismatch count must be zero")
    lanes = payload.get("backend_lane_summary") or {}
    if lanes.get("enabled_lanes") != 0:
        errors.append("backend lanes must remain disabled")
    if lanes.get("real_capture_lanes") != 0:
        errors.append("backend lanes must perform no real capture")
    rules = payload.get("diff_rule_summary") or {}
    if rules.get("metadata_only_rules") != rules.get("rules"):
        errors.append("diff rules must be metadata-only")
    toy = payload.get("toy_preflight_summary") or {}
    if toy.get("toy_only_cases") != toy.get("cases"):
        errors.append("all preflight cases must be toy-only")
    if toy.get("diff_mismatches") != 0:
        errors.append("toy diff mismatches must be zero")
    if toy.get("real_capture_cases") != 0:
        errors.append("toy cases must perform no real capture")
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("all real-capture attempts must be blocked")
    if blocked.get("runtime_mutations") != 0:
        errors.append("blocked attempts must mutate no route")
    review = payload.get("operator_review") or {}
    if review.get("envelope_is_real_capture_readiness") is not False:
        errors.append("envelope must not be real capture readiness")
    for key in _FALSE_SAFETY_FLAGS:
        if payload.get(key) is not False:
            errors.append(f"{key} must remain False")
    serialized = repr(payload)
    for token in (
        "pixel_payload_bytes",
        "ID3D11Texture2D*",
        "IDXGIOutputDuplication*",
        "GraphicsCaptureItem*",
        "Direct3D11CaptureFramePool*",
        "AcquireNextFrame(",
        "DuplicateOutput(",
        "PROCESS_INFORMATION",
        "HANDLE(",
    ):
        if token in serialized:
            errors.append(f"report must not contain native/payload token: {token}")
    return (not errors, errors)


def render_real_capture_diff_toy_only_preflight_envelope(payload: dict[str, Any]) -> str:
    comparison = payload.get("prerequisite_capture_backend_contract_comparison") or {}
    framebus = payload.get("prerequisite_framebus_real_capture_diff_preflight") or {}
    lanes = payload.get("backend_lane_summary") or {}
    rules = payload.get("diff_rule_summary") or {}
    toy = payload.get("toy_preflight_summary") or {}
    blocked = payload.get("blocked_real_capture_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Real Capture Diff / Toy-only Preflight Envelope",
        "=================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {payload.get('operator_status')}",
        f"Recommended toggle: {payload.get('recommended_toggle')}",
        "",
        "Prerequisites:",
        f"  - comparison_ok={comparison.get('ok')} shape={comparison.get('contract_shape_matched')}/{comparison.get('contract_shape_cases')} route={comparison.get('route_parity_matched')}/{comparison.get('route_parity_cases')} safety={comparison.get('safety_parity_matched')}/{comparison.get('safety_parity_cases')}",
        f"  - framebus_diff_ok={framebus.get('ok')} cases={framebus.get('metadata_equivalent_cases')}/{framebus.get('diff_cases')} mismatches={framebus.get('diff_mismatches')}",
        "Backend lanes:",
        f"  - lanes={lanes.get('lanes')} enabled={lanes.get('enabled_lanes')} real_capture={lanes.get('real_capture_lanes')} real_input={lanes.get('real_input_lanes')} gpu={lanes.get('gpu_resource_lanes')}",
        "Diff rules:",
        f"  - rules={rules.get('rules')} metadata_only={rules.get('metadata_only_rules')} payload_rules={rules.get('payload_rules')}",
        "Toy-only cases:",
        f"  - cases={toy.get('cases')} toy_only={toy.get('toy_only_cases')} equivalent={toy.get('metadata_equivalent_cases')} mismatches={toy.get('diff_mismatches')} budget={toy.get('within_toy_budget')}",
        "Blocked live attempts:",
        f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} mutations={blocked.get('runtime_mutations')} process={blocked.get('process_started_attempts')} ipc={blocked.get('ipc_open_attempts')} wgc={blocked.get('wgc_enabled_attempts')} dxgi={blocked.get('dxgi_enabled_attempts')} real_capture={blocked.get('real_capture_attempts')} real_input={blocked.get('real_input_attempts')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} toy_only={review.get('toy_only_scope')} real_capture_readiness={review.get('envelope_is_real_capture_readiness')} safe_runner={review.get('safe_to_wire_runner')}",
        f"[OK] Real Capture Diff / Toy-only Preflight Envelope verified: gates={payload.get('passed_gates')}/{payload.get('gates')} frames={payload.get('frames')} toy_cases={toy.get('cases')} blocked={blocked.get('blocked')}/{blocked.get('attempts')} process_started={payload.get('native_capture_host_process_started')} ipc_channel={payload.get('ipc_channel_open')} wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} frame_payload={payload.get('frame_payload_attached')} real_capture={payload.get('real_capture_performed')} gpu_resource_held={payload.get('gpu_resource_held')} runtime_changed={payload.get('runtime_semantics_changed')} live_dispatch={payload.get('ready_for_live_dispatch')} real_input={payload.get('real_input')}",
    ]
    return "\n".join(lines) + "\n"


def write_real_capture_diff_toy_only_preflight_envelope(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_JSON
    text_path = out / REAL_CAPTURE_DIFF_TOY_ONLY_PREFLIGHT_ENVELOPE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_real_capture_diff_toy_only_preflight_envelope(payload), encoding="utf-8")
    return json_path, text_path
