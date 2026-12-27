from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_controlled_route_fault_injection import (
    DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CONTRACT,
    build_detection_bus_monitor_multi_template_controlled_route_fault_injection,
    check_detection_bus_monitor_multi_template_controlled_route_fault_injection,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_multi_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_multi_template_controlled_route_fault_matrix_fails_closed(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_controlled_route_fault_injection(
        plan=_plan(), project_root=tmp_path, project_name="multi-template fault matrix",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MULTI_TEMPLATE_CONTROLLED_ROUTE_FAULT_CONTRACT
    assert payload["prerequisite_summary"] == {
        "ok": True, "cases": 5, "case_count": 5, "checks": 18, "check_count": 18,
    }
    assert payload["passed_case_count"] == payload["case_count"] == 9
    assert payload["passed_check_count"] == payload["check_count"] == 20
    assert payload["multi_template_identity_preserved"] is True
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["candidate_count"] == 3
    assert payload["fail_closed_to_legacy"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert check_detection_bus_monitor_multi_template_controlled_route_fault_injection(payload) == []

    cases = {case["case"]: case for case in payload["cases"]}
    assert cases["healthy_control"]["selection"]["route_applied"] is True
    assert cases["healthy_control"]["selection"]["route_source"] == "detection_bus_shadow_route"
    for name in (
        "ack_lost", "projection_parity_mismatch", "shadow_route_parity_mismatch",
        "event_expired_before_ack", "scope_changed_before_claim", "target_edge_missing",
        "target_edge_ambiguous", "bus_internal_exception",
    ):
        assert cases[name]["ok"] is True
        assert cases[name]["selection"]["route_applied"] is False
        assert cases[name]["selection"]["route_source"] == "legacy_monitor"
        assert cases[name]["selection"]["fallback_reason"]
    assert cases["target_edge_missing"]["actual_next_after_monitor"] == ""
    assert cases["target_edge_missing"]["legacy_action_target"] == {}
    assert cases["target_edge_ambiguous"]["actual_next_after_monitor"] == "target_from_watcher"
    assert cases["bus_internal_exception"]["monitor_record"]["detection_bus_query_exception"]


def test_multi_template_fault_checker_detects_identity_regression(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_controlled_route_fault_injection(
        plan=_plan(), project_root=tmp_path, output_dir=tmp_path / "runs",
    )
    payload["multi_template_identity_preserved"] = False
    assert "multi-template identity must remain preserved" in check_detection_bus_monitor_multi_template_controlled_route_fault_injection(payload)
