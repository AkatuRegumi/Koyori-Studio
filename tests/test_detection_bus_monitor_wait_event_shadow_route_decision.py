from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_decision import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY,
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_TXT,
    build_detection_bus_monitor_wait_event_shadow_route_decision,
    check_detection_bus_monitor_wait_event_shadow_route_decision,
    write_detection_bus_monitor_wait_event_shadow_route_decision,
)

PROJECT = Path(
    "examples/detection_bus_monitor_wait_event_shadow_route_decision_demo.blueprint_v2.json"
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def test_wait_event_shadow_route_report_and_files(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_shadow_route_decision(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event shadow route test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_PARITY
    assert payload["passed_case_count"] == payload["case_count"] == 3
    assert payload["passed_check_count"] == payload["check_count"] == 25
    parity = payload["healthy_shadow_route_parity"]
    assert parity["matched"] is True
    assert parity["passed"] == parity["total"] == 13
    shadow = payload["healthy_shadow_route_decision"]
    legacy = payload["healthy_legacy_route_decision"]
    assert shadow["selected_edge_id"] == legacy["selected_edge_id"] == "e_monitor_done"
    assert shadow["selected_dst_node"] == legacy["selected_dst_node"] == "log_done"
    assert shadow["read_only"] is True
    assert shadow["authoritative"] is False
    assert shadow["route_applied"] is False
    assert payload["feature_flag_default"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_shadow_decision"] is False
    assert payload["action_target_consumes_shadow_decision"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert payload["readiness_status"] == "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_MATRIX"
    assert check_detection_bus_monitor_wait_event_shadow_route_decision(payload) == []

    json_path, txt_path = write_detection_bus_monitor_wait_event_shadow_route_decision(
        payload, output_dir=tmp_path
    )
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_TXT
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Cases: 3/3" in text
    assert "Aggregate checks: 25/25" in text
    assert "Shadow route parity: 13/13" in text


def test_wait_event_shadow_route_timeout_is_fail_closed(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_shadow_route_decision(
        plan=_plan(), project_root=PROJECT.parent, project_path=PROJECT, output_dir=tmp_path
    )
    cases = {item["case"]: item for item in payload["cases"]}
    timeout = cases["legacy_timeout_blocks_shadow_route"]
    assert timeout["ok"] is True
    record = timeout["record"]
    assert record["ack_succeeded"] is False
    assert record["shadow_route_decision"] == {}
    assert record["shadow_route_skip_reason"] == "guarded_ack_not_succeeded"
    assert record["legacy_route_decision"]["selected_edge_id"] == "e_monitor_safe"
    assert record["legacy_route_decision"]["selected_dst_node"] == "log_safe"
    assert record["release_succeeded"] is True


def test_wait_event_shadow_route_output_is_structurally_isolated(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_shadow_route_decision(
        plan=_plan(), project_root=PROJECT.parent, project_path=PROJECT, output_dir=tmp_path
    )
    shadow = payload["healthy_shadow_route_decision"]
    legacy = payload["healthy_legacy_route_decision"]
    assert shadow is not legacy
    assert shadow["selected_edge"] is not legacy["selected_edge"]
    broken = deepcopy(payload)
    broken["shadow_route_applied"] = True
    broken["monitor_routes_from_shadow_decision"] = True
    broken["action_target_consumes_shadow_decision"] = True
    assert check_detection_bus_monitor_wait_event_shadow_route_decision(broken)
