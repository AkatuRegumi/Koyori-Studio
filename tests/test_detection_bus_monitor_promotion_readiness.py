from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_promotion_readiness import (
    DETECTION_BUS_MONITOR_PROMOTION_READINESS_CONTRACT,
    DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT,
    build_detection_bus_monitor_promotion_readiness,
    check_detection_bus_monitor_promotion_readiness,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_detection_bus_monitor_promotion_readiness_gate(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_promotion_readiness(
        plan=_plan(),
        project_root=tmp_path,
        project_name="monitor promotion readiness test",
        output_dir=tmp_path / "runs",
    )

    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_PROMOTION_READINESS_CONTRACT
    assert payload["stage_order"] == [
        "publish",
        "query_claim",
        "ack",
        "projection",
        "shadow_route",
        "safety_matrix",
    ]
    assert payload["stage_count"] == 6
    assert payload["passed_stage_count"] == 6
    assert payload["failed_stage_count"] == 0
    assert payload["gate_check_count"] == 19
    assert payload["passed_gate_check_count"] == 19
    assert payload["failed_gate_check_count"] == 0
    assert payload["failed_gate_checks"] == []
    assert payload["promotion_status"] == "READY_FOR_CONTROLLED_ROUTE_FEATURE_FLAG_PROTOTYPE"
    assert payload["ready_for_controlled_promotion"] is True
    assert payload["ready_for_authoritative_cutover"] is False
    assert payload["authoritative_cutover_status"] == "BLOCKED_BY_DESIGN"
    assert len(payload["authoritative_cutover_blockers"]) >= 5
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["shadow_route_applied"] is False
    assert payload["runtime_plan_schema_changed"] is False
    assert payload["real_input"] is False
    assert check_detection_bus_monitor_promotion_readiness(payload) == []

    for stage in payload["stages"].values():
        assert stage["contract"] == DETECTION_BUS_MONITOR_PROMOTION_READINESS_STAGE_CONTRACT
        assert stage["ok"] is True
        assert stage["runtime_plan_schema_changed"] is False
        assert stage["real_input"] is False


def test_promotion_readiness_evidence_is_complete(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_promotion_readiness(
        plan=_plan(),
        project_root=tmp_path,
        output_dir=tmp_path / "runs",
    )
    stages = payload["stages"]

    assert stages["publish"]["parity"] == {
        "matched": True,
        "passed": 14,
        "total": 14,
        "failed_fields": [],
    }
    assert stages["query_claim"]["counts"]["claimed_event_count"] == 1
    assert stages["query_claim"]["counts"]["acked_event_count"] == 0
    assert stages["query_claim"]["detection_bus_ack_enabled"] is False
    assert stages["ack"]["counts"]["claimed_event_count"] == 1
    assert stages["ack"]["counts"]["acked_event_count"] == 1
    assert stages["ack"]["ack_after_legacy_accept_only"] is True
    assert stages["projection"]["parity"]["passed"] == 22
    assert stages["projection"]["parity"]["total"] == 22
    assert stages["projection"]["projection_read_only"] is True
    assert stages["projection"]["projection_authoritative"] is False
    assert stages["shadow_route"]["parity"]["passed"] == 13
    assert stages["shadow_route"]["parity"]["total"] == 13
    assert stages["shadow_route"]["shadow_route_applied"] is False
    assert stages["safety_matrix"]["passed_case_count"] == 6
    assert stages["safety_matrix"]["case_count"] == 6
    assert stages["safety_matrix"]["negative_reasons_observed"] is True
    assert stages["safety_matrix"]["shadow_route_never_applied_all_cases"] is True
    assert all(payload["gate_checks"].values())
