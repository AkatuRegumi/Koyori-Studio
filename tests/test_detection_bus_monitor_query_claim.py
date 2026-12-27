from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_query_claim import (
    DETECTION_BUS_MONITOR_QUERY_CLAIM_CONTRACT,
    DETECTION_BUS_MONITOR_QUERY_CLAIM_PARITY,
    build_detection_bus_monitor_query_claim,
    check_detection_bus_monitor_query_claim,
)
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.watcher_template_headless_routing import (
    WatcherTemplateHeadlessProbeExecutor,
    prepare_watcher_template_headless_assets,
)


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_template_headless_action_target_demo_project(),
        default_registry(),
    )


def test_detection_bus_monitor_query_claim_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_query_claim(
        plan=_plan(),
        project_root=tmp_path,
        project_name="monitor query claim test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_QUERY_CLAIM_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_QUERY_CLAIM_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_query_claim_result_count"] == 1
    assert payload["parity"]["matched"] is True
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 0
    assert payload["post_claim_unclaimed_query"]["candidate_count"] == 0
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_query_claim(payload) == []


def test_runner_monitor_query_claim_is_opt_in_and_non_authoritative(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])

    run_id = "run_monitor_query_claim"
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
    )
    assert result.ok is True
    assert result.detection_bus_v2["event_count"] == 1
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 0
    assert len(result.detection_bus_v2_monitor_results) == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["query"]["candidate_count"] == 1
    assert record["claim"]["ok"] is True
    assert record["claim"]["consumer_id"] == "monitor:monitor_poll"
    assert record["legacy_event_found"] is True
    assert record["detection_bus_event_found"] is True
    assert record["event_found_parity"] is True
    assert record["legacy_monitor_authoritative"] is True
    assert record["monitor_routes_from_detection_bus"] is False
    assert result.data_outputs["monitor_poll"]["event_found"] is True
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"

    no_claim_result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id="run_monitor_query_claim_disabled"),
        detection_bus_v2=DetectionBusPrototype(run_id="run_monitor_query_claim_disabled", default_ttl_ms=1000),
    )
    assert no_claim_result.ok is True
    assert no_claim_result.detection_bus_v2["claimed_event_count"] == 0
    assert no_claim_result.detection_bus_v2_monitor_results == []


def test_detection_bus_query_rejects_unmatched_and_missing_point() -> None:
    bus = DetectionBusPrototype(run_id="run_filters", default_ttl_ms=1000)
    bus.publish(
        event_id="evt_miss",
        run_id="run_filters",
        frame_id="frame_1",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        scope="inline",
        state="default",
        payload={"matched": False, "score": 0.2, "point": {}},
    )
    query = bus.query(
        run_id="run_filters",
        scope="inline",
        source_node="watch_template",
        source_op="watcher_template_match",
        source_type="watcher",
        matched=True,
        require_point=True,
        unclaimed_only=True,
    )
    assert query["candidate_count"] == 0
    reasons = query["rejections"][0]["reasons"]
    assert "matched_mismatch" in reasons
    assert "point_missing" in reasons
