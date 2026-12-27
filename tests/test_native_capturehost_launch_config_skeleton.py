from __future__ import annotations

from automation_studio.native_capturehost_launch_config_skeleton import (
    NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT,
    NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE,
    run_native_capturehost_launch_config_skeleton,
    validate_native_capturehost_launch_config_skeleton,
)


def _payload():
    return run_native_capturehost_launch_config_skeleton(self_test=True, frames=12, seed=20260616)


def test_launch_config_skeleton_payload_validates_and_is_review_only():
    payload = _payload()
    ok, errors = validate_native_capturehost_launch_config_skeleton(payload)
    assert ok, errors
    assert payload["contract"] == NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_CONTRACT
    assert payload["source"] == NATIVE_CAPTUREHOST_LAUNCH_CONFIG_SKELETON_ROUTE
    assert payload["terminal_reason"] == "native_capturehost_launch_config_skeleton_verified"
    assert payload["operator_review"]["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_LAUNCH_CONFIG_REVIEW_ONLY"
    assert payload["operator_review"]["launch_config_is_process_readiness"] is False


def test_launch_config_consumes_fallback_rollback_prerequisite_cleanly():
    prereq = _payload()["prerequisite_fallback_rollback"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["review_only"] is True
    assert prereq["rollback_failures"] == 0
    assert prereq["route_mutations"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False


def test_launch_config_fields_are_metadata_only_and_side_effect_free():
    payload = _payload()
    summary = payload["launch_config_field_summary"]
    assert summary["fields"] >= 28
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_only_fields"] == summary["fields"]
    assert summary["process_side_effect_fields"] == 0
    assert summary["ipc_side_effect_fields"] == 0
    assert summary["real_capture_side_effect_fields"] == 0


def test_launch_config_validation_rejects_live_shapes_fail_closed():
    payload = _payload()
    summary = payload["config_validation_summary"]
    assert summary["cases"] >= 20
    assert summary["rejected"] >= 12
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["launch_performed_cases"] == 0
    rejected = {row["case_id"] for row in payload["config_validation_matrix"] if row["rejected"]}
    assert "resolved_executable_path_rejected" in rejected
    assert "autostart_true_rejected" in rejected
    assert "ipc_transport_live_rejected" in rejected
    assert "wgc_preferred_backend_rejected" in rejected
    assert "dxgi_preferred_backend_rejected" in rejected
    assert "real_input_policy_enabled_rejected" in rejected


def test_launch_lifecycle_and_blocked_attempts_never_launch():
    payload = _payload()
    lifecycle = payload["lifecycle_plan_summary"]
    blocked = payload["blocked_launch_attempt_summary"]
    assert lifecycle["steps"] >= 10
    assert lifecycle["launch_performed_steps"] == 0
    assert lifecycle["route_mutations"] == 0
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    assert blocked["launch_performed_attempts"] == 0
    assert blocked["route_mutations"] == 0


def test_launch_config_all_cutover_flags_stay_false():
    payload = _payload()
    for key in (
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "native_capture_host_process_running",
        "native_capture_host_launch_performed",
        "native_capture_host_launch_config_promoted",
        "native_capture_host_autostart_enabled",
        "native_capture_host_restart_timer_live",
        "native_capture_host_heartbeat_live",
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


def test_launch_config_report_contains_no_process_or_payload_handles():
    payload = _payload()
    serialized = repr(payload)
    for token in (
        "shared_texture_handle",
        "ID3D11Texture2D*",
        "pixel_payload_bytes",
        "CreateProcessW(",
        "subprocess.Popen(",
    ):
        assert token not in serialized
