from pathlib import Path

from automation_studio.blueprint_v2.demo import (
    make_watcher_multi_template_headless_action_target_demo_project,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.detection_bus_monitor_multi_template_ack_legacy_accept import (
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_ACK_CONTRACT,
    DETECTION_BUS_MONITOR_MULTI_TEMPLATE_ACK_PARITY,
    build_detection_bus_monitor_multi_template_ack_legacy_accept,
    check_detection_bus_monitor_multi_template_ack_legacy_accept,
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


class _SelectedTemplateMismatchBus(DetectionBusPrototype):
    def query(self, **kwargs):  # type: ignore[override]
        result = super().query(**kwargs)
        candidates = result.get("candidates") if isinstance(result.get("candidates"), list) else []
        if candidates and isinstance(candidates[-1], dict):
            candidate = dict(candidates[-1])
            payload = dict(candidate.get("payload") or {})
            payload["matched_template"] = "intentional_wrong_template"
            candidate["payload"] = payload
            candidates[-1] = candidate
            result["candidates"] = candidates
        return result


def test_detection_bus_monitor_multi_template_ack_report(tmp_path: Path) -> None:
    payload = build_detection_bus_monitor_multi_template_ack_legacy_accept(
        plan=_plan(),
        project_root=tmp_path,
        project_name="multi-template guarded ack test",
        output_dir=tmp_path / "runs",
    )
    assert payload["ok"] is True
    assert payload["contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_ACK_CONTRACT
    assert payload["parity_contract"] == DETECTION_BUS_MONITOR_MULTI_TEMPLATE_ACK_PARITY
    assert payload["legacy_event_count"] == 1
    assert payload["detection_bus_event_count"] == 1
    assert payload["monitor_ack_result_count"] == 1
    assert payload["selected_template"] == "target_button"
    assert payload["selected_index"] == 1
    assert payload["selection_mode"] == "priority_then_score"
    assert payload["candidate_count"] == 3
    assert payload["parity"]["matched"] is True
    assert payload["parity"]["passed"] == payload["parity"]["total"]
    assert payload["detection_bus_snapshot"]["claimed_event_count"] == 1
    assert payload["detection_bus_snapshot"]["acked_event_count"] == 1
    assert payload["post_ack_unclaimed_query"]["candidate_count"] == 0
    record = payload["monitor_ack_result"]
    assert record["legacy_consumption_accepted"] is True
    assert record["legacy_provenance_matches"] is True
    assert record["selected_template_identity_required"] is True
    assert record["selected_template_identity_matches"] is True
    assert all(record["selected_template_identity_checks"].values())
    assert record["ack_allowed"] is True
    assert record["ack_attempted"] is True
    assert record["ack_succeeded"] is True
    assert record["ack"]["status"] == "legacy_monitor_consumed"
    assert payload["legacy_monitor_authoritative"] is True
    assert payload["monitor_routes_from_detection_bus"] is False
    assert payload["action_target_consumes_detection_bus"] is False
    assert payload["legacy_input_result"]["backend"] == "dry_run"
    assert check_detection_bus_monitor_multi_template_ack_legacy_accept(payload) == []


def test_runner_multi_template_ack_requires_selected_template_identity(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_ack_identity_mismatch"
    result = run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=create_run_control(run_id=run_id),
        detection_bus_v2=_SelectedTemplateMismatchBus(
            run_id=run_id,
            default_ttl_ms=1000,
        ),
        detection_bus_v2_monitor_query_claim=True,
        detection_bus_v2_monitor_ack_on_legacy_accept=True,
    )
    assert result.ok is True
    assert result.data_outputs["monitor_poll"]["consumption_accepted"] is True
    assert result.detection_bus_v2["claimed_event_count"] == 1
    assert result.detection_bus_v2["acked_event_count"] == 0
    record = result.detection_bus_v2_monitor_results[0]
    assert record["legacy_provenance_matches"] is True
    assert record["selected_template_identity_required"] is True
    assert record["selected_template_identity_matches"] is False
    assert record["selected_template_identity_checks"]["matched_template"] is False
    assert record["ack_allowed"] is False
    assert record["ack_attempted"] is False
    assert record["ack_succeeded"] is False
    assert record["ack_skip_reason"] == "selected_template_identity_mismatch"
    assert record["ack"] == {}
    assert result.action_targets["target_from_watcher"]
    assert result.input_results["click_target"]["backend"] == "dry_run"


def test_multi_template_query_claim_mode_remains_unacked_without_ack_opt_in(tmp_path: Path) -> None:
    plan = _plan()
    plan.settings["event_ttl_ms"] = 1000
    assets = prepare_headless_multi_template_action_target_assets(tmp_path)
    executor = WatcherMultiTemplateHeadlessProbeExecutor(
        plan,
        project_root=tmp_path,
        frame=assets["frame"],
    )
    run_id = "run_multi_template_query_claim_compat"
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
    assert record["selected_template_identity_required"] is True
    assert record["selected_template_identity_matches"] is True
    assert record["ack_enabled"] is False
    assert record["ack_skip_reason"] == "ack_disabled"
