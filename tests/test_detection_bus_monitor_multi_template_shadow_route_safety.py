from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_multi_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision import (
    build_detection_bus_monitor_multi_template_shadow_route_decision,
)
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_safety import (
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT,
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CONTRACT,
    build_detection_bus_monitor_multi_template_shadow_route_safety,
    check_detection_bus_monitor_multi_template_shadow_route_safety,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_multi_template_headless_action_target_demo_project(),
        default_registry(),
    )


def _case_map(payload: dict) -> dict[str, dict]:
    return {str(item.get("case")): item for item in payload.get("cases", [])}


def test_detection_bus_monitor_multi_template_shadow_route_safety_matrix(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_shadow_route_safety(
        plan=_plan(),
        project_root=tmp_path,
        project_name="multi-template shadow route safety test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CONTRACT
    assert payload["case_count"] == 6
    assert payload["passed_case_count"] == 6
    assert payload["failed_case_count"] == 0
    assert payload["case_names"] == [
        "event",
        "no_event",
        "stale",
        "scope_mismatch",
        "missing_edge",
        "ambiguous_edge",
    ]
    assert payload["negative_reasons_observed"] is True
    assert payload["multi_template_identity_preserved"] is True
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["candidate_count"] == 3
    assert payload["shadow_route_read_only"] is True
    assert payload["shadow_route_authoritative"] is False
    assert payload["shadow_route_applied"] is False
    assert payload["shadow_route_never_applied_all_cases"] is True
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_shadow_decision"] is False
    assert payload["action_target_consumes_shadow_decision"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_multi_template_shadow_route_safety(payload) == []

    for case in payload["cases"]:
        assert case["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_SAFETY_CASE_CONTRACT
        assert case["ok"] is True
        assert case["failed_checks"] == []
        shadow = case["shadow_route_decision"]
        assert shadow["read_only"] is True
        assert shadow["authoritative"] is False
        assert shadow["route_applied"] is False
        assert shadow["routing_enabled"] is False
        assert shadow["action_target_consumption_enabled"] is False


def test_multi_template_shadow_route_safety_negative_cases_are_observable_and_isolated(
    tmp_path: Path,
) -> None:
    payload = build_detection_bus_monitor_multi_template_shadow_route_safety(
        plan=_plan(),
        project_root=tmp_path,
        output_dir=tmp_path / "runs",
    )
    cases = _case_map(payload)

    event = cases["event"]
    assert event["projection_variant"] == "multi_template"
    assert event["selected_template"] == "target_button"
    assert event["selected_index"] == 1
    assert event["candidate_count"] == 3
    assert event["projection_parity"]["matched"] is True
    assert event["projection_parity"]["passed"] == 28
    assert event["shadow_route_parity"]["matched"] is True
    assert event["shadow_route_decision"]["selected_edge_id"] == "e_poll_target"
    assert event["actual_next_after_monitor"] == "target_from_watcher"
    assert event["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert event["detection_bus_snapshot"]["acked_event_count"] == 1

    no_event = cases["no_event"]
    assert "matched_mismatch" in no_event["query_rejection_reasons"]
    assert no_event["projection_variant"] == "standard"
    assert no_event["selected_template"] == ""
    assert no_event["shadow_route_decision"]["outcome"] == "no_event"
    assert no_event["shadow_route_decision"]["selected_dst_node"] == "log_fail"
    assert no_event["shadow_route_parity"]["matched"] is False
    assert no_event["actual_next_after_monitor"] == "target_from_watcher"
    assert no_event["legacy_action_target_created"] is True
    assert no_event["legacy_input_backend"] == "dry_run"

    stale = cases["stale"]
    assert "event_expired" in stale["query_rejection_reasons"]
    assert stale["shadow_route_decision"]["outcome"] == "no_event"
    assert stale["actual_next_after_monitor"] == "target_from_watcher"

    scope = cases["scope_mismatch"]
    assert "scope_mismatch" in scope["query_rejection_reasons"]
    assert scope["shadow_route_decision"]["outcome"] == "no_event"
    assert scope["actual_next_after_monitor"] == "target_from_watcher"

    missing = cases["missing_edge"]
    assert missing["projection_variant"] == "multi_template"
    assert missing["shadow_route_decision"]["route_available"] is False
    assert missing["shadow_route_decision"]["candidate_edge_count"] == 0
    assert missing["shadow_route_parity"]["matched"] is True
    assert missing["actual_next_after_monitor"] == ""
    assert missing["legacy_action_target_created"] is False
    assert missing["legacy_input_backend"] == ""

    ambiguous = cases["ambiguous_edge"]
    assert ambiguous["projection_variant"] == "multi_template"
    assert ambiguous["shadow_route_decision"]["ambiguous"] is True
    assert ambiguous["shadow_route_decision"]["candidate_edge_count"] == 2
    assert ambiguous["shadow_route_decision"]["selected_edge_id"] == "e_poll_target"
    assert ambiguous["shadow_route_parity"]["matched"] is True
    assert ambiguous["actual_next_after_monitor"] == "target_from_watcher"
    assert ambiguous["legacy_input_backend"] == "dry_run"


def test_v4314_multi_template_shadow_route_decision_remains_compatible(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_shadow_route_decision(
        plan=_plan(),
        project_root=tmp_path,
        output_dir=tmp_path / "runs_v4314",
    )
    assert payload["ok"] is True
    assert payload["projection_parity"]["matched"] is True
    assert payload["projection_parity"]["passed"] == 28
    assert payload["shadow_route_parity"]["matched"] is True
    assert payload["shadow_route_parity"]["passed"] == 13
    assert payload["actual_next_after_monitor"] == "target_from_watcher"
    assert payload["shadow_route_applied"] is False
