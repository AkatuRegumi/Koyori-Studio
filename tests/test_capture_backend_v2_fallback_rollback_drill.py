from __future__ import annotations

from automation_studio.capture_backend_v2_fallback_rollback_drill import (
    CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT,
    CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_SCHEMA,
    render_capture_backend_v2_fallback_rollback_drill,
    run_capture_backend_v2_fallback_rollback_drill,
    validate_capture_backend_v2_fallback_rollback_drill,
)


def _payload():
    return run_capture_backend_v2_fallback_rollback_drill(self_test=True, frames=12, seed=20260616)


def test_payload_validates_and_is_review_only():
    payload = _payload()
    ok, errors = validate_capture_backend_v2_fallback_rollback_drill(payload)
    assert ok, errors
    assert payload["schema_version"] == CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_SCHEMA
    assert payload["contract"] == CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_DRILL_CONTRACT
    assert payload["terminal_reason"] == "capture_backend_v2_fallback_rollback_drill_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["operator_status"] == "READY_FOR_CAPTURE_BACKEND_V2_FALLBACK_ROLLBACK_REVIEW_ONLY"


def test_adapter_readiness_prerequisite_consumed_cleanly():
    prereq = _payload()["prerequisite_adapter_readiness"]
    assert prereq["adapter_readiness_ok"] is True
    assert prereq["adapter_readiness_contract"] == "capture_backend_v2_adapter_readiness_matrix_v0_1"
    assert prereq["blocked_promotion_failures"] == 0
    assert prereq["fallback_available_for_manual_rollback"] is True
    assert prereq["fallback_auto_promoted"] is False
    assert prereq["safe_for_operator_review_only"] is True
    assert prereq["adapter_readiness_is_real_capture_readiness"] is False
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["frame_payload_attached"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["gpu_resource_held"] is False


def test_fallback_matrix_is_fail_closed_and_metadata_only():
    payload = _payload()
    summary = payload["fallback_summary"]
    assert summary["cases"] >= 10
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["legacy_route_unchanged_cases"] == summary["cases"]
    assert summary["route_mutations"] == 0
    assert summary["payload_attached_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runner_hot_path_cases"] == 0


def test_rollback_drills_cover_safety_faults_and_route_to_legacy():
    payload = _payload()
    summary = payload["rollback_summary"]
    assert summary["drills"] >= 18
    assert summary["rollback_required"] > 0
    assert summary["rollback_successful"] == summary["rollback_required"]
    assert summary["rollback_failures"] == 0
    assert summary["route_mutations"] == 0
    assert summary["legacy_route_unchanged"] is True
    assert summary["candidate_route_not_promoted"] is True
    ids = {row["drill_id"] for row in payload["rollback_drills"]}
    for required in [
        "stale_frame_rollback",
        "max_age_violation_rollback",
        "backend_generation_mismatch_rollback",
        "device_generation_mismatch_rollback",
        "window_generation_mismatch_rollback",
        "native_host_start_attempt_rollback",
        "ipc_open_attempt_rollback",
        "payload_attach_attempt_rollback",
        "gpu_resource_claim_attempt_rollback",
        "wgc_backend_enable_attempt_rollback",
        "dxgi_backend_enable_attempt_rollback",
        "runner_hot_path_attempt_rollback",
        "live_dispatch_attempt_rollback",
        "real_input_attempt_rollback",
    ]:
        assert required in ids
    for row in payload["rollback_drills"]:
        assert row["effective_route_after"] == payload["fallback_route"]
        assert row["legacy_route_unchanged"] is True
        assert row["route_mutations"] == 0
        assert row["native_capture_host_process_started"] is False
        assert row["ipc_channel_open"] is False
        assert row["frame_payload_attached"] is False
        assert row["gpu_resource_held"] is False
        assert row["real_capture_performed"] is False
        assert row["runner_hot_path_wired"] is False
        assert row["live_dispatch_enabled"] is False
        assert row["real_input"] is False


def test_diagnostic_observability_is_actionable_without_runtime_mutation():
    payload = _payload()
    obs = payload["observability_summary"]
    assert obs["diagnostic_events"] == payload["rollback_summary"]["drills"]
    assert obs["all_events_have_fault"] is True
    assert obs["all_events_have_reason_code"] is True
    assert obs["all_events_have_operator_action"] is True
    assert obs["all_events_have_route_before_after"] is True
    assert obs["all_events_report_no_runtime_mutation"] is True
    assert obs["all_events_route_after_legacy"] is True
    for event in payload["diagnostic_events"]:
        assert event["route_after"] == payload["fallback_route"]
        assert event["runtime_mutated"] is False
        assert event["native_capture_host_process_started"] is False
        assert event["ipc_channel_open"] is False
        assert event["wgc_backend_enabled"] is False
        assert event["dxgi_backend_enabled"] is False
        assert event["frame_payload_attached"] is False
        assert event["gpu_resource_held"] is False
        assert event["real_capture_performed"] is False
        assert event["real_input_allowed"] is False


def test_operator_review_not_real_capture_readiness():
    review = _payload()["operator_review"]
    assert review["safe_for_operator_review_only"] is True
    assert review["fallback_rollback_is_real_capture_readiness"] is False
    assert review["fallback_available_for_manual_rollback"] is True
    assert review["fallback_auto_promoted"] is False
    assert review["safe_to_promote_adapter"] is False
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_bind_wgc_backend"] is False
    assert review["safe_to_bind_dxgi_backend"] is False
    assert review["safe_to_attach_frame_payload"] is False
    assert review["safe_to_attach_gpu_resource_handle"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_all_cutover_flags_remain_false():
    payload = _payload()
    for flag in [
        "capture_backend_v2_fallback_rollback_promoted",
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
    text = render_capture_backend_v2_fallback_rollback_drill(payload)
    blob = str({k: v for k, v in payload.items() if k not in {"gate_results", "validation_errors"}})
    assert "shared_texture_handle" not in blob
    assert "pixel_payload_bytes" not in blob
    assert "pixel_bytes" not in blob
    assert "Capture Backend v2 Fallback / Rollback Drill" in text
