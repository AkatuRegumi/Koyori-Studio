from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_multi_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_result_projection import (
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_CONTRACT,
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY,
    build_detection_bus_monitor_multi_template_result_projection,
    check_detection_bus_monitor_multi_template_result_projection,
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


class _CandidateSummaryMismatchBus(DetectionBusPrototype):
    def query(self, **kwargs):  # type: ignore[override]
        result = super().query(**kwargs)
        candidates = result.get("candidates") if isinstance(result.get("candidates"), list) else []
        if candidates and isinstance(candidates[-1], dict):
            candidate = dict(candidates[-1])
            payload = dict(candidate.get("payload") or {})
            summaries = [dict(item) if isinstance(item, dict) else item for item in payload.get("candidates", [])]
            if summaries and isinstance(summaries[0], dict):
                summaries[0]["name"] = "intentional_projection_summary_mismatch"
            payload["candidates"] = summaries
            candidate["payload"] = payload
            candidates[-1] = candidate
            result["candidates"] = candidates
        return result


def test_detection_bus_monitor_multi_template_projection_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_result_projection(
        plan=_plan(),
        project_root=tmp_path,
        project_name="multi-template result projection test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_projection_result_count"] == 1
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["selection_mode"] == "priority_then_score"
    assert payload["selected_priority"] == 50
    assert payload["candidate_count"] == 3
    assert len(payload["candidate_summary"]) == 3
    assert payload["projection_parity"]["matched"] is True
    assert payload["projection_parity"]["passed"] == 28
    assert payload["projection_parity"]["total"] == 28
    assert payload["projection_isolated_from_legacy"] is True
    projection = payload["projected_monitor_result"]
    assert projection["schema_version"] == "detection_bus_monitor_result_projection_v0_1"
    assert projection["projection_variant"] == "multi_template"
    assert projection["matched_template"] == "target_button"
    assert projection["matched_index"] == 1
    assert projection["selection_mode"] == "priority_then_score"
    assert projection["template_priority"] == 50
    assert projection["candidate_count"] == 3
    assert len(projection["candidates"]) == 3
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
    assert check_detection_bus_monitor_multi_template_result_projection(payload) == []


def test_runner_multi_template_projection_is_after_ack_and_isolated(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_monitor_projection"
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
    assert record["selected_template_identity_required"] is True
    assert record["selected_template_identity_matches"] is True
    assert record["result_projection_enabled"] is True
    assert record["projection_parity"]["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_PROJECTION_PARITY
    assert record["projection_parity"]["matched"] is True
    assert record["projection_parity"]["passed"] == 28
    projection = record["projected_monitor_result"]
    output_projection = result.data_outputs["monitor_poll"]["detection_bus_v2_monitor_projection"]
    legacy_result = result.data_outputs["monitor_poll"]["result"]
    original_legacy_candidates = [dict(item) for item in legacy_result["candidates"]]
    original_record_candidates = [dict(item) for item in projection["candidates"]]
    output_projection["candidates"][0]["name"] = "mutated_output_only"
    assert legacy_result["candidates"] == original_legacy_candidates
    assert projection["candidates"] == original_record_candidates
    names = [item.get("event") for item in events]
    assert names.index("detection_bus_v2_monitor_query_claim") < names.index(
        "detection_bus_v2_monitor_ack_on_legacy_accept"
    ) < names.index("detection_bus_v2_monitor_result_projection")
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_multi_template_candidate_summary_mismatch_is_observable_only(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_projection_summary_mismatch"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=_CandidateSummaryMismatchBus(run_id=run_id, default_ttl_ms=1000),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
        detection_bus_v2_monitor_result_projection=True,
    )
    assert result.ok is True
    assert result.data_outputs["monitor_poll"]["consumption_accepted"] is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 1
    record = result.detection_bus_v2_monitor_results[0]
    assert record["selected_template_identity_matches"] is True
    assert record["projection_parity"]["matched"] is False
    assert record["projection_parity"]["failed_fields"] == ["candidates"]
    assert record["projected_monitor_result"]["authoritative"] is False
    assert record["projected_monitor_result"]["routing_enabled"] is False
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_v4312_multi_template_ack_mode_remains_without_projection(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_ack_v4312_compat"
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
    assert record["selected_template_identity_required"] is True
    assert record["selected_template_identity_matches"] is True
    assert record["result_projection_enabled"] is False
    assert record["projected_monitor_result"] == {}
    assert record["projection_parity"] == {}
    assert result.data_outputs["monitor_poll"]["detection_bus_v2_monitor_projection"] == {}
