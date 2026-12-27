from __future__ import annotations

from automation_studio.capture_backend_v2_profiler_skeleton_bridge import (
    CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_CONTRACT,
    CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_SCHEMA,
    SKELETON_ROUTE,
    run_capture_backend_v2_profiler_skeleton_bridge,
    validate_capture_backend_v2_profiler_skeleton_bridge,
)
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE


def test_capture_backend_v2_profiler_skeleton_bridge_self_test_validates():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_capture_backend_v2_profiler_skeleton_bridge(payload)
    assert ok, errors
    assert payload["schema_version"] == CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_SCHEMA
    assert payload["contract"] == CAPTURE_BACKEND_V2_PROFILER_SKELETON_BRIDGE_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "capture_backend_v2_profiler_skeleton_bridge_verified"


def test_capture_backend_v2_profiler_skeleton_bridge_consumes_preflight_prerequisite():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_real_capture_diff_preflight_summary"]
    assert prereq["preflight_ok"] is True
    assert prereq["diff_mismatches"] == 0
    assert prereq["real_capture_performed"] is False
    assert prereq["native_capture_host_spawned"] is False
    assert prereq["gpu_resource_held"] is False
    assert prereq["blocked_failures"] == 0
    assert prereq["safe_to_enable_real_capture"] is False


def test_capture_backend_v2_profiler_skeleton_bridge_declares_disabled_skeleton_components():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=12, seed=20260616)
    summary = payload["skeleton_component_summary"]
    assert summary["components"] >= 6
    assert summary["enabled_components"] == 0
    assert summary["runtime_mutations"] == 0
    component_ids = {item["component_id"] for item in payload["skeleton_components"]}
    assert "capture_backend_v2_bridge" in component_ids
    assert "capture_backend_v2_profiler" in component_ids
    assert "native_capture_host_ipc_client" in component_ids
    assert "framelease_ledger" in component_ids
    assert "devicelost_fail_closed_policy" in component_ids


def test_capture_backend_v2_profiler_skeleton_bridge_profiler_is_synthetic_only():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=12, seed=20260616)
    profiler = payload["profiler_summary"]
    assert profiler["profiler_fields"] >= 12
    assert profiler["profiler_samples"] >= 1
    assert profiler["synthetic_samples"] == profiler["profiler_samples"]
    assert profiler["real_capture_samples"] == 0
    assert profiler["gpu_resource_held_samples"] == 0
    assert profiler["unsafe_promotions"] == 0
    fields = {item["field"] for item in payload["profiler_field_manifest"]}
    for expected in ["capture_latency_ms", "copy_latency_ms", "frame_age_ms", "device_generation", "lease_state", "safe_to_promote"]:
        assert expected in fields


def test_capture_backend_v2_profiler_skeleton_bridge_blocks_real_capture_and_runner_cutover():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=12, seed=20260616)
    readiness = payload["bridge_readiness_summary"]
    blocked = payload["blocked_bridge_attempt_summary"]
    review = payload["operator_review"]
    assert readiness["requirements"] >= 8
    assert readiness["ready_requirements"] == 0
    assert readiness["real_capture_blocked_by_requirements"] is True
    assert blocked["blocked_attempts"] >= 8
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert blocked["skeleton_route"] == SKELETON_ROUTE
    assert review["operator_status"] == "READY_FOR_CAPTURE_BACKEND_V2_PROFILER_SKELETON_REVIEW_ONLY"
    assert review["promotion_state"] == "not_promoted_skeleton_report_only"
    assert review["safe_to_enable_real_capture"] is False
    assert review["safe_to_spawn_native_capture_host"] is False
    assert review["safe_to_wire_runner"] is False


def test_capture_backend_v2_profiler_skeleton_bridge_never_enables_live_runtime_paths():
    payload = run_capture_backend_v2_profiler_skeleton_bridge(self_test=True, frames=6, seed=20260616)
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
