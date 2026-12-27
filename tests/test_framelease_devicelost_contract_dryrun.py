from __future__ import annotations

from automation_studio.framelease_devicelost_contract_dryrun import (
    FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT,
    FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_SCHEMA,
    FRAMELEASE_ROUTE,
    run_framelease_devicelost_contract_dryrun,
    validate_framelease_devicelost_contract_dryrun,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE


def test_framelease_devicelost_contract_dryrun_self_test_validates():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_framelease_devicelost_contract_dryrun(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_SCHEMA
    assert payload["contract"] == FRAMELEASE_DEVICELOST_CONTRACT_DRYRUN_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framelease_devicelost_contract_dryrun_verified"


def test_framelease_devicelost_contract_dryrun_consumes_skeleton_prerequisite():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_capture_backend_v2_skeleton_summary"]
    assert prereq["skeleton_ok"] is True
    assert prereq["enabled_components"] == 0
    assert prereq["runtime_mutations"] == 0
    assert prereq["real_capture_samples"] == 0
    assert prereq["gpu_resource_held_samples"] == 0
    assert prereq["safe_to_enable_real_capture"] is False


def test_framelease_contract_manifest_forbids_payloads():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    manifest = {item["field"]: item for item in payload["framelease_contract_manifest"]}
    assert manifest["lease_id"]["rule"] == "required"
    assert manifest["device_generation"]["rule"] == "required"
    assert manifest["shared_texture_handle"]["rule"] == "forbidden_in_report"
    assert manifest["pixel_payload"]["rule"] == "forbidden_in_report"
    assert manifest["safe_to_share_gpu_resource"]["rule"] == "required_false_for_now"


def test_framelease_lifecycle_cases_are_safe_fail_closed_and_metadata_only():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["framelease_lifecycle_summary"]
    assert summary["cases"] >= 6
    assert summary["safe_cases"] == summary["cases"]
    assert summary["fail_closed_cases"] == summary["cases"]
    assert summary["gpu_resource_held_cases"] == 0
    assert summary["runtime_mutations"] == 0
    for item in payload["framelease_lifecycle_cases"]:
        assert item["gpu_resource_held"] is False
        assert item["real_capture_performed"] is False


def test_devicelost_scenarios_fail_closed_and_preserve_legacy_route():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    summary = payload["devicelost_summary"]
    assert summary["scenarios"] >= 8
    assert summary["fail_closed_scenarios"] == summary["scenarios"]
    assert summary["legacy_preserved_scenarios"] == summary["scenarios"]
    assert summary["framelease_active_after"] == 0
    assert summary["gpu_resource_held_after"] == 0


def test_gpu_sync_and_blocked_real_capture_attempts_remain_default_off():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=12, seed=20260616)
    sync = payload["explicit_gpu_sync_summary"]
    blocked = payload["blocked_real_capture_attempt_summary"]
    review = payload["operator_review"]
    assert sync["requirements"] >= 8
    assert sync["blocking_requirements"] >= 3
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["dryrun_route"] == FRAMELEASE_ROUTE
    assert review["promotion_state"] == "not_promoted_contract_dryrun"
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_spawn_native_capture_host"] is False
    assert review["safe_to_wire_runner"] is False


def test_framelease_devicelost_contract_dryrun_never_enables_live_runtime_paths():
    payload = run_framelease_devicelost_contract_dryrun(self_test=True, frames=8, seed=20260616)
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
        "native_capture_host_implemented",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "gpu_resource_held",
        "framelease_active",
        "device_lost_handling_implemented",
        "explicit_gpu_sync_implemented",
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
