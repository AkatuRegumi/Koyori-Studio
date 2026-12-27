from __future__ import annotations

from automation_studio.native_capturehost_crash_disconnect_drill import (
    NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT,
    NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE,
    run_native_capturehost_crash_disconnect_drill,
    validate_native_capturehost_crash_disconnect_drill,
)


def _payload():
    return run_native_capturehost_crash_disconnect_drill(self_test=True, frames=12, seed=20260616)


def test_crash_disconnect_payload_validates_and_is_review_only():
    payload = _payload()
    ok, errors = validate_native_capturehost_crash_disconnect_drill(payload)
    assert ok, errors
    assert payload["contract"] == NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_CONTRACT
    assert payload["source"] == NATIVE_CAPTUREHOST_CRASH_DISCONNECT_DRILL_ROUTE
    assert payload["terminal_reason"] == "native_capturehost_crash_disconnect_drill_verified"
    assert payload["operator_review"]["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_CRASH_DISCONNECT_REVIEW_ONLY"
    assert payload["operator_review"]["crash_disconnect_drill_is_real_recovery_readiness"] is False
    assert payload["operator_review"]["auto_restart_allowed"] is False


def test_crash_disconnect_consumes_process_lifecycle_prerequisite_cleanly():
    prereq = _payload()["prerequisite_process_lifecycle_dryrun"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["route_matches"] is True
    assert prereq["state_transition_fail_closed"] is True
    assert prereq["lifecycle_diagnostics_generated"] is True
    assert prereq["lifecycle_cleanup_completed"] is True
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["native_capture_host_process_running"] is False
    assert prereq["ipc_channel_open"] is False


def test_crash_disconnect_matrix_fails_closed_and_emits_diagnostics():
    payload = _payload()
    summary = payload["crash_disconnect_summary"]
    assert summary["cases"] >= 20
    assert summary["crash_cases"] > 0
    assert summary["disconnect_cases"] > 0
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["diagnostic_events"] == summary["cases"]
    assert summary["cleanup_completed"] == summary["cases"]
    assert summary["session_invalidated"] == summary["cases"]
    assert summary["scene_state_expired"] == summary["cases"]
    assert summary["input_released"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_open_cases"] == 0
    assert summary["restart_scheduled_cases"] == 0
    assert summary["route_mutations"] == 0


def test_disconnect_recovery_requires_ack_and_blocks_auto_restart():
    payload = _payload()
    summary = payload["disconnect_recovery_summary"]
    assert summary["steps"] >= 12
    assert summary["fail_closed_steps"] == summary["steps"]
    assert summary["auto_restart_blocked"] == summary["steps"]
    assert summary["manual_restart_required"] == summary["steps"]
    assert summary["operator_ack_required"] == summary["steps"]
    assert summary["generation_invalidated"] == summary["steps"]
    assert summary["evidence_expired"] == summary["steps"]
    assert summary["input_released"] == summary["steps"]
    assert summary["process_started_steps"] == 0
    assert summary["ipc_open_steps"] == 0
    assert summary["route_mutations"] == 0


def test_crash_cleanup_matrix_leaves_no_handles_resources_or_input():
    payload = _payload()
    summary = payload["crash_cleanup_summary"]
    assert summary["cases"] >= 14
    assert summary["cleanup_completed"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["remaining_process_handles"] == 0
    assert summary["remaining_pipe_handles"] == 0
    assert summary["remaining_ipc_channels"] == 0
    assert summary["remaining_timers"] == 0
    assert summary["remaining_frameleases"] == 0
    assert summary["remaining_gpu_resources"] == 0
    assert summary["remaining_input_ownership"] == 0
    assert summary["route_mutations"] == 0


def test_crash_diagnostic_observability_is_report_safe():
    payload = _payload()
    summary = payload["diagnostic_observability_summary"]
    assert summary["events"] >= 16
    assert summary["operator_visible"] == summary["events"]
    assert summary["behavior_stop_required"] == summary["events"]
    assert summary["input_release_required"] == summary["events"]
    assert summary["diagnostic_only"] == summary["events"]
    assert summary["safe_for_report"] == summary["events"]
    assert summary["payload_leaks"] == 0
    assert summary["gpu_handle_leaks"] == 0
    assert summary["process_handle_leaks"] == 0
    assert summary["pid_leaks"] == 0
    assert summary["route_mutations"] == 0


def test_crash_recovery_attempts_all_blocked_and_fail_closed():
    payload = _payload()
    summary = payload["blocked_crash_attempt_summary"]
    assert summary["attempts"] >= 16
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["process_started_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["restart_scheduled_attempts"] == 0
    assert summary["real_capture_attempts"] == 0
    assert summary["real_input_attempts"] == 0
    assert summary["route_mutations"] == 0


def test_crash_disconnect_all_cutover_flags_stay_false():
    payload = _payload()
    for key in (
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "native_capture_host_process_running",
        "native_capture_host_process_handle_open",
        "native_capture_host_process_pid_assigned",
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
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "real_capture_allowed",
        "real_capture_performed",
        "framebus_hot_path_wired",
        "runner_hot_path_wired",
        "ordinary_runner_integration",
        "ready_for_live_dispatch",
        "real_input",
        "continuous_real_input",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        assert payload[key] is False, key


def test_crash_disconnect_report_contains_no_process_payload_or_gpu_handles():
    payload = _payload()
    serialized = repr(payload)
    for token in (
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
    ):
        assert token not in serialized
