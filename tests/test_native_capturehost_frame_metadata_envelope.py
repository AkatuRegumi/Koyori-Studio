from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_frame_metadata_envelope import (
    FRAME_METADATA_ENVELOPE_ROUTE,
    NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_CONTRACT,
    NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_SCHEMA,
    render_native_capturehost_frame_metadata_envelope,
    run_native_capturehost_frame_metadata_envelope,
    validate_native_capturehost_frame_metadata_envelope,
)


def _payload():
    return run_native_capturehost_frame_metadata_envelope(self_test=True, frames=12, seed=20260616)


def test_frame_metadata_payload_validates_and_remains_report_only():
    payload = _payload()
    ok, errors = validate_native_capturehost_frame_metadata_envelope(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_CONTRACT
    assert payload["terminal_reason"] == "native_capturehost_frame_metadata_envelope_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["operator_status"] == "READY_FOR_NATIVE_CAPTUREHOST_FRAME_METADATA_ENVELOPE_REVIEW_ONLY"



def test_prerequisite_session_matrix_is_clean():
    payload = _payload()
    prereq = payload["prerequisite_session_summary"]
    assert prereq["session_ok"] is True
    assert prereq["metadata_only_fields"] == prereq["session_fields"]
    assert prereq["generation_checked_transitions"] == prereq["session_transitions"]
    assert prereq["token_fail_closed_cases"] == prereq["token_cases"]
    assert prereq["replay_rejected_cases"] == prereq["replay_cases"]
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["real_capture_performed"] is False



def test_frame_metadata_fields_are_safe_metadata_only():
    payload = _payload()
    summary = payload["frame_metadata_field_summary"]
    assert summary["fields"] >= 24
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_fields"] == summary["fields"]
    assert summary["generation_checked_fields"] >= 7
    assert summary["gpu_resource_handle_fields"] == 0
    assert summary["pixel_payload_fields"] == 0
    assert summary["process_handle_fields"] == 0
    assert summary["real_ipc_socket_fields"] == 0



def test_frame_sequence_matrix_rejects_stale_replay_and_rewind():
    payload = _payload()
    summary = payload["frame_sequence_summary"]
    assert summary["cases"] >= 16
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["generation_checked_cases"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["rejected_cases"] >= 10
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["payload_attached_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0



def test_ttl_max_age_matrix_rejects_stale_and_invalid_timing():
    payload = _payload()
    summary = payload["ttl_max_age_summary"]
    assert summary["cases"] >= 12
    assert summary["ttl_checked_cases"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["rejected_cases"] >= 7
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["payload_attached_cases"] == 0



def test_dirty_rect_and_drop_matrix_is_summary_only():
    payload = _payload()
    summary = payload["dirty_rect_drop_summary"]
    assert summary["cases"] >= 12
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dirty_rect_summary_only_cases"] == summary["cases"]
    assert summary["drop_counter_checked_cases"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["rejected_cases"] >= 6
    assert summary["payload_attached_cases"] == 0



def test_blocked_frame_metadata_attempts_preserve_legacy_route():
    payload = _payload()
    summary = payload["blocked_frame_metadata_attempt_summary"]
    assert summary["blocked_successes"] == summary["blocked_attempts"]
    assert summary["blocked_failures"] == 0
    assert summary["frame_metadata_route"] == FRAME_METADATA_ENVELOPE_ROUTE
    assert summary["effective_route_after_all_blocks"] == LEGACY_ROUTE



def test_cutover_flags_remain_false():
    payload = _payload()
    for flag in [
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
        "real_capture_performed",
        "gpu_resource_held",
        "framelease_active",
        "framebus_hot_path_wired",
        "real_input",
        "runtime_semantics_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[flag] is False, flag
    review = payload["operator_review"]
    assert review["promotion_state"] == "not_promoted_frame_metadata_envelope"
    assert review["safe_to_promote_frame_metadata_envelope"] is False
    assert review["safe_to_attach_frame_payload"] is False
    assert review["safe_to_enable_real_capture"] is False



def test_report_does_not_leak_pixel_payload_or_shared_texture_handle_tokens():
    payload = _payload()
    text = render_native_capturehost_frame_metadata_envelope(payload)
    blob = str({k: v for k, v in payload.items() if k not in {"gate_results", "validation_errors"}})
    assert "shared_texture_handle" not in blob
    assert "pixel_payload_bytes" not in blob
    assert "pixel_bytes" not in blob
    assert "Native CaptureHost Frame Metadata Envelope" in text
