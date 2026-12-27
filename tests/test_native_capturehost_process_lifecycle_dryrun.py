from __future__ import annotations

from automation_studio.native_capturehost_process_lifecycle_dryrun import (
    NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT,
    NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE,
    run_native_capturehost_process_lifecycle_dryrun,
    validate_native_capturehost_process_lifecycle_dryrun,
)


def _payload():
    return run_native_capturehost_process_lifecycle_dryrun(self_test=True, frames=12, seed=20260616)


def test_process_lifecycle_payload_validates_and_is_review_only():
    payload = _payload()
    ok, errors = validate_native_capturehost_process_lifecycle_dryrun(payload)
    assert ok, errors
    assert payload["contract"] == NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_CONTRACT
    assert payload["source"] == NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_DRYRUN_ROUTE
    assert payload["terminal_reason"] == "native_capturehost_process_lifecycle_dryrun_verified"
    assert payload["operator_review"]["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_PROCESS_LIFECYCLE_REVIEW_ONLY"
    assert payload["operator_review"]["process_lifecycle_is_real_launch_readiness"] is False


def test_process_lifecycle_consumes_launch_config_prerequisite_cleanly():
    prereq = _payload()["prerequisite_launch_config_skeleton"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["route_matches"] is True
    assert prereq["fields_metadata_only"] is True
    assert prereq["config_validation_fail_closed"] is True
    assert prereq["launch_performed_steps"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False


def test_process_state_transition_matrix_rejects_running_without_process():
    payload = _payload()
    summary = payload["state_transition_summary"]
    assert summary["cases"] >= 16
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["route_mutations"] == 0
    rejected = {row["step_id"] for row in payload["process_state_transition_matrix"] if row["rejected"]}
    assert "running_state_rejected" in rejected
    assert "pid_assignment_rejected" in rejected
    assert "process_handle_rejected" in rejected
    assert "ipc_after_process_rejected" in rejected


def test_process_lifecycle_drills_emit_diagnostics_and_cleanup_without_process():
    payload = _payload()
    summary = payload["process_lifecycle_drill_summary"]
    assert summary["drills"] >= 18
    assert summary["diagnostic_events"] == summary["drills"]
    assert summary["cleanup_completed"] == summary["drills"]
    assert summary["process_started_drills"] == 0
    assert summary["process_running_drills"] == 0
    assert summary["ipc_open_drills"] == 0
    assert summary["restart_scheduled_drills"] == 0
    assert summary["route_mutations"] == 0


def test_process_lifecycle_cleanup_matrix_leaves_no_handles_or_resources():
    payload = _payload()
    summary = payload["cleanup_summary"]
    assert summary["cases"] >= 10
    assert summary["cleanup_completed"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["remaining_process_handles"] == 0
    assert summary["remaining_pipe_handles"] == 0
    assert summary["remaining_ipc_channels"] == 0
    assert summary["remaining_gpu_resources"] == 0
    assert summary["remaining_input_ownership"] == 0
    assert summary["route_mutations"] == 0


def test_process_attempts_all_blocked_and_fail_closed():
    payload = _payload()
    summary = payload["blocked_process_attempt_summary"]
    assert summary["attempts"] >= 16
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["process_started_attempts"] == 0
    assert summary["process_running_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["route_mutations"] == 0


def test_process_lifecycle_all_cutover_flags_stay_false():
    payload = _payload()
    for key in (
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "native_capture_host_process_running",
        "native_capture_host_launch_performed",
        "native_capture_host_process_lifecycle_promoted",
        "native_capture_host_process_handle_open",
        "native_capture_host_process_pid_assigned",
        "native_capture_host_stdout_pipe_open",
        "native_capture_host_stderr_pipe_open",
        "native_capture_host_watchdog_live",
        "native_capture_host_heartbeat_live",
        "native_capture_host_restart_timer_live",
        "ipc_channel_open",
        "ipc_transport_live",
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


def test_process_lifecycle_report_contains_no_process_payload_or_gpu_handles():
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
    ):
        assert token not in serialized
