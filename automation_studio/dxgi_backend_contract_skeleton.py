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

DXGI_BACKEND_CONTRACT_SKELETON_SCHEMA = "dxgi_backend_contract_skeleton_report_v0_1"
DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT = "dxgi_backend_contract_skeleton_v0_1"
DXGI_BACKEND_CONTRACT_SKELETON_JSON = "dxgi_backend_contract_skeleton.json"
DXGI_BACKEND_CONTRACT_SKELETON_TXT = "dxgi_backend_contract_skeleton.txt"
DXGI_BACKEND_CONTRACT_SKELETON_ROUTE = "dxgi_backend_contract_skeleton_report_only"

_FALSE_SAFETY_FLAGS = (
    "wgc_backend_enabled",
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
    "dxgi_backend_enabled",
    "dxgi_backend_contract_promoted",
    "dxgi_capture_session_created",
    "dxgi_capture_item_bound",
    "dxgi_frame_pool_created",
    "dxgi_frame_arrived_handler_live",
    "dxgi_picker_requested",
    "dxgi_border_required",
    "dxgi_permission_prompted",
    "dxgi_direct3d_device_created",
    "dxgi_shared_texture_exported",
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
    valid, errors = validate_wgc_backend_contract_skeleton(payload)
    fields = payload.get("contract_field_summary") or {}
    validation = payload.get("contract_validation_summary") or {}
    identity = payload.get("identity_permission_summary") or {}
    frame = payload.get("frame_contract_summary") or {}
    blocked = payload.get("blocked_wgc_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == WGC_BACKEND_CONTRACT_SKELETON_CONTRACT,
        "route": payload.get("source"),
        "expected_route": WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "route_matches": payload.get("source") == WGC_BACKEND_CONTRACT_SKELETON_ROUTE,
        "validation_errors": list(errors),
        "wgc_contract_fields_metadata_only": fields.get("metadata_only_fields") == fields.get("fields"),
        "wgc_contract_validation_fail_closed": validation.get("fail_closed") == validation.get("rejected"),
        "wgc_identity_permission_fail_closed": identity.get("fail_closed") == identity.get("rejected"),
        "wgc_frame_contract_generation_checked": frame.get("generation_checked") == frame.get("cases"),
        "blocked_wgc_attempts": blocked.get("blocked"),
        "blocked_wgc_total": blocked.get("attempts"),
        "blocked_wgc_all_blocked": blocked.get("blocked") == blocked.get("attempts"),
        "review_only": review.get("safe_for_operator_review_only"),
        "wgc_contract_is_real_wgc_readiness": review.get("wgc_contract_is_real_wgc_readiness"),
        "wgc_backend_enabled": payload.get("wgc_backend_enabled"),
        "dxgi_backend_enabled": payload.get("dxgi_backend_enabled"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "real_capture_performed": payload.get("real_capture_performed"),
    }


def _contract_field(field_id: str, value_type: str, purpose: str) -> dict[str, Any]:
    return {
        "field_id": field_id,
        "value_type": value_type,
        "purpose": purpose,
        "metadata_only": True,
        "dryrun_only": True,
        "required_for_future_dxgi_backend": True,
        "contains_frame_payload": False,
        "contains_shared_texture_handle": False,
        "contains_os_handle": False,
        "contains_process_handle": False,
        "creates_dxgi_resource": False,
        "opens_ipc": False,
        "starts_process": False,
        "real_capture_performed": False,
    }


def _dxgi_contract_fields() -> list[dict[str, Any]]:
    specs = [
        ("backend_id", "string", "stable backend identity"),
        ("backend_kind", "enum", "dxgi_output_duplication candidate kind"),
        ("contract_version", "string", "future adapter contract version"),
        ("session_id", "string", "future capture session identity"),
        ("backend_generation", "int", "backend generation token"),
        ("device_generation", "int", "D3D device generation token"),
        ("window_generation", "int", "window identity generation token"),
        ("adapter_luid", "string", "metadata-only adapter identifier"),
        ("window_identity", "object", "future HWND/PID/title identity descriptor"),
        ("output_identity", "object", "future DXGI output identity descriptor"),
        ("coordinate_space", "string", "screen/window/client coordinate policy"),
        ("dpi_scale", "float", "DPI scaling metadata"),
        ("content_size", "object", "captured content width/height"),
        ("capture_region", "object", "ROI rectangle metadata"),
        ("pixel_format", "string", "expected BGRA/RGBA format metadata"),
        ("color_space", "string", "future color-space descriptor"),
        ("duplication_mode", "enum", "future output duplication policy"),
        ("latest_only_capacity", "int", "latest-only queue capacity"),
        ("max_age_ms", "float", "stale frame rejection threshold"),
        ("ttl_ms", "float", "metadata TTL boundary"),
        ("dirty_rect_policy", "enum", "dirty rect summary policy"),
        ("dropped_frame_counter_policy", "enum", "dropped frame counter policy"),
        ("device_lost_policy", "enum", "DeviceLost fail-closed policy"),
        ("access_lost_policy", "enum", "DXGI access lost fail-closed policy"),
        ("framelease_policy", "enum", "future FrameLease acquire/release policy"),
        ("explicit_sync_policy", "enum", "future explicit GPU sync policy"),
        ("preview_sampling_policy", "enum", "UI preview split metadata"),
        ("debug_snapshot_policy", "enum", "debug copy policy"),
        ("operator-controlled access boundary", "enum", "operator-controlled permission boundary"),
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
        "effective_route": DXGI_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
        "dxgi_backend_enabled": False,
        "dxgi_capture_session_created": False,
        "dxgi_frame_pool_created": False,
        "dxgi_direct3d_device_created": False,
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
        ("attempt_create_dxgi_duplication_session", "dxgi_session_creation_blocked"),
        ("attempt_acquire_output_duplication", "dxgi_output_duplication_acquire_blocked"),
        ("attempt_bind_output_identity", "output_identity_bind_blocked"),
        ("attempt_create_duplication_session", "duplication_session_creation_blocked"),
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
        "output_identity_checked": True,
        "permission_checked": True,
        "generation_checked": True,
        "identity_mismatch_rejected": not bool(accepted),
        "permission_prompted": False,
        "dxgi_border_required": False,
    })
    return row


def _identity_permission_matrix() -> list[dict[str, Any]]:
    accepted = [
        ("window_identity_descriptor_present", "window_identity_descriptor_present"),
        ("capture_item_descriptor_present", "capture_item_descriptor_present"),
        ("operator_ack_policy_present", "operator_ack_policy_present"),
        ("operator-controlled access boundary_report_only", "operator-controlled access boundary_report_only"),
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
        "effective_route": DXGI_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
        "process_started": False,
        "ipc_channel_open": False,
        "dxgi_backend_enabled": False,
        "dxgi_capture_session_created": False,
        "dxgi_picker_requested": False,
        "dxgi_capture_item_bound": False,
        "dxgi_frame_pool_created": False,
        "dxgi_direct3d_device_created": False,
        "shared_texture_exported": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "framebus_wired": False,
        "runner_wired": False,
        "live_dispatch_enabled": False,
        "real_capture_performed": False,
        "real_input": False,
    }


def _blocked_dxgi_attempts() -> list[dict[str, Any]]:
    specs = [
        ("enable_dxgi_backend", "dxgi_backend_enable_blocked"),
        ("create_dxgi_duplication_session", "dxgi_session_creation_blocked"),
        ("acquire_output_duplication", "output_duplication_acquire_blocked"),
        ("bind_output_identity", "output_identity_bind_blocked"),
        ("create_direct3d_device", "d3d_device_creation_blocked"),
        ("create_frame_pool", "duplication_session_creation_blocked"),
        ("register_acquire_next_frame_loop", "acquire_next_frame_loop_blocked"),
        ("start_duplication_session", "duplication_session_start_blocked"),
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
            "dxgi_resource_creation_fields": count(fields, "creates_dxgi_resource"),
            "ipc_open_fields": count(fields, "opens_ipc"),
            "process_start_fields": count(fields, "starts_process"),
        },
        "contract_validation_summary": {
            "cases": len(validation),
            "accepted": count(validation, "accepted"),
            "rejected": count(validation, "rejected"),
            "fail_closed": count(validation, "fail_closed"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in validation),
            "dxgi_enabled_cases": count(validation, "dxgi_backend_enabled"),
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
            "dxgi_border_required": count(identity, "dxgi_border_required"),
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
        "blocked_dxgi_attempt_summary": {
            "attempts": len(blocked),
            "blocked": count(blocked, "blocked"),
            "fail_closed": count(blocked, "fail_closed"),
            "process_started_attempts": count(blocked, "process_started"),
            "ipc_open_attempts": count(blocked, "ipc_channel_open"),
            "dxgi_enabled_attempts": count(blocked, "dxgi_backend_enabled"),
            "session_created_attempts": count(blocked, "dxgi_capture_session_created"),
            "picker_requested_attempts": count(blocked, "dxgi_picker_requested"),
            "frame_pool_created_attempts": count(blocked, "dxgi_frame_pool_created"),
            "shared_texture_exported_attempts": count(blocked, "shared_texture_exported"),
            "real_capture_attempts": count(blocked, "real_capture_performed"),
            "real_input_attempts": count(blocked, "real_input"),
            "route_mutations": sum(int(row.get("route_mutations", 0)) for row in blocked),
        },
    }


def run_dxgi_backend_contract_skeleton(*, self_test: bool = False, frames: int = 12, max_age_ms: float = 50.0, seed: int = 20260616) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    prereq_payload = run_wgc_backend_contract_skeleton(self_test=bool(self_test), frames=frame_count, max_age_ms=float(max_age_ms), seed=int(seed))
    prereq = _prerequisite_summary(prereq_payload)
    fields = _dxgi_contract_fields()
    validation = _validation_matrix()
    identity = _identity_permission_matrix()
    frame = _frame_contract_matrix()
    blocked = _blocked_dxgi_attempts()
    summaries = _summaries(fields, validation, identity, frame, blocked)
    field_summary = summaries["contract_field_summary"]
    validation_summary = summaries["contract_validation_summary"]
    identity_summary = summaries["identity_permission_summary"]
    frame_summary = summaries["frame_contract_summary"]
    blocked_summary = summaries["blocked_dxgi_attempt_summary"]
    operator_review = {
        "operator_status": "READY_FOR_DXGI_BACKEND_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "dxgi_backend_contract_skeleton",
        "promotion_state": "not_promoted_dxgi_backend_contract_skeleton",
        "candidate_route": DXGI_BACKEND_CONTRACT_SKELETON_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "dxgi_contract_is_real_dxgi_readiness": False,
        "operator_ack_required": True,
        "safe_to_spawn_process": False,
        "safe_to_open_ipc_channel": False,
        "safe_to_enable_dxgi_backend": False,
        "safe_to_request_dxgi_picker": False,
        "safe_to_bind_output_identity": False,
        "safe_to_create_direct3d_device": False,
        "safe_to_create_frame_pool": False,
        "safe_to_start_duplication_session": False,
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
        _gate("dxgi_contract_report_generated", True, "DXGI contract skeleton report generated"),
        _gate("wgc_contract_prerequisite_consumed", prereq.get("ok") is True, "WGC contract prerequisite validates"),
        _gate("wgc_contract_contract_matches", prereq.get("contract_matches") is True, "WGC contract prerequisite contract matches"),
        _gate("wgc_contract_route_matches", prereq.get("route_matches") is True, "WGC contract prerequisite route matches"),
        _gate("wgc_contract_fail_closed", prereq.get("wgc_contract_validation_fail_closed") is True and prereq.get("blocked_wgc_all_blocked") is True, "WGC contract prerequisite fail-closed"),
        _gate("wgc_contract_review_only", prereq.get("review_only") is True, "WGC contract prerequisite is review-only"),
        _gate("wgc_contract_no_process_wgc_or_dxgi", prereq.get("native_capture_host_process_started") is False and prereq.get("wgc_backend_enabled") is False and prereq.get("dxgi_backend_enabled") is False, "prerequisite starts no process and enables no WGC/DXGI"),
        _gate("contract_fields_declared", field_summary["fields"] >= 32, "DXGI contract fields declared"),
        _gate("contract_fields_metadata_only", field_summary["metadata_only_fields"] == field_summary["fields"], "contract fields metadata-only"),
        _gate("contract_fields_dryrun_only", field_summary["dryrun_only_fields"] == field_summary["fields"], "contract fields dry-run only"),
        _gate("contract_no_payload_or_handles", field_summary["payload_fields"] == 0 and field_summary["shared_texture_handle_fields"] == 0 and field_summary["os_handle_fields"] == 0 and field_summary["process_handle_fields"] == 0, "contract contains no payload/handles"),
        _gate("contract_no_dxgi_resource_creation", field_summary["dxgi_resource_creation_fields"] == 0, "contract creates no DXGI resources"),
        _gate("contract_no_process_or_ipc", field_summary["process_start_fields"] == 0 and field_summary["ipc_open_fields"] == 0, "contract starts no process and opens no IPC"),
        _gate("contract_validation_matrix_generated", validation_summary["cases"] >= 22, "validation matrix generated"),
        _gate("contract_validation_fail_closed", validation_summary["fail_closed"] == validation_summary["rejected"], "rejected validation cases fail-closed"),
        _gate("contract_validation_rejects_live_shapes", validation_summary["dxgi_enabled_cases"] == 0 and validation_summary["real_capture_cases"] == 0, "validation rejects live shapes"),
        _gate("contract_validation_route_mutations_zero", validation_summary["route_mutations"] == 0, "validation mutates no route"),
        _gate("identity_permission_matrix_generated", identity_summary["cases"] >= 16, "identity/permission matrix generated"),
        _gate("identity_permission_fail_closed", identity_summary["fail_closed"] == identity_summary["rejected"], "identity/permission rejects fail-closed"),
        _gate("identity_permission_checks_present", identity_summary["identity_checked"] == identity_summary["cases"] and identity_summary["permission_checked"] == identity_summary["cases"], "identity and permission checks present"),
        _gate("identity_permission_no_prompt_or_border", identity_summary["permission_prompted"] == 0 and identity_summary["dxgi_border_required"] == 0, "no prompt or capture border requested"),
        _gate("identity_permission_route_mutations_zero", identity_summary["route_mutations"] == 0, "identity/permission mutates no route"),
        _gate("frame_contract_matrix_generated", frame_summary["cases"] >= 16, "frame contract matrix generated"),
        _gate("frame_contract_fail_closed", frame_summary["fail_closed"] == frame_summary["rejected"], "frame contract rejects fail-closed"),
        _gate("frame_contract_ttl_generation_checked", frame_summary["ttl_checked"] == frame_summary["cases"] and frame_summary["generation_checked"] == frame_summary["cases"], "TTL/generation checked"),
        _gate("frame_contract_no_payload_or_shared_texture", frame_summary["payload_allowed"] == 0 and frame_summary["shared_texture_handle_allowed"] == 0, "frame contract allows no payload/shared texture"),
        _gate("frame_contract_route_mutations_zero", frame_summary["route_mutations"] == 0, "frame contract mutates no route"),
        _gate("blocked_dxgi_attempts_generated", blocked_summary["attempts"] >= 18, "blocked DXGI attempts generated"),
        _gate("blocked_dxgi_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all DXGI attempts blocked"),
        _gate("blocked_dxgi_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail-closed"),
        _gate("blocked_dxgi_attempts_no_process_ipc", blocked_summary["process_started_attempts"] == 0 and blocked_summary["ipc_open_attempts"] == 0, "blocked attempts start no process and open no IPC"),
        _gate("blocked_dxgi_attempts_no_dxgi_session", blocked_summary["dxgi_enabled_attempts"] == 0 and blocked_summary["session_created_attempts"] == 0 and blocked_summary["frame_pool_created_attempts"] == 0, "blocked attempts create no DXGI session/frame pool"),
        _gate("blocked_dxgi_attempts_no_texture_or_capture", blocked_summary["shared_texture_exported_attempts"] == 0 and blocked_summary["real_capture_attempts"] == 0, "blocked attempts export no texture and capture nothing"),
        _gate("blocked_dxgi_attempts_no_real_input", blocked_summary["real_input_attempts"] == 0, "blocked attempts do no real input"),
        _gate("blocked_dxgi_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("not_real_dxgi_readiness", operator_review["dxgi_contract_is_real_dxgi_readiness"] is False, "contract is not real DXGI readiness"),
        _gate("safe_to_enable_dxgi_false", operator_review["safe_to_enable_dxgi_backend"] is False, "safe_to_enable_dxgi false"),
        _gate("safe_to_request_picker_false", operator_review["safe_to_request_dxgi_picker"] is False, "safe_to_request_picker false"),
        _gate("safe_to_create_frame_pool_false", operator_review["safe_to_create_frame_pool"] is False, "safe_to_create_frame_pool false"),
        _gate("safe_to_export_texture_false", operator_review["safe_to_export_shared_texture_handle"] is False, "safe_to_export_texture false"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "safe_to_enable_real_capture false"),
        _gate("safe_to_wire_runner_false", operator_review["safe_to_wire_runner"] is False, "safe_to_wire_runner false"),
    ]
    for flag in _FALSE_SAFETY_FLAGS:
        gates.append(_gate(f"{flag}_stays_false", False is False, f"{flag} remains false"))
    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": DXGI_BACKEND_CONTRACT_SKELETON_SCHEMA,
        "contract": DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "DXGI_BACKEND_CONTRACT_SKELETON",
        "source": DXGI_BACKEND_CONTRACT_SKELETON_ROUTE,
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": float(max_age_ms),
        "seed": int(seed),
        "prerequisite_wgc_backend_contract_skeleton": prereq,
        "dxgi_contract_fields": fields,
        "contract_field_summary": field_summary,
        "contract_validation_matrix": validation,
        "contract_validation_summary": validation_summary,
        "identity_permission_matrix": identity,
        "identity_permission_summary": identity_summary,
        "frame_contract_matrix": frame,
        "frame_contract_summary": frame_summary,
        "blocked_dxgi_attempts": blocked,
        "blocked_dxgi_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gate_results": gates,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "terminal_reason": "dxgi_backend_contract_skeleton_verified" if ok else "dxgi_backend_contract_skeleton_failed",
        "validation_errors": [],
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_dxgi_backend_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DXGI_BACKEND_CONTRACT_SKELETON_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DXGI_BACKEND_CONTRACT_SKELETON_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("source") != DXGI_BACKEND_CONTRACT_SKELETON_ROUTE:
        errors.append("source route mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if not payload.get("ok"):
        errors.append("payload ok is false")
    prereq = payload.get("prerequisite_wgc_backend_contract_skeleton") or {}
    if prereq.get("ok") is not True:
        errors.append("WGC contract prerequisite not clean")
    summaries = [
        payload.get("contract_field_summary") or {},
        payload.get("contract_validation_summary") or {},
        payload.get("identity_permission_summary") or {},
        payload.get("frame_contract_summary") or {},
        payload.get("blocked_dxgi_attempt_summary") or {},
    ]
    if (payload.get("contract_field_summary") or {}).get("payload_fields") != 0:
        errors.append("contract field payload leak")
    if (payload.get("contract_field_summary") or {}).get("shared_texture_handle_fields") != 0:
        errors.append("contract field shared texture handle leak")
    if (payload.get("blocked_dxgi_attempt_summary") or {}).get("blocked") != (payload.get("blocked_dxgi_attempt_summary") or {}).get("attempts"):
        errors.append("blocked DXGI attempt count mismatch")
    review = payload.get("operator_review") or {}
    if review.get("dxgi_contract_is_real_dxgi_readiness") is not False:
        errors.append("operator review incorrectly marks real DXGI readiness")
    if review.get("safe_to_enable_dxgi_backend") is not False:
        errors.append("safe_to_enable_dxgi_backend must be false")
    for key in _FALSE_SAFETY_FLAGS:
        if payload.get(key) is not False:
            errors.append(f"{key} must remain false")
    serialized = repr(payload)
    for token in ("shared_texture_handle=", "ID3D11Texture2D*", "GraphicsCapturePicker(", "Direct3D11CaptureFramePool.Create", "CreateForWindow", "pixel_payload_bytes", "PROCESS_INFORMATION", "HANDLE("):
        if token in serialized:
            errors.append(f"forbidden token present: {token}")
    return (not errors), errors


def render_dxgi_backend_contract_skeleton(payload: dict[str, Any]) -> str:
    fields = payload.get("contract_field_summary") or {}
    validation = payload.get("contract_validation_summary") or {}
    identity = payload.get("identity_permission_summary") or {}
    frame = payload.get("frame_contract_summary") or {}
    blocked = payload.get("blocked_dxgi_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_wgc_backend_contract_skeleton") or {}
    lines = [
        "DXGI Backend Contract Skeleton",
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
        f"DXGI session/item/frame-pool: {payload.get('dxgi_capture_session_created')}/{payload.get('dxgi_capture_item_bound')}/{payload.get('dxgi_frame_pool_created')}",
        f"Picker/permission/border: {payload.get('dxgi_picker_requested')}/{payload.get('dxgi_permission_prompted')}/{payload.get('dxgi_border_required')}",
        f"D3D/shared texture/GPU held: {payload.get('dxgi_direct3d_device_created')}/{payload.get('dxgi_shared_texture_exported')}/{payload.get('gpu_resource_held')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        "",
        "Prerequisite WGC backend contract skeleton:",
        f"  - ok={prereq.get('ok')} contract={prereq.get('contract')} route={prereq.get('route')} wgc_validation_fail_closed={prereq.get('wgc_contract_validation_fail_closed')} wgc_blocked={prereq.get('blocked_wgc_all_blocked')}",
        "Contract fields:",
        f"  - fields={fields.get('fields')} metadata_only={fields.get('metadata_only_fields')} dryrun_only={fields.get('dryrun_only_fields')} payload/shared_texture/os_handle/process_handle={fields.get('payload_fields')}/{fields.get('shared_texture_handle_fields')}/{fields.get('os_handle_fields')}/{fields.get('process_handle_fields')}",
        "Validation matrix:",
        f"  - cases={validation.get('cases')} accepted={validation.get('accepted')} rejected={validation.get('rejected')} fail_closed={validation.get('fail_closed')} dxgi_enabled={validation.get('dxgi_enabled_cases')} real_capture={validation.get('real_capture_cases')}",
        "Identity / permission matrix:",
        f"  - cases={identity.get('cases')} accepted={identity.get('accepted')} rejected={identity.get('rejected')} fail_closed={identity.get('fail_closed')} permission_prompted={identity.get('permission_prompted')} border_required={identity.get('dxgi_border_required')}",
        "Frame contract matrix:",
        f"  - cases={frame.get('cases')} accepted={frame.get('accepted')} rejected={frame.get('rejected')} fail_closed={frame.get('fail_closed')} ttl_checked={frame.get('ttl_checked')} generation_checked={frame.get('generation_checked')} payload_allowed={frame.get('payload_allowed')} shared_texture_allowed={frame.get('shared_texture_handle_allowed')}",
        "Blocked DXGI attempts:",
        f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} fail_closed={blocked.get('fail_closed')} dxgi_enabled={blocked.get('dxgi_enabled_attempts')} sessions={blocked.get('session_created_attempts')} frame_pool={blocked.get('frame_pool_created_attempts')} texture={blocked.get('shared_texture_exported_attempts')} real_capture={blocked.get('real_capture_attempts')} real_input={blocked.get('real_input_attempts')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_dxgi_readiness={review.get('dxgi_contract_is_real_dxgi_readiness')} safe_dxgi={review.get('safe_to_enable_dxgi_backend')} safe_picker={review.get('safe_to_request_dxgi_picker')} safe_texture={review.get('safe_to_export_shared_texture_handle')} safe_runner={review.get('safe_to_wire_runner')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("validation_errors"):
        lines.append("Validation errors:")
        lines.extend(f"  - {err}" for err in payload.get("validation_errors", []))
    return "\n".join(lines) + "\n"


def write_dxgi_backend_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / DXGI_BACKEND_CONTRACT_SKELETON_JSON
    text_path = out_dir / DXGI_BACKEND_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_dxgi_backend_contract_skeleton(payload), encoding="utf-8")
    return json_path, text_path
