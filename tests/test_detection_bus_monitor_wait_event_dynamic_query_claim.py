from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.runtime_plan.detection_bus_monitor_wait_event_dynamic_query_claim import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_TXT,
    build_detection_bus_monitor_wait_event_dynamic_query_claim,
    check_detection_bus_monitor_wait_event_dynamic_query_claim,
    write_detection_bus_monitor_wait_event_dynamic_query_claim,
)


def test_wait_event_dynamic_query_claim_lease_release_matrix(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_dynamic_query_claim()
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 14
    assert payload["failed_case_count"] == 0
    assert payload["resolved_blocker_count"] == 2
    assert payload["dynamic_detection_bus_query_during_wait"] is True
    assert payload["claim_lease_supported"] is True
    assert payload["claimed_event_release_supported"] is True
    assert payload["claimed_event_abandon_supported"] is True
    assert payload["feature_flag_default"] is False
    assert payload["shadow_runtime_integration_enabled"] is True
    assert payload["authoritative_runtime_integration_enabled"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["ack_enabled"] is False
    assert payload["projection_enabled"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert payload["safe_no_action_target"] is True
    assert payload["safe_no_input"] is True
    assert check_detection_bus_monitor_wait_event_dynamic_query_claim(payload) == []

    cases = {item["case"]: item for item in payload["cases"]}
    assert cases["feature_flag_default_off"]["legacy_monitor_outcome"] == "timeout"
    dynamic = cases["dynamic_arrival_claim_release_on_timeout"]["dynamic_record"]
    assert dynamic["claim_succeeded"] is True
    assert dynamic["release_succeeded"] is True
    assert dynamic["legacy_monitor_outcome"] == "timeout"
    assert dynamic["claim_lease_safety_margin_ms"] >= 1000
    assert dynamic["claim"]["lease_ms"] >= dynamic["wait_elapsed_ms"] + 100
    assert cases["claim_lease_expiry_auto_release"]["snapshot"]["released_claim_count"] == 1
    assert cases["claim_lease_expiry_auto_release"]["terminal_cleanup"]["already_released"] is True
    assert cases["stop_after_claim"]["dynamic_record"]["release"]["disposition"] == "abandoned"
    assert cases["cancel_after_claim"]["dynamic_record"]["release"]["disposition"] == "abandoned"

    json_path, txt_path = write_detection_bus_monitor_wait_event_dynamic_query_claim(payload, output_dir=tmp_path)
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_TXT
    assert json_path.exists() and txt_path.exists()
    assert "READY_FOR_WAIT_EVENT_READ_ONLY_PROJECTION_PROTOTYPE" in txt_path.read_text(encoding="utf-8")


def test_wait_event_dynamic_query_claim_check_fails_closed() -> None:
    payload = build_detection_bus_monitor_wait_event_dynamic_query_claim()
    broken = deepcopy(payload)
    broken["monitor_routes_from_detection_bus"] = True
    broken["feature_flag_default"] = True
    errors = check_detection_bus_monitor_wait_event_dynamic_query_claim(broken)
    assert any("monitor_routes_from_detection_bus" in item for item in errors)
    assert any("feature_flag_default" in item for item in errors)
