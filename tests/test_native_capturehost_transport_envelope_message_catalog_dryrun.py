from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_transport_envelope_message_catalog_dryrun import (
    NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_CONTRACT,
    NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_SCHEMA,
    TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE,
    run_native_capturehost_transport_envelope_message_catalog_dryrun,
    validate_native_capturehost_transport_envelope_message_catalog_dryrun,
)


def test_transport_envelope_message_catalog_self_test_validates():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_native_capturehost_transport_envelope_message_catalog_dryrun(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_TRANSPORT_ENVELOPE_MESSAGE_CATALOG_DRYRUN_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "native_capturehost_transport_envelope_message_catalog_dryrun_verified"


def test_transport_dryrun_consumes_ipc_failure_soak_prerequisite():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_ipc_failure_soak_summary"]
    assert prereq["ipc_failure_soak_ok"] is True
    assert prereq["soak_fail_closed_cases"] == prereq["soak_cases"]
    assert prereq["soak_legacy_preserved_cases"] == prereq["soak_cases"]
    assert prereq["backoff_dryrun_rows"] == prereq["backoff_rows"]
    assert prereq["backoff_metadata_only_rows"] == prereq["backoff_rows"]
    assert prereq["backoff_real_timer_scheduled_rows"] == 0
    assert prereq["circuit_fail_closed_transitions"] == prereq["circuit_transitions"]
    assert prereq["blocked_soak_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["heartbeat_live"] is False
    assert prereq["backoff_timer_live"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["gpu_resource_held"] is False


def test_transport_envelope_fields_are_metadata_only_and_safe():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["transport_envelope_field_summary"]
    assert summary["fields"] >= 12
    assert summary["required_fields"] == summary["fields"]
    assert summary["metadata_only_fields"] == summary["fields"]
    assert summary["dryrun_fields"] == summary["fields"]
    assert summary["gpu_handle_fields"] == 0
    assert summary["pixel_payload_fields"] == 0
    assert summary["process_handle_fields"] == 0
    assert summary["real_ipc_socket_fields"] == 0
    for field in payload["transport_envelope_fields"]:
        assert field["allows_gpu_handle"] is False
        assert field["allows_pixel_payload"] is False
        assert field["allows_real_ipc_socket"] is False


def test_message_catalog_is_metadata_only_generation_checked_and_starts_nothing():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["message_catalog_summary"]
    assert summary["messages"] >= 12
    assert summary["metadata_only_messages"] == summary["messages"]
    assert summary["dryrun_messages"] == summary["messages"]
    assert summary["fail_closed_unknown_messages"] == summary["messages"]
    assert summary["generation_checked_messages"] == summary["messages"]
    assert summary["gpu_handle_messages"] == 0
    assert summary["pixel_payload_messages"] == 0
    assert summary["process_started_messages"] == 0
    assert summary["ipc_channel_open_messages"] == 0
    assert summary["live_timer_messages"] == 0
    assert summary["runtime_mutations"] == 0
    message_types = {item["message_type"] for item in payload["message_catalog"]}
    assert "client.hello" in message_types
    assert "host.hello_ack" in message_types
    assert "host.frame_metadata_notice" in message_types
    assert "host.device_lost_notice" in message_types


def test_envelope_validation_cases_fail_closed_preserve_legacy():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["envelope_validation_summary"]
    assert summary["cases"] >= 10
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["diagnostic_events"] == summary["cases"]
    assert summary["metadata_only_cases"] == summary["cases"]
    assert summary["dryrun_cases"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["message_dispatch_live_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0
    for case in payload["envelope_validation_cases"]:
        assert case["effective_route_after"] == LEGACY_ROUTE
        assert case["candidate_route_after"] == TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE


def test_message_catalog_check_matrix_is_dryrun_and_diagnostic():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["message_catalog_check_summary"]
    assert summary["rows"] >= 12
    assert summary["known_messages"] == summary["rows"]
    assert summary["metadata_only_rows"] == summary["rows"]
    assert summary["dryrun_rows"] == summary["rows"]
    assert summary["fail_closed_unknown_rows"] == summary["rows"]
    assert summary["diagnostic_events"] == summary["rows"]
    assert summary["process_started_rows"] == 0
    assert summary["ipc_channel_open_rows"] == 0
    assert summary["live_timer_rows"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_transport_attempts_remain_default_off():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_transport_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["transport_route"] == TRANSPORT_ENVELOPE_MESSAGE_CATALOG_ROUTE
    assert review["promotion_state"] == "not_promoted_transport_envelope_message_catalog_dryrun"
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_dispatch_live_messages"] is False
    assert review["safe_to_enable_transport_timer"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_transport_dryrun_never_enables_live_runtime_paths():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=8, seed=20260616)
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


def test_transport_report_has_no_gpu_handle_or_pixel_payload_tokens():
    payload = run_native_capturehost_transport_envelope_message_catalog_dryrun(self_test=True, frames=12, seed=20260616)
    text = repr(payload)
    assert "shared_texture_handle" not in text
    assert "pixel_payload_bytes" not in text
    assert "pixel_bytes" not in text
