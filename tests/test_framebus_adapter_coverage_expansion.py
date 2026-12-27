from __future__ import annotations

from automation_studio.framebus_adapter_coverage_expansion import (
    FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_CONTRACT,
    FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_SCHEMA,
    expanded_capture_service_requests,
    run_framebus_adapter_coverage_expansion,
    validate_framebus_adapter_coverage_expansion,
)


def test_framebus_adapter_coverage_expansion_self_test_validates():
    payload = run_framebus_adapter_coverage_expansion(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_framebus_adapter_coverage_expansion(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_SCHEMA
    assert payload["contract"] == FRAMEBUS_ADAPTER_COVERAGE_EXPANSION_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_adapter_coverage_expansion_verified"


def test_framebus_adapter_coverage_expands_surface_variants():
    payload = run_framebus_adapter_coverage_expansion(self_test=True, frames=12, seed=20260616)
    coverage = payload["coverage_summary"]
    surfaces = coverage["surface_counts"]
    assert coverage["safe_request_variants"] >= 12
    assert coverage["expanded_beyond_default_request_count"] is True
    for surface in ["watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"]:
        assert surface in surfaces
    for surface in ["node.color_match", "node.multicolor_match", "node.ocr_region", "node.yolo_region"]:
        assert surface in surfaces
    assert coverage["metadata_only"] is True
    assert coverage["duplicate_transform_specs_present"] is True


def test_framebus_adapter_coverage_routes_cleanly_and_saves_work():
    payload = run_framebus_adapter_coverage_expansion(self_test=True, frames=12, seed=20260616)
    parity = payload["parity_stats"]
    fallback = payload["fallback_stats"]
    stats = payload["coverage_stats"]
    savings = payload["savings"]
    assert parity["parity_mismatches"] == 0
    assert parity["parity_comparisons"] == parity["parity_matches"]
    assert fallback["fallback_legacy_requests"] == 0
    assert fallback["stale_replay_rejected"] is True
    assert fallback["negative_cases_passed"] == fallback["negative_cases"]
    assert stats["routed_requests"] == payload["frames"] * payload["coverage_summary"]["safe_request_variants"]
    assert stats["rgb_cache_hit_ratio"] > 0.0
    assert stats["transform_cache_hit_ratio"] > 0.0
    assert savings["avoided_capture_calls"] > 0
    assert savings["avoided_rgb_conversions"] > 0
    assert savings["avoided_transform_calls"] > 0


def test_framebus_adapter_coverage_blocks_unsafe_variants():
    payload = run_framebus_adapter_coverage_expansion(self_test=True, frames=6, seed=20260616)
    cases = {item["case_id"]: item for item in payload["negative_cases"]}
    for case_id in [
        "invalid_roi_blocked",
        "invalid_resize_blocked",
        "invalid_threshold_blocked",
        "fresh_frame_not_required_blocked",
        "legacy_fallback_policy_blocked",
        "coordinate_space_mismatch_blocked",
        "real_capture_flag_blocked",
        "real_input_flag_blocked",
        "runner_mutation_flag_blocked",
        "detection_bus_mutation_flag_blocked",
    ]:
        assert cases[case_id]["passed"] is True
        assert cases[case_id]["actual_ok"] is False


def test_framebus_adapter_coverage_requests_are_report_only_metadata():
    for request in expanded_capture_service_requests():
        data = request.to_dict()
        assert "payload" not in data
        assert data["route_policy"] == "prefer_framebus_shadow_no_legacy_fallback"
        assert data["require_fresh_frame"] is True
        assert data["allow_real_capture"] is False
        assert data["allow_real_input"] is False
        assert data["allow_runner_mutation"] is False
        assert data["allow_runtime_plan_mutation"] is False
        assert data["allow_detection_bus_mutation"] is False


def test_framebus_adapter_coverage_never_enables_runtime_paths():
    payload = run_framebus_adapter_coverage_expansion(self_test=True, frames=6, seed=20260616)
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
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
