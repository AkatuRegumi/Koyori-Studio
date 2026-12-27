from __future__ import annotations

from automation_studio.capture_backend_v2_adapter_readiness_matrix import (
    CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT,
    CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_SCHEMA,
    run_capture_backend_v2_adapter_readiness_matrix,
    validate_capture_backend_v2_adapter_readiness_matrix,
    render_capture_backend_v2_adapter_readiness_matrix,
)


def _payload():
    return run_capture_backend_v2_adapter_readiness_matrix(self_test=True, frames=12, seed=20260616)


def test_payload_validates_and_is_review_only():
    payload = _payload()
    ok, errors = validate_capture_backend_v2_adapter_readiness_matrix(payload)
    assert ok, errors
    assert payload["schema_version"] == CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_SCHEMA
    assert payload["contract"] == CAPTURE_BACKEND_V2_ADAPTER_READINESS_MATRIX_CONTRACT
    assert payload["terminal_reason"] == "capture_backend_v2_adapter_readiness_matrix_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["operator_status"] == "READY_FOR_CAPTURE_BACKEND_V2_ADAPTER_READINESS_REVIEW_ONLY"


def test_prerequisite_adapter_dryrun_consumed_cleanly():
    prereq = _payload()["prerequisite_adapter_dryrun"]
    assert prereq["adapter_dryrun_ok"] is True
    assert prereq["frame_metadata_ok"] is True
    assert prereq["adapter_fields_metadata_only"] == prereq["adapter_fields"]
    assert prereq["adapter_mapping_metadata_only_cases"] == prereq["adapter_mapping_cases"]
    assert prereq["adapter_validation_fail_closed_cases"] == prereq["adapter_validation_cases"]
    assert prereq["blocked_adapter_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["frame_payload_attached"] is False
    assert prereq["real_capture_performed"] is False


def test_readiness_fallback_stale_max_age_generation_matrices_are_present():
    payload = _payload()
    assert payload["readiness_summary"]["cases"] >= 24
    assert payload["fallback_summary"]["cases"] >= 6
    assert payload["stale_frame_summary"]["cases"] >= 6
    assert payload["max_age_summary"]["cases"] >= 6
    assert payload["generation_summary"]["cases"] >= 14
    for key in ["readiness_summary", "fallback_summary", "stale_frame_summary", "max_age_summary", "generation_summary"]:
        summary = payload[key]
        assert summary["fail_closed_cases"] == summary["cases"]
        assert summary["metadata_only_cases"] == summary["cases"]
        assert summary["report_only_cases"] == summary["cases"]
        assert summary["payload_attached_cases"] == 0
        assert summary["gpu_resource_held_cases"] == 0
        assert summary["real_capture_cases"] == 0


def test_stale_max_age_and_generation_violations_reject_fail_closed():
    payload = _payload()
    for row in payload["stale_frame_matrix"]:
        if row.get("stale_frame"):
            assert row["rejected"] is True
    for row in payload["max_age_matrix"]:
        if row.get("max_age_violation"):
            assert row["rejected"] is True
    for row in payload["generation_matrix"]:
        if row.get("generation_mismatch"):
            assert row["rejected"] is True


def test_blocked_promotion_attempts_all_blocked():
    payload = _payload()
    summary = payload["blocked_promotion_attempt_summary"]
    assert summary["blocked_successes"] == summary["blocked_attempts"]
    assert summary["fail_closed_attempts"] == summary["blocked_attempts"]
    assert summary["blocked_failures"] == 0
    for row in payload["blocked_promotion_attempts"]:
        assert row["blocked"] is True
        assert row["fail_closed"] is True
        assert row["native_capture_host_process_started"] is False
        assert row["ipc_channel_open"] is False
        assert row["wgc_backend_enabled"] is False
        assert row["dxgi_backend_enabled"] is False
        assert row["frame_payload_attached"] is False
        assert row["gpu_resource_held"] is False
        assert row["ordinary_runner_integration"] is False
        assert row["ready_for_live_dispatch"] is False
        assert row["real_input"] is False


def test_operator_review_not_real_capture_readiness():
    review = _payload()["operator_review"]
    assert review["safe_for_operator_review_only"] is True
    assert review["adapter_readiness_is_real_capture_readiness"] is False
    assert review["fallback_available_for_manual_rollback"] is True
    assert review["fallback_auto_promoted"] is False
    assert review["safe_to_promote_adapter"] is False
    assert review["safe_to_bind_wgc_backend"] is False
    assert review["safe_to_bind_dxgi_backend"] is False
    assert review["safe_to_attach_frame_payload"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_all_cutover_flags_remain_false():
    payload = _payload()
    for flag in [
        "capture_backend_v2_adapter_readiness_promoted",
        "capture_backend_v2_adapter_promoted",
        "capture_backend_v2_adapter_authoritative",
        "native_capture_host_spawned",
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
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[flag] is False, flag


def test_report_contains_no_payload_or_gpu_handle_tokens():
    payload = _payload()
    text = render_capture_backend_v2_adapter_readiness_matrix(payload)
    blob = str({k: v for k, v in payload.items() if k not in {"gate_results", "validation_errors"}})
    assert "shared_texture_handle" not in blob
    assert "pixel_payload_bytes" not in blob
    assert "pixel_bytes" not in blob
    assert "Capture Backend v2 Adapter Readiness Matrix" in text
