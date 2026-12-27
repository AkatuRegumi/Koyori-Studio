from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_multi_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_query_claim import (
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_CONTRACT,
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY,
    build_detection_bus_monitor_multi_template_query_claim,
    check_detection_bus_monitor_multi_template_query_claim,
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


def test_detection_bus_monitor_multi_template_query_claim_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_query_claim(
        plan=_plan(),
        project_root=tmp_path,
        project_name="monitor multi-template query claim test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_QUERY_CLAIM_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_query_claim_result_count"] == 1
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["selection_mode"] == "priority_then_score"
    assert payload["candidate_count"] == 3
    assert payload["parity"]["matched"] is True
    assert payload["parity"]["passed"] == payload["parity"]["total"] == 17
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 0
    assert payload["post_claim_unclaimed_query"]["candidate_count"] == 0
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_multi_template_query_claim(payload) == []


def test_runner_multi_template_query_claim_is_opt_in_and_non_authoritative(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )

    run_id = "run_multi_template_query_claim"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
    )
    assert result.ok is True
    assert result.detection_bus_v2["event_count"] == 1
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 0
    assert len(result.detection_bus_v2_monitor_results) == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["query"]["candidate_count"] == 1
    assert record["candidate"]["source_op"] == "watcher_multi_template_match"
    assert record["candidate"]["payload"]["matched_template"] == "target_button"
    assert record["candidate"]["payload"]["candidate_count"] == 3
    assert record["claim"]["ok"] is True
    assert record["claim"]["consumer_id"] == "monitor:monitor_poll"
    assert record["event_found_parity"] is True
    assert record["legacy_monitor_authoritative"] is True
    assert record["monitor_routes_from_detection_bus"] is False
    assert result.data_outputs["monitor_poll"]["event_found"] is True
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"

    disabled_run_id = "run_multi_template_query_claim_disabled"
    disabled = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=disabled_run_id),
        detection_bus_v2=DetectionBusPrototype(
            run_id=disabled_run_id,
            default_ttl_ms=1000,
        ),
    )
    assert disabled.ok is True
    assert disabled.detection_bus_v2["claimed_event_count"] == 0
    assert disabled.detection_bus_v2_monitor_results == []


def test_multi_template_query_filters_out_other_watcher_sources() -> None:
    bus = DetectionBusPrototype(run_id="run_multi_source_filter", default_ttl_ms=1000)
    bus.publish(
        event_id="evt_template",
        run_id="run_multi_source_filter",
        frame_id="frame_1",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        scope="inline",
        state="default",
        payload={"matched": True, "score": 1.0, "point": {"x": 1, "y": 2}},
    )
    query = bus.query(
        run_id="run_multi_source_filter",
        scope="inline",
        source_node="watch_multi_template",
        source_op="watcher_multi_template_match",
        source_type="watcher",
        matched=True,
        require_point=True,
        unclaimed_only=True,
    )
    assert query["candidate_count"] == 0
    reasons = query["rejections"][0]["reasons"]
    assert "source_node_mismatch" in reasons
    assert "source_op_mismatch" in reasons
