from __future__ import annotations

from automation_studio.framebus_limited_opt_in_config_gate import (
    FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_CONTRACT,
    FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_SCHEMA,
    run_framebus_limited_opt_in_config_gate,
    validate_framebus_limited_opt_in_config_gate,
)


def test_limited_opt_in_config_gate_self_test_validates():
    payload = run_framebus_limited_opt_in_config_gate(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_framebus_limited_opt_in_config_gate(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_SCHEMA
    assert payload["contract"] == FRAMEBUS_LIMITED_OPT_IN_CONFIG_GATE_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_limited_opt_in_config_gate_verified"


def test_limited_opt_in_config_gate_consumes_clean_coverage_prerequisite():
    payload = run_framebus_limited_opt_in_config_gate(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_coverage_summary"]
    assert prereq["coverage_ok"] is True
    assert prereq["safe_request_variants"] >= 12
    assert prereq["existing_surface_count"] >= 8
    assert prereq["parity_mismatches"] == 0
    assert prereq["fallback_legacy_requests"] == 0
    assert prereq["negative_cases_all_passed"] is True
    assert prereq["capture_savings_positive"] is True
    assert prereq["rgb_savings_positive"] is True
    assert prereq["transform_savings_positive"] is True


def test_limited_opt_in_config_gate_accepts_only_safe_preview_modes():
    payload = run_framebus_limited_opt_in_config_gate(self_test=True, frames=12, seed=20260616)
    safe = {item["mode"]: item for item in payload["safe_config_results"]}
    assert safe["default_off"]["accepted"] is True
    assert safe["default_off"]["effective_route"] == "legacy_capture_service_unchanged"
    assert safe["shadow_report_only"]["accepted"] is True
    assert safe["limited_opt_in_route_dryrun"]["accepted"] is True
    assert safe["limited_opt_in_route_dryrun"]["effective_route"] == "framebus_limited_opt_in_shadow_route_dryrun"
    assert safe["rollback_preview"]["accepted"] is True
    assert safe["rollback_preview"]["effective_route"] == "legacy_capture_service_unchanged"
    preview = payload["dryrun_route_preview"]
    assert preview["route_activation_scope"] == "metadata_only_config_gate_preview"
    assert preview["production_capture_route_enabled"] is False
    assert preview["runner_hot_path_enabled"] is False
    assert preview["live_dispatch_enabled"] is False


def test_limited_opt_in_config_gate_blocks_unsafe_config_attempts():
    payload = run_framebus_limited_opt_in_config_gate(self_test=True, frames=6, seed=20260616)
    blocked = {item["mode"]: item for item in payload["blocked_config_results"]}
    for mode in [
        "blocked_report_only_false",
        "blocked_dry_run_false",
        "blocked_production_capture_route",
        "blocked_real_capture",
        "blocked_real_input",
        "blocked_runner_hot_path",
        "blocked_live_dispatch",
        "blocked_runtime_semantics_change",
        "blocked_runtime_plan_change",
        "blocked_detection_bus_change",
    ]:
        assert blocked[mode]["accepted"] is False
        assert blocked[mode]["blocked_reasons"], mode
    summary = payload["config_gate_summary"]
    assert summary["blocked_attempts"] == summary["blocked_attempts_successfully_blocked"]
    assert summary["blocked_attempt_failures"] == 0


def test_limited_opt_in_config_gate_never_enables_runtime_paths():
    payload = run_framebus_limited_opt_in_config_gate(self_test=True, frames=6, seed=20260616)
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
