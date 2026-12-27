from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_controlled_route_fault_injection import (
    CASE_CONTRACT,
    CONTRACT,
    JSON_NAME,
    SCHEMA,
    TXT_NAME,
    build_detection_bus_monitor_wait_event_controlled_route_fault_injection,
    check_detection_bus_monitor_wait_event_controlled_route_fault_injection,
    write_detection_bus_monitor_wait_event_controlled_route_fault_injection,
)

PROJECT = Path("examples/detection_bus_monitor_wait_event_controlled_route_fault_injection_demo.blueprint_v2.json")


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def _payload(tmp_path: Path):
    return build_detection_bus_monitor_wait_event_controlled_route_fault_injection(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event controlled route fault test",
        output_dir=tmp_path / "runs",
    )


def test_wait_event_controlled_route_fault_report_and_files(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    assert payload["ok"] is True
    assert payload["schema_version"] == SCHEMA
    assert payload["contract"] == CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 10
    assert payload["passed_check_count"] == payload["check_count"] == 22
    assert payload["fault_injection_test_only"] is True
    assert payload["fail_closed_to_legacy"] is True
    assert payload["route_budget_preserved_on_fault"] is True
    assert payload["legacy_monitor_data_authoritative"] is True
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload) == []
    json_path, txt_path = write_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload, tmp_path)
    assert json_path.name == JSON_NAME and txt_path.name == TXT_NAME
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Cases: 10/10" in text
    assert "Aggregate checks: 22/22" in text


def test_wait_event_controlled_route_faults_rollback_and_preserve_budget(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cases = {case["case"]: case for case in payload["cases"]}
    healthy = cases["healthy_control"]
    assert healthy["contract"] == CASE_CONTRACT
    assert healthy["selection"]["route_applied"] is True
    assert healthy["selection"]["commit_succeeded"] is True
    assert healthy["selection"]["route_budget_remaining_after"] == 0
    for name, case in cases.items():
        assert case["actual_next_after_monitor"] == "log_done"
        assert case["detection_bus_snapshot"]["claimed_event_count"] == 1
        assert case["detection_bus_snapshot"]["acked_event_count"] == 1
        assert case["selection"]["legacy_monitor_data_authoritative"] is True
        assert case["selection"]["action_target_consumes_detection_bus"] is False
        if name == "healthy_control":
            continue
        assert case["selection"]["route_applied"] is False
        assert case["selection"]["route_source"] == "legacy_monitor"
        assert case["selection"]["fallback_reason"]
        assert case["selection"]["route_budget_remaining_after"] == 1
        assert case["selection"]["route_budget_consumed"] == 0


def test_wait_event_controlled_route_commit_faults_clear_override(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cases = {case["case"]: case for case in payload["cases"]}
    commit_faults = {
        "pre_commit_exception",
        "selected_destination_invalidated",
        "route_budget_debit_exception",
        "route_identity_tampered",
        "controlled_selection_corrupted",
        "detection_bus_internal_exception",
        "post_selection_commit_exception",
    }
    for name in commit_faults:
        selection = cases[name]["selection"]
        assert selection["commit_attempted"] is True
        assert selection["commit_succeeded"] is False
        assert selection["rollback_performed"] is True
        assert selection["rollback_to_legacy"] is True
        assert selection["selected_dst_node"] == ""
        assert cases[name]["actual_next_after_monitor"] == "log_done"
    for name in {"projection_last_moment_drift", "ack_last_moment_drift"}:
        selection = cases[name]["selection"]
        assert selection["commit_attempted"] is False
        assert selection["rollback_performed"] is False
        assert selection["route_applied"] is False


def test_wait_event_controlled_route_fault_checker_fails_closed() -> None:
    payload = {
        "schema_version": "bad",
        "contract": "bad",
        "case_count": 10,
        "passed_case_count": 9,
        "failed_case_count": 1,
        "check_count": 22,
        "passed_check_count": 21,
        "failed_check_count": 1,
        "fault_injection_test_only": True,
        "fail_closed_to_legacy": True,
        "rollback_supported": True,
        "route_budget_preserved_on_fault": True,
        "legacy_monitor_data_authoritative": True,
        "action_target_consumes_detection_bus": False,
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "readiness_status": "bad",
        "errors": [],
    }
    assert check_detection_bus_monitor_wait_event_controlled_route_fault_injection(payload)
