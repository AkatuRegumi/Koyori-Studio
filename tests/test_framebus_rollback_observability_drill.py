from __future__ import annotations

from automation_studio.framebus_rollback_observability_drill import (
    FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_CONTRACT,
    FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_SCHEMA,
    LEGACY_ROUTE,
    LIMITED_ROUTE,
    run_framebus_rollback_observability_drill,
    validate_framebus_rollback_observability_drill,
)


def test_rollback_observability_drill_self_test_validates():
    payload = run_framebus_rollback_observability_drill(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_framebus_rollback_observability_drill(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_SCHEMA
    assert payload["contract"] == FRAMEBUS_ROLLBACK_OBSERVABILITY_DRILL_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_rollback_observability_drill_verified"


def test_rollback_observability_drill_consumes_config_gate_prerequisite():
    payload = run_framebus_rollback_observability_drill(self_test=True, frames=12, seed=20260616)
    prereq = payload["prerequisite_config_gate_summary"]
    assert prereq["config_gate_ok"] is True
    assert prereq["coverage_ok"] is True
    assert prereq["parity_mismatches"] == 0
    assert prereq["fallback_legacy_requests"] == 0
    assert prereq["blocked_attempt_failures"] == 0
    assert prereq["limited_opt_in_route_effective_route"] == LIMITED_ROUTE


def test_rollback_drills_keep_legacy_route_unchanged():
    payload = run_framebus_rollback_observability_drill(self_test=True, frames=12, seed=20260616)
    rollback = payload["rollback_summary"]
    assert rollback["drills"] >= 7
    assert rollback["rollback_required"] > 0
    assert rollback["rollback_successful"] == rollback["rollback_required"]
    assert rollback["rollback_failures"] == 0
    assert rollback["route_mutations"] == 0
    assert rollback["legacy_route_unchanged"] is True
    assert rollback["candidate_route_not_promoted"] is True
    for drill in payload["rollback_drills"]:
        assert drill["effective_route_after"] == LEGACY_ROUTE
        assert drill["legacy_route_unchanged"] is True
        assert drill["route_mutations"] == 0


def test_rollback_observability_has_diagnostics_and_cutover_reasons():
    payload = run_framebus_rollback_observability_drill(self_test=True, frames=12, seed=20260616)
    obs = payload["observability_summary"]
    cutover = payload["cutover_review"]
    assert obs["diagnostic_events"] == payload["rollback_summary"]["drills"]
    assert obs["warning_events"] >= 1
    assert obs["blocked_cutover_reason_count"] >= 8
    assert obs["all_events_have_operator_action"] is True
    assert obs["all_events_have_route_before_after"] is True
    assert obs["all_events_report_no_runtime_mutation"] is True
    assert cutover["promotion_state"] == "not_promoted_report_only_dryrun"
    assert cutover["rollback_route"] == LEGACY_ROUTE
    assert cutover["production_capture_route_enabled"] is False
    assert cutover["runner_hot_path_enabled"] is False
    assert cutover["live_dispatch_enabled"] is False
    assert cutover["real_capture_allowed"] is False
    assert cutover["real_input_allowed"] is False


def test_rollback_observability_never_enables_runtime_paths():
    payload = run_framebus_rollback_observability_drill(self_test=True, frames=6, seed=20260616)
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
