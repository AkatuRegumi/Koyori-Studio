from __future__ import annotations

from automation_studio.wgc_backend_contract_skeleton import (
    run_wgc_backend_contract_skeleton,
    validate_wgc_backend_contract_skeleton,
)


def _payload():
    payload = run_wgc_backend_contract_skeleton(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_wgc_backend_contract_skeleton(payload)
    assert ok, errors
    return payload


def test_wgc_backend_contract_payload_validates_and_consumes_prerequisite():
    payload = _payload()
    assert payload["ok"] is True
    assert payload["terminal_reason"] == "wgc_backend_contract_skeleton_verified"
    assert payload["passed_gates"] == payload["gates"]
    prereq = payload["prerequisite_crash_disconnect_drill"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["route_matches"] is True
    assert prereq["crash_disconnect_fail_closed"] is True
    assert prereq["disconnect_recovery_operator_ack_required"] is True
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["wgc_backend_enabled"] is False


def test_wgc_contract_fields_are_metadata_only_and_handle_free():
    payload = _payload()
    summary = payload["contract_field_summary"]
    assert summary["fields"] >= 32
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_only_fields"] == summary["fields"]
    assert summary["payload_fields"] == 0
    assert summary["shared_texture_handle_fields"] == 0
    assert summary["os_handle_fields"] == 0
    assert summary["process_handle_fields"] == 0
    assert summary["wgc_resource_creation_fields"] == 0
    assert summary["process_start_fields"] == 0
    assert summary["ipc_open_fields"] == 0


def test_wgc_validation_identity_and_frame_matrices_fail_closed():
    payload = _payload()
    validation = payload["contract_validation_summary"]
    identity = payload["identity_permission_summary"]
    frame = payload["frame_contract_summary"]
    assert validation["cases"] >= 22
    assert validation["fail_closed"] == validation["rejected"]
    assert validation["wgc_enabled_cases"] == 0
    assert validation["real_capture_cases"] == 0
    assert validation["route_mutations"] == 0
    assert identity["cases"] >= 16
    assert identity["fail_closed"] == identity["rejected"]
    assert identity["identity_checked"] == identity["cases"]
    assert identity["permission_checked"] == identity["cases"]
    assert identity["permission_prompted"] == 0
    assert identity["wgc_border_required"] == 0
    assert frame["cases"] >= 16
    assert frame["fail_closed"] == frame["rejected"]
    assert frame["ttl_checked"] == frame["cases"]
    assert frame["generation_checked"] == frame["cases"]
    assert frame["payload_allowed"] == 0
    assert frame["shared_texture_handle_allowed"] == 0


def test_wgc_blocked_attempts_never_create_live_resources():
    payload = _payload()
    summary = payload["blocked_wgc_attempt_summary"]
    assert summary["attempts"] >= 18
    assert summary["blocked"] == summary["attempts"]
    assert summary["fail_closed"] == summary["attempts"]
    assert summary["process_started_attempts"] == 0
    assert summary["ipc_open_attempts"] == 0
    assert summary["wgc_enabled_attempts"] == 0
    assert summary["session_created_attempts"] == 0
    assert summary["frame_pool_created_attempts"] == 0
    assert summary["shared_texture_exported_attempts"] == 0
    assert summary["real_capture_attempts"] == 0
    assert summary["real_input_attempts"] == 0
    assert summary["route_mutations"] == 0


def test_wgc_operator_review_is_not_real_wgc_readiness():
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_for_operator_review_only"] is True
    assert review["wgc_contract_is_real_wgc_readiness"] is False
    assert review["safe_to_enable_wgc_backend"] is False
    assert review["safe_to_request_wgc_picker"] is False
    assert review["safe_to_bind_capture_item"] is False
    assert review["safe_to_create_direct3d_device"] is False
    assert review["safe_to_create_frame_pool"] is False
    assert review["safe_to_start_capture_session"] is False
    assert review["safe_to_export_shared_texture_handle"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False
    assert review["safe_to_enable_real_input"] is False


def test_wgc_all_cutover_flags_stay_false():
    payload = _payload()
    for key in (
        "native_capture_host_spawned",
        "native_capture_host_process_started",
        "native_capture_host_process_running",
        "ipc_channel_open",
        "ipc_transport_live",
        "message_dispatch_live",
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


def test_wgc_report_contains_no_real_wgc_or_gpu_payload_tokens():
    payload = _payload()
    serialized = repr(payload)
    for token in (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "GraphicsCapturePicker(",
        "Direct3D11CaptureFramePool.Create",
        "CreateForWindow",
        "pixel_payload_bytes",
        "PROCESS_INFORMATION",
        "HANDLE(",
    ):
        assert token not in serialized
