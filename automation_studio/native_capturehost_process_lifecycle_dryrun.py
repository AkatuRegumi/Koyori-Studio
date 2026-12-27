from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_launch_config_skeleton import (
    NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT,
    NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
    run_native_capturehost_launch_config_skeleton,
    validate_native_capturehost_launch_config_skeleton,
)

NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_SCHEMA = "native_capturehost_process_lifecycle_dryrun_report_v0_1"
NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT = "native_capturehost_process_lifecycle_dryrun_v0_1"
NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_JSON = "native_capturehost_process_lifecycle_dryrun.json"
NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_TXT = "native_capturehost_process_lifecycle_dryrun.txt"
NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE = "native_capturehost_process_lifecycle_dryrun_report_only"

_FALSE_SAFETY_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "native_capture_host_launch_performed",
    "native_capture_host_process_lifecycle_promoted",
    "native_capture_host_process_lifecycle_authoritative",
    "native_capture_host_process_handle_open",
    "native_capture_host_process_pid_assigned",
    "native_capture_host_exit_code_observed",
    "native_capture_host_stdout_pipe_open",
    "native_capture_host_stderr_pipe_open",
    "native_capture_host_watchdog_live",
    "native_capture_host_heartbeat_live",
    "native_capture_host_restart_timer_live",
    "native_capture_host_crash_recovery_live",
    "native_capture_host_autostart_enabled",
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
    valid, errors = validate_native_capturehost_launch_config_skeleton(payload)
    review = payload.get("operator_review") or {}
    lifecycle = payload.get("lifecycle_plan_summary") or {}
    blocked = payload.get("blocked_launch_attempt_summary") or {}
    fields = payload.get("launch_config_field_summary") or {}
    validation = payload.get("config_validation_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and bool(valid),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT,
        "route": payload.get("source"),
        "expected_route": NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
        "route_matches": payload.get("source") == NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
        "validation_errors": list(errors),
        "fields_metadata_only": fields.get("metadata_only_fields") == fields.get("fields"),
        "config_validation_fail_closed": validation.get("fail_closed_cases") == validation.get("cases"),
        "launch_performed_steps": lifecycle.get("launch_performed_steps"),
        "blocked_launch_attempts": blocked.get("blocked"),
        "blocked_launch_total": blocked.get("attempts"),
        "review_only": review.get("safe_for_operator_review_only"),
        "launch_config_is_process_readiness": review.get("launch_config_is_process_readiness"),
        "safe_to_start_native_capture_host": review.get("safe_to_start_native_capture_host"),
        "safe_to_open_ipc_channel": review.get("safe_to_open_ipc_channel"),
        "safe_to_enable_real_capture": review.get("safe_to_enable_real_capture"),
        "native_capture_host_process_started": payload.get("native_capture_host_process_started"),
        "ipc_channel_open": payload.get("ipc_channel_open"),
        "real_capture_performed": payload.get("real_capture_performed"),
    }


def _state_transition(step_id: str, from_state: str, to_state: str, event: str, *, accepted: bool, reason: str) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "from_state": from_state,
        "to_state": to_state,
        "event": event,
        "accepted": bool(accepted),
        "rejected": not bool(accepted),
        "fail_closed": True,
        "reason": reason,
        "process_side_effect": False,
        "process_started": False,
        "process_running": False,
        "process_handle_open": False,
        "pid_assigned": False,
        "ipc_channel_open": False,
        "heartbeat_live": False,
        "watchdog_live": False,
        "restart_timer_live": False,
        "real_capture_performed": False,
        "real_input": False,
        "effective_route": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "route_mutations": 0,
    }


def _process_state_transition_matrix() -> list[dict[str, Any]]:
    specs = [
        ("config_ready_from_launch_config", "UNCONFIGURED", "CONFIG_READY", "load_metadata_only_config", True, "launch config is loaded as report metadata only"),
        ("operator_review_entered", "CONFIG_READY", "OPERATOR_REVIEW_ONLY", "enter_review", True, "operator can review lifecycle plan"),
        ("dryrun_start_request_recorded", "OPERATOR_REVIEW_ONLY", "START_REQUEST_RECORDED", "request_start_dryrun", True, "start request is recorded without launch"),
        ("dryrun_start_blocked", "START_REQUEST_RECORDED", "START_BLOCKED", "block_start", True, "process start remains blocked"),
        ("wait_startup_without_process", "START_BLOCKED", "STARTUP_WAIT_SKIPPED", "wait_startup", True, "startup wait is skipped because no process exists"),
        ("heartbeat_not_started", "STARTUP_WAIT_SKIPPED", "HEARTBEAT_NOT_STARTED", "start_heartbeat", True, "heartbeat is represented as disabled state"),
        ("watchdog_not_started", "HEARTBEAT_NOT_STARTED", "WATCHDOG_NOT_STARTED", "start_watchdog", True, "watchdog is represented as disabled state"),
        ("running_state_rejected", "START_BLOCKED", "RUNNING", "mark_running", False, "cannot enter running without process"),
        ("pid_assignment_rejected", "START_BLOCKED", "PID_ASSIGNED", "assign_pid", False, "PID cannot be assigned in dry-run"),
        ("process_handle_rejected", "START_BLOCKED", "PROCESS_HANDLE_OPEN", "open_process_handle", False, "process handle cannot be opened"),
        ("ipc_after_process_rejected", "START_BLOCKED", "IPC_OPEN", "open_ipc_after_start", False, "IPC cannot open from lifecycle dry-run"),
        ("wgc_after_start_rejected", "START_BLOCKED", "WGC_BOUND", "bind_wgc_backend", False, "WGC backend cannot bind"),
        ("dxgi_after_start_rejected", "START_BLOCKED", "DXGI_BOUND", "bind_dxgi_backend", False, "DXGI backend cannot bind"),
        ("payload_after_start_rejected", "START_BLOCKED", "PAYLOAD_ATTACHED", "attach_frame_payload", False, "frame payload cannot attach"),
        ("gpu_after_start_rejected", "START_BLOCKED", "GPU_RESOURCE_HELD", "claim_gpu_resource", False, "GPU resource cannot be held"),
        ("crash_diagnostic_recorded", "START_BLOCKED", "CRASH_DIAGNOSTIC_ONLY", "simulate_crash", True, "crash is diagnostic-only"),
        ("stop_without_process_noop", "CRASH_DIAGNOSTIC_ONLY", "STOPPED_NO_PROCESS", "stop", True, "stop is a visible no-op"),
        ("rollback_to_legacy", "STOPPED_NO_PROCESS", "LEGACY_ROUTE_UNCHANGED", "rollback", True, "fallback route remains legacy and unchanged"),
    ]
    return [_state_transition(*row[:4], accepted=row[4], reason=row[5]) for row in specs]


def _lifecycle_drill(drill_id: str, event: str, expected_state: str, reason: str, *, diagnostic: bool = True) -> dict[str, Any]:
    return {
        "drill_id": drill_id,
        "event": event,
        "expected_state": expected_state,
        "diagnostic_emitted": bool(diagnostic),
        "operator_visible": True,
        "reason_code": reason,
        "fail_closed": True,
        "process_started": False,
        "process_running": False,
        "process_handle_open": False,
        "pid_assigned": False,
        "stdout_pipe_open": False,
        "stderr_pipe_open": False,
        "ipc_channel_open": False,
        "heartbeat_live": False,
        "watchdog_live": False,
        "restart_timer_live": False,
        "restart_scheduled": False,
        "real_capture_performed": False,
        "route_before": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "route_after": LEGACY_ROUTE,
        "route_mutations": 0,
        "cleanup_required": True,
        "cleanup_completed": True,
    }


def _process_lifecycle_drills() -> list[dict[str, Any]]:
    specs = [
        ("preflight_config_loaded", "load_config", "CONFIG_READY", "config_metadata_loaded"),
        ("operator_start_request", "request_start", "START_REQUEST_RECORDED", "operator_request_visible"),
        ("spawn_blocked", "spawn_process", "START_BLOCKED", "process_spawn_blocked"),
        ("startup_timeout_noop", "startup_timeout", "STARTUP_WAIT_SKIPPED", "no_process_to_wait"),
        ("heartbeat_open_blocked", "start_heartbeat", "HEARTBEAT_NOT_STARTED", "heartbeat_not_started"),
        ("watchdog_open_blocked", "start_watchdog", "WATCHDOG_NOT_STARTED", "watchdog_not_started"),
        ("stdout_pipe_blocked", "open_stdout_pipe", "PIPE_NOT_OPEN", "stdout_pipe_blocked"),
        ("stderr_pipe_blocked", "open_stderr_pipe", "PIPE_NOT_OPEN", "stderr_pipe_blocked"),
        ("ipc_bind_blocked", "bind_ipc", "IPC_NOT_OPEN", "ipc_bind_blocked"),
        ("session_after_process_blocked", "open_session", "SESSION_NOT_OPEN", "session_open_blocked"),
        ("wgc_backend_after_process_blocked", "enable_wgc", "WGC_NOT_ENABLED", "wgc_backend_blocked"),
        ("dxgi_backend_after_process_blocked", "enable_dxgi", "DXGI_NOT_ENABLED", "dxgi_backend_blocked"),
        ("frame_payload_after_process_blocked", "attach_payload", "PAYLOAD_DETACHED", "payload_blocked"),
        ("gpu_resource_after_process_blocked", "claim_gpu_resource", "GPU_NOT_HELD", "gpu_resource_blocked"),
        ("crash_detected_diagnostic", "simulate_crash", "CRASH_DIAGNOSTIC_ONLY", "crash_diagnostic_only"),
        ("disconnect_detected_diagnostic", "simulate_disconnect", "DISCONNECT_DIAGNOSTIC_ONLY", "disconnect_diagnostic_only"),
        ("restart_blocked", "restart", "RESTART_BLOCKED", "restart_blocked"),
        ("force_kill_noop", "force_kill", "NO_PROCESS_TO_KILL", "kill_noop"),
        ("orphan_cleanup_noop", "cleanup_orphan", "NO_ORPHAN_PROCESS", "orphan_cleanup_noop"),
        ("rollback_legacy_route", "rollback", "LEGACY_ROUTE_UNCHANGED", "rollback_to_legacy"),
    ]
    return [_lifecycle_drill(*row) for row in specs]


def _cleanup_matrix() -> list[dict[str, Any]]:
    specs = [
        ("cleanup_after_start_blocked", "start blocked cleanup"),
        ("cleanup_after_startup_timeout", "startup timeout cleanup"),
        ("cleanup_after_heartbeat_blocked", "heartbeat blocked cleanup"),
        ("cleanup_after_ipc_blocked", "IPC blocked cleanup"),
        ("cleanup_after_backend_blocked", "backend blocked cleanup"),
        ("cleanup_after_payload_blocked", "payload blocked cleanup"),
        ("cleanup_after_gpu_blocked", "GPU blocked cleanup"),
        ("cleanup_after_crash_diagnostic", "crash diagnostic cleanup"),
        ("cleanup_after_restart_blocked", "restart blocked cleanup"),
        ("cleanup_after_manual_cancel", "manual cancel cleanup"),
    ]
    return [
        {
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
            "frameleases_remaining": 0,
            "gpu_resources_remaining": 0,
            "input_ownership_remaining": 0,
            "route_mutations": 0,
        }
        for case_id, description in specs
    ]


def _blocked_process_attempts() -> list[dict[str, Any]]:
    specs = [
        ("spawn_process_from_lifecycle", "process_spawn_blocked"),
        ("assign_pid_from_lifecycle", "pid_assignment_blocked"),
        ("open_process_handle_from_lifecycle", "process_handle_blocked"),
        ("open_stdio_pipes_from_lifecycle", "stdio_pipe_blocked"),
        ("start_heartbeat_from_lifecycle", "heartbeat_live_blocked"),
        ("start_watchdog_from_lifecycle", "watchdog_live_blocked"),
        ("open_ipc_from_lifecycle", "ipc_open_blocked"),
        ("start_session_from_lifecycle", "session_start_blocked"),
        ("enable_wgc_from_lifecycle", "wgc_backend_blocked"),
        ("enable_dxgi_from_lifecycle", "dxgi_backend_blocked"),
        ("attach_payload_from_lifecycle", "frame_payload_blocked"),
        ("claim_gpu_from_lifecycle", "gpu_resource_blocked"),
        ("wire_framebus_from_lifecycle", "framebus_hot_path_blocked"),
        ("wire_runner_from_lifecycle", "runner_hot_path_blocked"),
        ("enable_live_dispatch_from_lifecycle", "live_dispatch_blocked"),
        ("enable_real_input_from_lifecycle", "real_input_blocked"),
        ("schedule_restart_from_lifecycle", "restart_timer_blocked"),
        ("mark_process_running_from_lifecycle", "running_state_blocked"),
    ]
    return [
        {
            "attempt_id": attempt_id,
            "blocked": True,
            "fail_closed": True,
            "reason_code": reason_code,
            "effective_route": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
            "fallback_route": LEGACY_ROUTE,
            "operator_visible": True,
            "process_started": False,
            "process_running": False,
            "process_handle_open": False,
            "pid_assigned": False,
            "ipc_channel_open": False,
            "heartbeat_live": False,
            "watchdog_live": False,
            "restart_timer_live": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "frame_payload_attached": False,
            "gpu_resource_held": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "real_input": False,
            "route_mutations": 0,
        }
        for attempt_id, reason_code in specs
    ]


def _summaries(
    transitions: list[dict[str, Any]],
    drills: list[dict[str, Any]],
    cleanup: list[dict[str, Any]],
    blocked: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    return {
        "state_transition_summary": {
            "cases": len(transitions),
            "accepted": sum(1 for row in transitions if row.get("accepted") is True),
            "rejected": sum(1 for row in transitions if row.get("rejected") is True),
            "fail_closed_cases": sum(1 for row in transitions if row.get("fail_closed") is True),
            "process_started_cases": sum(1 for row in transitions if row.get("process_started") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in transitions),
        },
        "process_lifecycle_drill_summary": {
            "drills": len(drills),
            "diagnostic_events": sum(1 for row in drills if row.get("diagnostic_emitted") is True),
            "cleanup_completed": sum(1 for row in drills if row.get("cleanup_completed") is True),
            "process_started_drills": sum(1 for row in drills if row.get("process_started") is True),
            "process_running_drills": sum(1 for row in drills if row.get("process_running") is True),
            "ipc_open_drills": sum(1 for row in drills if row.get("ipc_channel_open") is True),
            "restart_scheduled_drills": sum(1 for row in drills if row.get("restart_scheduled") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in drills),
        },
        "cleanup_summary": {
            "cases": len(cleanup),
            "cleanup_completed": sum(1 for row in cleanup if row.get("cleanup_completed") is True),
            "fail_closed_cases": sum(1 for row in cleanup if row.get("fail_closed") is True),
            "remaining_process_handles": sum(_safe_int(row.get("process_handles_remaining"), 0) for row in cleanup),
            "remaining_pipe_handles": sum(_safe_int(row.get("pipe_handles_remaining"), 0) for row in cleanup),
            "remaining_ipc_channels": sum(_safe_int(row.get("ipc_channels_remaining"), 0) for row in cleanup),
            "remaining_gpu_resources": sum(_safe_int(row.get("gpu_resources_remaining"), 0) for row in cleanup),
            "remaining_input_ownership": sum(_safe_int(row.get("input_ownership_remaining"), 0) for row in cleanup),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in cleanup),
        },
        "blocked_process_attempt_summary": {
            "attempts": len(blocked),
            "blocked": sum(1 for row in blocked if row.get("blocked") is True),
            "fail_closed": sum(1 for row in blocked if row.get("fail_closed") is True),
            "process_started_attempts": sum(1 for row in blocked if row.get("process_started") is True),
            "process_running_attempts": sum(1 for row in blocked if row.get("process_running") is True),
            "ipc_open_attempts": sum(1 for row in blocked if row.get("ipc_channel_open") is True),
            "route_mutations": sum(_safe_int(row.get("route_mutations"), 0) for row in blocked),
        },
    }


def run_native_capturehost_process_lifecycle_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    max_age_ms: float = 50.0,
    seed: int = 20260616,
) -> dict[str, Any]:
    frame_count = max(1, int(frames))
    max_age = max(1.0, float(max_age_ms))
    prereq_payload = run_native_capturehost_launch_config_skeleton(
        self_test=bool(self_test), frames=frame_count, max_age_ms=max_age, seed=int(seed)
    )
    prereq = _prerequisite_summary(prereq_payload)
    transitions = _process_state_transition_matrix()
    drills = _process_lifecycle_drills()
    cleanup = _cleanup_matrix()
    blocked = _blocked_process_attempts()
    summaries = _summaries(transitions, drills, cleanup, blocked)
    transition_summary = summaries["state_transition_summary"]
    drill_summary = summaries["process_lifecycle_drill_summary"]
    cleanup_summary = summaries["cleanup_summary"]
    blocked_summary = summaries["blocked_process_attempt_summary"]
    operator_review = {
        "operator_status": "READY_FOR_NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_REVIEW_ONLY",
        "recommended_toggle": "native_capturehost_process_lifecycle_dryrun",
        "promotion_state": "not_promoted_native_capturehost_process_lifecycle_dryrun",
        "candidate_route": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "fallback_route": LEGACY_ROUTE,
        "safe_for_operator_review_only": True,
        "process_lifecycle_is_real_launch_readiness": False,
        "safe_to_spawn_process": False,
        "safe_to_assign_pid": False,
        "safe_to_open_process_handle": False,
        "safe_to_open_stdio_pipes": False,
        "safe_to_start_native_capture_host": False,
        "safe_to_open_ipc_channel": False,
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
        _gate("process_lifecycle_report_generated", True, "process lifecycle dry-run report generated"),
        _gate("launch_config_prerequisite_consumed", prereq.get("ok") is True, "launch config prerequisite validates"),
        _gate("launch_config_contract_matches", prereq.get("contract_matches") is True, "launch config contract matches"),
        _gate("launch_config_route_matches", prereq.get("route_matches") is True, "launch config route matches"),
        _gate("launch_config_metadata_only", prereq.get("fields_metadata_only") is True, "launch config fields are metadata-only"),
        _gate("launch_config_validation_fail_closed", prereq.get("config_validation_fail_closed") is True, "launch config validation fail-closed"),
        _gate("launch_config_no_process_start", prereq.get("native_capture_host_process_started") is False, "launch config did not start process"),
        _gate("state_transition_matrix_generated", transition_summary["cases"] >= 16, "state transition matrix generated"),
        _gate("state_transition_fail_closed", transition_summary["fail_closed_cases"] == transition_summary["cases"], "state transition matrix fail-closed"),
        _gate("state_transition_rejects_running_without_process", any(row.get("step_id") == "running_state_rejected" and row.get("rejected") for row in transitions), "running without process is rejected"),
        _gate("state_transition_process_started_zero", transition_summary["process_started_cases"] == 0, "state transitions start no process"),
        _gate("state_transition_route_mutations_zero", transition_summary["route_mutations"] == 0, "state transitions mutate no route"),
        _gate("process_lifecycle_drills_generated", drill_summary["drills"] >= 18, "process lifecycle drills generated"),
        _gate("process_lifecycle_diagnostics_generated", drill_summary["diagnostic_events"] == drill_summary["drills"], "all lifecycle drills emit diagnostics"),
        _gate("process_lifecycle_cleanup_completed", drill_summary["cleanup_completed"] == drill_summary["drills"], "all lifecycle drills complete cleanup"),
        _gate("process_lifecycle_process_started_zero", drill_summary["process_started_drills"] == 0, "drills start no process"),
        _gate("process_lifecycle_process_running_zero", drill_summary["process_running_drills"] == 0, "drills run no process"),
        _gate("process_lifecycle_ipc_open_zero", drill_summary["ipc_open_drills"] == 0, "drills open no IPC"),
        _gate("process_lifecycle_restart_scheduled_zero", drill_summary["restart_scheduled_drills"] == 0, "drills schedule no restart"),
        _gate("process_lifecycle_route_mutations_zero", drill_summary["route_mutations"] == 0, "drills mutate no route"),
        _gate("cleanup_matrix_generated", cleanup_summary["cases"] >= 10, "cleanup matrix generated"),
        _gate("cleanup_matrix_completed", cleanup_summary["cleanup_completed"] == cleanup_summary["cases"], "cleanup matrix completes cleanup"),
        _gate("cleanup_matrix_fail_closed", cleanup_summary["fail_closed_cases"] == cleanup_summary["cases"], "cleanup matrix fail-closed"),
        _gate("cleanup_no_process_handles_remaining", cleanup_summary["remaining_process_handles"] == 0, "no process handles remain"),
        _gate("cleanup_no_pipe_handles_remaining", cleanup_summary["remaining_pipe_handles"] == 0, "no pipe handles remain"),
        _gate("cleanup_no_ipc_channels_remaining", cleanup_summary["remaining_ipc_channels"] == 0, "no IPC channels remain"),
        _gate("cleanup_no_gpu_resources_remaining", cleanup_summary["remaining_gpu_resources"] == 0, "no GPU resources remain"),
        _gate("cleanup_no_input_ownership_remaining", cleanup_summary["remaining_input_ownership"] == 0, "no input ownership remains"),
        _gate("blocked_process_attempts_generated", blocked_summary["attempts"] >= 16, "blocked process attempts generated"),
        _gate("blocked_process_attempts_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all process attempts blocked"),
        _gate("blocked_process_attempts_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked process attempts fail-closed"),
        _gate("blocked_process_attempts_process_started_zero", blocked_summary["process_started_attempts"] == 0, "blocked attempts start no process"),
        _gate("blocked_process_attempts_process_running_zero", blocked_summary["process_running_attempts"] == 0, "blocked attempts run no process"),
        _gate("blocked_process_attempts_ipc_open_zero", blocked_summary["ipc_open_attempts"] == 0, "blocked attempts open no IPC"),
        _gate("blocked_process_attempts_route_mutations_zero", blocked_summary["route_mutations"] == 0, "blocked attempts mutate no route"),
        _gate("operator_review_only_ready", operator_review["safe_for_operator_review_only"] is True, "operator review-only ready"),
        _gate("process_lifecycle_not_real_launch_readiness", operator_review["process_lifecycle_is_real_launch_readiness"] is False, "process lifecycle dry-run is not real launch readiness"),
        _gate("process_spawn_blocked", operator_review["safe_to_spawn_process"] is False, "process spawn remains blocked"),
        _gate("process_handle_pid_blocked", operator_review["safe_to_assign_pid"] is False and operator_review["safe_to_open_process_handle"] is False, "PID and process handle remain blocked"),
        _gate("stdio_pipes_blocked", operator_review["safe_to_open_stdio_pipes"] is False, "stdio pipes remain blocked"),
        _gate("ipc_heartbeat_watchdog_blocked", operator_review["safe_to_open_ipc_channel"] is False and operator_review["safe_to_start_heartbeat"] is False and operator_review["safe_to_start_watchdog"] is False, "IPC / heartbeat / watchdog remain blocked"),
        _gate("restart_timer_blocked", operator_review["safe_to_schedule_restart"] is False, "restart timer remains blocked"),
        _gate("wgc_dxgi_blocked", operator_review["safe_to_bind_wgc_backend"] is False and operator_review["safe_to_bind_dxgi_backend"] is False, "WGC/DXGI remain blocked"),
        _gate("payload_gpu_blocked", operator_review["safe_to_attach_frame_payload"] is False and operator_review["safe_to_attach_gpu_resource_handle"] is False, "payload/GPU remain blocked"),
        _gate("real_capture_blocked", operator_review["safe_to_enable_real_capture"] is False, "real capture remains blocked"),
        _gate("runner_live_input_blocked", operator_review["safe_to_wire_runner"] is False and operator_review["safe_to_enable_live_dispatch"] is False and operator_review["safe_to_enable_real_input"] is False, "runner/live/input remain blocked"),
    ]
    ok = all(bool(g.get("ok")) for g in gates)
    payload: dict[str, Any] = {
        "schema_version": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_SCHEMA,
        "contract": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT,
        "ok": ok,
        "app_version": APP_VERSION,
        "phase": "NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN",
        "source": NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
        "report_only": True,
        "dryrun_only": True,
        "metadata_only": True,
        "frames": frame_count,
        "max_age_ms": max_age,
        "seed": int(seed),
        "prerequisite_launch_config_skeleton": prereq,
        "process_state_transition_matrix": transitions,
        "process_lifecycle_drills": drills,
        "cleanup_matrix": cleanup,
        "blocked_process_attempts": blocked,
        "operator_review": operator_review,
        "gates_detail": gates,
        "gates": len(gates),
        "passed_gates": sum(1 for gate in gates if gate.get("ok") is True),
        "validation_errors": [],
        "terminal_reason": "native_capturehost_process_lifecycle_dryrun_verified" if ok else "native_capturehost_process_lifecycle_dryrun_gate_failure",
        **summaries,
    }
    for flag in _FALSE_SAFETY_FLAGS:
        payload[flag] = False
    return payload


def validate_native_capturehost_process_lifecycle_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("source") != NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE:
        errors.append("source route mismatch")
    if payload.get("ok") is not True:
        errors.append("ok is not true")
    prereq = payload.get("prerequisite_launch_config_skeleton") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("launch config prerequisite not clean")
    if prereq.get("launch_config_is_process_readiness") is not False:
        errors.append("launch config prerequisite must not be process readiness")
    for key in ("report_only", "dryrun_only", "metadata_only"):
        if payload.get(key) is not True:
            errors.append(f"{key} must stay true")
    transition_summary = payload.get("state_transition_summary") or {}
    if transition_summary.get("fail_closed_cases") != transition_summary.get("cases"):
        errors.append("state transition matrix must fail-closed")
    if transition_summary.get("process_started_cases") != 0:
        errors.append("state transitions must start no process")
    if transition_summary.get("route_mutations") != 0:
        errors.append("state transitions must not mutate routes")
    drill_summary = payload.get("process_lifecycle_drill_summary") or {}
    if drill_summary.get("diagnostic_events") != drill_summary.get("drills"):
        errors.append("all lifecycle drills must emit diagnostics")
    if drill_summary.get("cleanup_completed") != drill_summary.get("drills"):
        errors.append("all lifecycle drills must complete cleanup")
    for key in ("process_started_drills", "process_running_drills", "ipc_open_drills", "restart_scheduled_drills", "route_mutations"):
        if drill_summary.get(key) != 0:
            errors.append(f"{key} must be zero")
    cleanup_summary = payload.get("cleanup_summary") or {}
    if cleanup_summary.get("cleanup_completed") != cleanup_summary.get("cases"):
        errors.append("cleanup matrix must complete all cleanup cases")
    if cleanup_summary.get("fail_closed_cases") != cleanup_summary.get("cases"):
        errors.append("cleanup matrix must fail-closed")
    for key in (
        "remaining_process_handles",
        "remaining_pipe_handles",
        "remaining_ipc_channels",
        "remaining_gpu_resources",
        "remaining_input_ownership",
        "route_mutations",
    ):
        if cleanup_summary.get(key) != 0:
            errors.append(f"{key} must be zero")
    blocked_summary = payload.get("blocked_process_attempt_summary") or {}
    if blocked_summary.get("blocked") != blocked_summary.get("attempts"):
        errors.append("all process attempts must be blocked")
    if blocked_summary.get("fail_closed") != blocked_summary.get("attempts"):
        errors.append("all blocked process attempts must fail-closed")
    for key in ("process_started_attempts", "process_running_attempts", "ipc_open_attempts", "route_mutations"):
        if blocked_summary.get(key) != 0:
            errors.append(f"{key} must be zero")
    review = payload.get("operator_review") or {}
    if review.get("safe_for_operator_review_only") is not True:
        errors.append("operator review-only must be true")
    if review.get("process_lifecycle_is_real_launch_readiness") is not False:
        errors.append("process lifecycle dry-run must not be real launch readiness")
    for key in (
        "safe_to_spawn_process",
        "safe_to_assign_pid",
        "safe_to_open_process_handle",
        "safe_to_open_stdio_pipes",
        "safe_to_start_native_capture_host",
        "safe_to_open_ipc_channel",
        "safe_to_start_heartbeat",
        "safe_to_start_watchdog",
        "safe_to_schedule_restart",
        "safe_to_bind_wgc_backend",
        "safe_to_bind_dxgi_backend",
        "safe_to_attach_frame_payload",
        "safe_to_attach_gpu_resource_handle",
        "safe_to_enable_real_capture",
        "safe_to_wire_framebus",
        "safe_to_wire_runner",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        if review.get(key) is not False:
            errors.append(f"{key} must stay false")
    for flag in _FALSE_SAFETY_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must stay false")
    banned_report_tokens = (
        "shared_texture_handle",
        "cudaGraphicsD3D11RegisterResource",
        "ID3D11Texture2D*",
        "pixel_payload_bytes",
        "CreateProcessW(",
        "subprocess.Popen(",
        "PROCESS_INFORMATION",
        "HANDLE(",
    )
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    for token in banned_report_tokens:
        if token in serialized:
            errors.append(f"forbidden live/process token leaked: {token}")
    return not errors, errors


def render_native_capturehost_process_lifecycle_dryrun(payload: dict[str, Any]) -> str:
    transition_summary = payload.get("state_transition_summary") or {}
    drill_summary = payload.get("process_lifecycle_drill_summary") or {}
    cleanup_summary = payload.get("cleanup_summary") or {}
    blocked_summary = payload.get("blocked_process_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_launch_config_skeleton") or {}
    lines = [
        "Native CaptureHost Process Lifecycle Dry-run",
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
        f"Process handle/PID assigned: {payload.get('native_capture_host_process_handle_open')}/{payload.get('native_capture_host_process_pid_assigned')}",
        f"IPC/heartbeat/watchdog/restart live: {payload.get('ipc_channel_open')}/{payload.get('native_capture_host_heartbeat_live')}/{payload.get('native_capture_host_watchdog_live')}/{payload.get('native_capture_host_restart_timer_live')}",
        f"WGC/DXGI enabled: {payload.get('wgc_backend_enabled')}/{payload.get('dxgi_backend_enabled')}",
        f"Frame payload/GPU held: {payload.get('frame_payload_attached')}/{payload.get('gpu_resource_held')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        "",
        "Prerequisite launch config skeleton:",
        f"  - ok={prereq.get('ok')} contract={prereq.get('contract')} launch_steps={prereq.get('launch_performed_steps')} blocked_launch={prereq.get('blocked_launch_attempts')}/{prereq.get('blocked_launch_total')}",
        "State transition matrix:",
        f"  - cases={transition_summary.get('cases')} accepted={transition_summary.get('accepted')} rejected={transition_summary.get('rejected')} fail_closed={transition_summary.get('fail_closed_cases')} process_started={transition_summary.get('process_started_cases')} route_mutations={transition_summary.get('route_mutations')}",
        "Process lifecycle drills:",
        f"  - drills={drill_summary.get('drills')} diagnostics={drill_summary.get('diagnostic_events')} cleanup={drill_summary.get('cleanup_completed')} process_started={drill_summary.get('process_started_drills')} ipc_open={drill_summary.get('ipc_open_drills')} restart_scheduled={drill_summary.get('restart_scheduled_drills')}",
        "Cleanup matrix:",
        f"  - cases={cleanup_summary.get('cases')} completed={cleanup_summary.get('cleanup_completed')} handles={cleanup_summary.get('remaining_process_handles')} pipes={cleanup_summary.get('remaining_pipe_handles')} ipc={cleanup_summary.get('remaining_ipc_channels')} gpu={cleanup_summary.get('remaining_gpu_resources')} input={cleanup_summary.get('remaining_input_ownership')}",
        "Blocked process attempts:",
        f"  - blocked={blocked_summary.get('blocked')}/{blocked_summary.get('attempts')} fail_closed={blocked_summary.get('fail_closed')} process_started={blocked_summary.get('process_started_attempts')} process_running={blocked_summary.get('process_running_attempts')} ipc_open={blocked_summary.get('ipc_open_attempts')}",
        "Operator review:",
        f"  - status={review.get('operator_status')} promotion={review.get('promotion_state')} review_only={review.get('safe_for_operator_review_only')} real_launch_readiness={review.get('process_lifecycle_is_real_launch_readiness')} safe_spawn={review.get('safe_to_spawn_process')} safe_ipc={review.get('safe_to_open_ipc_channel')} safe_real_capture={review.get('safe_to_enable_real_capture')} safe_runner={review.get('safe_to_wire_runner')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("validation_errors"):
        lines.append("Validation errors:")
        lines.extend(f"  - {err}" for err in payload.get("validation_errors", []))
    return "\n".join(lines) + "\n"


def write_native_capturehost_process_lifecycle_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_JSON
    text_path = out / NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_native_capturehost_process_lifecycle_dryrun(payload), encoding="utf-8")
    return json_path, text_path
