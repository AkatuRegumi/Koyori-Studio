from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_result_projection import (
    DETECTION_BUS_MONITOR_PROJECTION_CONTRACT,
    DETECTION_BUS_MONITOR_PROJECTION_PARITY,
    build_detection_bus_monitor_result_projection,
    check_detection_bus_monitor_result_projection,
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


class _ProjectedScoreMismatchBus(DetectionBusPrototype):
    def query(self, **kwargs):  # type: ignore[override]
        result = super().query(**kwargs)
        candidates = result.get("candidates") if isinstance(result.get("candidates"), list) else []
        if candidates and isinstance(candidates[-1], dict):
            candidate = dict(candidates[-1])
            payload = dict(candidate.get("payload") or {})
            payload["score"] = 0.123456
            candidate["payload"] = payload
            candidates[-1] = candidate
            result["candidates"] = candidates
        return result


def test_detection_bus_monitor_result_projection_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_result_projection(
        plan=_plan(),
        project_root=tmp_path,
        project_name="monitor result projection test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_PROJECTION_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_PROJECTION_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_projection_result_count"] == 1
    assert payload["projection_parity"]["matched"] is True
    assert payload["projection_parity"]["passed"] == 22
    assert payload["projection_parity"]["total"] == 22
    assert payload["projection_isolated_from_legacy"] is True
    projection = payload["projected_monitor_result"]
    assert projection["schema_version"] == "detection_bus_monitor_result_projection_v0_1"
    assert projection["read_only"] is True
    assert projection["authoritative"] is False
    assert projection["routing_enabled"] is False
    assert projection["action_target_consumption_enabled"] is False
    assert projection["claimed"] is True
    assert projection["acked"] is True
    assert projection["consumption_accepted"] is True
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 1
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_projection"] is False
    assert payload["action_target_consumes_projection"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_result_projection(payload) == []


def test_runner_projection_is_after_ack_and_structurally_isolated(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_projection"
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
    )
    assert result.ok is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["schema_version"] == "detection_bus_monitor_query_claim_result_v0_3"
    assert record["result_projection_enabled"] is True
    assert record["projection_parity"]["matched"] is True
    projection = record["projected_monitor_result"]
    output_projection = result.data_outputs["monitor_poll"]["detection_bus_v2_monitor_projection"]
    legacy_result = result.data_outputs["monitor_poll"]["result"]
    original_legacy_point = dict(legacy_result["point"])
    original_record_point = dict(projection["point"])
    output_projection["point"]["x"] = -999
    assert legacy_result["point"] == original_legacy_point
    assert projection["point"] == original_record_point
    names = [item.get("event") for item in events]
    assert names.index("detection_bus_v2_monitor_query_claim") < names.index(
        "detection_bus_v2_monitor_ack_on_legacy_accept"
    ) < names.index("detection_bus_v2_monitor_result_projection")
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_projection_parity_mismatch_is_observable_but_never_routes(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_projection_mismatch"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=_ProjectedScoreMismatchBus(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
    )
    assert result.ok is True
    assert result.data_outputs["monitor_poll"]["consumption_accepted"] is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["projection_parity"]["matched"] is False
    assert record["projection_parity"]["failed_fields"] == ["score"]
    assert record["projected_monitor_result"]["authoritative"] is False
    assert record["projected_monitor_result"]["routing_enabled"] is False
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_v4303_ack_mode_remains_without_projection(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_ack_v4303_compat"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
    )
    assert result.ok is True
    record = result.detection_bus_v2_monitor_results[0]
    assert record["schema_version"] == "detection_bus_monitor_query_claim_result_v0_2"
    assert record["result_projection_enabled"] is False
    assert record["projected_monitor_result"] == {}
    assert record["projection_parity"] == {}
    assert result.data_outputs["monitor_poll"]["detection_bus_v2_monitor_projection"] == {}
