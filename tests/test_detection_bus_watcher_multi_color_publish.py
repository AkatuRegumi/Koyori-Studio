from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_color_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.detection_bus_watcher_multi_color_publish import (
    DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT,
    DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_CONTRACT,
    build_detection_bus_watcher_multi_color_publish,
    check_detection_bus_watcher_multi_color_publish,
)
from automation_studio.runtime_plan.headless_multi_color_action_target import prepare_headless_multi_color_action_target_assets
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.watcher_multi_color_headless_routing import WatcherMultiColorHeadlessProbeExecutor


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_watcher_multi_color_headless_action_target_demo_project(),
        default_registry(),
    )


def test_detection_bus_watcher_multi_color_publish_report_uses_real_legacy_fields(tmp_path: Path) -> None:
    payload = build_detection_bus_watcher_multi_color_publish(
        plan=_plan(),
        project_root=tmp_path,
        project_name="multi-color dual write test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_WATCHER_MULTI_COLOR_PUBLISH_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_WATCHER_MULTI_COLOR_PARITY_CONTRACT
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["match_mode"] == "all"
    assert payload["anchor_name"] == "anchor"
    assert payload["anchor_index"] == 0
    assert payload["anchor_point"] == {"x": 370, "y": 213}
    assert payload["tolerance"] == 4
    assert payload["point_count"] == 3
    assert payload["matched_count"] == 3
    assert payload["failed_count"] == 0
    assert payload["color_points_resource_id"] == "colors"
    assert payload["resource_input_used"] is True
    assert payload["dual_write_parity"]["matched"] is True
    assert payload["dual_write_parity"]["passed"] == payload["dual_write_parity"]["total"] == 30
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 0
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 0
    assert payload["legacy_event_authoritative"] is True
    assert payload["feature_flag_default"] is False
    assert payload["publish_requires_explicit_detection_bus"] is True
    assert payload["monitor_consumes_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_watcher_multi_color_publish(payload) == []


def test_runner_multi_color_dual_write_is_opt_in_publish_only_and_legacy_route_stays_authoritative(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_color_action_target_assets(tmp_path)
    executor = WatcherMultiColorHeadlessProbeExecutor(plan, frame=assets["frame"])

    control = create_run_control(run_id="run_multi_color_dual_write")
    bus = DetectionBusPrototype(run_id="run_multi_color_dual_write", default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=control,
        detection_bus_v2=bus,
    )
    assert result.ok is True
    assert len(result.detection_bus_v2_events) == 1
    event = result.detection_bus_v2_events[0]
    payload = event["payload"]
    provenance = event["target_provenance"]
    assert event["source"] == "watcher.multi_color_match"
    assert event["source_op"] == "watcher_multi_color_match"
    assert event["source_node"] == "watch_multi_color"
    assert payload["matched"] is True
    assert payload["match_mode"] == "all"
    assert payload["anchor_name"] == "anchor"
    assert payload["anchor_index"] == 0
    assert payload["anchor_point"] == {"x": 370, "y": 213}
    assert payload["point"] == {"x": 370, "y": 213}
    assert len(payload["points"]) == 3
    assert payload["points"] == payload["matched_points"]
    assert payload["failed_points"] == []
    assert payload["point_count"] == payload["matched_count"] == 3
    assert payload["failed_count"] == 0
    assert payload["tolerance"] == 4
    assert payload["color_points_resource_id"] == "colors"
    assert payload["color_point_resource_input_v0_1"] is True
    assert payload["legacy_event_id"]
    assert provenance["anchor"] == "anchor_point"
    assert provenance["anchor_name"] == "anchor"
    assert provenance["anchor_point"] == {"x": 370, "y": 213}
    assert result.detection_bus_v2["claimed_event_count"] == 0
    assert result.detection_bus_v2["acked_event_count"] == 0
    assert result.data_outputs["monitor_poll"]["event_found"] is True
    assert result.input_results["click_target"]["backend"] == "dry_run"
    assert result.input_results["click_target"]["real_input_enabled"] is False

    no_bus_result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id="run_multi_color_without_dual_write"),
    )
    assert no_bus_result.ok is True
    assert no_bus_result.detection_bus_v2 == {}
    assert no_bus_result.detection_bus_v2_events == []
    assert no_bus_result.detection_bus_v2_publish_results == []
