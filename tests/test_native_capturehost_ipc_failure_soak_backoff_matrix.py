from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_ipc_failure_soak_backoff_matrix import (
    IPC_FAILURE_SOAK_BACKOFF_ROUTE,
    NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_CONTRACT,
    NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_SCHEMA,
    run_native_capturehost_ipc_failure_soak_backoff_matrix,
    validate_native_capturehost_ipc_failure_soak_backoff_matrix,
)


def test_ipc_failure_soak_backoff_self_test_validates():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_native_capturehost_ipc_failure_soak_backoff_matrix(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_IPC_FAILURE_SOAK_BACKOFF_MATRIX_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "native_capturehost_ipc_failure_soak_backoff_matrix_verified"


def test_ipc_failure_soak_consumes_handshake_heartbeat_prerequisite():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_handshake_heartbeat_summary"]
    assert prereq["handshake_heartbeat_ok"] is True
    assert prereq["handshake_metadata_only_steps"] == prereq["handshake_steps"]
    assert prereq["handshake_process_started_steps"] == 0
    assert prereq["handshake_ipc_channel_open_steps"] == 0
    assert prereq["heartbeat_fail_closed_cases"] == prereq["heartbeat_cases"]
    assert prereq["heartbeat_live_cases"] == 0
    assert prereq["failure_observations_fail_closed"] == prereq["failure_observations"]
    assert prereq["diagnostic_events"] == prereq["failure_observations"]
    assert prereq["blocked_drill_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["gpu_resource_held"] is False


def test_failure_soak_cases_fail_closed_preserve_legacy_and_open_circuit():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["soak_case_summary"]
    assert summary["cases"] >= 10
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["diagnostic_events"] == summary["cases"]
    assert summary["circuit_breaker_open_cases"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["heartbeat_live_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0
    for case in payload["failure_soak_cases"]:
        assert case["effective_route_after"] == LEGACY_ROUTE
        assert case["candidate_route_after"] == IPC_FAILURE_SOAK_BACKOFF_ROUTE
        assert case["circuit_breaker_open"] is True


def test_backoff_matrix_is_deterministic_metadata_only_and_schedules_no_real_timers():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["backoff_matrix_summary"]
    assert summary["rows"] >= 8
    assert summary["deterministic_rows"] == summary["rows"]
    assert summary["metadata_only_rows"] == summary["rows"]
    assert summary["dryrun_rows"] == summary["rows"]
    assert summary["fail_closed_rows"] == summary["rows"]
    assert summary["real_timer_scheduled_rows"] == 0
    assert summary["process_started_rows"] == 0
    assert summary["ipc_channel_open_rows"] == 0
    assert summary["runtime_mutations"] == 0
    for row in payload["backoff_matrix"]:
        assert row["real_timer_scheduled"] is False
        assert row["dryrun_only"] is True


def test_circuit_breaker_matrix_fail_closed_and_diagnostic():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    summary = payload["circuit_breaker_summary"]
    assert summary["transitions"] >= 8
    assert summary["fail_closed_transitions"] == summary["transitions"]
    assert summary["legacy_preserved_transitions"] == summary["transitions"]
    assert summary["diagnostic_events"] == summary["transitions"]
    assert summary["process_started_transitions"] == 0
    assert summary["ipc_channel_open_transitions"] == 0
    assert summary["heartbeat_live_transitions"] == 0
    assert summary["gpu_resource_held_transitions"] == 0
    assert summary["real_capture_transitions"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_soak_attempts_remain_default_off():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_soak_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["soak_route"] == IPC_FAILURE_SOAK_BACKOFF_ROUTE
    assert review["promotion_state"] == "not_promoted_ipc_failure_soak_backoff_matrix"
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_enable_live_heartbeat"] is False
    assert review["safe_to_enable_backoff_timer"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_ipc_failure_soak_never_enables_live_runtime_paths():
    payload = run_native_capturehost_ipc_failure_soak_backoff_matrix(self_test=True, frames=8, seed=20260616)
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
