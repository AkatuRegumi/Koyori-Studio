from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_controlled_route_feature_flag import (
    CASE_CONTRACT,
    CONTRACT,
    JSON_NAME,
    SCHEMA,
    TXT_NAME,
    build_detection_bus_monitor_wait_event_controlled_route_feature_flag,
    check_detection_bus_monitor_wait_event_controlled_route_feature_flag,
    write_detection_bus_monitor_wait_event_controlled_route_feature_flag,
)

PROJECT = Path(
    "examples/detection_bus_monitor_wait_event_controlled_route_feature_flag_demo.blueprint_v2.json"
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def _payload(tmp_path: Path):
    return build_detection_bus_monitor_wait_event_controlled_route_feature_flag(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event controlled route feature flag test",
        output_dir=tmp_path / "runs",
    )


def test_wait_event_controlled_route_report_and_files(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    assert payload["ok"] is True
    assert payload["schema_version"] == SCHEMA
    assert payload["contract"] == CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 6
    assert payload["passed_check_count"] == payload["check_count"] == 20
    assert payload["feature_flag_default"] is False
    assert payload["default_route_budget"] == 1
    assert payload["single_route_budget_required"] is True
    assert payload["rollback_supported"] is True
    assert payload["legacy_monitor_data_authoritative"] is True
    assert payload["monitor_route_can_be_controlled_in_test_mode"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_wait_event_controlled_route_feature_flag(payload) == []

    json_path, txt_path = write_detection_bus_monitor_wait_event_controlled_route_feature_flag(
        payload, output_dir=tmp_path
    )
    assert json_path.name == JSON_NAME
    assert txt_path.name == TXT_NAME
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Cases: 6/6" in text
    assert "Aggregate checks: 20/20" in text
    assert "Single route budget: 1" in text


def test_wait_event_controlled_route_applies_only_after_all_gates(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cases = {case["case"]: case for case in payload["cases"]}
    enabled = cases["enabled_after_readiness"]
    selection = enabled["selection"]
    assert enabled["contract"] == CASE_CONTRACT
    assert selection["route_applied"] is True
    assert selection["route_source"] == "detection_bus_wait_event_shadow_route"
    assert selection["selected_edge_id"] == "e_monitor_done"
    assert selection["selected_dst_node"] == "log_done"
    assert selection["route_budget_remaining_before"] == 1
    assert selection["route_budget_consumed"] == 1
    assert selection["route_budget_remaining_after"] == 0
    assert enabled["actual_next_after_monitor"] == "log_done"
    assert enabled["projection_parity"]["passed"] == enabled["projection_parity"]["total"] == 20
    assert enabled["shadow_route_parity"]["passed"] == enabled["shadow_route_parity"]["total"] == 13
    assert enabled["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert enabled["detection_bus_snapshot"]["acked_event_count"] == 1


def test_wait_event_controlled_route_fallbacks_and_budget(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cases = {case["case"]: case for case in payload["cases"]}
    expected = {
        "default_off": "feature_flag_disabled",
        "readiness_blocked": "readiness_gate_not_passed",
        "test_mode_blocked": "test_mode_required",
        "budget_exhausted": "route_budget_exhausted",
        "rollback_disabled": "feature_flag_disabled",
    }
    for name, reason in expected.items():
        selection = cases[name]["selection"]
        assert selection["route_applied"] is False
        assert selection["route_source"] == "legacy_monitor"
        assert selection["fallback_to_legacy"] is True
        assert selection["fallback_reason"] == reason
        assert cases[name]["actual_next_after_monitor"] == "log_done"
    budget = cases["budget_exhausted"]["selection"]
    assert budget["route_budget_remaining_before"] == 0
    assert budget["route_budget_consumed"] == 0
    assert budget["route_budget_remaining_after"] == 0


def test_wait_event_controlled_route_checker_fails_closed() -> None:
    payload = {
        "schema_version": "bad",
        "contract": "bad",
        "case_count": 6,
        "passed_case_count": 5,
        "failed_case_count": 1,
        "check_count": 20,
        "passed_check_count": 19,
        "failed_check_count": 1,
        "feature_flag_default": False,
        "readiness_required": True,
        "test_mode_required": True,
        "dry_run_required": True,
        "single_route_budget_required": True,
        "default_route_budget": 1,
        "rollback_supported": True,
        "legacy_monitor_data_authoritative": True,
        "monitor_route_can_be_controlled_in_test_mode": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "cases": [],
        "errors": [],
    }
    assert check_detection_bus_monitor_wait_event_controlled_route_feature_flag(
        deepcopy(payload)
    )
