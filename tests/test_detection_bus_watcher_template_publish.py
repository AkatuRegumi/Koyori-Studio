from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.detection_bus_watcher_template_publish import (
    DETECTION_BUS_WATCHER_TEMPLATE_PARITY_CONTRACT,
    DETECTION_BUS_WATCHER_TEMPLATE_PUBLISH_CONTRACT,
    build_detection_bus_watcher_template_publish,
    check_detection_bus_watcher_template_publish,
)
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


def test_detection_bus_watcher_template_publish_report(tmp_path: Path) -> None:
    payload = build_detection_bus_watcher_template_publish(
        plan=_plan(),
        project_root=tmp_path,
        project_name="dual write test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_WATCHER_TEMPLATE_PUBLISH_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_WATCHER_TEMPLATE_PARITY_CONTRACT
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["dual_write_parity"]["matched"] is True
    assert payload["dual_write_parity"]["passed"] == payload["dual_write_parity"]["total"]
    assert payload["legacy_event_authoritative"] is True
    assert payload["feature_flag_default"] is False
    assert payload["publish_requires_explicit_detection_bus"] is True
    assert payload["monitor_consumes_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_watcher_template_publish(payload) == []


def test_runner_detection_bus_dual_write_is_opt_in_and_publish_only(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])

    control = create_run_control(run_id="run_dual_write")
    bus = DetectionBusPrototype(run_id="run_dual_write", default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=control,
        detection_bus_v2=bus,
    )
    assert result.ok is True
    assert len(result.detection_bus_v2_events) == 1
    event = result.detection_bus_v2_events[0]
    assert event["source"] == "watcher.template_match"
    assert event["source_op"] == "watcher_template_match"
    assert event["source_node"] == "watch_template"
    assert event["payload"]["matched"] is True
    assert event["payload"]["legacy_event_id"]
    assert result.detection_bus_v2["claimed_event_count"] == 0
    assert result.detection_bus_v2["acked_event_count"] == 0
    assert result.data_outputs["monitor_poll"]["event_found"] is True
    assert result.input_results["click_target"]["backend"] == "dry_run"

    no_bus_result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id="run_without_dual_write"),
    )
    assert no_bus_result.ok is True
    assert no_bus_result.detection_bus_v2 == {}
    assert no_bus_result.detection_bus_v2_events == []
    assert no_bus_result.detection_bus_v2_publish_results == []
