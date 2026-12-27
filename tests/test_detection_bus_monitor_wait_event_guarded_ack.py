from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_ack import (
    WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT,
)
from automation_studio.runtime_plan.detection_bus_monitor_wait_event_guarded_ack import (
    DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_CONTRACT,
    _legacy_event_route_authoritative,
    DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_JSON,
    DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_TXT,
    build_detection_bus_monitor_wait_event_guarded_ack,
    check_detection_bus_monitor_wait_event_guarded_ack,
    write_detection_bus_monitor_wait_event_guarded_ack,
)

PROJECT = Path("examples/detection_bus_monitor_wait_event_guarded_ack_demo.blueprint_v2.json")


def _plan():
    return compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(PROJECT), default_registry())


def test_wait_event_guarded_ack_report_and_files(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_guarded_ack(
        plan=_plan(), project_root=PROJECT.parent, project_path=PROJECT,
        project_name="wait event guarded ack test", output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_CONTRACT
    assert payload["eligibility_contract"] == WAIT_EVENT_ACK_ELIGIBILITY_CONTRACT
    assert payload["passed_case_count"] == payload["case_count"] == 9
    assert payload["passed_check_count"] == payload["check_count"] == 22
    assert payload["healthy_eligibility"]["eligible"] is True
    assert payload["healthy_eligibility"]["passed"] == payload["healthy_eligibility"]["total"] == 16
    assert payload["healthy_projection_parity"]["matched"] is True
    assert payload["healthy_projection_parity"]["passed"] == payload["healthy_projection_parity"]["total"] == 20
    assert payload["healthy_snapshot"]["claimed_event_count"] == 1
    assert payload["healthy_snapshot"]["acked_event_count"] == 1
    assert payload["healthy_snapshot"]["released_claim_count"] == 0
    assert payload["feature_flag_default"] is False
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["projection_read_only"] is True
    assert payload["projection_authoritative"] is False
    assert payload["legacy_writeback_enabled"] is False
    assert payload["controlled_route_enabled"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert payload["guarded_ack_test_event_ttl_ms"] == 10_000
    assert payload["guarded_ack_test_claim_lease_ms"] == 5_000
    assert payload["windows_debug_run_timing_hardened"] is True
    assert payload["readiness_status"] == "READY_FOR_WAIT_EVENT_SHADOW_ROUTE_DECISION_PROTOTYPE"
    assert check_detection_bus_monitor_wait_event_guarded_ack(payload) == []

    json_path, txt_path = write_detection_bus_monitor_wait_event_guarded_ack(payload, output_dir=tmp_path)
    assert json_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_JSON
    assert txt_path.name == DETECTION_BUS_MONITOR_WAIT_EVENT_ACK_TXT
    assert json_path.exists() and txt_path.exists()
    text = txt_path.read_text(encoding="utf-8")
    assert "Cases: 9/9" in text
    assert "Aggregate checks: 22/22" in text
    assert "Eligibility: 16/16" in text


def test_wait_event_guarded_ack_negative_cases_fail_closed(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_guarded_ack(
        plan=_plan(), project_root=PROJECT.parent, project_path=PROJECT, output_dir=tmp_path,
    )
    cases = {item["case"]: item for item in payload["cases"]}
    for name in (
        "legacy_timeout_blocks_ack",
        "projection_parity_mismatch_blocks_ack",
        "scope_mismatch_blocks_ack",
        "state_mismatch_blocks_ack",
        "claim_identity_mismatch_blocks_ack",
        "event_expired_before_ack_blocks_ack",
        "ack_internal_exception_fails_closed",
    ):
        case = cases[name]
        assert case["ok"] is True
        assert case["snapshot"]["acked_event_count"] == 0
        assert case["snapshot"]["claimed_event_count"] == 0
        assert case["snapshot"]["released_claim_count"] == 1
        assert case["action_target_created"] is False
        assert case["input_executed"] is False


def test_wait_event_guarded_ack_check_rejects_boundary_drift(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_wait_event_guarded_ack(
        plan=_plan(), project_root=PROJECT.parent, project_path=PROJECT, output_dir=tmp_path,
    )
    broken = deepcopy(payload)
    broken["legacy_monitor_authoritative"] = False
    broken["monitor_routes_from_detection_bus"] = True
    broken["action_target_consumes_detection_bus"] = True
    broken["controlled_route_enabled"] = True
    errors = check_detection_bus_monitor_wait_event_guarded_ack(broken)
    assert errors


def test_legacy_event_route_authority_uses_finalized_monitor_consumption_not_downstream_log() -> None:
    monitor = {"monitor_outcome": "event"}
    record = {
        "legacy_monitor_authoritative": True,
        "legacy_monitor_outcome": "event",
        "ack_eligibility": {
            "legacy_consumption": {
                "accepted": True,
                "monitor_outcome": "event",
                "terminal_status": "accepted",
                "terminal_reason": "event_consumed",
            }
        },
    }
    assert _legacy_event_route_authoritative(monitor, record) is True

    broken = deepcopy(record)
    broken["ack_eligibility"]["legacy_consumption"]["accepted"] = False
    assert _legacy_event_route_authoritative(monitor, broken) is False


def test_wait_event_guarded_ack_does_not_require_downstream_log_visit(
    tmp_path: Path, monkeypatch,
) -> None:
    import automation_studio.runtime_plan.detection_bus_monitor_wait_event_guarded_ack as module

    original_run_case = module._run_case

    def _without_demo_log(*args, **kwargs):
        result, record = original_run_case(*args, **kwargs)
        if kwargs.get("run_id") == "run_wait_ack_healthy":
            result.visited = [node_id for node_id in result.visited if node_id != "log_done"]
        return result, record

    monkeypatch.setattr(module, "_run_case", _without_demo_log)
    payload = module.build_detection_bus_monitor_wait_event_guarded_ack(
        plan=_plan(),
        project_root=PROJECT.parent,
        project_path=PROJECT,
        output_dir=tmp_path,
    )
    assert payload["ok"] is True
    assert payload["aggregate_checks"]["legacy_event_route_authoritative"] is True
    healthy = next(item for item in payload["cases"] if item["case"] == "healthy_guarded_ack")
    assert "log_done" not in healthy["visited"]
