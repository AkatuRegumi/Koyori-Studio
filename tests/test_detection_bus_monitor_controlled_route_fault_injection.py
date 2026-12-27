from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_controlled_route_fault_injection import (
    DETECTION_BUS_CONTROLLED_ROUTE_FAULT_CONTRACT,
    build_detection_bus_monitor_controlled_route_fault_injection,
    check_detection_bus_monitor_controlled_route_fault_injection,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_controlled_route_fault_injection_matrix_fails_closed(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_controlled_route_fault_injection(
        plan=_plan(),
        project_root=tmp_path,
        project_name="controlled route fault injection test",
        output_dir=tmp_path / "runs",
    )

    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_CONTROLLED_ROUTE_FAULT_CONTRACT
    assert payload["prerequisite_summary"] == {
        "ok": True,
        "cases": 5,
        "case_count": 5,
        "checks": 14,
        "check_count": 14,
    }
    assert payload["case_order"] == [
        "healthy_control",
        "ack_lost",
        "projection_parity_mismatch",
        "shadow_route_parity_mismatch",
        "event_expired_before_ack",
        "scope_changed_before_claim",
        "target_edge_missing",
        "target_edge_ambiguous",
        "bus_internal_exception",
    ]
    assert payload["passed_case_count"] == payload["case_count"] == 9
    assert payload["passed_check_count"] == payload["check_count"] == 16
    assert payload["failed_cases"] == []
    assert payload["failed_checks"] == []
    assert payload["fault_injection_test_only"] is True
    assert payload["fail_closed_to_legacy"] is True
    assert payload["legacy_monitor_data_authoritative"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_controlled_route_fault_injection(payload) == []

    cases = {case["case"]: case for case in payload["cases"]}
    healthy = cases["healthy_control"]
    assert healthy["selection"]["route_applied"] is True
    assert healthy["selection"]["route_source"] == "detection_bus_shadow_route"

    expected_reasons = {
        "ack_lost": "ack_not_succeeded",
        "projection_parity_mismatch": "projection_parity_mismatch",
        "shadow_route_parity_mismatch": "shadow_route_parity_mismatch",
        "event_expired_before_ack": "ack_not_succeeded",
        "scope_changed_before_claim": "ack_not_succeeded",
        "target_edge_missing": "shadow_route_unavailable",
        "target_edge_ambiguous": "shadow_route_ambiguous",
        "bus_internal_exception": "ack_not_succeeded",
    }
    for name, reason in expected_reasons.items():
        case = cases[name]
        assert case["ok"] is True
        assert case["selection"]["route_applied"] is False
        assert case["selection"]["route_source"] == "legacy_monitor"
        assert case["selection"]["fallback_reason"] == reason
        assert case["selection"]["legacy_monitor_data_authoritative"] is True
        assert case["selection"]["action_target_consumes_detection_bus"] is False

    assert cases["target_edge_missing"]["actual_next_after_monitor"] == ""
    assert cases["target_edge_missing"]["legacy_action_target"] == {}
    assert cases["target_edge_ambiguous"]["actual_next_after_monitor"] == "target_from_watcher"
    assert cases["bus_internal_exception"]["monitor_record"]["detection_bus_query_exception"]


def test_controlled_route_fault_checker_detects_fail_open_contract(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_controlled_route_fault_injection(
        plan=_plan(),
        project_root=tmp_path,
        output_dir=tmp_path / "runs",
    )
    payload["fail_closed_to_legacy"] = False
    errors = check_detection_bus_monitor_controlled_route_fault_injection(payload)
    assert "fault injection must fail closed to legacy routing" in errors
