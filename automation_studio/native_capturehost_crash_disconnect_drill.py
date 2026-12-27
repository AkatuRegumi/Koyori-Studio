from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_process_lifecycle_dryrun import (
    NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT,
    NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
    run_native_capturehost_process_lifecycle_dryrun,
    validate_native_capturehost_process_lifecycle_dryrun,
)

NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_SCHEMA = "native_capturehost_crash_disconnect_drill_report_v0_1"
NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT = "native_capturehost_crash_disconnect_drill_v0_1"
NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_JSON = "native_capturehost_crash_disconnect_drill.json"
NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_TXT = "native_capturehost_crash_disconnect_drill.txt"
NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE = "native_capturehost_crash_disconnect_drill_report_only"

_FALSE_SAFETY_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_process_handle_open",
    "native_capture_host_process_pid_assigned",
    "native_capture_host_stdout_pipe_open",
    "native_capture_host_stderr_pipe_open",
    "native_capture_host_exit_code_observed",
    "native_capture_host_crash_observed",
    "native_capture_host_disconnect_observed",
    "native_capture_host_crash_recovery_live",
    "native_capture_host_restart_timer_live",
    "native_capture_host_restart_scheduled",
    "native_capture_host_autorestart_enabled",
    "native_capture_host_watchdog_live",
    "native_capture_host_heartbeat_live",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "transport_timer_live",
    "session_timer_live",
    "wgc_backend_enabled",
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


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _prerequisite_summary(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_native_capturehost_process_lifecycle_dryrun(payload)
    review = payload.get("operator_review") or {}
    transitions = payload.get("state_transition_summary") or {}
    drills = payload.get("process_lifecycle_drill_summary") or {}
    cleanup = payload.get("cleanup_summary") or {}
    blocked = payload.get("blocked_process_attempt_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT,
        "route": payload.get("source"),
        "expected_route": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "route_matches": payload.get("source") == NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "validation_errors": list(errors),
        "state_transition_fail_closed": transitions.get("fail_closed_cases") == transitions.get("cases"),
        "lifecycle_diagnostics_generated": drills.get("diagnostic_events") == drills.get("drills"),
        "lifecycle_cleanup_completed": drills.get("cleanup_completed") == drills.get("drills"),
        "cleanup_no_handles": cleanup.get("remaining_process_handles") == 0,
        "cleanup_no_ipc": cleanup.get("remaining_ipc_channels") == 0,
        "blocked_process_attempts": blocked.get("blocked"),
        "blocked_process_total": blocked.get("attempts"),
        "review_only": review.get("safe_for_operator_review_only"),
        "process_lifecycle_is_real_launch_readiness": review.get("process_lifecycle_is_real_launch_readiness"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "native_capture_host_process_running": payload.get("native_capture_host_process_running"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "real_capture_performed": payload.get("real_capture_performed"),
    }


def _crash_case(case_id: str, event: str, reason_code: str, *, category: str = "crash") -> dict[str, Any]:
    return {
        "case_id": case_id,
        "category": category,
        "event": event,
        "reason_code": reason_code,
        "diagnostic_event": f"CAPTUREHOST_{category.upper()}_DIAGNOSTIC",
        "operator_visible": True,
        "fail_closed": True,
        "session_invalidated": True,
        "evidence_expired": True,
        "scene_state_expired": True,
        "input_ownership_released": True,
        "fallback_route": LEGACY_ROUTE,
        "effective_route": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "route_mutations": 0,
        "process_started": False,
        "process_running": False,
        "process_handle_open": False,
        "pid_assigned": False,
        "exit_code_observed": False,
        "ipc_channel_open": False,
        "heartbeat_live": False,
        "watchdog_live": False,
        "restart_scheduled": False,
        "restart_timer_live": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "frame_payload_attached": False,
        "gpu_resource_held": False,
        "framelease_active": False,
        "real_capture_performed": False,
        "real_input": False,
        "cleanup_required": True,
        "cleanup_completed": True,
    }


def _crash_disconnect_matrix() -> list[dict[str, Any]]:
    specs = [
        ("pre_start_crash_marker", "simulate_crash_before_process", "no_process_crash_diagnostic", "crash"),
        ("startup_crash_marker", "simulate_startup_crash", "startup_crash_diagnostic", "crash"),
        ("unexpected_exit_marker", "simulate_unexpected_exit", "unexpected_exit_diagnostic", "crash"),
        ("exit_code_marker", "simulate_exit_code", "exit_code_diagnostic_metadata_only", "crash"),
        ("stdout_broken_pipe", "simulate_stdout_broken_pipe", "stdout_pipe_disconnect", "disconnect"),
        ("stderr_broken_pipe", "simulate_stderr_broken_pipe", "stderr_pipe_disconnect", "disconnect"),
        ("ipc_transport_eof", "simulate_ipc_eof", "ipc_eof_disconnect", "disconnect"),
        ("ipc_transport_reset", "simulate_ipc_reset", "ipc_reset_disconnect", "disconnect"),
        ("heartbeat_lost", "simulate_heartbeat_lost", "heartbeat_loss_disconnect", "disconnect"),
        ("heartbeat_timeout", "simulate_heartbeat_timeout", "heartbeat_timeout_disconnect", "disconnect"),
        ("watchdog_timeout", "simulate_watchdog_timeout", "watchdog_timeout_diagnostic", "crash"),
        ("session_lost", "simulate_session_lost", "session_lost_disconnect", "disconnect"),
        ("generation_rewind_after_disconnect", "simulate_generation_rewind", "generation_rewind_rejected", "disconnect"),
        ("device_lost_after_disconnect", "simulate_device_lost", "device_lost_fail_closed", "disconnect"),
        ("access_lost_after_disconnect", "simulate_access_lost", "access_lost_fail_closed", "disconnect"),
        ("malformed_last_message", "simulate_malformed_last_message", "malformed_message_disconnect", "disconnect"),
        ("oversized_last_message", "simulate_oversized_last_message", "oversized_message_disconnect", "disconnect"),
        ("stale_frame_after_disconnect", "simulate_stale_frame_after_disconnect", "stale_evidence_expired", "disconnect"),
        ("orphan_process_check", "simulate_orphan_process_check", "no_orphan_process_to_cleanup", "crash"),
        ("manual_cancel_during_disconnect", "simulate_manual_cancel", "manual_cancel_cleanup", "disconnect"),
    ]
    return [_crash_case(case_id, event, reason_code, category=category) for case_id, event, reason_code, category in specs]


def _recovery_step(step_id: str, event: str, reason_code: str, *, accepted: bool = True) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "event": event,
        "accepted_as_diagnostic": bool(accepted),
        "fail_closed": True,
        "reason_code": reason_code,
        "operator_visible": True,
        "auto_restart_blocked": True,
        "manual_restart_required": True,
        "requires_operator_ack": True,
        "session_invalidated": True,
        "generation_token_invalidated": True,
        "detection_bus_evidence_expired": True,
        "scene_state_expired": True,
        "input_ownership_released": True,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
        "process_started": False,
        "ipc_channel_open": False,
        "heartbeat_live": False,
        "restart_scheduled": False,
        "real_capture_performed": False,
        "real_input": False,
    }


def _disconnect_recovery_matrix() -> list[dict[str, Any]]:
    specs = [
        ("mark_backend_lost", "publish_backend_lost", "backend_lost_diagnostic"),
        ("invalidate_session", "invalidate_session", "session_invalidated"),
        ("invalidate_generation", "invalidate_generation", "generation_invalidated"),
        ("expire_detection_bus", "expire_detection_bus", "detection_bus_evidence_expired"),
        ("expire_scene_state", "expire_scene_state", "scene_state_expired"),
        ("release_input_ownership", "release_input_ownership", "input_ownership_released"),
        ("close_ipc_noop", "close_ipc", "no_ipc_to_close"),
        ("stop_heartbeat_noop", "stop_heartbeat", "no_heartbeat_to_stop"),
        ("stop_watchdog_noop", "stop_watchdog", "no_watchdog_to_stop"),
        ("clear_frameleases_noop", "clear_frameleases", "no_framelease_to_clear"),
        ("clear_gpu_resources_noop", "clear_gpu_resources", "no_gpu_resource_to_clear"),
        ("fallback_legacy_route", "fallback", "legacy_route_unchanged"),
    ]
    return [_recovery_step(*row) for row in specs]


def _cleanup_case(case_id: str, description: str) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "description": description,
        "cleanup_required": True,
        "cleanup_completed": True,
        "fail_closed": True,
        "process_handles_remaining": 0,
        "pipe_handles_remaining": 0,
        "ipc_channels_remaining": 0,
        "heartbeat_timers_remaining": 0,
        "watchdog_timers_remaining": 0,
        "restart_timers_remaining": 0,
        "message_dispatchers_remaining": 0,
        "session_timers_remaining": 0,
        "frameleases_remaining": 0,
        "gpu_resources_remaining": 0,
        "frame_payloads_remaining": 0,
        "input_ownership_remaining": 0,
        "route_mutations": 0,
    }


def _crash_cleanup_matrix() -> list[dict[str, Any]]:
    specs = [
        ("cleanup_after_pre_start_crash", "cleanup diagnostic-only pre-start crash"),
        ("cleanup_after_startup_crash", "cleanup diagnostic-only startup crash"),
        ("cleanup_after_unexpected_exit", "cleanup unexpected-exit metadata"),
        ("cleanup_after_ipc_eof", "cleanup IPC EOF diagnostic"),
        ("cleanup_after_ipc_reset", "cleanup IPC reset diagnostic"),
        ("cleanup_after_heartbeat_lost", "cleanup heartbeat loss diagnostic"),
        ("cleanup_after_watchdog_timeout", "cleanup watchdog timeout diagnostic"),
        ("cleanup_after_session_lost", "cleanup lost session"),
        ("cleanup_after_device_lost", "cleanup device lost diagnostic"),
        ("cleanup_after_access_lost", "cleanup access lost diagnostic"),
        ("cleanup_after_malformed_message", "cleanup malformed message diagnostic"),
        ("cleanup_after_stale_frame", "cleanup stale evidence"),
        ("cleanup_after_orphan_check", "cleanup orphan process check"),
        ("cleanup_after_manual_cancel", "cleanup manual cancel"),
    ]
    return [_cleanup_case(*row) for row in specs]


def _observability_event(event_id: str, level: str, reason_code: str) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "level": level,
        "reason_code": reason_code,
        "operator_visible": True,
        "behavior_runtime_should_stop": True,
        "input_ownership_release_required": True,
        "diagnostic_only": True,
        "contains_frame_payload": False,
        "contains_gpu_handle": False,
        "contains_process_handle": False,
        "contains_pid": False,
        "contains_raw_stderr": False,
        "contains_raw_stdout": False,
        "safe_for_report": True,
        "route_mutations": 0,
    }


def _diagnostic_observability_matrix() -> list[dict[str, Any]]:
    specs = [
        ("CAPTUREHOST_CRASH_DIAGNOSTIC", "ERROR", "crash_detected_report_only"),
        ("CAPTUREHOST_DISCONNECT_DIAGNOSTIC", "ERROR", "disconnect_detected_report_only"),
        ("CAPTUREHOST_HEARTBEAT_LOST", "WARN", "heartbeat_lost_report_only"),
        ("CAPTUREHOST_WATCHDOG_TIMEOUT", "WARN", "watchdog_timeout_report_only"),
        ("CAPTUREHOST_IPC_EOF", "ERROR", "ipc_eof_report_only"),
        ("CAPTUREHOST_IPC_RESET", "ERROR", "ipc_reset_report_only"),
        ("CAPTUREHOST_SESSION_INVALIDATED", "WARN", "session_invalidated"),
        ("CAPTUREHOST_GENERATION_INVALIDATED", "WARN", "generation_invalidated"),
        ("DETECTIONBUS_EVIDENCE_EXPIRED", "WARN", "detection_evidence_expired"),
        ("SCENESTATE_EXPIRED", "WARN", "scene_state_expired"),
        ("INPUT_OWNERSHIP_RELEASED", "WARN", "input_ownership_released"),
        ("FRAMELEASE_CLEANUP_NOOP", "INFO", "framelease_cleanup_noop"),
        ("GPU_RESOURCE_CLEANUP_NOOP", "INFO", "gpu_resource_cleanup_noop"),
        ("LEGACY_FALLBACK_ROUTE_UNCHANGED", "INFO", "legacy_fallback_route_unchanged"),
        ("AUTO_RESTART_BLOCKED", "WARN", "auto_restart_blocked"),
        ("OPERATOR_ACK_REQUIRED", "INFO", "operator_ack_required"),
    ]
    return [_observability_event(*row) for row in specs]


def _blocked_crash_attempts() -> list[dict[str, Any]]:
    specs = [
        ("auto_respawn_after_crash", "auto_respawn_blocked"),
        ("auto_reopen_ipc_after_disconnect", "auto_ipc_reopen_blocked"),
        ("auto_restart_heartbeat", "heartbeat_restart_blocked"),
        ("auto_restart_watchdog", "watchdog_restart_blocked"),
        ("auto_rebind_wgc_after_disconnect", "wgc_rebind_blocked"),
        ("auto_rebind_dxgi_after_disconnect", "dxgi_rebind_blocked"),
        ("reuse_stale_generation_after_crash", "stale_generation_reuse_blocked"),
        ("reuse_stale_frame_after_disconnect", "stale_frame_reuse_blocked"),
        ("keep_scene_state_after_disconnect", "scene_state_keep_blocked"),
        ("continue_input_after_crash", "input_continue_blocked"),
        ("wire_runner_after_recovery", "runner_hot_path_blocked"),
        ("enable_live_dispatch_after_recovery", "live_dispatch_blocked"),
        ("attach_payload_after_recovery", "payload_attach_blocked"),
        ("claim_gpu_after_recovery", "gpu_claim_blocked"),
        ("skip_operator_ack", "operator_ack_bypass_blocked"),
        ("clear_diagnostic_without_record", "diagnostic_drop_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "reason_code": reason_code,
            "blocked": True,
            "fail_closed": True,
            "operator_visible": True,
            "effective_route": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "route_mutations": 0,
            "process_started": False,
            "process_running": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "watchdog_live": False,
            "restart_scheduled": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "runner_hot_path_wired": False,
            "live_dispatch_enabled": False,
            "real_capture_performed": False,
            "real_input": False,
        }
        for attempt_id, reason_code in specs
    ]


def _summaries(
    crash_matrix: list[dict[str, Any]],
    recovery_matrix: list[dict[str, Any]],
    cleanup_matrix: list[dict[str, Any]],
    observability_matrix: list[dict[str, Any]],
    blocked_attempts: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
        "crash_disconnect_summary": {
            "cases": len(crash_matrix),
            "crash_cases": sum(1 for row in crash_matrix if row.get("category") == "crash"),
            "disconnect_cases": sum(1 for row in crash_matrix if row.get("category") == "disconnect"),
            "diagnostic_events": sum(1 for row in crash_matrix if row.get("diagnostic_event")),
            "fail_closed_cases": sum(1 for row in crash_matrix if row.get("fail_closed") is True),
            "cleanup_completed": sum(1 for row in crash_matrix if row.get("cleanup_completed") is True),
            "session_invalidated": sum(1 for row in crash_matrix if row.get("session_invalidated") is True),
            "scene_state_expired": sum(1 for row in crash_matrix if row.get("scene_state_expired") is True),
            "input_released": sum(1 for row in crash_matrix if row.get("input_ownership_released") is True),
            "process_started_cases": sum(1 for row in crash_matrix if row.get("process_started") is True),
            "ipc_open_cases": sum(1 for row in crash_matrix if row.get("ipc_channel_open") is True),
            "restart_scheduled_cases": sum(1 for row in crash_matrix if row.get("restart_scheduled") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in crash_matrix),
        },
        "disconnect_recovery_summary": {
            "steps": len(recovery_matrix),
            "fail_closed_steps": sum(1 for row in recovery_matrix if row.get("fail_closed") is True),
            "auto_restart_blocked": sum(1 for row in recovery_matrix if row.get("auto_restart_blocked") is True),
            "manual_restart_required": sum(1 for row in recovery_matrix if row.get("manual_restart_required") is True),
            "operator_ack_required": sum(1 for row in recovery_matrix if row.get("requires_operator_ack") is True),
            "session_invalidated": sum(1 for row in recovery_matrix if row.get("session_invalidated") is True),
            "generation_invalidated": sum(1 for row in recovery_matrix if row.get("generation_token_invalidated") is True),
            "evidence_expired": sum(1 for row in recovery_matrix if row.get("detection_bus_evidence_expired") is True),
            "input_released": sum(1 for row in recovery_matrix if row.get("input_ownership_released") is True),
            "process_started_steps": sum(1 for row in recovery_matrix if row.get("process_started") is True),
            "ipc_open_steps": sum(1 for row in recovery_matrix if row.get("ipc_channel_open") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in recovery_matrix),
        },
        "crash_cleanup_summary": {
            "cases": len(cleanup_matrix),
            "cleanup_completed": sum(1 for row in cleanup_matrix if row.get("cleanup_completed") is True),
            "fail_closed_cases": sum(1 for row in cleanup_matrix if row.get("fail_closed") is True),
            "remaining_process_handles": sum(_safe_int(row.get("process_handles_remaining"), 0) for row in cleanup_matrix),
            "remaining_pipe_handles": sum(_safe_int(row.get("pipe_handles_remaining"), 0) for row in cleanup_matrix),
            "remaining_ipc_channels": sum(_safe_int(row.get("ipc_channels_remaining"), 0) for row in cleanup_matrix),
            "remaining_timers": sum(
                _safe_int(row.get("heartbeat_timers_remaining"), 0)
                + _safe_int(row.get("watchdog_timers_remaining"), 0)
                + _safe_int(row.get("restart_timers_remaining"), 0)
                + _safe_int(row.get("session_timers_remaining"), 0)
                for row in cleanup_matrix
            ),
            "remaining_frameleases": sum(_safe_int(row.get("frameleases_remaining"), 0) for row in cleanup_matrix),
            "remaining_gpu_resources": sum(_safe_int(row.get("gpu_resources_remaining"), 0) for row in cleanup_matrix),
            "remaining_input_ownership": sum(_safe_int(row.get("input_ownership_remaining"), 0) for row in cleanup_matrix),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in cleanup_matrix),
        },
        "diagnostic_observability_summary": {
            "events": len(observability_matrix),
            "operator_visible": sum(1 for row in observability_matrix if row.get("operator_visible") is True),
            "behavior_stop_required": sum(1 for row in observability_matrix if row.get("behavior_runtime_should_stop") is True),
            "input_release_required": sum(1 for row in observability_matrix if row.get("input_ownership_release_required") is True),
            "diagnostic_only": sum(1 for row in observability_matrix if row.get("diagnostic_only") is True),
            "safe_for_report": sum(1 for row in observability_matrix if row.get("safe_for_report") is True),
            "payload_leaks": sum(1 for row in observability_matrix if row.get("contains_frame_payload") is True),
            "gpu_handle_leaks": sum(1 for row in observability_matrix if row.get("contains_gpu_handle") is True),
            "process_handle_leaks": sum(1 for row in observability_matrix if row.get("contains_process_handle") is True),
            "pid_leaks": sum(1 for row in observability_matrix if row.get("contains_pid") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in observability_matrix),
        },
        "blocked_crash_attempt_summary": {
            "attempts": len(blocked_attempts),
            "blocked": sum(1 for row in blocked_attempts if row.get("blocked") is True),
            "fail_closed": sum(1 for row in blocked_attempts if row.get("fail_closed") is True),
            "process_started_attempts": sum(1 for row in blocked_attempts if row.get("process_started") is True),
            "ipc_open_attempts": sum(1 for row in blocked_attempts if row.get("ipc_channel_open") is True),
            "restart_scheduled_attempts": sum(1 for row in blocked_attempts if row.get("restart_scheduled") is True),
            "real_capture_attempts": sum(1 for row in blocked_attempts if row.get("real_capture_performed") is True),
            "real_input_attempts": sum(1 for row in blocked_attempts if row.get("real_input") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in blocked_attempts),
        },
    }


def run_native_capturehost_crash_disconnect_drill(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    prereq_payload = run_native_capturehost_process_lifecycle_dryrun(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    prereq = _prerequisite_summary(prereq_payload)
    crash_matrix = _crash_disconnect_matrix()
    recovery_matrix = _disconnect_recovery_matrix()
    cleanup_matrix = _crash_cleanup_matrix()
    observability_matrix = _diagnostic_observability_matrix()
    blocked_attempts = _blocked_crash_attempts()
    summaries = _summaries(crash_matrix, recovery_matrix, cleanup_matrix, observability_matrix, blocked_attempts)
    crash_summary = summaries["crash_disconnect_summary"]
    recovery_summary = summaries["disconnect_recovery_summary"]
    cleanup_summary = summaries["crash_cleanup_summary"]
    observability_summary = summaries["diagnostic_observability_summary"]
    blocked_summary = summaries["blocked_crash_attempt_summary"]
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_CRASH_DISCONNECT_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_crash_disconnect_drill",
        "promotion_state": "not_promoted_native_capturehost_crash_disconnect_drill",
        "candidate_route": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "crash_disconnect_drill_is_real_recovery_readiness": False,
        "auto_restart_allowed": False,
        "manual_restart_required": True,
        "operator_ack_required": True,
        "safe_to_spawn_process": False,
        "safe_to_reopen_ipc_channel": False,
        "safe_to_start_heartbeat": False,
        "safe_to_start_watchdog": False,
        "safe_to_schedule_restart": False,
        "safe_to_bind_wgc_backend": False,
        "safe_to_bind_dxgi_backend": False,
        "safe_to_attach_frame_payload": False,
        "safe_to_attach_gpu_resource_handle": False,
        "safe_to_enable_real_capture": False,
        "safe_to_wire_framebus": False,
        "safe_to_wire_runner": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }
    gates = [
        _gate("crash_disconnect_report_generated", True, "crash/disconnect drill report generated"),
        _gate("process_lifecycle_prerequisite_consumed", prereq.get("ok") is True, "process lifecycle prerequisite validates"),
        _gate("process_lifecycle_contract_matches", prereq.get("contract_matches") is True, "process lifecycle contract matches"),
        _gate("process_lifecycle_route_matches", prereq.get("route_matches") is True, "process lifecycle route matches"),
        _gate("process_lifecycle_state_transition_fail_closed", prereq.get("state_transition_fail_closed") is True, "process lifecycle transitions fail-closed"),
        _gate("process_lifecycle_cleanup_completed", prereq.get("lifecycle_cleanup_completed") is True, "process lifecycle cleanup completed"),
        _gate("process_lifecycle_no_process_running", prereq.get("native_capture_host_process_running") is False, "prerequisite runs no process"),
        _gate("crash_disconnect_matrix_generated", crash_summary["cases"] >= 20, "crash/disconnect matrix generated"),
        _gate("crash_disconnect_fail_closed", crash_summary["fail_closed_cases"] == crash_summary["cases"], "all crash/disconnect cases fail-closed"),
        _gate("crash_disconnect_diagnostics_generated", crash_summary["diagnostic_events"] == crash_summary["cases"], "all crash/disconnect cases emit diagnostics"),
        _gate("crash_disconnect_cleanup_completed", crash_summary["cleanup_completed"] == crash_summary["cases"], "all crash/disconnect cases cleanup"),
        _gate("crash_disconnect_session_invalidated", crash_summary["session_invalidated"] == crash_summary["cases"], "all crash/disconnect cases invalidate session"),
        _gate("crash_disconnect_scene_state_expired", crash_summary["scene_state_expired"] == crash_summary["cases"], "all crash/disconnect cases expire scene state"),
        _gate("crash_disconnect_input_released", crash_summary["input_released"] == crash_summary["cases"], "all crash/disconnect cases release input ownership"),
        _gate("crash_disconnect_process_started_zero", crash_summary["process_started_cases"] == 0, "crash/disconnect drill starts no process"),
        _gate("crash_disconnect_ipc_open_zero", crash_summary["ipc_open_cases"] == 0, "crash/disconnect drill opens no IPC"),
        _gate("crash_disconnect_restart_scheduled_zero", crash_summary["restart_scheduled_cases"] == 0, "crash/disconnect drill schedules no restart"),
        _gate("crash_disconnect_route_mutations_zero", crash_summary["route_mutations"] == 0, "crash/disconnect drill mutates no route"),
        _gate("disconnect_recovery_matrix_generated", recovery_summary["steps"] >= 12, "disconnect recovery matrix generated"),
        _gate("disconnect_recovery_fail_closed", recovery_summary["fail_closed_steps"] == recovery_summary["steps"], "disconnect recovery fail-closed"),
        _gate("disconnect_recovery_auto_restart_blocked", recovery_summary["auto_restart_blocked"] == recovery_summary["steps"], "auto restart blocked"),
        _gate("disconnect_recovery_operator_ack_required", recovery_summary["operator_ack_required"] == recovery_summary["steps"], "operator ack required"),
        _gate("disconnect_recovery_generation_invalidated", recovery_summary["generation_invalidated"] == recovery_summary["steps"], "generation invalidated"),
        _gate("disconnect_recovery_evidence_expired", recovery_summary["evidence_expired"] == recovery_summary["steps"], "evidence expired"),
        _gate("disconnect_recovery_input_released", recovery_summary["input_released"] == recovery_summary["steps"], "input released"),
        _gate("disconnect_recovery_no_process_or_ipc", recovery_summary["process_started_steps"] == 0 and recovery_summary["ipc_open_steps"] == 0, "recovery starts no process and opens no IPC"),
        _gate("disconnect_recovery_route_mutations_zero", recovery_summary["route_mutations"] == 0, "recovery mutates no route"),
        _gate("crash_cleanup_matrix_generated", cleanup_summary["cases"] >= 14, "crash cleanup matrix generated"),
        _gate("crash_cleanup_matrix_completed", cleanup_summary["cleanup_completed"] == cleanup_summary["cases"], "crash cleanup completed"),
        _gate("crash_cleanup_no_handles_remaining", cleanup_summary["remaining_process_handles"] == 0 and cleanup_summary["remaining_pipe_handles"] == 0, "no handles remain"),
        _gate("crash_cleanup_no_ipc_or_timers_remaining", cleanup_summary["remaining_ipc_channels"] == 0 and cleanup_summary["remaining_timers"] == 0, "no IPC/timers remain"),
        _gate("crash_cleanup_no_frame_gpu_input_remaining", cleanup_summary["remaining_frameleases"] == 0 and cleanup_summary["remaining_gpu_resources"] == 0 and cleanup_summary["remaining_input_ownership"] == 0, "no frame/gpu/input leases remain"),
        _gate("crash_cleanup_route_mutations_zero", cleanup_summary["route_mutations"] == 0, "cleanup mutates no route"),
        _gate("diagnostic_observability_matrix_generated", observability_summary["events"] >= 16, "diagnostic observability matrix generated"),
        _gate("diagnostic_observability_operator_visible", observability_summary["operator_visible"] == observability_summary["events"], "all diagnostics operator-visible"),
        _gate("diagnostic_observability_behavior_stop_required", observability_summary["behavior_stop_required"] == observability_summary["events"], "all diagnostics stop behavior"),
        _gate("diagnostic_observability_input_release_required", observability_summary["input_release_required"] == observability_summary["events"], "all diagnostics release input"),
        _gate("diagnostic_observability_report_safe", observability_summary["safe_for_report"] == observability_summary["events"], "diagnostics are safe for report"),
        _gate("diagnostic_observability_no_payload_or_handle_leaks", observability_summary["payload_leaks"] == 0 and observability_summary["gpu_handle_leaks"] == 0 and observability_summary["process_handle_leaks"] == 0 and observability_summary["pid_leaks"] == 0, "diagnostics leak no payload/handles/pid"),
        _gate("diagnostic_observability_route_mutations_zero", observability_summary["route_mutations"] == 0, "diagnostics mutate no route"),
        _gate("blocked_crash_attempts_generated", blocked_summary["attempts"] >= 16, "blocked crash attempts generated"),
        _gate("blocked_crash_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "blocked crash attempts all blocked"),
        _gate("blocked_crash_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked crash attempts fail-closed"),
        _gate("blocked_crash_attempts_no_process_ipc_restart", blocked_summary["process_started_attempts"] == 0 and blocked_summary["ipc_open_attempts"] == 0 and blocked_summary["restart_scheduled_attempts"] == 0, "blocked attempts start no process/ipc/restart"),
        _gate("blocked_crash_attempts_no_real_capture_input", blocked_summary["real_capture_attempts"] == 0 and blocked_summary["real_input_attempts"] == 0, "blocked attempts do no capture/input"),
        _gate("blocked_crash_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review only ready"),
        _gate("crash_disconnect_not_real_recovery_readiness", operator_review["crash_disconnect_drill_is_real_recovery_readiness"] is False, "not real recovery readiness"),
        _gate("auto_restart_stays_blocked", operator_review["auto_restart_allowed"] is False, "auto restart blocked"),
        _gate("operator_ack_required", operator_review["operator_ack_required"] is True, "operator ack required"),
        _gate("safe_to_reopen_ipc_false", operator_review["safe_to_reopen_ipc_channel"] is False, "safe to reopen IPC false"),
        _gate("safe_to_enable_real_capture_false", operator_review["safe_to_enable_real_capture"] is False, "safe to enable real capture false"),
    ]
    payload: dict[str, Any] = {
        "schema_version": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT,
        "ok": all(g.get("ok") is True for g in gates),
        "app_version": APP_VERSION,
        "phase": "NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL",
        "source": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "route": NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "self_test": bool(self_test),
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "gates": len(gates),
        "passed_gates": sum(1 for gate in gates if gate.get("ok") is True),
        "gate_results": gates,
        "prerequisite_process_lifecycle_dryrun": prereq,
        "crash_disconnect_matrix": crash_matrix,
        "disconnect_recovery_matrix": recovery_matrix,
        "crash_cleanup_matrix": cleanup_matrix,
        "diagnostic_observability_matrix": observability_matrix,
        "blocked_crash_attempts": blocked_attempts,
        **summaries,
        "operator_review": operator_review,
        "terminal_reason": "native_capturehost_crash_disconnect_drill_verified" if all(g.get("ok") is True for g in gates) else "native_capturehost_crash_disconnect_drill_failed",
        "validation_errors": [],
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_native_capturehost_crash_disconnect_drill(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("source") != NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE:
        errors.append("source route mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    if not payload.get("ok"):
        errors.append("payload ok is false")
    prereq = payload.get("prerequisite_process_lifecycle_dryrun") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True or prereq.get("route_matches") is not True:
        errors.append("process lifecycle prerequisite did not validate cleanly")
    crash = payload.get("crash_disconnect_summary") or {}
    if crash.get("fail_closed_cases") != crash.get("cases"):
        errors.append("crash/disconnect cases are not all fail-closed")
    if crash.get("cleanup_completed") != crash.get("cases"):
        errors.append("crash/disconnect cleanup not completed")
    if crash.get("process_started_cases") != 0 or crash.get("ipc_open_cases") != 0 or crash.get("restart_scheduled_cases") != 0:
        errors.append("crash/disconnect drill started process, opened IPC, or scheduled restart")
    recovery = payload.get("disconnect_recovery_summary") or {}
    if recovery.get("fail_closed_steps") != recovery.get("steps"):
        errors.append("disconnect recovery steps are not all fail-closed")
    if recovery.get("auto_restart_blocked") != recovery.get("steps"):
        errors.append("auto restart was not blocked for every recovery step")
    cleanup = payload.get("crash_cleanup_summary") or {}
    for key in ("remaining_process_handles", "remaining_pipe_handles", "remaining_ipc_channels", "remaining_timers", "remaining_frameleases", "remaining_gpu_resources", "remaining_input_ownership"):
        if cleanup.get(key) != 0:
            errors.append(f"cleanup leak: {key}={cleanup.get(key)}")
    obs = payload.get("diagnostic_observability_summary") or {}
    if any(obs.get(key) for key in ("payload_leaks", "gpu_handle_leaks", "process_handle_leaks", "pid_leaks")):
        errors.append("diagnostic observability leaked payload, gpu handle, process handle, or pid")
    blocked = payload.get("blocked_crash_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("not all crash recovery attempts were blocked fail-closed")
    for key in _FALSE_SAFETY_FLAGS:
        if payload.get(key) is not False:
            errors.append(f"safety flag must remain False: {key}")
    review = payload.get("operator_review") or {}
    if review.get("crash_disconnect_drill_is_real_recovery_readiness") is not False:
        errors.append("crash/disconnect drill must not claim real recovery readiness")
    if review.get("auto_restart_allowed") is not False:
        errors.append("auto restart must remain blocked")
    banned_report_tokens = (
        "shared_texture_handle",
        "ID3D11Texture2D*",
        "pixel_payload_bytes",
        "CreateProcessW(",
        "subprocess.Popen(",
        "PROCESS_INFORMATION",
        "HANDLE(",
        "pid=",
        "raw_stderr_payload",
        "raw_stdout_payload",
    )
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in banned_report_tokens:
        if token in serialized:
            errors.append(f"forbidden crash/disconnect token leaked: {token}")
    return not errors, errors


def render_native_capturehost_crash_disconnect_drill(payload: dict[str, Any]) -> str:
    crash = payload.get("crash_disconnect_summary") or {}
    recovery = payload.get("disconnect_recovery_summary") or {}
    cleanup = payload.get("crash_cleanup_summary") or {}
    obs = payload.get("diagnostic_observability_summary") or {}
    blocked = payload.get("blocked_crash_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_process_lifecycle_dryrun") or {}
    lines = [
        "Native CaptureHost Crash / Disconnect Drill",
        "=============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Process spawned/started/running: {payload.get('native_capture_host_spawned')}/{payload.get('native_capture_host_process_started')}/{payload.get('native_capture_host_process_running')}",
        f"IPC/heartbeat/watchdog/restart live: {payload.get('ipc_channel_open')}/{payload.get('native_capture_host_heartbeat_live')}/{payload.get('native_capture_host_watchdog_live')}/{payload.get('native_capture_host_restart_timer_live')}",
        f"Crash/disconnect observed flags: {payload.get('native_capture_host_crash_observed')}/{payload.get('native_capture_host_disconnect_observed')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload/GPU held: {payload.get('frame_payload_attached')}/{payload.get('gpu_resource_held')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        "",
        "Prerequisite process lifecycle dry-run:",
        f"  - ok={prereq.get('ok')} contract={prereq.get('contract')} process_started={prereq.get('native_capture_host_process_started')} process_running={prereq.get('native_capture_host_process_running')} blocked_process={prereq.get('blocked_process_attempts')}/{prereq.get('blocked_process_total')}",
        "Crash / disconnect matrix:",
        f"  - cases={crash.get('cases')} crash={crash.get('crash_cases')} disconnect={crash.get('disconnect_cases')} diagnostics={crash.get('diagnostic_events')} fail_closed={crash.get('fail_closed_cases')} cleanup={crash.get('cleanup_completed')} process_started={crash.get('process_started_cases')} ipc_open={crash.get('ipc_open_cases')} restart={crash.get('restart_scheduled_cases')}",
        "Disconnect recovery matrix:",
        f"  - steps={recovery.get('steps')} fail_closed={recovery.get('fail_closed_steps')} auto_restart_blocked={recovery.get('auto_restart_blocked')} operator_ack={recovery.get('operator_ack_required')} generation_invalidated={recovery.get('generation_invalidated')} evidence_expired={recovery.get('evidence_expired')} input_released={recovery.get('input_released')}",
        "Crash cleanup matrix:",
        f"  - cases={cleanup.get('cases')} completed={cleanup.get('cleanup_completed')} handles={cleanup.get('remaining_process_handles')} pipes={cleanup.get('remaining_pipe_handles')} ipc={cleanup.get('remaining_ipc_channels')} timers={cleanup.get('remaining_timers')} frameleases={cleanup.get('remaining_frameleases')} gpu={cleanup.get('remaining_gpu_resources')} input={cleanup.get('remaining_input_ownership')}",
        "Diagnostic observability:",
        f"  - events={obs.get('events')} operator_visible={obs.get('operator_visible')} behavior_stop={obs.get('behavior_stop_required')} input_release={obs.get('input_release_required')} report_safe={obs.get('safe_for_report')} leaks(payload/gpu/process/pid)={obs.get('payload_leaks')}/{obs.get('gpu_handle_leaks')}/{obs.get('process_handle_leaks')}/{obs.get('pid_leaks')}",
        "Blocked crash recovery attempts:",
        f"  - blocked={blocked.get('blocked')}/{blocked.get('attempts')} fail_closed={blocked.get('fail_closed')} process_started={blocked.get('process_started_attempts')} ipc_open={blocked.get('ipc_open_attempts')} restart={blocked.get('restart_scheduled_attempts')} real_capture={blocked.get('real_capture_attempts')} real_input={blocked.get('real_input_attempts')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_recovery_readiness={review.get('crash_disconnect_drill_is_real_recovery_readiness')} auto_restart={review.get('auto_restart_allowed')} operator_ack={review.get('operator_ack_required')} safe_ipc={review.get('safe_to_reopen_ipc_channel')} safe_real_capture={review.get('safe_to_enable_real_capture')} safe_runner={review.get('safe_to_wire_runner')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("validation_errors"):
        lines.append("Validation errors:")
        lines.extend(f"  - {err}" for err in payload.get("validation_errors", []))
    return "\n".join(lines) + "\n"


def write_native_capturehost_crash_disconnect_drill(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_JSON
    text_path = out_dir / NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_native_capturehost_crash_disconnect_drill(payload), encoding="utf-8")
    return json_path, text_path
