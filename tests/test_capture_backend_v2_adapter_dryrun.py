from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.capture_backend_v2_adapter_dryrun import (
    CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT,
    CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE,
    CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_SCHEMA,
    render_capture_backend_v2_adapter_dryrun,
    run_capture_backend_v2_adapter_dryrun,
    validate_capture_backend_v2_adapter_dryrun,
)
from automation_studio.native_capturehost_frame_metadata_envelope import FRAME_METADATA_ENVELOPE_ROUTE


def _payload():
    return run_capture_backend_v2_adapter_dryrun(self_test=True, frames=12, seed=20260616)


def test_capture_backend_v2_adapter_payload_validates_and_remains_report_only():
    payload = _payload()
    ok, errors = validate_capture_backend_v2_adapter_dryrun(payload)
    assert ok, errors
    assert payload["schema_version"] == CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_SCHEMA
    assert payload["contract"] == CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_CONTRACT
    assert payload["terminal_reason"] == "capture_backend_v2_adapter_dryrun_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["operator_status"] == "READY_FOR_CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_REVIEW_ONLY"


def test_prerequisite_frame_metadata_envelope_is_clean():
    payload = _payload()
    prereq = payload["prerequisite_frame_metadata_summary"]
    assert prereq["frame_metadata_ok"] is True
    assert prereq["metadata_only_fields"] == prereq["fields"]
    assert prereq["frame_sequence_generation_checked_cases"] == prereq["frame_sequence_cases"]
    assert prereq["ttl_checked_cases"] == prereq["ttl_cases"]
    assert prereq["dirty_rect_summary_only_cases"] == prereq["dirty_drop_cases"]
    assert prereq["blocked_frame_metadata_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["frame_payload_attached"] is False
    assert prereq["real_capture_performed"] is False


def test_adapter_fields_are_metadata_only_and_do_not_bind_payload_or_backends():
    payload = _payload()
    summary = payload["adapter_field_summary"]
    assert summary["fields"] >= 20
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_fields"] == summary["fields"]
    assert summary["adapter_owned_fields"] == summary["fields"]
    assert summary["generation_checked_fields"] >= 8
    assert summary["payload_mapping_fields"] == 0
    assert summary["gpu_resource_handle_fields"] == 0
    assert summary["pixel_payload_fields"] == 0
    assert summary["native_process_handle_fields"] == 0
    assert summary["real_ipc_socket_fields"] == 0
    assert summary["wgc_dxgi_binding_fields"] == 0
    assert summary["runner_mutating_fields"] == 0


def test_adapter_mapping_matrix_preserves_legacy_route_and_maps_metadata_only():
    payload = _payload()
    summary = payload["adapter_mapping_summary"]
    assert summary["cases"] >= 16
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["generation_checked_cases"] >= 8
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["payload_attached_cases"] == 0
    assert summary["pixel_payload_attached_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["wgc_enabled_cases"] == 0
    assert summary["dxgi_enabled_cases"] == 0
    assert summary["runtime_mutations"] == 0


def test_adapter_validation_matrix_rejects_stale_replay_payload_and_backend_hazards():
    payload = _payload()
    summary = payload["adapter_validation_summary"]
    assert summary["cases"] >= 14
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["rejected_cases"] >= 9
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["generation_checked_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["payload_attached_cases"] == 0
    assert summary["pixel_payload_attached_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_adapter_attempts_preserve_legacy_route():
    payload = _payload()
    summary = payload["blocked_adapter_attempt_summary"]
    assert summary["blocked_successes"] == summary["blocked_attempts"]
    assert summary["blocked_failures"] == 0
    assert summary["adapter_route"] == CAPTURE_BACKEND_V2_ADAPTER_DRYRUN_ROUTE
    assert summary["frame_metadata_route"] == FRAME_METADATA_ENVELOPE_ROUTE
    assert summary["effective_route_after_all_blocks"] == LEGACY_ROUTE


def test_cutover_flags_remain_false():
    payload = _payload()
    for flag in [
        "capture_backend_v2_adapter_promoted",
        "capture_backend_v2_adapter_authoritative",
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
        "runtime_semantics_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[flag] is False, flag
    review = payload["operator_review"]
    assert review["promotion_state"] == "not_promoted_capture_backend_v2_adapter_dryrun"
    assert review["safe_to_promote_adapter"] is False
    assert review["safe_to_bind_wgc_backend"] is False
    assert review["safe_to_bind_dxgi_backend"] is False
    assert review["safe_to_request_real_frame_payload"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_report_does_not_leak_pixel_payload_or_shared_texture_handle_tokens():
    payload = _payload()
    text = render_capture_backend_v2_adapter_dryrun(payload)
    blob = str({k: v for k, v in payload.items() if k not in {"gate_results", "validation_errors"}})
    assert "shared_texture_handle" not in blob
    assert "pixel_payload_bytes" not in blob
    assert "pixel_bytes" not in blob
    assert "Capture Backend v2 Adapter Dry-run" in text
