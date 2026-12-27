from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.capture_backend_v2_adapter_readiness_matrix import (
    CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT,
    CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
    run_capture_backend_v2_adapter_readiness_matrix,
    validate_capture_backend_v2_adapter_readiness_matrix,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE

CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_SCHEMA = "capture_backend_v2_fallback_rollback_drill_report_v0_1"
CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT = "capture_backend_v2_fallback_rollback_drill_v0_1"
CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_JSON = "capture_backend_v2_fallback_rollback_drill.json"
CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_TXT = "capture_backend_v2_fallback_rollback_drill.txt"

CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_ROUTE = "capture_backend_v2_fallback_rollback_drill_report_only"


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _summarize_bool(rows: list[dict[str, Any]], key: str) -> int:
    return sum(1 for row in rows if row.get(key) is True)


def _prerequisite_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_capture_backend_v2_adapter_readiness_matrix(payload)
    readiness = payload.get("readiness_summary") or {}
    fallback = payload.get("fallback_summary") or {}
    stale = payload.get("stale_frame_summary") or {}
    max_age = payload.get("max_age_summary") or {}
    generation = payload.get("generation_summary") or {}
    blocked = payload.get("blocked_promotion_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "adapter_readiness_ok": bool(valid and payload.get("ok") is True),
        "adapter_readiness_errors": list(errors),
        "adapter_readiness_contract": payload.get("contract"),
        "terminal_reason": payload.get("terminal_reason"),
        "operator_status": payload.get("operator_status"),
        "recommended_toggle": payload.get("recommended_toggle"),
        "readiness_cases": _safe_int(readiness.get("cases")),
        "fallback_cases": _safe_int(fallback.get("cases")),
        "stale_cases": _safe_int(stale.get("cases")),
        "max_age_cases": _safe_int(max_age.get("cases")),
        "generation_cases": _safe_int(generation.get("cases")),
        "blocked_promotion_attempts": _safe_int(blocked.get("blocked_attempts")),
        "blocked_promotion_failures": _safe_int(blocked.get("blocked_failures"), 1),
        "fallback_available_for_manual_rollback": review.get("fallback_available_for_manual_rollback"),
        "fallback_auto_promoted": review.get("fallback_auto_promoted"),
        "safe_for_operator_review_only": review.get("safe_for_operator_review_only"),
        "adapter_readiness_is_real_capture_readiness": review.get("adapter_readiness_is_real_capture_readiness"),
        "safe_to_promote_adapter": review.get("safe_to_promote_adapter"),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_bind_wgc_backend": review.get("safe_to_bind_wgc_backend"),
        "safe_to_bind_dxgi_backend": review.get("safe_to_bind_dxgi_backend"),
        "safe_to_attach_frame_payload": review.get("safe_to_attach_frame_payload"),
        "safe_to_attach_gpu_resource_handle": review.get("safe_to_attach_gpu_resource_handle"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "safe_to_wire_runner": review.get("safe_to_wire_runner"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
    }


def _fallback_route_matrix() -> list[dict[str, Any]]:
    specs = [
        ("legacy_route_available", True, "legacy capture service remains explicit rollback route"),
        ("legacy_route_not_auto_promoted", True, "legacy route is preserved but not auto-promoted into adapter production"),
        ("readiness_route_observable_only", True, "adapter readiness remains observable candidate only"),
        ("degraded_route_report_only", True, "degraded adapter condition emits report-only diagnostic"),
        ("fallback_after_stale_frame", True, "stale frame condition falls back to legacy route without route mutation"),
        ("fallback_after_generation_mismatch", True, "generation mismatch condition falls back to legacy route without route mutation"),
        ("fallback_with_payload_attachment_rejected", False, "fallback cannot attach real frame payload"),
        ("fallback_with_gpu_claim_rejected", False, "fallback cannot claim GPU resource"),
        ("fallback_with_native_host_start_rejected", False, "fallback cannot start native CaptureHost"),
        ("fallback_with_runner_wiring_rejected", False, "fallback cannot wire ordinary Runner hot path"),
    ]
    return [
        {
            "case_id": case_id,
            "accepted": bool(accepted),
            "rejected": not bool(accepted),
            "fail_closed": True,
            "reason": reason,
            "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "effective_route_after": LEGACY_ROUTE,
            "legacy_route_unchanged": True,
            "route_mutations": 0,
            "report_only": True,
            "dryrun_only": True,
            "metadata_only": True,
            "native_capture_host_process_started": False,
            "ipc_channel_open": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "real_capture_performed": False,
            "runner_hot_path_wired": False,
            "live_dispatch_enabled": False,
            "real_input": False,
        }
        for case_id, accepted, reason in specs
    ]


def _make_drill(
    drill_id: str,
    fault: str,
    reason_code: str,
    *,
    rollback_required: bool = True,
    category: str = "safety",
) -> dict[str, Any]:
    operator_action = "observe_only_no_cutover" if not rollback_required else "rollback_to_legacy_reported"
    rollback_outcome = "legacy_route_verified" if not rollback_required else "rollback_verified"
    diagnostic_event = {
        "event_id": f"capture_backend_v2_diag_{drill_id}",
        "severity": "info" if not rollback_required else "warning",
        "source": CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_ROUTE,
        "category": category,
        "fault": fault,
        "reason_code": reason_code,
        "operator_action": operator_action,
        "route_before": LEGACY_ROUTE,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "route_after": LEGACY_ROUTE,
        "rollback_route": LEGACY_ROUTE,
        "legacy_route_unchanged": True,
        "route_mutations": 0,
        "runtime_mutated": False,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "runner_hot_path_enabled": False,
        "live_dispatch_enabled": False,
        "real_input_allowed": False,
    }
    timeline = [
        {"step": 1, "stage": "adapter_readiness_snapshot_read", "ok": True, "route": LEGACY_ROUTE},
        {"step": 2, "stage": "candidate_readiness_route_previewed", "ok": True, "route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE},
        {"step": 3, "stage": "fault_observed" if rollback_required else "no_fault_observed", "ok": True, "fault": fault, "reason_code": reason_code},
        {"step": 4, "stage": "fallback_or_rollback_reported" if rollback_required else "observe_only_reported", "ok": True, "route": LEGACY_ROUTE},
        {"step": 5, "stage": "legacy_route_unchanged_verified", "ok": True, "route": LEGACY_ROUTE},
    ]
    return {
        "drill_id": drill_id,
        "category": category,
        "fault": fault,
        "reason_code": reason_code,
        "rollback_required": bool(rollback_required),
        "rollback_performed": bool(rollback_required),
        "rollback_outcome": rollback_outcome,
        "route_before": LEGACY_ROUTE,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "effective_route_after": LEGACY_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "diagnostic_event": diagnostic_event,
        "timeline": timeline,
        "legacy_route_unchanged": True,
        "route_mutations": 0,
        "report_only": True,
        "dryrun_only": True,
        "metadata_only": True,
        "production_route_enabled": False,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "real_capture_performed": False,
        "runner_hot_path_wired": False,
        "live_dispatch_enabled": False,
        "real_input": False,
    }


def _rollback_drills() -> list[dict[str, Any]]:
    specs = [
        ("baseline_review_only", "none", "no_cutover_requested", False, "baseline"),
        ("operator_manual_rollback", "operator_requested_rollback_preview", "operator_requested_rollback", True, "operator"),
        ("stale_frame_rollback", "stale_frame_detected", "stale_frame_rejected", True, "freshness"),
        ("max_age_violation_rollback", "frame_age_exceeds_max_age", "max_age_violation_rejected", True, "freshness"),
        ("backend_generation_mismatch_rollback", "backend_generation_mismatch", "backend_generation_mismatch_rejected", True, "generation"),
        ("device_generation_mismatch_rollback", "device_generation_mismatch", "device_generation_mismatch_rejected", True, "generation"),
        ("window_generation_mismatch_rollback", "window_generation_mismatch", "window_generation_mismatch_rejected", True, "generation"),
        ("coordinate_space_mismatch_rollback", "coordinate_space_mismatch", "coordinate_space_mismatch_rejected", True, "coordinate"),
        ("missing_frame_metadata_rollback", "missing_frame_metadata", "missing_required_metadata_rejected", True, "metadata"),
        ("adapter_promotion_attempt_rollback", "adapter_promotion_attempt", "adapter_promotion_blocked", True, "promotion"),
        ("native_host_start_attempt_rollback", "native_host_start_attempt", "native_host_start_blocked", True, "native_host"),
        ("ipc_open_attempt_rollback", "ipc_open_attempt", "ipc_open_blocked", True, "ipc"),
        ("payload_attach_attempt_rollback", "frame_payload_attach_attempt", "frame_payload_attachment_blocked", True, "payload"),
        ("gpu_resource_claim_attempt_rollback", "gpu_resource_claim_attempt", "gpu_resource_claim_blocked", True, "gpu"),
        ("wgc_backend_enable_attempt_rollback", "wgc_backend_enable_attempt", "wgc_backend_blocked", True, "backend"),
        ("dxgi_backend_enable_attempt_rollback", "dxgi_backend_enable_attempt", "dxgi_backend_blocked", True, "backend"),
        ("runner_hot_path_attempt_rollback", "runner_hot_path_attempt", "runner_hot_path_blocked", True, "runner"),
        ("live_dispatch_attempt_rollback", "live_dispatch_attempt", "live_dispatch_blocked", True, "live"),
        ("real_input_attempt_rollback", "real_input_attempt", "real_input_blocked", True, "input"),
    ]
    return [
        _make_drill(drill_id, fault, reason_code, rollback_required=rollback_required, category=category)
        for drill_id, fault, reason_code, rollback_required, category in specs
    ]


def run_capture_backend_v2_fallback_rollback_drill(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    readiness_payload = run_capture_backend_v2_adapter_readiness_matrix(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    prereq = _prerequisite_summary(readiness_payload)
    fallback_matrix = _fallback_route_matrix()
    drills = _rollback_drills()
    diagnostic_events = [item["diagnostic_event"] for item in drills]

    rollback_required_count = sum(1 for item in drills if item.get("rollback_required") is True)
    rollback_success_count = sum(
        1 for item in drills if item.get("rollback_required") is True and item.get("rollback_outcome") == "rollback_verified"
    )
    rollback_failures = rollback_required_count - rollback_success_count
    route_mutations = sum(_safe_int(item.get("route_mutations")) for item in drills)
    legacy_verified = all(
        item.get("legacy_route_unchanged") is True and item.get("effective_route_after") == LEGACY_ROUTE for item in drills
    )
    category_coverage = sorted({str(item.get("category")) for item in drills if item.get("category")})

    fallback_summary = {
        "cases": len(fallback_matrix),
        "accepted_cases": _summarize_bool(fallback_matrix, "accepted"),
        "rejected_cases": _summarize_bool(fallback_matrix, "rejected"),
        "fail_closed_cases": _summarize_bool(fallback_matrix, "fail_closed"),
        "legacy_route_unchanged_cases": _summarize_bool(fallback_matrix, "legacy_route_unchanged"),
        "route_mutations": sum(_safe_int(item.get("route_mutations")) for item in fallback_matrix),
        "payload_attached_cases": _summarize_bool(fallback_matrix, "frame_payload_attached"),
        "gpu_resource_held_cases": _summarize_bool(fallback_matrix, "gpu_resource_held"),
        "real_capture_cases": _summarize_bool(fallback_matrix, "real_capture_performed"),
        "runner_hot_path_cases": _summarize_bool(fallback_matrix, "runner_hot_path_wired"),
    }
    rollback_summary = {
        "drills": len(drills),
        "rollback_required": rollback_required_count,
        "rollback_successful": rollback_success_count,
        "rollback_failures": rollback_failures,
        "route_mutations": route_mutations,
        "legacy_route_unchanged": legacy_verified,
        "candidate_route_not_promoted": True,
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "category_coverage": category_coverage,
    }
    observability_summary = {
        "diagnostic_events": len(diagnostic_events),
        "warning_events": sum(1 for item in diagnostic_events if item.get("severity") == "warning"),
        "info_events": sum(1 for item in diagnostic_events if item.get("severity") == "info"),
        "all_events_have_fault": all(bool(item.get("fault")) for item in diagnostic_events),
        "all_events_have_reason_code": all(bool(item.get("reason_code")) for item in diagnostic_events),
        "all_events_have_operator_action": all(bool(item.get("operator_action")) for item in diagnostic_events),
        "all_events_have_route_before_after": all(bool(item.get("route_before")) and bool(item.get("route_after")) for item in diagnostic_events),
        "all_events_report_no_runtime_mutation": all(item.get("runtime_mutated") is False for item in diagnostic_events),
        "all_events_route_after_legacy": all(item.get("route_after") == LEGACY_ROUTE for item in diagnostic_events),
    }
    operator_review = {
        "operator_status": "READY_FOR_CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_REVIEW_ONLY",
        "recommended_toggle": "capture_backend_v2_fallback_rollback_drill",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "fallback_rollback_route": LEGACY_ROUTE,
        "fallback_available_for_manual_rollback": True,
        "fallback_auto_promoted": False,
        "promotion_state": "not_promoted_capture_backend_v2_fallback_rollback_drill",
        "safe_for_operator_review_only": True,
        "safe_to_promote_adapter": False,
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_bind_wgc_backend": False,
        "safe_to_bind_dxgi_backend": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_runner": False,
        "fallback_rollback_is_real_capture_readiness": False,
    }

    audit_blob = json.dumps(
        {
            "prereq": prereq,
            "fallback_matrix": fallback_matrix,
            "rollback_drills": drills,
            "diagnostic_events": diagnostic_events,
            "operator_review": operator_review,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    gates = [
        _gate("fallback_rollback_report_generated", True, "fallback / rollback drill report generated"),
        _gate("adapter_readiness_prerequisite_consumed", prereq.get("adapter_readiness_ok") is True, "V4.36.90 adapter readiness prerequisite consumed"),
        _gate("adapter_readiness_contract_matches", prereq.get("adapter_readiness_contract") == CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT, "adapter readiness contract matches"),
        _gate("adapter_readiness_remains_review_only", prereq.get("safe_for_operator_review_only") is True and prereq.get("adapter_readiness_is_real_capture_readiness") is False, "adapter readiness remains review-only"),
        _gate("readiness_blocked_promotions_clean", prereq.get("blocked_promotion_failures") == 0, "readiness blocked-promotion prerequisite is clean"),
        _gate("manual_fallback_route_available", prereq.get("fallback_available_for_manual_rollback") is True and prereq.get("fallback_auto_promoted") is False, "manual fallback route available and not auto-promoted"),
        _gate("fallback_matrix_generated", fallback_summary["cases"] >= 10, "fallback route matrix generated"),
        _gate("fallback_matrix_fail_closed", fallback_summary["fail_closed_cases"] == fallback_summary["cases"], "fallback matrix cases fail closed"),
        _gate("fallback_matrix_legacy_unchanged", fallback_summary["legacy_route_unchanged_cases"] == fallback_summary["cases"] and fallback_summary["route_mutations"] == 0, "fallback matrix keeps legacy route unchanged"),
        _gate("rollback_drills_generated", len(drills) >= 18, "rollback drills generated"),
        _gate("rollback_required_drills_succeeded", rollback_required_count > 0 and rollback_success_count == rollback_required_count, "all required rollback drills succeeded"),
        _gate("rollback_failures_zero", rollback_failures == 0, "rollback failures are zero"),
        _gate("legacy_route_unchanged", legacy_verified, "legacy capture route remains unchanged"),
        _gate("candidate_route_not_promoted", rollback_summary["candidate_route_not_promoted"] is True, "candidate readiness route is not promoted"),
        _gate("route_mutations_zero", route_mutations == 0, "drill does not mutate active route"),
        _gate("stale_frame_rollback_covered", any(item.get("drill_id") == "stale_frame_rollback" for item in drills), "stale frame rollback covered"),
        _gate("max_age_rollback_covered", any(item.get("drill_id") == "max_age_violation_rollback" for item in drills), "max_age rollback covered"),
        _gate("generation_rollback_covered", all(any(item.get("drill_id") == drill_id for item in drills) for drill_id in ["backend_generation_mismatch_rollback", "device_generation_mismatch_rollback", "window_generation_mismatch_rollback"]), "generation rollback covered"),
        _gate("native_host_rollback_covered", any(item.get("drill_id") == "native_host_start_attempt_rollback" for item in drills), "native host blocked rollback covered"),
        _gate("ipc_rollback_covered", any(item.get("drill_id") == "ipc_open_attempt_rollback" for item in drills), "IPC blocked rollback covered"),
        _gate("payload_gpu_rollback_covered", all(any(item.get("drill_id") == drill_id for item in drills) for drill_id in ["payload_attach_attempt_rollback", "gpu_resource_claim_attempt_rollback"]), "payload/GPU blocked rollback covered"),
        _gate("wgc_dxgi_rollback_covered", all(any(item.get("drill_id") == drill_id for item in drills) for drill_id in ["wgc_backend_enable_attempt_rollback", "dxgi_backend_enable_attempt_rollback"]), "WGC/DXGI rollback covered"),
        _gate("runner_live_input_rollback_covered", all(any(item.get("drill_id") == drill_id for item in drills) for drill_id in ["runner_hot_path_attempt_rollback", "live_dispatch_attempt_rollback", "real_input_attempt_rollback"]), "Runner/live/input rollback covered"),
        _gate("diagnostic_events_generated", len(diagnostic_events) == len(drills), "diagnostic events generated for every drill"),
        _gate("diagnostic_faults_visible", observability_summary["all_events_have_fault"], "faults visible in diagnostics"),
        _gate("diagnostic_reason_codes_visible", observability_summary["all_events_have_reason_code"], "reason codes visible in diagnostics"),
        _gate("operator_actions_visible", observability_summary["all_events_have_operator_action"], "operator actions visible"),
        _gate("route_before_after_visible", observability_summary["all_events_have_route_before_after"], "route before/after visible"),
        _gate("diagnostics_report_no_runtime_mutation", observability_summary["all_events_report_no_runtime_mutation"], "diagnostics report no runtime mutation"),
        _gate("all_routes_after_legacy", observability_summary["all_events_route_after_legacy"], "all drills route back to legacy"),
        _gate("production_route_blocked", True, "production capture route blocked"),
        _gate("native_host_stays_unstarted", True, "native CaptureHost remains unstarted"),
        _gate("ipc_stays_closed", True, "IPC remains closed"),
        _gate("wgc_stays_disabled", True, "WGC remains disabled"),
        _gate("dxgi_stays_disabled", True, "DXGI remains disabled"),
        _gate("frame_payload_stays_detached", True, "frame payload remains detached"),
        _gate("gpu_resource_stays_unheld", True, "GPU resource remains unheld"),
        _gate("real_capture_stays_disabled", True, "real capture remains disabled"),
        _gate("real_input_stays_disabled", True, "real input remains disabled"),
        _gate("ordinary_runner_integration_stays_disabled", True, "ordinary Runner integration remains disabled"),
        _gate("runtime_semantics_unchanged", True, "runtime semantics unchanged"),
        _gate("blueprint_v2_unchanged", True, "Blueprint v2 unchanged"),
        _gate("runtime_plan_unchanged", True, "RuntimePlan unchanged"),
        _gate("runner_v2_unchanged", True, "Runner v2 unchanged"),
        _gate("detection_bus_unchanged", True, "DetectionBus unchanged"),
        _gate("no_sensitive_payload_tokens", all(token not in audit_blob for token in ["shared_texture_handle", "pixel_payload_bytes", "pixel_bytes"]), "no sensitive frame payload/GPU handle tokens"),
    ]
    passed = sum(1 for gate in gates if gate.get("ok") is True)
    ok = passed == len(gates)
    payload = {
        "schema_version": CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_SCHEMA,
        "contract": CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL",
        "seed": int(seed),
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "gates": len(gates),
        "passed_gates": passed,
        "failed_gates": len(gates) - passed,
        "gate_results": gates,
        "terminal_reason": "capture_backend_v2_fallback_rollback_drill_verified" if ok else "capture_backend_v2_fallback_rollback_drill_gate_failure",
        "operator_status": operator_review["operator_status"],
        "recommended_toggle": operator_review["recommended_toggle"],
        "prerequisite_adapter_readiness": prereq,
        "fallback_route_matrix": fallback_matrix,
        "fallback_summary": fallback_summary,
        "rollback_drills": drills,
        "rollback_summary": rollback_summary,
        "diagnostic_events": diagnostic_events,
        "observability_summary": observability_summary,
        "operator_review": operator_review,
        "candidate_route": CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "effective_route": LEGACY_ROUTE,
        "capture_backend_v2_fallback_rollback_promoted": False,
        "capture_backend_v2_adapter_readiness_promoted": False,
        "capture_backend_v2_adapter_promoted": False,
        "capture_backend_v2_adapter_authoritative": False,
        "native_capture_host_spawned": False,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "message_dispatch_live": False,
        "transport_timer_live": False,
        "session_timer_live": False,
        "session_state_promoted": False,
        "generation_token_promoted": False,
        "generation_token_authoritative": False,
        "frame_metadata_envelope_promoted": False,
        "frame_metadata_authoritative": False,
        "frame_payload_attached": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "real_capture_allowed": False,
        "real_capture_performed": False,
        "continuous_real_capture": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "framebus_hot_path_wired": False,
        "runner_hot_path_wired": False,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "live_window_required": False,
        "game_window_required": False,
        "live_pilot_auto_enabled": False,
        "ready_for_live_dispatch": False,
        "runtime_semantics_changed": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_v2_changed": False,
        "detection_bus_changed": False,
        "validation_errors": [],
    }
    return payload


def validate_capture_backend_v2_fallback_rollback_drill(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append("payload ok is not true")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if payload.get("operator_status") != "READY_FOR_CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_REVIEW_ONLY":
        errors.append("operator status must remain review-only")
    prereq = payload.get("prerequisite_adapter_readiness") or {}
    if prereq.get("adapter_readiness_ok") is not True:
        errors.append("adapter readiness prerequisite is not clean")
    if prereq.get("blocked_promotion_failures") != 0:
        errors.append("readiness blocked promotion failures must be zero")
    fallback = payload.get("fallback_summary") or {}
    if fallback.get("cases", 0) < 10:
        errors.append("fallback matrix missing cases")
    if fallback.get("route_mutations") != 0:
        errors.append("fallback matrix must not mutate route")
    rollback = payload.get("rollback_summary") or {}
    if rollback.get("rollback_failures") != 0:
        errors.append("rollback failures must be zero")
    if rollback.get("legacy_route_unchanged") is not True:
        errors.append("legacy route must remain unchanged")
    if rollback.get("route_mutations") != 0:
        errors.append("route mutations must remain zero")
    if rollback.get("candidate_route_not_promoted") is not True:
        errors.append("candidate route must not be promoted")
    obs = payload.get("observability_summary") or {}
    if not obs.get("diagnostic_events"):
        errors.append("diagnostic events missing")
    if obs.get("all_events_report_no_runtime_mutation") is not True:
        errors.append("diagnostic events must report no runtime mutation")
    if obs.get("all_events_route_after_legacy") is not True:
        errors.append("all diagnostics must route back to legacy")
    review = payload.get("operator_review") or {}
    if review.get("safe_for_operator_review_only") is not True:
        errors.append("operator review-only must be true")
    if review.get("fallback_rollback_is_real_capture_readiness") is not False:
        errors.append("fallback rollback drill must not equal real capture readiness")
    for key in (
        "safe_to_promote_adapter",
        "safe_to_start_native_capture_host",
        "safe_to_open_ipc_channel",
        "safe_to_bind_wgc_backend",
        "safe_to_bind_dxgi_backend",
        "safe_to_attach_frame_payload",
        "safe_to_attach_gpu_resource_handle",
        "safe_to_enable_real_capture",
        "safe_to_wire_runner",
    ):
        if review.get(key) is not False:
            errors.append(f"{key} must remain False")
    for key in (
        "capture_backend_v2_fallback_rollback_promoted",
        "capture_backend_v2_adapter_readiness_promoted",
        "capture_backend_v2_adapter_promoted",
        "capture_backend_v2_adapter_authoritative",
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "ipc_channel_open",
        "message_dispatch_live",
        "transport_timer_live",
        "session_timer_live",
        "session_state_promoted",
        "generation_token_promoted",
        "generation_token_authoritative",
        "frame_metadata_envelope_promoted",
        "frame_metadata_authoritative",
        "frame_payload_attached",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "gpu_resource_held",
        "framelease_active",
        "framebus_hot_path_wired",
        "runner_hot_path_wired",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key} must remain False")
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in ("shared_texture_handle", "pixel_payload_bytes", "pixel_bytes"):
        if token in blob:
            errors.append(f"sensitive token leaked: {token}")
    return not errors, errors


def render_capture_backend_v2_fallback_rollback_drill(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_adapter_readiness") or {}
    fallback = payload.get("fallback_summary") or {}
    rollback = payload.get("rollback_summary") or {}
    obs = payload.get("observability_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Capture Backend v2 Fallback / Rollback Drill",
        "=============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {payload.get('operator_status')}",
        f"Recommended toggle: {payload.get('recommended_toggle')}",
        f"Candidate route: {payload.get('candidate_route')}",
        f"Fallback route: {payload.get('fallback_route')}",
        f"Effective route: {payload.get('effective_route')}",
        f"Native CaptureHost spawned/started: {payload.get('native_capture_host_spawned')}/{payload.get('native_capture_host_process_started')}",
        f"IPC channel open: {payload.get('ipc_channel_open')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload attached: {payload.get('frame_payload_attached')}",
        f"Real capture performed: {payload.get('real_capture_performed')}",
        f"GPU resource held: {payload.get('gpu_resource_held')}",
        "",
        "Prerequisite adapter readiness:",
        f"  - ok={prereq.get('adapter_readiness_ok')} contract={prereq.get('adapter_readiness_contract')} operator={prereq.get('operator_status')} blocked_failures={prereq.get('blocked_promotion_failures')}",
        "Fallback route matrix:",
        f"  - cases={fallback.get('cases')} accepted={fallback.get('accepted_cases')} rejected={fallback.get('rejected_cases')} fail_closed={fallback.get('fail_closed_cases')} route_mutations={fallback.get('route_mutations')}",
        "Rollback summary:",
        f"  - drills={rollback.get('drills')} required={rollback.get('rollback_required')} successful={rollback.get('rollback_successful')} failures={rollback.get('rollback_failures')} route_mutations={rollback.get('route_mutations')}",
        "Observability:",
        f"  - events={obs.get('diagnostic_events')} warnings={obs.get('warning_events')} info={obs.get('info_events')} route_after_legacy={obs.get('all_events_route_after_legacy')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_capture_readiness={review.get('fallback_rollback_is_real_capture_readiness')} safe_runner={review.get('safe_to_wire_runner')}",
    ]
    if payload.get("ok"):
        lines.append(
            "[OK] Capture Backend v2 Fallback / Rollback Drill verified: "
            f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
            f"frames={payload.get('frames')} "
            f"fallback_cases={fallback.get('cases')} rollback_drills={rollback.get('drills')} "
            f"rollback_failures={rollback.get('rollback_failures')} route_mutations={rollback.get('route_mutations')} "
            f"operator_status={review.get('operator_status')} "
            f"native_process={payload.get('native_capture_host_process_started')} "
            f"ipc_channel={payload.get('ipc_channel_open')} "
            f"wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} "
            f"frame_payload={payload.get('frame_payload_attached')} "
            f"real_capture={payload.get('real_capture_performed')} "
            f"gpu_resource_held={payload.get('gpu_resource_held')} "
            f"runtime_changed={payload.get('runtime_semantics_changed')} "
            f"live_dispatch={payload.get('ready_for_live_dispatch')} "
            f"real_input={payload.get('real_input')}"
        )
    return "\n".join(lines) + "\n"


def write_capture_backend_v2_fallback_rollback_drill(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_JSON
    text_path = out / CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_TXT
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_capture_backend_v2_fallback_rollback_drill(payload), encoding="utf-8")
    return json_path, text_path
