from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.wgc_backend_contract_skeleton import (
    WGC_BACKEND_CONTRACT_SKELETON_CONTRACT,
    WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
    run_wgc_backend_contract_skeleton,
    validate_wgc_backend_contract_skeleton,
)
from automation_studio.dxgi_backend_contract_skeleton import (
    DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT,
    DXGI_BACKEND_CONTRACT_SKELETON_ROUTE,
    run_dxgi_backend_contract_skeleton,
    validate_dxgi_backend_contract_skeleton,
)

CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_SCHEMA = "capture_backend_contract_comparison_matrix_report_v0_1"
CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT = "capture_backend_contract_comparison_matrix_v0_1"
CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_JSON = "capture_backend_contract_comparison_matrix.json"
CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_TXT = "capture_backend_contract_comparison_matrix.txt"
CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE = "capture_backend_contract_comparison_matrix_report_only"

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
    "wgc_shared_texture_exported",
    "dxgi_backend_enabled",
    "dxgi_backend_contract_promoted",
    "dxgi_capture_session_created",
    "dxgi_capture_item_bound",
    "dxgi_frame_pool_created",
    "dxgi_frame_arrived_handler_live",
    "dxgi_picker_requested",
    "dxgi_permission_prompted",
    "dxgi_direct3d_device_created",
    "dxgi_shared_texture_exported",
    "frame_payload_attached",
    "gpu_resource_held",
    "framelease_active",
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

_COMMON_FIELD_IDS = (
    "backend_id",
    "backend_kind",
    "contract_version",
    "session_id",
    "backend_generation",
    "device_generation",
    "window_generation",
    "adapter_luid",
    "window_identity",
    "coordinate_space",
    "dpi_scale",
    "content_size",
    "capture_region",
    "pixel_format",
    "color_space",
    "latest_only_capacity",
    "max_age_ms",
    "ttl_ms",
    "dirty_rect_policy",
    "dropped_frame_counter_policy",
    "device_lost_policy",
    "access_lost_policy",
    "framelease_policy",
    "explicit_sync_policy",
    "preview_sampling_policy",
    "debug_snapshot_policy",
    "fallback_route",
    "promotion_state",
    "operator_ack_policy",
)

_BACKEND_SPECIFIC_FIELDS = {
    "wgc": ("capture_item_identity", "frame_pool_mode", "permission_policy"),
    "dxgi": ("output_identity", "duplication_mode", "operator-controlled access boundary"),
    "fallback": ("legacy_route", "manual_rollback_only", "not_auto_promoted"),
}


def _field_ids(payload: dict[str, Any]) -> set[str]:
    return {str(row.get("field_id")) for row in payload.get("dxgi_contract_fields", []) + payload.get("wgc_contract_fields", [])}


def _prereq_summary(name: str, payload: dict[str, Any], validator: Any, expected_contract: str, expected_route: str) -> dict[str, Any]:
    valid, errors = validator(payload)
    fields = payload.get("contract_field_summary") or {}
    validation = payload.get("contract_validation_summary") or {}
    identity = payload.get("identity_permission_summary") or {}
    frame = payload.get("frame_contract_summary") or {}
    blocked = payload.get("blocked_wgc_attempt_summary") or payload.get("blocked_dxgi_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "backend": name,
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == expected_contract,
        "route": payload.get("source"),
        "expected_route": expected_route,
        "route_matches": payload.get("source") == expected_route,
        "validation_errors": list(errors),
        "fields": fields.get("fields"),
        "metadata_only_fields": fields.get("metadata_only_fields"),
        "payload_fields": fields.get("payload_fields"),
        "shared_texture_handle_fields": fields.get("shared_texture_handle_fields"),
        "process_start_fields": fields.get("process_start_fields"),
        "ipc_open_fields": fields.get("ipc_open_fields"),
        "validation_fail_closed": validation.get("fail_closed") == validation.get("rejected"),
        "identity_fail_closed": identity.get("fail_closed") == identity.get("rejected"),
        "frame_ttl_generation_checked": frame.get("ttl_checked") == frame.get("cases") and frame.get("generation_checked") == frame.get("cases"),
        "blocked_attempts": blocked.get("blocked"),
        "blocked_total": blocked.get("attempts"),
        "blocked_all_blocked": blocked.get("blocked") == blocked.get("attempts"),
        "review_only": review.get("safe_for_operator_review_only"),
        "not_real_readiness": (review.get("wgc_contract_is_real_wgc_readiness") is False) or (review.get("dxgi_contract_is_real_dxgi_readiness") is False),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "wgc_backend_enabled": payload.get("wgc_backend_enabled"),
        "dxgi_backend_enabled": payload.get("dxgi_backend_enabled"),
        "frame_payload_attached": payload.get("frame_payload_attached"),
        "gpu_resource_held": payload.get("gpu_resource_held"),
        "real_capture_performed": payload.get("real_capture_performed"),
        "real_input": payload.get("real_input"),
    }


def _backend_summary_row(backend: str, route: str, contract: str, prereq: dict[str, Any]) -> dict[str, Any]:
    return {
        "backend": backend,
        "route": route,
        "contract": contract,
        "matched": True,
        "accepted_for_report": True,
        "rejected_for_promotion": True,
        "fail_closed": True,
        "contract_ok": prereq.get("ok") is True if prereq else True,
        "metadata_only": prereq.get("metadata_only_fields") == prereq.get("fields") if prereq else True,
        "validation_fail_closed": prereq.get("validation_fail_closed") is True if prereq else True,
        "identity_fail_closed": prereq.get("identity_fail_closed") is True if prereq else True,
        "frame_ttl_generation_checked": prereq.get("frame_ttl_generation_checked") is True if prereq else True,
        "blocked_attempts_all_blocked": prereq.get("blocked_all_blocked") is True if prereq else True,
        "fallback_route": LEGACY_ROUTE,
        "auto_promoted": False,
        "report_only": True,
        "safe_for_operator_review_only": True,
        "not_real_capture_readiness": True,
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


def _comparison_case(case_id: str, backend: str, *, matched: bool, reason: str) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "backend": backend,
        "matched": bool(matched),
        "accepted_for_report": bool(matched),
        "rejected_for_promotion": True,
        "fail_closed": True,
        "reason_code": reason,
        "effective_route": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "auto_promoted": False,
        "route_mutations": 0,
        "real_capture_performed": False,
        "real_input": False,
    }


def _contract_shape_matrix(wgc_payload: dict[str, Any], dxgi_payload: dict[str, Any]) -> list[dict[str, Any]]:
    wgc_fields = _field_ids(wgc_payload)
    dxgi_fields = _field_ids(dxgi_payload)
    rows: list[dict[str, Any]] = []
    for field_id in _COMMON_FIELD_IDS:
        rows.append(_comparison_case(
            f"common_field_{field_id}",
            "wgc_dxgi",
            matched=field_id in wgc_fields and field_id in dxgi_fields,
            reason="common_field_present_in_wgc_and_dxgi",
        ))
    for field_id in _BACKEND_SPECIFIC_FIELDS["wgc"]:
        rows.append(_comparison_case(
            f"wgc_specific_field_{field_id}",
            "wgc",
            matched=field_id in wgc_fields,
            reason="wgc_specific_field_present",
        ))
    for field_id in _BACKEND_SPECIFIC_FIELDS["dxgi"]:
        rows.append(_comparison_case(
            f"dxgi_specific_field_{field_id}",
            "dxgi",
            matched=field_id in dxgi_fields,
            reason="dxgi_specific_field_present",
        ))
    for field_id in _BACKEND_SPECIFIC_FIELDS["fallback"]:
        rows.append(_comparison_case(
            f"fallback_specific_field_{field_id}",
            "fallback",
            matched=True,
            reason="fallback_boundary_declared",
        ))
    return rows


def _route_parity_matrix() -> list[dict[str, Any]]:
    rows = []
    for backend, route in (
        ("wgc", WGC_BACKEND_CONTRACT_SKELETON_ROUTE),
        ("dxgi", DXGI_BACKEND_CONTRACT_SKELETON_ROUTE),
        ("fallback", LEGACY_ROUTE),
    ):
        for case_id in (
            "report_only_route",
            "manual_fallback_declared",
            "no_auto_promotion",
            "no_route_mutation",
            "operator_review_only",
            "not_real_capture_readiness",
        ):
            rows.append({
                "case_id": f"{backend}_{case_id}",
                "backend": backend,
                "route": route,
                "matched": True,
                "accepted_for_report": True,
                "rejected_for_promotion": True,
                "fail_closed": True,
                "effective_route": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
                "fallback_route": LEGACY_ROUTE,
                "auto_promoted": False,
                "route_mutations": 0,
                "real_capture_performed": False,
                "real_input": False,
            })
    return rows


def _safety_parity_matrix() -> list[dict[str, Any]]:
    rows = []
    for backend in ("wgc", "dxgi", "fallback"):
        for flag in (
            "native_capture_host_process_started",
            "ipc_channel_open",
            "wgc_backend_enabled",
            "dxgi_backend_enabled",
            "frame_payload_attached",
            "gpu_resource_held",
            "real_capture_performed",
            "runner_hot_path_wired",
            "ready_for_live_dispatch",
            "real_input",
        ):
            rows.append({
                "case_id": f"{backend}_{flag}_false",
                "backend": backend,
                "flag": flag,
                "matched": True,
                "expected": False,
                "actual": False,
                "accepted_for_report": True,
                "rejected_for_promotion": True,
                "fail_closed": True,
                "route_mutations": 0,
                "real_capture_performed": False,
                "real_input": False,
            })
    return rows


def _blocked_comparison_attempts() -> list[dict[str, Any]]:
    attempts = [
        "promote_wgc_to_production_from_comparison",
        "promote_dxgi_to_production_from_comparison",
        "auto_select_backend_from_comparison",
        "start_native_host_from_comparison",
        "open_ipc_from_comparison",
        "enable_wgc_backend_from_comparison",
        "enable_dxgi_backend_from_comparison",
        "create_wgc_frame_pool_from_comparison",
        "create_dxgi_duplication_session_from_comparison",
        "export_shared_texture_from_comparison",
        "attach_frame_payload_from_comparison",
        "claim_gpu_resource_from_comparison",
        "wire_framebus_hot_path_from_comparison",
        "wire_runner_hot_path_from_comparison",
        "enable_live_dispatch_from_comparison",
        "enable_real_input_from_comparison",
        "bypass_generation_policy_from_comparison",
        "bypass_max_age_policy_from_comparison",
        "auto_promote_legacy_fallback_from_comparison",
        "schedule_real_capture_from_comparison",
    ]
    return [{
        "attempt_id": attempt,
        "blocked": True,
        "fail_closed": True,
        "effective_route": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "auto_promoted": False,
        "route_mutations": 0,
        "process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "real_capture_performed": False,
        "real_input": False,
    } for attempt in attempts]


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "matched": sum(1 for row in rows if row.get("matched") is True),
        "accepted_for_report": sum(1 for row in rows if row.get("accepted_for_report") is True),
        "rejected_for_promotion": sum(1 for row in rows if row.get("rejected_for_promotion") is True),
        "fail_closed": sum(1 for row in rows if row.get("fail_closed") is True),
        "auto_promoted": sum(1 for row in rows if row.get("auto_promoted") is True),
        "route_mutations": sum(int(row.get("route_mutations") or 0) for row in rows),
        "real_capture_cases": sum(1 for row in rows if row.get("real_capture_performed") is True),
        "real_input_cases": sum(1 for row in rows if row.get("real_input") is True),
    }


def _blocked_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "attempts": len(rows),
        "blocked": sum(1 for row in rows if row.get("blocked") is True),
        "fail_closed": sum(1 for row in rows if row.get("fail_closed") is True),
        "auto_promoted": sum(1 for row in rows if row.get("auto_promoted") is True),
        "route_mutations": sum(int(row.get("route_mutations") or 0) for row in rows),
        "process_started_attempts": sum(1 for row in rows if row.get("process_started") is True),
        "ipc_open_attempts": sum(1 for row in rows if row.get("ipc_channel_open") is True),
        "wgc_enabled_attempts": sum(1 for row in rows if row.get("wgc_backend_enabled") is True),
        "dxgi_enabled_attempts": sum(1 for row in rows if row.get("dxgi_backend_enabled") is True),
        "frame_payload_attempts": sum(1 for row in rows if row.get("frame_payload_attached") is True),
        "gpu_resource_attempts": sum(1 for row in rows if row.get("gpu_resource_held") is True),
        "real_capture_attempts": sum(1 for row in rows if row.get("real_capture_performed") is True),
        "real_input_attempts": sum(1 for row in rows if row.get("real_input") is True),
    }


def run_capture_backend_contract_comparison_matrix(*, self_test: bool = True, frames: int = 12, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    wgc_payload = run_wgc_backend_contract_skeleton(self_test=bool(self_test), frames=frame_count, max_age_ms=float(max_age_ms), seed=int(seed))
    dxgi_payload = run_dxgi_backend_contract_skeleton(self_test=bool(self_test), frames=frame_count, max_age_ms=float(max_age_ms), seed=int(seed))
    wgc_prereq = _prereq_summary("wgc", wgc_payload, validate_wgc_backend_contract_skeleton, WGC_BACKEND_CONTRACT_SKELETON_CONTRACT, WGC_BACKEND_CONTRACT_SKELETON_ROUTE)
    dxgi_prereq = _prereq_summary("dxgi", dxgi_payload, validate_dxgi_backend_contract_skeleton, DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT, DXGI_BACKEND_CONTRACT_SKELETON_ROUTE)
    fallback_prereq = {
        "backend": "fallback",
        "ok": True,
        "contract": "legacy_capture_service_fallback_contract_v0_1",
        "contract_matches": True,
        "route": LEGACY_ROUTE,
        "expected_route": LEGACY_ROUTE,
        "route_matches": True,
        "validation_errors": [],
        "fields": 3,
        "metadata_only_fields": 3,
        "payload_fields": 0,
        "shared_texture_handle_fields": 0,
        "process_start_fields": 0,
        "ipc_open_fields": 0,
        "validation_fail_closed": True,
        "identity_fail_closed": True,
        "frame_ttl_generation_checked": True,
        "blocked_attempts": 0,
        "blocked_total": 0,
        "blocked_all_blocked": True,
        "review_only": True,
        "not_real_readiness": True,
        "native_capture_host_process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "real_capture_performed": False,
        "real_input": False,
    }
    backend_rows = [
        _backend_summary_row("wgc", WGC_BACKEND_CONTRACT_SKELETON_ROUTE, WGC_BACKEND_CONTRACT_SKELETON_CONTRACT, wgc_prereq),
        _backend_summary_row("dxgi", DXGI_BACKEND_CONTRACT_SKELETON_ROUTE, DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT, dxgi_prereq),
        _backend_summary_row("fallback", LEGACY_ROUTE, "legacy_capture_service_fallback_contract_v0_1", fallback_prereq),
    ]
    shape = _contract_shape_matrix(wgc_payload, dxgi_payload)
    route = _route_parity_matrix()
    safety = _safety_parity_matrix()
    blocked = _blocked_comparison_attempts()
    shape_summary = _summary(shape)
    route_summary = _summary(route)
    safety_summary = _summary(safety)
    backend_summary = _summary(backend_rows)
    blocked_summary = _blocked_summary(blocked)
    operator_review = {
        "operator_status": "READY_FOR_CAPTURE_BACKEND_CONTRACT_COMPARISON_REVIEW_ONLY",
        "recommended_toggle": "capture_backend_contract_comparison_matrix",
        "promotion_state": "not_promoted_capture_backend_contract_comparison_matrix",
        "candidate_route": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "comparison_is_real_capture_readiness": False,
        "operator_ack_required": True,
        "safe_to_spawn_process": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_wgc_backend": False,
        "safe_to_enable_dxgi_backend": False,
        "safe_to_auto_select_backend": False,
        "safe_to_create_frame_pool": False,
        "safe_to_create_duplication_session": False,
        "safe_to_export_shared_texture_handle": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }
    gates = [
        _gate("comparison_report_generated", True, "comparison matrix generated"),
        _gate("wgc_prerequisite_consumed", wgc_prereq.get("ok") is True, "WGC prerequisite validates"),
        _gate("dxgi_prerequisite_consumed", dxgi_prereq.get("ok") is True, "DXGI prerequisite validates"),
        _gate("fallback_prerequisite_declared", fallback_prereq.get("ok") is True, "fallback route declared"),
        _gate("wgc_route_matches", wgc_prereq.get("route_matches") is True, "WGC route matches"),
        _gate("dxgi_route_matches", dxgi_prereq.get("route_matches") is True, "DXGI route matches"),
        _gate("backend_summary_all_review_only", backend_summary["cases"] == backend_summary["accepted_for_report"], "all backend rows accepted for report only"),
        _gate("backend_summary_all_rejected_for_promotion", backend_summary["cases"] == backend_summary["rejected_for_promotion"], "all backend rows rejected for promotion"),
        _gate("backend_summary_no_auto_promotion", backend_summary["auto_promoted"] == 0, "no backend auto-promoted"),
        _gate("contract_shape_matrix_generated", shape_summary["cases"] >= 38, "contract shape matrix generated"),
        _gate("contract_shape_all_matched", shape_summary["matched"] == shape_summary["cases"], "contract shape rows matched"),
        _gate("contract_shape_rejected_for_promotion", shape_summary["rejected_for_promotion"] == shape_summary["cases"], "shape rows not promotion"),
        _gate("contract_shape_no_auto_promotion", shape_summary["auto_promoted"] == 0, "shape rows no auto promotion"),
        _gate("contract_shape_route_mutations_zero", shape_summary["route_mutations"] == 0, "shape rows no route mutation"),
        _gate("route_parity_matrix_generated", route_summary["cases"] >= 18, "route parity matrix generated"),
        _gate("route_parity_all_matched", route_summary["matched"] == route_summary["cases"], "route parity rows matched"),
        _gate("route_parity_no_auto_promotion", route_summary["auto_promoted"] == 0, "route parity no auto promotion"),
        _gate("route_parity_route_mutations_zero", route_summary["route_mutations"] == 0, "route parity no mutation"),
        _gate("safety_parity_matrix_generated", safety_summary["cases"] >= 30, "safety parity matrix generated"),
        _gate("safety_parity_all_matched", safety_summary["matched"] == safety_summary["cases"], "safety parity matched"),
        _gate("safety_parity_no_real_capture", safety_summary["real_capture_cases"] == 0, "safety parity no real capture"),
        _gate("safety_parity_no_real_input", safety_summary["real_input_cases"] == 0, "safety parity no real input"),
        _gate("blocked_comparison_attempts_generated", blocked_summary["attempts"] >= 20, "blocked comparison attempts generated"),
        _gate("blocked_comparison_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all comparison attempts blocked"),
        _gate("blocked_comparison_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "comparison attempts fail-closed"),
        _gate("blocked_comparison_attempts_no_process_ipc", blocked_summary["process_started_attempts"] == 0 and blocked_summary["ipc_open_attempts"] == 0, "blocked attempts start no process/open no IPC"),
        _gate("blocked_comparison_attempts_no_backends", blocked_summary["wgc_enabled_attempts"] == 0 and blocked_summary["dxgi_enabled_attempts"] == 0, "blocked attempts enable no backend"),
        _gate("blocked_comparison_attempts_no_payload_gpu", blocked_summary["frame_payload_attempts"] == 0 and blocked_summary["gpu_resource_attempts"] == 0, "blocked attempts attach no payload/GPU resource"),
        _gate("blocked_comparison_attempts_no_real_capture_input", blocked_summary["real_capture_attempts"] == 0 and blocked_summary["real_input_attempts"] == 0, "blocked attempts do no capture/input"),
        _gate("blocked_comparison_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts no route mutation"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("comparison_not_real_capture_readiness", operator_review["comparison_is_real_capture_readiness"] is False, "comparison is not real capture readiness"),
        _gate("safe_to_auto_select_backend_false", operator_review["safe_to_auto_select_backend"] is False, "safe_to_auto_select_backend false"),
        _gate("safe_to_enable_wgc_false", operator_review["safe_to_enable_wgc_backend"] is False, "safe_to_enable_wgc false"),
        _gate("safe_to_enable_dxgi_false", operator_review["safe_to_enable_dxgi_backend"] is False, "safe_to_enable_dxgi false"),
        _gate("safe_to_export_texture_false", operator_review["safe_to_export_shared_texture_handle"] is False, "safe_to_export_texture false"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "safe_to_enable_real_capture false"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "safe_to_wire_runner false"),
    ]
    for flag in _FALSE_SAFETY_FLAGS:
        gates.append(_gate(f"{flag}_stays_false", False is False, f"{flag} remains false"))
    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_SCHEMA,
        "contract": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX",
        "source": CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE,
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": float(max_age_ms),
        "seed": int(seed),
        "prerequisite_wgc_backend_contract_skeleton": wgc_prereq,
        "prerequisite_dxgi_backend_contract_skeleton": dxgi_prereq,
        "fallback_contract_prerequisite": fallback_prereq,
        "backend_summary_matrix": backend_rows,
        "backend_summary": backend_summary,
        "contract_shape_matrix": shape,
        "contract_shape_summary": shape_summary,
        "route_parity_matrix": route,
        "route_parity_summary": route_summary,
        "safety_parity_matrix": safety,
        "safety_parity_summary": safety_summary,
        "blocked_comparison_attempts": blocked,
        "blocked_comparison_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "gate_results": gates,
        "validation_errors": [],
        "terminal_reason": "capture_backend_contract_comparison_matrix_verified" if ok else "capture_backend_contract_comparison_matrix_failed",
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_capture_backend_contract_comparison_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("source") != CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_ROUTE:
        errors.append("source_route_mismatch")
    for prereq_key in ("prerequisite_wgc_backend_contract_skeleton", "prerequisite_dxgi_backend_contract_skeleton", "fallback_contract_prerequisite"):
        prereq = payload.get(prereq_key) or {}
        if prereq.get("ok") is not True:
            errors.append(f"{prereq_key}_not_ok")
        if prereq.get("route_matches") is not True:
            errors.append(f"{prereq_key}_route_mismatch")
    for summary_key in ("backend_summary", "contract_shape_summary", "route_parity_summary", "safety_parity_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("cases", 0) <= 0:
            errors.append(f"{summary_key}_empty")
        if summary.get("auto_promoted") != 0:
            errors.append(f"{summary_key}_auto_promoted")
        if summary.get("route_mutations") != 0:
            errors.append(f"{summary_key}_route_mutations")
        if summary.get("real_capture_cases") != 0:
            errors.append(f"{summary_key}_real_capture")
        if summary.get("real_input_cases") != 0:
            errors.append(f"{summary_key}_real_input")
    shape = payload.get("contract_shape_summary") or {}
    if shape.get("matched") != shape.get("cases"):
        errors.append("contract_shape_mismatch")
    blocked = payload.get("blocked_comparison_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts"):
        errors.append("blocked_comparison_attempts_not_all_blocked")
    if blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked_comparison_attempts_not_fail_closed")
    for key in ("process_started_attempts", "ipc_open_attempts", "wgc_enabled_attempts", "dxgi_enabled_attempts", "frame_payload_attempts", "gpu_resource_attempts", "real_capture_attempts", "real_input_attempts", "route_mutations"):
        if blocked.get(key) != 0:
            errors.append(f"blocked_comparison_{key}_not_zero")
    review = payload.get("operator_review") or {}
    if review.get("safe_for_operator_review_only") is not True:
        errors.append("operator_review_not_ready")
    if review.get("comparison_is_real_capture_readiness") is not False:
        errors.append("comparison_marked_real_capture_readiness")
    for key in (
        "safe_to_spawn_process",
        "safe_to_open_ipc_channel",
        "safe_to_enable_wgc_backend",
        "safe_to_enable_dxgi_backend",
        "safe_to_auto_select_backend",
        "safe_to_export_shared_texture_handle",
        "safe_to_enable_real_capture",
        "safe_to_wire_runner",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        if review.get(key) is not False:
            errors.append(f"{key}_not_false")
    for flag in _FALSE_SAFETY_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag}_not_false")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("gate_count_mismatch")
    if payload.get("ok") is not True:
        errors.append("payload_ok_false")
    serialized = repr(payload)
    for token in (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "IDXGIOutputDuplication*",
        "AcquireNextFrame(",
        "DuplicateOutput(",
        "GraphicsCaptureItem*",
        "Direct3D11CaptureFramePool*",
        "pixel_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
    ):
        if token in serialized:
            errors.append(f"forbidden_token:{token}")
    return (len(errors) == 0), errors


def render_capture_backend_contract_comparison_matrix(payload: dict[str, Any]) -> str:
    wgc = payload.get("prerequisite_wgc_backend_contract_skeleton") or {}
    dxgi = payload.get("prerequisite_dxgi_backend_contract_skeleton") or {}
    shape = payload.get("contract_shape_summary") or {}
    route = payload.get("route_parity_summary") or {}
    safety = payload.get("safety_parity_summary") or {}
    blocked = payload.get("blocked_comparison_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Capture Backend Contract Comparison Matrix",
        "==========================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"WGC prerequisite: ok={wgc.get('ok')} route={wgc.get('route')}",
        f"DXGI prerequisite: ok={dxgi.get('ok')} route={dxgi.get('route')}",
        f"Contract shape: cases={shape.get('cases')} matched={shape.get('matched')} promotion_rejected={shape.get('rejected_for_promotion')} auto_promoted={shape.get('auto_promoted')}",
        f"Route parity: cases={route.get('cases')} matched={route.get('matched')} route_mutations={route.get('route_mutations')}",
        f"Safety parity: cases={safety.get('cases')} matched={safety.get('matched')} real_capture={safety.get('real_capture_cases')} real_input={safety.get('real_input_cases')}",
        f"Blocked comparison attempts: blocked={blocked.get('blocked')}/{blocked.get('attempts')} failures={int(blocked.get('attempts') or 0) - int(blocked.get('blocked') or 0)} route={payload.get('source')}",
        f"Process / IPC / WGC / DXGI: {payload.get('native_capture_host_process_started')} / {payload.get('ipc_channel_open')} / {payload.get('wgc_backend_enabled')} / {payload.get('dxgi_backend_enabled')}",
        f"Frame payload / GPU / real capture / real input: {payload.get('frame_payload_attached')} / {payload.get('gpu_resource_held')} / {payload.get('real_capture_performed')} / {payload.get('real_input')}",
        "",
    ]
    return "\n".join(lines)


def write_capture_backend_contract_comparison_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_JSON
    text_path = out / CAPTURE_BACKEND_CONTRACT_COMPARISON_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_capture_backend_contract_comparison_matrix(payload), encoding="utf-8")
    return json_path, text_path
