from automation_studio.framebus_shadow_dual_report import (
    run_framebus_shadow_dual_report,
    validate_framebus_shadow_dual_report,
)


def test_shadow_dual_report_validates_and_rolls_up_sections():
    payload = run_framebus_shadow_dual_report(self_test=True, frames=5)
    ok, errors = validate_framebus_shadow_dual_report(payload)
    assert ok, errors
    assert payload["legacy_shadow_path"]["parity_mismatches"] == 0
    assert payload["framebus_preflight_route"]["fallback_legacy_requests"] == 0
    assert payload["parity_matrix_summary"]["failed"] == 0
    assert payload["operator_summary"]["status"] == "READY_FOR_SHADOW_REVIEW_ONLY"


def test_shadow_dual_report_preserves_surface_counts_and_savings():
    payload = run_framebus_shadow_dual_report(self_test=True, frames=3)
    surfaces = payload["legacy_shadow_path"]["surfaces"]
    assert surfaces["watcher.template_match"] == 3
    assert surfaces["node.template_match"] == 3
    assert surfaces["node.wait_template"] == 3
    assert surfaces["monitor.template_match"] == 3
    savings = payload["savings_rollup"]
    assert savings["avoided_capture_calls"] > 0
    assert savings["avoided_rgb_conversions"] > 0
    assert savings["avoided_transform_calls"] > 0


def test_shadow_dual_report_preserves_safety_flags():
    payload = run_framebus_shadow_dual_report(self_test=True, frames=2)
    for key in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[key] is False


def test_shadow_dual_report_is_metadata_only_and_review_only():
    payload = run_framebus_shadow_dual_report(self_test=True, frames=1)
    text = str({
        "legacy": payload["legacy_shadow_path"],
        "framebus": payload["framebus_preflight_route"],
        "matrix": payload["parity_matrix_summary"],
    })
    assert "payload" not in text
    assert payload["operator_summary"]["do_not_wire_runner_yet"] is True
    assert payload["operator_summary"]["recommended_action"] == "review_shadow_dual_report_only"
