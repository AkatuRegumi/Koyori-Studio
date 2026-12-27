from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_session_state_generation_token_matrix import (
    NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_CONTRACT,
    NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_SCHEMA,
    SESSION_STATE_GENERATION_TOKEN_ROUTE,
    run_native_capturehost_session_state_generation_token_matrix,
    validate_native_capturehost_session_state_generation_token_matrix,
)


def test_session_state_generation_token_self_test_validates():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_native_capturehost_session_state_generation_token_matrix(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_SESSION_STATE_GENERATION_TOKEN_MATRIX_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "native_capturehost_session_state_generation_token_matrix_verified"


def test_session_matrix_consumes_transport_prerequisite():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_transport_summary"]
    assert prereq["transport_ok"] is True
    assert prereq["metadata_only_fields"] == prereq["envelope_fields"]
    assert prereq["metadata_only_messages"] == prereq["messages"]
    assert prereq["dryrun_messages"] == prereq["messages"]
    assert prereq["generation_checked_messages"] == prereq["messages"]
    assert prereq["validation_fail_closed_cases"] == prereq["validation_cases"]
    assert prereq["catalog_check_dryrun_rows"] == prereq["catalog_check_rows"]
    assert prereq["blocked_transport_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["message_dispatch_live"] is False
    assert prereq["transport_timer_live"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["gpu_resource_held"] is False


def test_session_state_fields_are_metadata_only_and_safe():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["session_state_field_summary"]
    assert summary["fields"] >= 14
    assert summary["required_fields"] == summary["fields"]
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_fields"] == summary["fields"]
    assert summary["gpu_handle_fields"] == 0
    assert summary["pixel_payload_fields"] == 0
    assert summary["process_handle_fields"] == 0
    assert summary["real_ipc_socket_fields"] == 0
    assert summary["runner_mutating_fields"] == 0
    for field in payload["session_state_fields"]:
        assert field["allows_gpu_handle"] is False
        assert field["allows_pixel_payload"] is False
        assert field["allows_real_ipc_socket"] is False
        assert field["mutates_runner"] is False


def test_session_state_transition_matrix_generation_checked_fail_closed_and_legacy_preserved():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["session_state_transition_summary"]
    assert summary["transitions"] >= 12
    assert summary["metadata_only_transitions"] == summary["transitions"]
    assert summary["dryrun_transitions"] == summary["transitions"]
    assert summary["generation_checked_transitions"] == summary["transitions"]
    assert summary["fail_closed_transitions"] >= 6
    assert summary["legacy_preserved_transitions"] == summary["transitions"]
    assert summary["diagnostic_events"] == summary["transitions"]
    assert summary["process_started_transitions"] == 0
    assert summary["ipc_channel_open_transitions"] == 0
    assert summary["message_dispatch_live_transitions"] == 0
    assert summary["gpu_resource_held_transitions"] == 0
    assert summary["real_capture_transitions"] == 0
    assert summary["runtime_mutations"] == 0
    for row in payload["session_state_transition_matrix"]:
        assert row["effective_route_after"] == LEGACY_ROUTE
        assert row["candidate_route_after"] == SESSION_STATE_GENERATION_TOKEN_ROUTE


def test_generation_token_validation_rejects_stale_replay_and_rewind_cases():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["generation_token_validation_summary"]
    assert summary["cases"] >= 12
    assert summary["accepted_cases"] >= 1
    assert summary["rejected_cases"] >= 10
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["generation_checked_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["diagnostic_events"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["message_dispatch_live_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0
    case_ids = {row["case_id"] for row in payload["generation_token_validation_matrix"]}
    assert "host_generation_stale" in case_ids
    assert "device_generation_stale" in case_ids
    assert "sequence_rewind" in case_ids
    assert "nonce_reused" in case_ids


def test_replay_rewind_guard_rejects_all_bad_cases():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["replay_rewind_guard_summary"]
    assert summary["cases"] >= 10
    assert summary["rejected_cases"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["diagnostic_events"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["message_dispatch_live_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_session_attempts_remain_default_off():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_session_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["session_route"] == SESSION_STATE_GENERATION_TOKEN_ROUTE
    assert review["promotion_state"] == "not_promoted_session_state_generation_token_matrix"
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_dispatch_live_messages"] is False
    assert review["safe_to_enable_session_timer"] is False
    assert review["safe_to_promote_session_state"] is False
    assert review["safe_to_promote_generation_token"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_session_matrix_never_enables_live_runtime_paths():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=8, seed=20260616)
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "native_capture_host_implemented",
        "native_capture_host_process_started",
        "native_capture_host_binary_required",
        "ipc_channel_open",
        "ipc_transport_implemented",
        "transport_envelope_promoted",
        "message_catalog_promoted",
        "message_dispatch_live",
        "transport_timer_live",
        "heartbeat_live",
        "backoff_timer_live",
        "circuit_breaker_promoted",
        "session_state_promoted",
        "generation_token_promoted",
        "session_timer_live",
        "session_state_machine_live",
        "generation_token_authoritative",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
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
        assert payload[flag] is False


def test_session_matrix_report_has_no_gpu_handle_or_pixel_payload_tokens():
    payload = run_native_capturehost_session_state_generation_token_matrix(self_test=True, frames=12, seed=20260616)
    text = repr(payload)
    assert "shared_texture_handle" not in text
    assert "pixel_payload_bytes" not in text
    assert "pixel_bytes" not in text
