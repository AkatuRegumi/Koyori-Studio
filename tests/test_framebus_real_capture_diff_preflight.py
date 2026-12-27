from __future__ import annotations

from automation_studio.framebus_real_capture_diff_preflight import (
    FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT,
    FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_SCHEMA,
    LEGACY_ROUTE,
    PREFLIGHT_ROUTE,
    run_framebus_real_capture_diff_preflight,
    validate_framebus_real_capture_diff_preflight,
)


def test_real_capture_diff_preflight_self_test_validates():
    payload = run_framebus_real_capture_diff_preflight(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_framebus_real_capture_diff_preflight(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_SCHEMA
    assert payload["contract"] == FRAMEBUS_REAL_CAPTURE_DIFF_PREFLIGHT_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_real_capture_diff_report_preflight_verified"


def test_real_capture_diff_preflight_consumes_rollback_prerequisite():
    payload = run_framebus_real_capture_diff_preflight(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_rollback_summary"]
    assert prereq["rollback_ok"] is True
    assert prereq["rollback_failures"] == 0
    assert prereq["route_mutations"] == 0
    assert prereq["legacy_route_unchanged"] is True
    assert prereq["candidate_route_not_promoted"] is True
    assert prereq["rollback_route"] == LEGACY_ROUTE


def test_real_capture_diff_preflight_declares_disabled_candidate_backends_and_fields():
    payload = run_framebus_real_capture_diff_preflight(self_test=True, frames=12, seed=20260616)
    diff = payload["diff_summary"]
    assert diff["candidate_backends"] >= 4
    assert diff["disabled_candidate_backends"] == diff["candidate_backends"]
    assert diff["diff_fields"] >= 12
    assert diff["diff_cases"] >= 1
    assert diff["metadata_equivalent_cases"] == diff["diff_cases"]
    assert diff["diff_mismatches"] == 0
    assert diff["real_capture_performed"] is False
    assert diff["native_capture_host_spawned"] is False
    assert diff["gpu_resource_held"] is False
    backend_ids = {item["backend_id"] for item in payload["candidate_backends"]}
    assert "wgc_d3d11_window_candidate" in backend_ids
    assert "dxgi_output_duplication_candidate" in backend_ids
    assert "mss_fallback_candidate" in backend_ids


def test_real_capture_diff_preflight_blocks_live_attempts_and_review_only():
    payload = run_framebus_real_capture_diff_preflight(self_test=True, frames=12, seed=20260616)
    blocked = payload["blocked_live_attempt_summary"]
    review = payload["operator_review"]
    assert blocked["blocked_attempts"] >= 8
    assert blocked["blocked_successes"] == blocked["blocked_attempts"]
    assert blocked["blocked_failures"] == 0
    assert blocked["effective_route_after_all_blocks"] == LEGACY_ROUTE
    assert review["operator_status"] == "READY_FOR_REAL_CAPTURE_DIFF_PREFLIGHT_REVIEW_ONLY"
    assert review["candidate_route"] == PREFLIGHT_ROUTE
    assert review["promotion_state"] == "not_promoted_report_only_dryrun"
    assert review["safe_to_enable_real_capture"] is False
    assert review["requires_future_framelease"] is True
    assert review["requires_future_devicelost_fail_closed"] is True
    assert review["requires_future_explicit_gpu_sync"] is True


def test_real_capture_diff_preflight_never_enables_runtime_or_live_paths():
    payload = run_framebus_real_capture_diff_preflight(self_test=True, frames=6, seed=20260616)
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "continuous_real_capture",
        "native_capture_host_spawned",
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
