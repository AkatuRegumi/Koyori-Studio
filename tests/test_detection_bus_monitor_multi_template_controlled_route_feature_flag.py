from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_controlled_route_feature_flag import (
    CONTRACT,
    build_detection_bus_monitor_multi_template_controlled_route_feature_flag,
    check_detection_bus_monitor_multi_template_controlled_route_feature_flag,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_multi_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_multi_template_controlled_route_default_guards_and_rollback(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_controlled_route_feature_flag(
        plan=_plan(), project_root=tmp_path, project_name="multi template controlled route",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == CONTRACT
    assert payload["readiness_summary"]["checks"] == payload["readiness_summary"]["check_count"] == 28
    assert payload["passed_case_count"] == payload["case_count"] == 5
    assert payload["passed_check_count"] == payload["check_count"] == 18
    assert payload["multi_template_identity_preserved"] is True
    assert payload["feature_flag_default"] is False
    assert payload["rollback_supported"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert check_detection_bus_monitor_multi_template_controlled_route_feature_flag(payload) == []

    cases = {case["case"]: case for case in payload["cases"]}
    assert cases["default_off"]["selection"]["fallback_reason"] == "feature_flag_disabled"
    assert cases["enabled_after_readiness"]["selection"]["route_applied"] is True
    assert cases["enabled_after_readiness"]["selection"]["route_source"] == "detection_bus_shadow_route"
    assert cases["readiness_blocked"]["selection"]["fallback_reason"] == "readiness_gate_not_passed"
    assert cases["test_mode_blocked"]["selection"]["fallback_reason"] == "test_mode_required"
    assert cases["rollback_disabled"]["selection"]["route_source"] == "legacy_monitor"
    for case in cases.values():
        assert case["ok"] is True
        assert case["actual_next_after_monitor"] == "target_from_watcher"
        assert case["projection"]["projection_variant"] == "multi_template"
        assert case["projection"]["matched_template"] == "target_button"
        assert case["projection"]["matched_index"] == 1
        assert case["projection_parity"]["passed"] == case["projection_parity"]["total"] == 28
        assert case["shadow_route_parity"]["passed"] == case["shadow_route_parity"]["total"] == 13
        assert case["legacy_input_result"]["backend"] == "dry_run"


def test_multi_template_controlled_route_validation_detects_identity_regression(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_controlled_route_feature_flag(
        plan=_plan(), project_root=tmp_path, output_dir=tmp_path / "runs",
    )
    payload["multi_template_identity_preserved"] = False
    assert "multi-template identity must be preserved" in check_detection_bus_monitor_multi_template_controlled_route_feature_flag(payload)
