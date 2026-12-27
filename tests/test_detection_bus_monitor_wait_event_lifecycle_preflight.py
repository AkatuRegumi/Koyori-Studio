from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.runtime_plan.detection_bus_monitor_wait_event_lifecycle_preflight import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT,
    DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_TXT,
    build_detection_bus_monitor_wait_event_lifecycle_preflight,
    check_detection_bus_monitor_wait_event_lifecycle_preflight,
    write_detection_bus_monitor_wait_event_lifecycle_preflight,
)


def test_wait_event_lifecycle_preflight_captures_real_runtime_and_expected_gaps(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_lifecycle_preflight()

    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 14
    assert payload["failed_case_count"] == 0
    assert payload["known_blocker_count"] == 2
    assert payload["known_blockers"] == [
        "dynamic_detection_bus_query_during_wait_not_implemented",
        "claimed_event_release_or_abandon_not_implemented",
    ]
    assert payload["readiness_status"] == "BLOCKED_BY_KNOWN_WAIT_LIFECYCLE_GAPS"
    assert payload["ready_for_runtime_query_claim_prototype"] is False
    assert payload["legacy_wait_event_static_input_snapshot"] is True
    assert payload["dynamic_detection_bus_query_during_wait"] is False
    assert payload["claimed_event_release_or_abandon_supported"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["feature_flag_default"] is False
    assert payload["runtime_integration_enabled"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert payload["safe_no_action_target"] is True
    assert payload["safe_no_input"] is True
    assert check_detection_bus_monitor_wait_event_lifecycle_preflight(payload) == []

    cases = {item["case"]: item for item in payload["cases"]}
    assert cases["fresh_event_immediate_accept"]["monitor_outcome"] == "event"
    assert cases["empty_input_timeout"]["monitor_outcome"] == "timeout"
    assert cases["empty_input_timeout"]["wait_attempted"] is True
    assert cases["stale_input_immediate_reject"]["wait_attempted"] is False
    assert cases["scope_mismatch_immediate_reject"]["wait_attempted"] is False
    assert cases["event_arrives_during_wait_query_gap"]["legacy_monitor_outcome"] == "timeout"
    assert cases["claim_after_wait_failure_release_gap"]["claim_release_supported"] is False
    assert cases["pause_resume"]["monitor_outcome"] == "timeout"
    assert "stopped" in cases["stop_during_wait"]["error"]
    assert "cancelled" in cases["cancel_during_wait"]["error"]

    json_path, txt_path = write_detection_bus_monitor_wait_event_lifecycle_preflight(
        payload, output_dir=tmp_path
    )
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_TXT
    assert json_path.exists()
    assert txt_path.exists()
    assert "BLOCKED_BY_KNOWN_WAIT_LIFECYCLE_GAPS" in txt_path.read_text(encoding="utf-8")


def test_wait_event_lifecycle_preflight_check_fails_closed_on_false_readiness() -> None:
    payload = build_detection_bus_monitor_wait_event_lifecycle_preflight()
    broken = deepcopy(payload)
    broken["ready_for_runtime_query_claim_prototype"] = True
    broken["dynamic_detection_bus_query_during_wait"] = True

    errors = check_detection_bus_monitor_wait_event_lifecycle_preflight(broken)

    assert any("must remain blocked" in item for item in errors)
    assert any("must remain disabled" in item for item in errors)
