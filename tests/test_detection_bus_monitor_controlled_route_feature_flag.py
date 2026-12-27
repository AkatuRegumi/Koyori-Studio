from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_controlled_route_feature_flag import (
    DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CONTRACT,
    build_detection_bus_monitor_controlled_route_feature_flag,
    check_detection_bus_monitor_controlled_route_feature_flag,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_controlled_route_feature_flag_default_enable_guards_and_rollback(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_controlled_route_feature_flag(
        plan=_plan(),
        project_root=tmp_path,
        project_name="controlled route feature flag test",
        output_dir=tmp_path / "runs",
    )

    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_CONTROLLED_ROUTE_CONTRACT
    assert payload["readiness_summary"] == {
        "ok": True,
        "stages": 6,
        "stage_count": 6,
        "checks": 19,
        "check_count": 19,
        "status": "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE",
    }
    assert payload["case_order"] == [
        "default_off",
        "enabled_after_readiness",
        "readiness_blocked",
        "test_mode_blocked",
        "rollback_disabled",
    ]
    assert payload["passed_case_count"] == payload["case_count"] == 5
    assert payload["passed_check_count"] == payload["check_count"] == 14
    assert payload["failed_cases"] == []
    assert payload["failed_checks"] == []
    assert payload["feature_flag_default"] is False
    assert payload["readiness_required"] is True
    assert payload["test_mode_required"] is True
    assert payload["rollback_supported"] is True
    assert payload["legacy_monitor_data_authoritative"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["authoritative_cutover_status"] == "BLOCKED_BY_DESIGN"
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_controlled_route_feature_flag(payload) == []

    cases = {case["case"]: case for case in payload["cases"]}
    default = cases["default_off"]["selection"]
    enabled = cases["enabled_after_readiness"]["selection"]
    readiness_blocked = cases["readiness_blocked"]["selection"]
    test_blocked = cases["test_mode_blocked"]["selection"]
    rollback = cases["rollback_disabled"]["selection"]

    assert default["route_applied"] is False
    assert default["route_source"] == "legacy_monitor"
    assert default["fallback_reason"] == "feature_flag_disabled"
    assert enabled["route_applied"] is True
    assert enabled["route_source"] == "detection_bus_shadow_route"
    assert enabled["selected_dst_node"] == "target_from_watcher"
    assert enabled["fallback_reason"] == ""
    assert readiness_blocked["route_applied"] is False
    assert readiness_blocked["fallback_reason"] == "readiness_gate_not_passed"
    assert test_blocked["route_applied"] is False
    assert test_blocked["fallback_reason"] == "test_mode_required"
    assert rollback["route_applied"] is False
    assert rollback["route_source"] == "legacy_monitor"
    assert rollback["rollback_supported"] is True

    for case in cases.values():
        assert case["ok"] is True
        assert case["actual_next_after_monitor"] == "target_from_watcher"
        assert case["legacy_action_target"]
        assert case["legacy_input_result"]["backend"] == "dry_run"
        assert case["projection_parity"]["passed"] == 22
        assert case["projection_parity"]["total"] == 22
        assert case["shadow_route_parity"]["passed"] == 13
        assert case["shadow_route_parity"]["total"] == 13
        assert case["selection"]["legacy_monitor_data_authoritative"] is True
        assert case["selection"]["action_target_consumes_detection_bus"] is False
        assert case["selection"]["authoritative_cutover"] is False


def test_controlled_route_report_detects_failed_rollback_contract(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_controlled_route_feature_flag(
        plan=_plan(),
        project_root=tmp_path,
        output_dir=tmp_path / "runs",
    )
    payload["rollback_supported"] = False
    errors = check_detection_bus_monitor_controlled_route_feature_flag(payload)
    assert "rollback must be supported" in errors
