from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_projection import (
    WAIT_EVENT_PROJECTION_CONTRACT,
    WAIT_EVENT_PROJECTION_PARITY_CONTRACT,
    WAIT_EVENT_PROJECTION_SCHEMA,
)
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_result_projection import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_TXT,
    build_detection_bus_monitor_wait_event_result_projection,
    check_detection_bus_monitor_wait_event_result_projection,
    write_detection_bus_monitor_wait_event_result_projection,
)


PROJECT = Path("examples/detection_bus_monitor_wait_event_result_projection_demo.blueprint_v2.json")


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def test_wait_event_read_only_projection_report_and_files(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_result_projection(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        project_name="wait event projection test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_CONTRACT
    assert payload["projection_contract"] == WAIT_EVENT_PROJECTION_CONTRACT
    assert payload["parity_contract"] == WAIT_EVENT_PROJECTION_PARITY_CONTRACT
    assert payload["passed_check_count"] == payload["check_count"] == 20
    assert payload["failed_checks"] == []
    assert payload["feature_flag_default"] is False
    assert payload["projection_requires_explicit_flag"] is True
    assert payload["dynamic_query_claim_enabled"] is True
    assert payload["monitor_result_projection_enabled"] is True
    assert payload["projection_read_only"] is True
    assert payload["projection_authoritative"] is False
    assert payload["projection_isolated_from_legacy"] is True
    assert payload["legacy_writeback_enabled"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["legacy_monitor_outcome"] == "timeout"
    assert payload["monitor_routes_from_projection"] is False
    assert payload["action_target_consumes_projection"] is False
    assert payload["ack_enabled"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert payload["readiness_status"] == "READY_FOR_WAIT_EVENT_GUARDED_ACK_PROTOTYPE"
    assert check_detection_bus_monitor_wait_event_result_projection(payload) == []

    projection = payload["projected_monitor_result"]
    assert projection["schema_version"] == WAIT_EVENT_PROJECTION_SCHEMA
    assert projection["projection_contract"] == WAIT_EVENT_PROJECTION_CONTRACT
    assert projection["read_only"] is True
    assert projection["authoritative"] is False
    assert projection["routing_enabled"] is False
    assert projection["legacy_writeback_enabled"] is False
    assert projection["action_target_consumption_enabled"] is False
    assert projection["claimed"] is True
    assert projection["acked"] is False
    assert projection["ack_attempted"] is False

    parity = payload["projection_parity"]
    assert parity["contract"] == WAIT_EVENT_PROJECTION_PARITY_CONTRACT
    assert parity["matched"] is True
    assert parity["passed"] == parity["total"] == 20
    assert parity["failed_fields"] == []

    snapshot = payload["detection_bus_snapshot"]
    assert snapshot["claimed_event_count"] == 0
    assert snapshot["released_claim_count"] == 1
    assert snapshot["acked_event_count"] == 0
    assert "log_safe" in payload["visited"]
    assert "target_from_watcher" not in payload["visited"]

    json_path, txt_path = write_detection_bus_monitor_wait_event_result_projection(
        payload, output_dir=tmp_path
    )
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_PROJECTION_TXT
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Checks: 20/20" in text
    assert "READY_FOR_WAIT_EVENT_GUARDED_ACK_PROTOTYPE" in text


def test_wait_event_projection_is_detached_and_never_writes_legacy(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_result_projection(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        output_dir=tmp_path,
    )
    projection = payload["projected_monitor_result"]
    legacy = payload["legacy_source_result"]
    monitor = payload["legacy_monitor_output"]

    original_legacy_point = deepcopy(legacy.get("point"))
    original_legacy_box = deepcopy(legacy.get("box"))
    projection.setdefault("point", {})["x"] = -999
    projection.setdefault("box", {})["left"] = -999

    assert legacy.get("point") == original_legacy_point
    assert legacy.get("box") == original_legacy_box
    assert not monitor.get("result")
    assert "projected_monitor_result" not in legacy
    assert "detection_bus_v2_monitor_wait_event_projection" not in legacy
    assert payload["legacy_monitor_outcome"] == "timeout"
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 0


def test_wait_event_projection_check_fails_closed() -> None:
    payload = build_detection_bus_monitor_wait_event_result_projection(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        output_dir=Path("runs/latest/test_wait_event_projection_check"),
    )
    broken = deepcopy(payload)
    broken["projection_authoritative"] = True
    broken["legacy_writeback_enabled"] = True
    broken["monitor_routes_from_projection"] = True
    broken["ack_enabled"] = True
    errors = check_detection_bus_monitor_wait_event_result_projection(broken)
    assert any("non-authoritative" in item for item in errors)
    assert any("legacy writeback" in item for item in errors)
    assert any("must not route" in item for item in errors)
    assert any("ack must remain disabled" in item for item in errors)
