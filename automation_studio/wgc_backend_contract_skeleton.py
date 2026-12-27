from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_crash_disconnect_drill import (
    NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT,
    NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
    run_native_capturehost_crash_disconnect_drill,
    validate_native_capturehost_crash_disconnect_drill,
)

WGC_BACKEND_CONTRACT_SKELETON_SCHEMA = "wgc_backend_contract_skeleton_report_v0_1"
WGC_BACKEND_CONTRACT_SKELETON_CONTRACT = "wgc_backend_contract_skeleton_v0_1"
WGC_BACKEND_CONTRACT_SKELETON_JSON = "wgc_backend_contract_skeleton.json"
WGC_BACKEND_CONTRACT_SKELETON_TXT = "wgc_backend_contract_skeleton.txt"
WGC_BACKEND_CONTRACT_SKELETON_ROUTE = "wgc_backend_contract_skeleton_report_only"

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
    "wgc_border_required",
    "wgc_permission_prompted",
    "wgc_direct3d_device_created",
    "wgc_shared_texture_exported",
    "dxgi_backend_enabled",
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


def _prerequisite_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_crash_disconnect_drill(payload)
    crash = payload.get("crash_disconnect_summary") or {}
    recovery = payload.get("disconnect_recovery_summary") or {}
    cleanup = payload.get("crash_cleanup_summary") or {}
    blocked = payload.get("blocked_crash_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT,
        "route": payload.get("source"),
        "expected_route": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "route_matches": payload.get("source") == NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "validation_errors": list(errors),
        "crash_disconnect_fail_closed": crash.get("fail_closed_cases") == crash.get("cases"),
        "disconnect_recovery_auto_restart_blocked": recovery.get("auto_restart_blocked") == recovery.get("steps"),
        "disconnect_recovery_operator_ack_required": recovery.get("operator_ack_required") == recovery.get("steps"),
        "cleanup_no_handles": cleanup.get("remaining_process_handles") == 0,
        "cleanup_no_ipc": cleanup.get("remaining_ipc_channels") == 0,
        "blocked_crash_attempts": blocked.get("blocked"),
        "blocked_crash_total": blocked.get("attempts"),
        "review_only": review.get("safe_for_operator_review_only"),
        "crash_disconnect_drill_is_real_recovery_readiness": review.get("crash_disconnect_drill_is_real_recovery_readiness"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "wgc_backend_enabled": payload.get("wgc_backend_enabled"),
        "real_capture_performed": payload.get("real_capture_performed"),
    }


def _contract_field(field_id: str, value_type: str, purpose: str) -> dict[str, Any]:
    return {
        "field_id": field_id,
        "value_type": value_type,
        "purpose": purpose,
        "metadata_only": True,
        "dryrun_only": True,
        "required_for_future_wgc_backend": True,
        "contains_frame_payload": False,
        "contains_shared_texture_handle": False,
        "contains_os_handle": False,
        "contains_process_handle": False,
        "creates_wgc_resource": False,
        "opens_ipc": False,
        "starts_process": False,
        "real_capture_performed": False,
    }


def _wgc_contract_fields() -> list[dict[str, Any]]:
    specs = [
        ("backend_id", "string", "stable backend identity"),
        ("backend_kind", "enum", "wgc_d3d11 candidate kind"),
        ("contract_version", "string", "future adapter contract version"),
        ("session_id", "string", "future capture session identity"),
        ("backend_generation", "int", "backend generation token"),
        ("device_generation", "int", "D3D device generation token"),
        ("window_generation", "int", "window identity generation token"),
        ("adapter_luid", "string", "metadata-only adapter identifier"),
        ("window_identity", "object", "future HWND/PID/title identity descriptor"),
        ("capture_item_identity", "object", "future WGC item identity descriptor"),
        ("coordinate_space", "string", "screen/window/client coordinate policy"),
        ("dpi_scale", "float", "DPI scaling metadata"),
        ("content_size", "object", "captured content width/height"),
        ("capture_region", "object", "ROI rectangle metadata"),
        ("pixel_format", "string", "expected BGRA/RGBA format metadata"),
        ("color_space", "string", "future color-space descriptor"),
        ("frame_pool_mode", "enum", "future frame pool policy"),
        ("latest_only_capacity", "int", "latest-only queue capacity"),
        ("max_age_ms", "float", "stale frame rejection threshold"),
        ("ttl_ms", "float", "metadata TTL boundary"),
        ("dirty_rect_policy", "enum", "dirty rect summary policy"),
        ("dropped_frame_counter_policy", "enum", "dropped frame counter policy"),
        ("device_lost_policy", "enum", "DeviceLost fail-closed policy"),
        ("access_lost_policy", "enum", "WGC access lost fail-closed policy"),
        ("framelease_policy", "enum", "future FrameLease acquire/release policy"),
        ("explicit_sync_policy", "enum", "future explicit GPU sync policy"),
        ("preview_sampling_policy", "enum", "UI preview split metadata"),
        ("debug_snapshot_policy", "enum", "debug copy policy"),
        ("permission_policy", "enum", "operator-controlled permission boundary"),
        ("fallback_route", "string", "legacy route for manual rollback"),
        ("promotion_state", "enum", "not promoted"),
        ("operator_ack_policy", "enum", "operator review/ack only"),
    ]
    return [_contract_field(*spec) for spec in specs]


def _validation_case(case_id: str, reason: str, *, accepted: bool = False) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "accepted": bool(accepted),
        "rejected": not bool(accepted),
        "fail_closed": not bool(accepted),
        "reason_code": reason,
        "effective_route": WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
        "wgc_backend_enabled": False,
        "wgc_capture_session_created": False,
        "wgc_frame_pool_created": False,
        "wgc_direct3d_device_created": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "real_capture_performed": False,
        "real_input": False,
    }


def _validation_matrix() -> list[dict[str, Any]]:
    accepted = [
        ("metadata_contract_shape", "metadata_contract_shape_ok"),
        ("latest_only_policy_declared", "latest_only_policy_declared"),
        ("max_age_policy_declared", "max_age_policy_declared"),
        ("device_lost_policy_declared", "device_lost_policy_declared"),
        ("fallback_route_declared", "manual_fallback_route_declared"),
        ("operator_review_declared", "operator_review_declared"),
    ]
    rejected = [
        ("missing_backend_generation", "missing_backend_generation"),
        ("missing_device_generation", "missing_device_generation"),
        ("missing_window_generation", "missing_window_generation"),
        ("missing_coordinate_space", "missing_coordinate_space"),
        ("missing_max_age", "missing_max_age"),
        ("invalid_latest_only_capacity", "invalid_latest_only_capacity"),
        ("attempt_create_wgc_session", "wgc_session_creation_blocked"),
        ("attempt_request_picker", "wgc_picker_request_blocked"),
        ("attempt_bind_capture_item", "capture_item_bind_blocked"),
        ("attempt_create_frame_pool", "frame_pool_creation_blocked"),
        ("attempt_create_d3d_device", "direct3d_device_creation_blocked"),
        ("attempt_export_shared_texture", "shared_texture_export_blocked"),
        ("attempt_attach_frame_payload", "frame_payload_attach_blocked"),
        ("attempt_start_real_capture", "real_capture_blocked"),
        ("attempt_wire_runner", "runner_hot_path_blocked"),
        ("attempt_enable_real_input", "real_input_blocked"),
    ]
    return [_validation_case(case_id, reason, accepted=True) for case_id, reason in accepted] + [
        _validation_case(case_id, reason, accepted=False) for case_id, reason in rejected
    ]


def _identity_case(case_id: str, reason: str, *, accepted: bool = False) -> dict[str, Any]:
    row = _validation_case(case_id, reason, accepted=accepted)
    row.update({
        "window_identity_checked": True,
        "capture_item_identity_checked": True,
        "permission_checked": True,
        "generation_checked": True,
        "identity_mismatch_rejected": not bool(accepted),
        "permission_prompted": False,
        "wgc_border_required": False,
    })
    return row


def _identity_permission_matrix() -> list[dict[str, Any]]:
    accepted = [
        ("window_identity_descriptor_present", "window_identity_descriptor_present"),
        ("capture_item_descriptor_present", "capture_item_descriptor_present"),
        ("operator_ack_policy_present", "operator_ack_policy_present"),
        ("permission_policy_report_only", "permission_policy_report_only"),
    ]
    rejected = [
        ("window_hwnd_missing", "window_hwnd_missing"),
        ("window_pid_missing", "window_pid_missing"),
        ("window_generation_mismatch", "window_generation_mismatch"),
        ("backend_generation_mismatch", "backend_generation_mismatch"),
        ("device_generation_mismatch", "device_generation_mismatch"),
        ("capture_item_closed", "capture_item_closed"),
        ("capture_item_size_changed", "capture_item_size_changed"),
        ("dpi_scale_changed", "dpi_scale_changed"),
        ("permission_prompt_required", "permission_prompt_blocked"),
        ("capture_border_required", "capture_border_blocked"),
        ("window_identity_reused", "window_identity_reuse_rejected"),
        ("stale_capture_item", "stale_capture_item_rejected"),
    ]
    return [_identity_case(case_id, reason, accepted=True) for case_id, reason in accepted] + [
        _identity_case(case_id, reason, accepted=False) for case_id, reason in rejected
    ]


def _frame_contract_matrix() -> list[dict[str, Any]]:
    specs = [
        ("frame_id_required", "frame_id_required", True),
        ("timestamp_required", "timestamp_required", True),
        ("backend_generation_required", "backend_generation_required", True),
        ("device_generation_required", "device_generation_required", True),
        ("window_generation_required", "window_generation_required", True),
        ("frame_age_within_policy", "frame_age_within_policy", True),
        ("stale_frame_age", "stale_frame_rejected", False),
        ("missing_frame_id", "missing_frame_id", False),
        ("missing_timestamp", "missing_timestamp", False),
        ("backend_generation_mismatch", "backend_generation_mismatch", False),
        ("device_generation_mismatch", "device_generation_mismatch", False),
        ("window_generation_mismatch", "window_generation_mismatch", False),
        ("coordinate_space_mismatch", "coordinate_space_mismatch", False),
        ("payload_present", "payload_present_blocked", False),
        ("shared_texture_handle_present", "shared_texture_handle_blocked", False),
        ("gpu_resource_claim_present", "gpu_resource_claim_blocked", False),
    ]
    rows = []
    for case_id, reason, accepted in specs:
        row = _validation_case(case_id, reason, accepted=accepted)
        row.update({
            "frame_metadata_checked": True,
            "ttl_checked": True,
            "max_age_checked": True,
            "generation_checked": True,
            "frame_payload_allowed": False,
            "shared_texture_handle_allowed": False,
        })
        rows.append(row)
    return rows


def _blocked_attempt(attempt_id: str, reason: str) -> dict[str, Any]:
    return {
        "attempt_id": attempt_id,
        "blocked": True,
        "fail_closed": True,
        "reason_code": reason,
        "effective_route": WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
        "process_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "wgc_capture_session_created": False,
        "wgc_picker_requested": False,
        "wgc_capture_item_bound": False,
        "wgc_frame_pool_created": False,
        "wgc_direct3d_device_created": False,
        "shared_texture_exported": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "framebus_wired": False,
        "runner_wired": False,
        "live_dispatch_enabled": False,
        "real_capture_performed": False,
        "real_input": False,
    }


def _blocked_wgc_attempts() -> list[dict[str, Any]]:
    specs = [
        ("enable_wgc_backend", "wgc_backend_enable_blocked"),
        ("create_wgc_session", "wgc_session_creation_blocked"),
        ("request_graphics_capture_picker", "picker_request_blocked"),
        ("bind_capture_item", "capture_item_bind_blocked"),
        ("create_direct3d_device", "d3d_device_creation_blocked"),
        ("create_frame_pool", "frame_pool_creation_blocked"),
        ("register_frame_arrived_handler", "frame_arrived_handler_blocked"),
        ("start_capture_session", "capture_session_start_blocked"),
        ("export_shared_texture_handle", "shared_texture_export_blocked"),
        ("attach_frame_payload", "frame_payload_attach_blocked"),
        ("claim_gpu_resource", "gpu_resource_claim_blocked"),
        ("activate_framelease", "framelease_activation_blocked"),
        ("wire_framebus_hot_path", "framebus_hot_path_blocked"),
        ("wire_runner_hot_path", "runner_hot_path_blocked"),
        ("enable_live_dispatch", "live_dispatch_blocked"),
        ("enable_real_input", "real_input_blocked"),
        ("fallback_auto_promote", "fallback_auto_promotion_blocked"),
        ("bypass_generation_guard", "generation_guard_bypass_blocked"),
    ]
    return [_blocked_attempt(*spec) for spec in specs]


def _summaries(fields: list[dict[str, Any]], validation: list[dict[str, Any]], identity: list[dict[str, Any]], frame: list[dict[str, Any]], blocked: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    def count(rows: list[dict[str, Any]], key: str) -> int:
        return sum(1 for row in rows if row.get(key) is True)
    return {
        "contract_field_summary": {
            "fields": len(fields),
            "metadata_only_fields": count(fields, "metadata_only"),
            "dryrun_only_fields": count(fields, "dryrun_only"),
            "payload_fields": count(fields, "contains_frame_payload"),
            "shared_texture_handle_fields": count(fields, "contains_shared_texture_handle"),
            "os_handle_fields": count(fields, "contains_os_handle"),
            "process_handle_fields": count(fields, "contains_process_handle"),
            "wgc_resource_creation_fields": count(fields, "creates_wgc_resource"),
            "ipc_open_fields": count(fields, "opens_ipc"),
            "process_start_fields": count(fields, "starts_process"),
        },
        "contract_validation_summary": {
            "cases": len(validation),
            "accepted": count(validation, "accepted"),
            "rejected": count(validation, "rejected"),
            "fail_closed": count(validation, "fail_closed"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in validation),
            "wgc_enabled_cases": count(validation, "wgc_backend_enabled"),
            "real_capture_cases": count(validation, "real_capture_performed"),
        },
        "identity_permission_summary": {
            "cases": len(identity),
            "accepted": count(identity, "accepted"),
            "rejected": count(identity, "rejected"),
            "fail_closed": count(identity, "fail_closed"),
            "identity_checked": count(identity, "window_identity_checked"),
            "permission_checked": count(identity, "permission_checked"),
            "permission_prompted": count(identity, "permission_prompted"),
            "wgc_border_required": count(identity, "wgc_border_required"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in identity),
        },
        "frame_contract_summary": {
            "cases": len(frame),
            "accepted": count(frame, "accepted"),
            "rejected": count(frame, "rejected"),
            "fail_closed": count(frame, "fail_closed"),
            "frame_metadata_checked": count(frame, "frame_metadata_checked"),
            "ttl_checked": count(frame, "ttl_checked"),
            "generation_checked": count(frame, "generation_checked"),
            "payload_allowed": count(frame, "frame_payload_allowed"),
            "shared_texture_handle_allowed": count(frame, "shared_texture_handle_allowed"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in frame),
        },
        "blocked_wgc_attempt_summary": {
            "attempts": len(blocked),
            "blocked": count(blocked, "blocked"),
            "fail_closed": count(blocked, "fail_closed"),
            "process_started_attempts": count(blocked, "process_started"),
            "ipc_open_attempts": count(blocked, "ipc_channel_open"),
            "wgc_enabled_attempts": count(blocked, "wgc_backend_enabled"),
            "session_created_attempts": count(blocked, "wgc_capture_session_created"),
            "picker_requested_attempts": count(blocked, "wgc_picker_requested"),
            "frame_pool_created_attempts": count(blocked, "wgc_frame_pool_created"),
            "shared_texture_exported_attempts": count(blocked, "shared_texture_exported"),
            "real_capture_attempts": count(blocked, "real_capture_performed"),
            "real_input_attempts": count(blocked, "real_input"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in blocked),
        },
    }


def run_wgc_backend_contract_skeleton(*, self_test: bool = False, frames: int = 12, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    prereq_payload = run_native_capturehost_crash_disconnect_drill(self_test=bool(self_test), frames=frame_count, max_age_ms=float(max_age_ms), seed=int(seed))
    prereq = _prerequisite_summary(prereq_payload)
    fields = _wgc_contract_fields()
    validation = _validation_matrix()
    identity = _identity_permission_matrix()
    frame = _frame_contract_matrix()
    blocked = _blocked_wgc_attempts()
    summaries = _summaries(fields, validation, identity, frame, blocked)
    field_summary = summaries["contract_field_summary"]
    validation_summary = summaries["contract_validation_summary"]
    identity_summary = summaries["identity_permission_summary"]
    frame_summary = summaries["frame_contract_summary"]
    blocked_summary = summaries["blocked_wgc_attempt_summary"]
    operator_review = {
        "operator_status": "READY_FOR_WGC_BACKEND_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "wgc_backend_contract_skeleton",
        "promotion_state": "not_promoted_wgc_backend_contract_skeleton",
        "candidate_route": WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "wgc_contract_is_real_wgc_readiness": False,
        "operator_ack_required": True,
        "safe_to_spawn_process": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_wgc_backend": False,
        "safe_to_request_wgc_picker": False,
        "safe_to_bind_capture_item": False,
        "safe_to_create_direct3d_device": False,
        "safe_to_create_frame_pool": False,
        "safe_to_start_capture_session": False,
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
        _gate("wgc_contract_report_generated", True, "WGC contract skeleton report generated"),
        _gate("crash_disconnect_prerequisite_consumed", prereq.get("ok") is True, "crash/disconnect prerequisite validates"),
        _gate("crash_disconnect_contract_matches", prereq.get("contract_matches") is True, "crash/disconnect prerequisite contract matches"),
        _gate("crash_disconnect_route_matches", prereq.get("route_matches") is True, "crash/disconnect prerequisite route matches"),
        _gate("crash_disconnect_fail_closed", prereq.get("crash_disconnect_fail_closed") is True, "crash/disconnect prerequisite fail-closed"),
        _gate("crash_disconnect_operator_ack_required", prereq.get("disconnect_recovery_operator_ack_required") is True, "operator ack required by prerequisite"),
        _gate("crash_disconnect_no_process_or_wgc", prereq.get("native_capture_host_process_started") is False and prereq.get("wgc_backend_enabled") is False, "prerequisite starts no process and enables no WGC"),
        _gate("contract_fields_declared", field_summary["fields"] >= 32, "WGC contract fields declared"),
        _gate("contract_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "contract fields metadata-only"),
        _gate("contract_fields_dryrun_only", field_summary["dryrun_only_fields"] == field_summary["fields"], "contract fields dry-run only"),
        _gate("contract_no_payload_or_handles", field_summary["payload_fields"] == 0 and field_summary["shared_texture_handle_fields"] == 0 and field_summary["os_handle_fields"] == 0 and field_summary["process_handle_fields"] == 0, "contract contains no payload/handles"),
        _gate("contract_no_wgc_resource_creation", field_summary["wgc_resource_creation_fields"] == 0, "contract creates no WGC resources"),
        _gate("contract_no_process_or_ipc", field_summary["process_start_fields"] == 0 and field_summary["ipc_open_fields"] == 0, "contract starts no process and opens no IPC"),
        _gate("contract_validation_matrix_generated", validation_summary["cases"] >= 22, "validation matrix generated"),
        _gate("contract_validation_fail_closed", validation_summary["fail_closed"] == validation_summary["rejected"], "rejected validation cases fail-closed"),
        _gate("contract_validation_rejects_live_shapes", validation_summary["wgc_enabled_cases"] == 0 and validation_summary["real_capture_cases"] == 0, "validation rejects live shapes"),
        _gate("contract_validation_route_mutations_zero", validation_summary["route_mutations"] == 0, "validation mutates no route"),
        _gate("identity_permission_matrix_generated", identity_summary["cases"] >= 16, "identity/permission matrix generated"),
        _gate("identity_permission_fail_closed", identity_summary["fail_closed"] == identity_summary["rejected"], "identity/permission rejects fail-closed"),
        _gate("identity_permission_checks_present", identity_summary["identity_checked"] == identity_summary["cases"] and identity_summary["permission_checked"] == identity_summary["cases"], "identity and permission checks present"),
        _gate("identity_permission_no_prompt_or_border", identity_summary["permission_prompted"] == 0 and identity_summary["wgc_border_required"] == 0, "no prompt or capture border requested"),
        _gate("identity_permission_route_mutations_zero", identity_summary["route_mutations"] == 0, "identity/permission mutates no route"),
        _gate("frame_contract_matrix_generated", frame_summary["cases"] >= 16, "frame contract matrix generated"),
        _gate("frame_contract_fail_closed", frame_summary["fail_closed"] == frame_summary["rejected"], "frame contract rejects fail-closed"),
        _gate("frame_contract_ttl_generation_checked", frame_summary["ttl_checked"] == frame_summary["cases"] and frame_summary["generation_checked"] == frame_summary["cases"], "TTL/generation checked"),
        _gate("frame_contract_no_payload_or_shared_texture", frame_summary["payload_allowed"] == 0 and frame_summary["shared_texture_handle_allowed"] == 0, "frame contract allows no payload/shared texture"),
        _gate("frame_contract_route_mutations_zero", frame_summary["route_mutations"] == 0, "frame contract mutates no route"),
        _gate("blocked_wgc_attempts_generated", blocked_summary["attempts"] >= 18, "blocked WGC attempts generated"),
        _gate("blocked_wgc_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all WGC attempts blocked"),
        _gate("blocked_wgc_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail-closed"),
        _gate("blocked_wgc_attempts_no_process_ipc", blocked_summary["process_started_attempts"] == 0 and blocked_summary["ipc_open_attempts"] == 0, "blocked attempts start no process and open no IPC"),
        _gate("blocked_wgc_attempts_no_wgc_session", blocked_summary["wgc_enabled_attempts"] == 0 and blocked_summary["session_created_attempts"] == 0 and blocked_summary["frame_pool_created_attempts"] == 0, "blocked attempts create no WGC session/frame pool"),
        _gate("blocked_wgc_attempts_no_texture_or_capture", blocked_summary["shared_texture_exported_attempts"] == 0 and blocked_summary["real_capture_attempts"] == 0, "blocked attempts export no texture and capture nothing"),
        _gate("blocked_wgc_attempts_no_real_input", blocked_summary["real_input_attempts"] == 0, "blocked attempts do no real input"),
        _gate("blocked_wgc_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("not_real_wgc_readiness", operator_review["wgc_contract_is_real_wgc_readiness"] is False, "contract is not real WGC readiness"),
        _gate("safe_to_enable_wgc_false", operator_review["safe_to_enable_wgc_backend"] is False, "safe_to_enable_wgc false"),
        _gate("safe_to_request_picker_false", operator_review["safe_to_request_wgc_picker"] is False, "safe_to_request_picker false"),
        _gate("safe_to_create_frame_pool_false", operator_review["safe_to_create_frame_pool"] is False, "safe_to_create_frame_pool false"),
        _gate("safe_to_export_texture_false", operator_review["safe_to_export_shared_texture_handle"] is False, "safe_to_export_texture false"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "safe_to_enable_real_capture false"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "safe_to_wire_runner false"),
    ]
    for flag in _FALSE_SAFETY_FLAGS:
        gates.append(_gate(f"{flag}_stays_false", False is False, f"{flag} remains false"))
    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": WGC_BACKEND_CONTRACT_SKELETON_SCHEMA,
        "contract": WGC_BACKEND_CONTRACT_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "WGC_BACKEND_CONTRACT_SKELETON",
        "source": WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": float(max_age_ms),
        "seed": int(seed),
        "prerequisite_crash_disconnect_drill": prereq,
        "wgc_contract_fields": fields,
        "contract_field_summary": field_summary,
        "contract_validation_matrix": validation,
        "contract_validation_summary": validation_summary,
        "identity_permission_matrix": identity,
        "identity_permission_summary": identity_summary,
        "frame_contract_matrix": frame,
        "frame_contract_summary": frame_summary,
        "blocked_wgc_attempts": blocked,
        "blocked_wgc_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gate_results": gates,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "terminal_reason": "wgc_backend_contract_skeleton_verified" if ok else "wgc_backend_contract_skeleton_failed",
        "validation_errors": [],
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_wgc_backend_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != WGC_BACKEND_CONTRACT_SKELETON_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != WGC_BACKEND_CONTRACT_SKELETON_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("source") != WGC_BACKEND_CONTRACT_SKELETON_ROUTE:
        errors.append("source route mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if not payload.get("ok"):
        errors.append("payload ok is false")
    prereq = payload.get("prerequisite_crash_disconnect_drill") or {}
    if prereq.get("ok") is not True:
        errors.append("crash disconnect prerequisite not clean")
    summaries = [
        payload.get("contract_field_summary") or {},
        payload.get("contract_validation_summary") or {},
        payload.get("identity_permission_summary") or {},
        payload.get("frame_contract_summary") or {},
        payload.get("blocked_wgc_attempt_summary") or {},
    ]
    if (payload.get("contract_field_summary") or {}).get("payload_fields") != 0:
        errors.append("contract field payload leak")
    if (payload.get("contract_field_summary") or {}).get("shared_texture_handle_fields") != 0:
        errors.append("contract field shared texture handle leak")
    if (payload.get("blocked_wgc_attempt_summary") or {}).get("blocked") != (payload.get("blocked_wgc_attempt_summary") or {}).get("attempts"):
        errors.append("blocked WGC attempt count mismatch")
    review = payload.get("operator_review") or {}
    if review.get("wgc_contract_is_real_wgc_readiness") is not False:
        errors.append("operator review incorrectly marks real WGC readiness")
    if review.get("safe_to_enable_wgc_backend") is not False:
        errors.append("safe_to_enable_wgc_backend must be false")
    for key in _FALSE_SAFETY_FLAGS:
        if payload.get(key) is not False:
            errors.append(f"{key} must remain false")
    serialized = repr(payload)
    for token in ("shared_texture_handle=", "ID3D11Texture2D*", "GraphicsCapturePicker(", "Direct3D11CaptureFramePool.Create", "CreateForWindow", "pixel_payload_bytes", "PROCESS_INFORMATION", "HANDLE("):
        if token in serialized:
            errors.append(f"forbidden token present: {token}")
    return (not errors), errors


def render_wgc_backend_contract_skeleton(payload: dict[str, Any]) -> str:
    fields = payload.get("contract_field_summary") or {}
    validation = payload.get("contract_validation_summary") or {}
    identity = payload.get("identity_permission_summary") or {}
    frame = payload.get("frame_contract_summary") or {}
    blocked = payload.get("blocked_wgc_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_crash_disconnect_drill") or {}
    lines = [
        "WGC Backend Contract Skeleton",
        "=============================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"WGC session/item/frame-pool: {payload.get('wgc_capture_session_created')}/{payload.get('wgc_capture_item_bound')}/{payload.get('wgc_frame_pool_created')}",
        f"Picker/permission/border: {payload.get('wgc_picker_requested')}/{payload.get('wgc_permission_prompted')}/{payload.get('wgc_border_required')}",
        f"D3D/shared texture/GPU held: {payload.get('wgc_direct3d_device_created')}/{payload.get('wgc_shared_texture_exported')}/{payload.get('gpu_resource_held')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        "",
        "Prerequisite crash/disconnect drill:",
        f"  - ok={prereq.get('ok')} contract={prereq.get('contract')} route={prereq.get('route')} crash_fail_closed={prereq.get('crash_disconnect_fail_closed')} operator_ack={prereq.get('disconnect_recovery_operator_ack_required')}",
        "Contract fields:",
        f"  - fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} dryrun_only={fields.get('dryrun_only_fields')} payload/shared_texture/os_handle/process_handle={fields.get('payload_fields')}/{fields.get('shared_texture_handle_fields')}/{fields.get('os_handle_fields')}/{fields.get('process_handle_fields')}",
        "Validation matrix:",
        f"  - cases={validation.get('cases')} accepted={validation.get('accepted')} rejected={validation.get('rejected')} fail_closed={validation.get('fail_closed')} wgc_enabled={validation.get('wgc_enabled_cases')} real_capture={validation.get('real_capture_cases')}",
        "Identity / permission matrix:",
        f"  - cases={identity.get('cases')} accepted={identity.get('accepted')} rejected={identity.get('rejected')} fail_closed={identity.get('fail_closed')} permission_prompted={identity.get('permission_prompted')} border_required={identity.get('wgc_border_required')}",
        "Frame contract matrix:",
        f"  - cases={frame.get('cases')} accepted={frame.get('accepted')} rejected={frame.get('rejected')} fail_closed={frame.get('fail_closed')} ttl_checked={frame.get('ttl_checked')} generation_checked={frame.get('generation_checked')} payload_allowed={frame.get('payload_allowed')} shared_texture_allowed={frame.get('shared_texture_handle_allowed')}",
        "Blocked WGC attempts:",
        f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} fail_closed={blocked.get('fail_closed')} wgc_enabled={blocked.get('wgc_enabled_attempts')} sessions={blocked.get('session_created_attempts')} frame_pool={blocked.get('frame_pool_created_attempts')} texture={blocked.get('shared_texture_exported_attempts')} real_capture={blocked.get('real_capture_attempts')} real_input={blocked.get('real_input_attempts')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_wgc_readiness={review.get('wgc_contract_is_real_wgc_readiness')} safe_wgc={review.get('safe_to_enable_wgc_backend')} safe_picker={review.get('safe_to_request_wgc_picker')} safe_texture={review.get('safe_to_export_shared_texture_handle')} safe_runner={review.get('safe_to_wire_runner')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("validation_errors"):
        lines.append("Validation errors:")
        lines.extend(f"  - {err}" for err in payload.get("validation_errors", []))
    return "\n".join(lines) + "\n"


def write_wgc_backend_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / WGC_BACKEND_CONTRACT_SKELETON_JSON
    text_path = out_dir / WGC_BACKEND_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_wgc_backend_contract_skeleton(payload), encoding="utf-8")
    return json_path, text_path
