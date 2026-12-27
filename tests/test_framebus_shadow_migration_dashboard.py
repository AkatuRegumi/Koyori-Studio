from __future__ import annotations

from automation_studio.framebus_shadow_migration_dashboard import (
    FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_CONTRACT,
    FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_SCHEMA,
    run_framebus_shadow_migration_dashboard,
    validate_framebus_shadow_migration_dashboard,
)


def test_framebus_shadow_migration_dashboard_self_test_validates():
    payload = run_framebus_shadow_migration_dashboard(self_test=True, frames=5)
    ok, errors = validate_framebus_shadow_migration_dashboard(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_SCHEMA
    assert payload["contract"] == FRAMEBUS_SHADOW_MIGRATION_DASHBOARD_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["dashboard"]["operator_status"] == "READY_FOR_MIGRATION_DASHBOARD_REVIEW_ONLY"
    assert payload["terminal_reason"] == "framebus_shadow_migration_dashboard_verified"


def test_framebus_shadow_migration_dashboard_toggle_matrix_is_safe():
    payload = run_framebus_shadow_migration_dashboard(self_test=True, frames=3)
    toggles = {item["mode"]: item for item in payload["migration_toggle_previews"]}
    assert toggles["default_off"]["effective_mode"] == "legacy_unchanged"
    assert toggles["shadow_report_only"]["effective_mode"] == "shadow_report_only"
    assert toggles["rollback_preview"]["effective_mode"] == "legacy_unchanged"
    assert toggles["blocked_production_capture_route"]["accepted"] is False
    assert toggles["blocked_runner_hot_path"]["accepted"] is False
    assert toggles["blocked_live_dispatch"]["accepted"] is False
    assert payload["blocked_toggle_count"] == 3


def test_framebus_shadow_migration_dashboard_reuses_parity_and_savings():
    payload = run_framebus_shadow_migration_dashboard(self_test=True, frames=5)
    summary = payload["dual_report_summary"]
    savings = payload["dashboard"]["savings"]
    assert summary["parity_mismatches"] == 0
    assert summary["matrix_failed"] == 0
    assert summary["fallback_legacy_requests"] == 0
    assert savings["avoided_capture_calls"] > 0
    assert savings["avoided_rgb_conversions"] > 0
    assert savings["avoided_transform_calls"] > 0


def test_framebus_shadow_migration_dashboard_never_enables_runtime_paths():
    payload = run_framebus_shadow_migration_dashboard(self_test=True, frames=2)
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
