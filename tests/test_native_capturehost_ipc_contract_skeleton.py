from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.native_capturehost_ipc_contract_skeleton import (
    IPC_SKELETON_ROUTE,
    NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_CONTRACT,
    NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_SCHEMA,
    run_native_capturehost_ipc_contract_skeleton,
    validate_native_capturehost_ipc_contract_skeleton,
)


def test_native_capturehost_ipc_contract_skeleton_self_test_validates():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_native_capturehost_ipc_contract_skeleton(payload)
    assert ok, errors
    assert payload["schema_version"] == NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_SCHEMA
    assert payload["contract"] == NATIVE_CAPTUREHOST_IPC_CONTRACT_SKELETON_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "native_capturehost_ipc_contract_skeleton_verified"


def test_native_capturehost_ipc_contract_skeleton_consumes_framelease_prerequisite():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_framelease_devicelost_summary"]
    assert prereq["framelease_ok"] is True
    assert prereq["lifecycle_fail_closed_cases"] == prereq["lifecycle_cases"]
    assert prereq["devicelost_fail_closed_scenarios"] == prereq["devicelost_scenarios"]
    assert prereq["devicelost_legacy_preserved_scenarios"] == prereq["devicelost_scenarios"]
    assert prereq["blocked_real_capture_failures"] == 0
    assert prereq["real_capture_performed"] is False
    assert prereq["native_capture_host_spawned"] is False
    assert prereq["gpu_resource_held"] is False


def test_ipc_schema_declares_handshake_and_forbids_payloads():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    schema = {item["message"]: item for item in payload["ipc_schema_manifest"]}
    assert schema["hello"]["rule"] == "required_skeleton"
    assert schema["hello_ack"]["rule"] == "required_skeleton"
    assert schema["heartbeat"]["rule"] == "required_skeleton"
    assert schema["capture_request"]["rule"] == "declared_but_blocked"
    assert schema["frame_metadata"]["rule"] == "metadata_only"
    assert schema["shared_texture_handle"]["rule"] == "forbidden_in_report"
    assert schema["pixel_payload"]["rule"] == "forbidden_in_report"


def test_handshake_sequence_is_metadata_only_and_starts_no_process():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    summary = payload["handshake_summary"]
    assert summary["steps"] >= 8
    assert summary["dryrun_steps"] == summary["steps"]
    assert summary["metadata_only_steps"] == summary["steps"]
    assert summary["process_started_steps"] == 0
    assert summary["ipc_channel_open_steps"] == 0
    assert summary["runtime_mutations"] == 0
    for item in payload["handshake_sequence"]:
        assert item["native_host_process_started"] is False
        assert item["ipc_channel_open"] is False


def test_heartbeat_contract_cases_fail_closed_and_preserve_legacy():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    summary = payload["heartbeat_summary"]
    assert summary["cases"] >= 6
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["legacy_preserved_cases"] == summary["cases"]
    assert summary["process_started_cases"] == 0
    assert summary["ipc_channel_open_cases"] == 0
    assert summary["runtime_mutations"] == 0


def test_ipc_failure_matrix_fail_closed_and_never_holds_gpu_resource():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    summary = payload["ipc_failure_summary"]
    assert summary["failures"] >= 10
    assert summary["fail_closed_failures"] == summary["failures"]
    assert summary["legacy_preserved_failures"] == summary["failures"]
    assert summary["process_started_failures"] == 0
    assert summary["ipc_channel_open_failures"] == 0
    assert summary["gpu_resource_held_failures"] == 0
    assert summary["real_capture_failures"] == 0
    assert summary["runtime_mutations"] == 0


def test_blocked_ipc_attempts_remain_default_off():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_ipc_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["skeleton_route"] == IPC_SKELETON_ROUTE
    assert review["promotion_state"] == "not_promoted_ipc_contract_skeleton"
    assert review["safe_to_start_native_capture_host"] is False
    assert review["safe_to_open_ipc_channel"] is False
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_wire_runner"] is False


def test_native_capturehost_ipc_contract_skeleton_never_enables_live_runtime_paths():
    payload = run_native_capturehost_ipc_contract_skeleton(self_test=True, frames=8, seed=20260616)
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
