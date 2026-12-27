from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_template_headless_action_target_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_ack_legacy_accept import (
    DETECTION_BUS_MONITOR_ACK_CONTRACT,
    DETECTION_BUS_MONITOR_ACK_PARITY,
    build_detection_bus_monitor_ack_legacy_accept,
    check_detection_bus_monitor_ack_legacy_accept,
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


class _ProvenanceMismatchBus(DetectionBusPrototype):
    def query(self, **kwargs):  # type: ignore[override]
        result = super().query(**kwargs)
        candidates = result.get("candidates") if isinstance(result.get("candidates"), list) else []
        if candidates and isinstance(candidates[-1], dict):
            candidate = dict(candidates[-1])
            payload = dict(candidate.get("payload") or {})
            payload["legacy_event_id"] = "evt_intentional_mismatch"
            candidate["payload"] = payload
            candidates[-1] = candidate
            result["candidates"] = candidates
        return result


def test_detection_bus_monitor_ack_legacy_accept_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_ack_legacy_accept(
        plan=_plan(),
        project_root=tmp_path,
        project_name="monitor ack legacy accept test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_ACK_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_ACK_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_ack_result_count"] == 1
    assert payload["parity"]["matched"] is True
    assert payload["parity"]["passed"] == 16
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 1
    assert payload["post_ack_unclaimed_query"]["candidate_count"] == 0
    record = payload["monitor_ack_result"]
    assert record["legacy_consumption_accepted"] is True
    assert record["legacy_provenance_matches"] is True
    assert record["ack_gate_stage"] == "after_legacy_consumption_finalized"
    assert record["ack_allowed"] is True
    assert record["ack_attempted"] is True
    assert record["ack_succeeded"] is True
    assert record["ack"]["status"] == "legacy_monitor_consumed"
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_ack_legacy_accept(payload) == []


def test_runner_ack_occurs_only_after_legacy_monitor_accept(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_ack_accept"
    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000)
    events: list[dict] = []
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        runtime_event_callback=events.append,
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
    )
    assert result.ok is True
    assert result.data_outputs["monitor_poll"]["consumption_accepted"] is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["ack_criteria"] == {
        "ack_enabled": True,
        "claim_succeeded": True,
        "legacy_consumption_accepted": True,
        "legacy_provenance_matches": True,
        "event_found_parity": True,
    }
    assert record["ack"]["claim_id"] == record["claim"]["claim_id"]
    names = [item.get("event") for item in events]
    assert names.index("detection_bus_v2_monitor_query_claim") < names.index(
        "detection_bus_v2_monitor_ack_on_legacy_accept"
    )
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_runner_does_not_ack_when_legacy_provenance_mismatches(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_ack_provenance_mismatch"
    bus = _ProvenanceMismatchBus(run_id=run_id, default_ttl_ms=1000)
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=bus,
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
    )
    assert result.ok is True
    assert result.data_outputs["monitor_poll"]["consumption_accepted"] is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 0
    record = result.detection_bus_v2_monitor_results[0]
    assert record["legacy_provenance_matches"] is False
    assert record["ack_allowed"] is False
    assert record["ack_attempted"] is False
    assert record["ack_succeeded"] is False
    assert record["ack_skip_reason"] == "legacy_provenance_mismatch"
    assert record["ack"] == {}
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_query_claim_mode_remains_unacked_without_v4303_opt_in(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_watcher_template_headless_assets(tmp_path, output_dir=tmp_path / "runs")
    executor = WatcherTemplateHeadlessProbeExecutor(plan, project_root=tmp_path, frame=assets["frame"])
    run_id = "run_monitor_query_claim_v4302_compat"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=DetectionBusPrototype(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
    )
    assert result.ok is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 0
    record = result.detection_bus_v2_monitor_results[0]
    assert record["ack_enabled"] is False
    assert record["ack_attempted"] is False
    assert record["ack_succeeded"] is False
    assert record["ack_skip_reason"] == "ack_disabled"
