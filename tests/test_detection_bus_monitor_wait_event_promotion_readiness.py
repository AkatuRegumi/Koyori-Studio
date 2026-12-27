from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_promotion_readiness import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_TXT,
    build_detection_bus_monitor_wait_event_promotion_readiness,
    check_detection_bus_monitor_wait_event_promotion_readiness,
    write_detection_bus_monitor_wait_event_promotion_readiness,
)

PROJECT = Path("examples/detection_bus_monitor_wait_event_promotion_readiness_demo.blueprint_v2.json")


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def _payload(tmp_path: Path):
    return build_detection_bus_monitor_wait_event_promotion_readiness(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event promotion readiness test",
        output_dir=tmp_path / "runs",
    )


def test_wait_event_promotion_readiness_report_and_files(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_CONTRACT
    assert payload["passed_stage_count"] == payload["stage_count"] == 6
    assert payload["passed_gate_check_count"] == payload["gate_check_count"] == 25
    assert payload["ready_for_controlled_route_prototype"] is True
    assert payload["promotion_status"] == "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE"
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["authoritative_cutover_status"] == "BLOCKED_BY_DESIGN"
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["shadow_route_applied"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_wait_event_promotion_readiness(payload) == []

    json_path, txt_path = write_detection_bus_monitor_wait_event_promotion_readiness(
        payload, output_dir=tmp_path
    )
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_PROMOTION_READINESS_TXT
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Stages: 6/6" in text
    assert "Gate checks: 25/25" in text
    assert "READY_FOR_WAIT_EVENT_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE" in text


def test_wait_event_promotion_readiness_contains_all_evidence(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    assert payload["stage_order"] == [
        "producer_publish",
        "dynamic_query_claim",
        "result_projection",
        "guarded_ack",
        "shadow_route_decision",
        "shadow_route_safety",
    ]
    stages = payload["stages"]
    assert stages["producer_publish"]["evidence"]["passed"] == 10
    assert stages["dynamic_query_claim"]["evidence"]["passed_cases"] == 14
    assert stages["result_projection"]["evidence"]["parity"]["passed"] == 20
    assert stages["guarded_ack"]["evidence"]["eligibility"]["passed"] == 16
    assert stages["shadow_route_decision"]["evidence"]["parity"]["passed"] == 13
    assert stages["shadow_route_safety"]["evidence"]["passed_cases"] == 11
    assert stages["shadow_route_safety"]["evidence"]["healthy_gate"] is True


def test_wait_event_promotion_readiness_fails_closed() -> None:
    payload = {
        "schema_version": "bad",
        "contract": "bad",
        "stage_contract": "bad",
        "stage_count": 6,
        "passed_stage_count": 5,
        "failed_stage_count": 1,
        "gate_check_count": 25,
        "passed_gate_check_count": 24,
        "failed_gate_check_count": 1,
        "failed_gate_checks": ["shadow_route_never_applied"],
        "ready_for_controlled_route_prototype": False,
        "promotion_status": "NOT_READY",
        "ready_for_authoritative_cutover": False,
        "authoritative_cutover_status": "BLOCKED_BY_DESIGN",
        "authoritative_cutover_blockers": ["blocked"],
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "shadow_route_applied": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "stages": {},
        "errors": [],
    }
    errors = check_detection_bus_monitor_wait_event_promotion_readiness(deepcopy(payload))
    assert errors
