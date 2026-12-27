from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_handshake_heartbeat_drill import (
    HANDSHAKE_HEARTBEAT_DRILL_ROUTE,
    NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_CONTRACT,
    NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_SCHEMA,
    run_native_capturehost_handshake_heartbeat_drill,
    validate_native_capturehost_handshake_heartbeat_drill,
)


def test_native_capturehost_handshake_heartbeat_drill_self_test_validates():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_native_capturehost_handshake_heartbeat_drill(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_HANDSHAKE_HEARTBEAT_DRILL_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "native_capturehost_handshake_heartbeat_drill_verified"


def test_handshake_heartbeat_drill_consumes_ipc_skeleton_prerequisite():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_ipc_skeleton_summary"]
    assert prereq["ipc_skeleton_ok"] is True
    assert prereq["handshake_dryrun_steps"] == prereq["handshake_steps"]
    assert prereq["handshake_metadata_only_steps"] == prereq["handshake_steps"]
    assert prereq["heartbeat_fail_closed_cases"] == prereq["heartbeat_cases"]
    assert prereq["ipc_fail_closed_failures"] == prereq["ipc_failures"]
    assert prereq["blocked_ipc_failures"] == 0
    assert prereq["native_capture_host_process_started"] is False
    assert prereq["ipc_channel_open"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["gpu_resource_held"] is False


def test_handshake_drill_metadata_only_fail_closed_and_preserves_legacy():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    summary = payload["handshake_drill_summary"]
    assert summary["steps"] >= 10
    assert summary["dryrun_steps"] == summary["steps"]
    assert summary["metadata_only_steps"] == summary["steps"]
    assert summary["fail_closed_steps"] == summary["steps"]
    assert summary["legacy_preserved_steps"] == summary["steps"]
    assert summary["process_started_steps"] == 0
    assert summary["ipc_channel_open_steps"] == 0
    assert summary["runtime_mutations"] == 0
    for item in payload["handshake_drill_steps"]:
        assert item["native_host_process_started"] is False
        assert item["ipc_channel_open"] is False
        assert item["effective_route_after"] if "effective_route_after" in item else True


def test_heartbeat_drill_cases_are_synthetic_and_not_live():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    summary = payload["heartbeat_drill_summary"]
    assert summary["cases"] >= 8
    assert summary["synthetic_ack_cases"] >= 1
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["live_heartbeat_cases"] == 0
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["real_capture_cases"] == 0
    assert summary["runtime_mutations"] == 0
    for item in payload["heartbeat_drill_cases"]:
        assert item["effective_route_after"] == LEGACY_ROUTE
        assert item["candidate_route_after"] == HANDSHAKE_HEARTBEAT_DRILL_ROUTE
        assert item["heartbeat_live"] is False


def test_failure_observations_emit_diagnostics_without_gpu_or_real_capture():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    summary = payload["failure_observation_summary"]
    assert summary["observations"] >= 12
    assert summary["fail_closed_observations"] == summary["observations"]
    assert summary["legacy_preserved_observations"] == summary["observations"]
    assert summary["diagnostic_events"] == summary["observations"]
    assert summary["process_started_observations"] == 0
    assert summary["ipc_channel_open_observations"] == 0
    assert summary["gpu_resource_held_observations"] == 0
    assert summary["real_capture_observations"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_drill_attempts_remain_default_off():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_drill_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["drill_route"] == HANDSHAKE_HEARTBEAT_DRILL_ROUTE
    assert review["promotion_state"] == "not_promoted_handshake_heartbeat_drill"
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_enable_live_heartbeat"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_handshake_heartbeat_drill_never_enables_live_runtime_paths():
    payload = run_native_capturehost_handshake_heartbeat_drill(self_test=True, frames=8, seed=20260616)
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
