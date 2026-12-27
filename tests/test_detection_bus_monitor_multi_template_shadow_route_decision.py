from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_multi_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_shadow_route_decision import (
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT,
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY,
    build_detection_bus_monitor_multi_template_shadow_route_decision,
    check_detection_bus_monitor_multi_template_shadow_route_decision,
)
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.headless_multi_template_action_target import (
    prepare_headless_multi_template_action_target_assets,
)
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.watcher_multi_template_headless_routing import (
    WatcherMultiTemplateHeadlessProbeExecutor,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_multi_template_headless_action_target_demo_project(),
        default_registry(),
    )


class _ClaimRejectedBus(DetectionBusPrototype):
    def claim(self, event_id: str, **kwargs):  # type: ignore[override]
        return {
            "ok": False,
            "operation": "claim",
            "reason": "test_claim_rejected",
            "event_id": str(event_id),
            "consumer_id": str(kwargs.get("consumer_id", "")),
        }


def test_detection_bus_monitor_multi_template_shadow_route_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_shadow_route_decision(
        plan=_plan(),
        project_root=tmp_path,
        project_name="multi-template shadow route test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY
    assert payload["monitor_shadow_route_result_count"] == 1
    assert payload["projection_parity"]["matched"] is True
    assert payload["projection_parity"]["passed"] == 28
    assert payload["projection_parity"]["total"] == 28
    assert payload["shadow_route_parity"]["matched"] is True
    assert payload["shadow_route_parity"]["passed"] == 13
    assert payload["shadow_route_parity"]["total"] == 13
    assert payload["shadow_route_isolated_from_legacy"] is True
    assert payload["runtime_event_order_valid"] is True
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["candidate_count"] == 3
    shadow = payload["shadow_route_decision"]
    legacy = payload["legacy_route_decision"]
    assert shadow["projection_variant"] == "multi_template"
    assert shadow["projection_matched_template"] == "target_button"
    assert shadow["read_only"] is True
    assert shadow["authoritative"] is False
    assert shadow["route_applied"] is False
    assert shadow["routing_enabled"] is False
    assert shadow["selected_edge_id"] == "e_poll_target"
    assert shadow["selected_dst_node"] == "target_from_watcher"
    assert legacy["authoritative"] is True
    assert legacy["selected_dst_node"] == "target_from_watcher"
    assert payload["actual_next_after_monitor"] == "target_from_watcher"
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 1
    assert payload["legacy_action_target"]
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_multi_template_shadow_route_decision(payload) == []


def test_multi_template_shadow_route_is_after_projection_and_never_applied(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_shadow_route"
    events: list[dict] = []
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=events.append,
        detection_bus_v2=DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
        detection_bus_v2_monitor_shadow_route_decision=True,
    )
    assert result.ok is True
    record = result.detection_bus_v2_monitor_results[0]
    assert record["schema_version"] == "detection_bus_monitor_query_claim_result_v0_4"
    assert record["projection_parity"]["contract"] == (
        "legacy_multi_template_watcher_result_detection_bus_projection_parity_v0_1"
    )
    assert record["projection_parity"]["passed"] == 28
    assert record["shadow_route_parity"]["contract"] == (
        DETECTION_BUS_MONITOR_MULTI_TEMPLATE_SHADOW_ROUTE_PARITY
    )
    assert record["shadow_route_parity"]["matched"] is True
    shadow = record["shadow_route_decision"]
    legacy = record["legacy_route_decision"]
    output_shadow = result.data_outputs["monitor_poll"][
        "detection_bus_v2_monitor_shadow_route_decision"
    ]
    original_legacy_edge = dict(legacy["selected_edge"])
    output_shadow["selected_edge"]["dst_node"] = "tampered_output_only"
    assert shadow["selected_edge"]["dst_node"] == "target_from_watcher"
    assert legacy["selected_edge"] == original_legacy_edge
    names = [item.get("event") for item in events]
    assert names.index("detection_bus_v2_monitor_query_claim") < names.index(
        "detection_bus_v2_monitor_ack_on_legacy_accept"
    ) < names.index("detection_bus_v2_monitor_result_projection") < names.index(
        "detection_bus_v2_monitor_shadow_route_decision"
    )
    monitor_index = result.visited.index("monitor_poll")
    assert result.visited[monitor_index + 1] == "target_from_watcher"
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_multi_template_shadow_route_mismatch_is_observable_only(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_shadow_route_mismatch"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=_ClaimRejectedBus(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
        detection_bus_v2_monitor_shadow_route_decision=True,
    )
    assert result.ok is True
    record = result.detection_bus_v2_monitor_results[0]
    shadow = record["shadow_route_decision"]
    legacy = record["legacy_route_decision"]
    parity = record["shadow_route_parity"]
    assert shadow["projection_variant"] == "multi_template"
    assert shadow["outcome"] == "no_event"
    assert shadow["selected_dst_node"] == "log_fail"
    assert legacy["outcome"] == "event"
    assert legacy["selected_dst_node"] == "target_from_watcher"
    assert parity["matched"] is False
    assert "outcome" in parity["failed_fields"]
    assert "selected_dst_node" in parity["failed_fields"]
    monitor_index = result.visited.index("monitor_poll")
    assert result.visited[monitor_index + 1] == "target_from_watcher"
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_v4313_multi_template_projection_mode_remains_without_shadow_route(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_projection_v4313_compat"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
    )
    assert result.ok is True
    record = result.detection_bus_v2_monitor_results[0]
    assert record["schema_version"] == "detection_bus_monitor_query_claim_result_v0_3"
    assert record["projection_parity"]["passed"] == 28
    assert record["shadow_route_decision_enabled"] is False
    assert record["shadow_route_decision"] == {}
    assert record["legacy_route_decision"] == {}
    assert record["shadow_route_parity"] == {}
