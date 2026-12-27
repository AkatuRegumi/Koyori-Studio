from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_shadow_route_safety import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_TXT,
    build_detection_bus_monitor_wait_event_shadow_route_safety,
    check_detection_bus_monitor_wait_event_shadow_route_safety,
    write_detection_bus_monitor_wait_event_shadow_route_safety,
)

PROJECT = Path(
    "examples/detection_bus_monitor_wait_event_shadow_route_safety_demo.blueprint_v2.json"
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def _payload(tmp_path: Path):
    return build_detection_bus_monitor_wait_event_shadow_route_safety(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event shadow route safety test",
        output_dir=tmp_path / "runs",
    )


def test_wait_event_shadow_route_safety_report_and_files(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 11
    assert payload["passed_check_count"] == payload["check_count"] == 20
    assert payload["shadow_route_read_only"] is True
    assert payload["shadow_route_authoritative"] is False
    assert payload["shadow_route_applied"] is False
    assert payload["safety_gate_runtime_applied"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert (
        payload["readiness_status"]
        == "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_PROMOTION_READINESS_GATE"
    )
    assert check_detection_bus_monitor_wait_event_shadow_route_safety(payload) == []

    json_path, txt_path = write_detection_bus_monitor_wait_event_shadow_route_safety(
        payload, output_dir=tmp_path
    )
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_SHADOW_ROUTE_SAFETY_TXT
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Cases: 11/11" in text
    assert "Aggregate checks: 20/20" in text
    assert "route_identity_mismatch" in text


def test_wait_event_shadow_route_safety_blocks_every_negative_case(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    cases = {item["case"]: item for item in payload["cases"]}
    assert cases["healthy_event_route"]["safety_gate_allowed"] is True
    for name in (
        "feature_flag_default_off",
        "legacy_timeout_route",
        "projection_parity_failure",
        "ack_internal_failure",
        "scope_drift",
        "state_drift",
        "ttl_expired",
        "missing_event_edge",
        "ambiguous_event_edges",
        "route_identity_mismatch",
    ):
        assert cases[name]["ok"] is True
        assert cases[name]["safety_gate_allowed"] is False
        assert cases[name]["shadow_route_decision"].get("route_applied", False) is False

    assert cases["missing_event_edge"]["safety_gate_block_reason"] == "no_enabled_event_edge"
    assert cases["ambiguous_event_edges"]["safety_gate_block_reason"] == "ambiguous_event_edges"
    assert cases["route_identity_mismatch"]["safety_gate_block_reason"] == "route_identity_mismatch"
    assert cases["route_identity_mismatch"]["shadow_route_parity"]["matched"] is False


def test_wait_event_shadow_route_safety_is_report_only(tmp_path: Path) -> None:
    payload = _payload(tmp_path)
    for case in payload["cases"]:
        assert case["action_target_created"] is False
        assert case["input_executed"] is False
    broken = dict(payload)
    broken["safety_gate_runtime_applied"] = True
    broken["controlled_route_enabled"] = True
    assert check_detection_bus_monitor_wait_event_shadow_route_safety(broken)
