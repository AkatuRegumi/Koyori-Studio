from __future__ import annotations

from datetime import datetime, timedelta, timezone

from automation_studio.blueprint_v2.demo import make_watcher_report_preview_demo_project
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import RuntimeProbeResult, run_minimal_runtime_plan
from automation_studio.watcher_monitor_report import (
    WATCHER_MONITOR_CONSUMPTION_CONTRACT,
    build_monitor_events,
    build_watcher_monitor_payloads,
    render_watcher_monitor_summary_text,
)


def _compile_preview(*, monitor_updates: dict | None = None):
    project = make_watcher_report_preview_demo_project()
    for node in project.nodes:
        if node.id == "monitor_poll" and monitor_updates:
            node.params.update(monitor_updates)
    return compile_blueprint_v2_to_runtime_plan(project, default_registry())


def _watcher_executor(*, created_at: str | None = None):
    def execute(node, plan):
        recognition = {
            "schema_version": "recognition_result_v1",
            "result_type": "watcher_multi_color_match",
            "op": "watcher_multi_color_match",
            "source_node": node.id,
            "source_port": "result",
            "ok": True,
            "matched": True,
            "hit": True,
            "score": 0.99,
            "threshold": 0.85,
            "point": {"x": 120, "y": 133},
            "center": {"x": 120, "y": 133},
            "coordinate_space": "screen",
            "created_at": created_at or datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "watcher_name": "multi_color_report_watcher",
            "watcher_outcome": "found",
            "watcher_attempts": 1,
            "watcher_elapsed_ms": 0,
            "stable_hits_required": 1,
            "stable_hits_current": 1,
            "metadata": {
                "watcher_v2": True,
                "watcher_name": "multi_color_report_watcher",
                "monitor_v2_ready": True,
            },
        }
        return RuntimeProbeResult(True, True, "deterministic monitor consumption test", recognition)

    return execute


def test_monitor_consumption_provenance_reaches_target_and_report():
    result = run_minimal_runtime_plan(_compile_preview(), watcher_probe_executor=_watcher_executor())
    assert result.ok is True

    monitor = result.data_outputs["monitor_poll"]
    consumption = monitor["consumption"]
    assert consumption["schema_version"] == "monitor_consumption_v0_1"
    assert consumption["accepted"] is True
    assert consumption["source_node"] == "watch_multi"
    assert consumption["source_op"] == "watcher_multi_color_match"
    assert consumption["source_watcher_name"] == "multi_color_report_watcher"
    assert consumption["monitor_outcome"] == "event"
    assert consumption["terminal_status"] == "accepted"
    assert consumption["terminal_reason"] == "event_consumed"
    assert consumption["wait_attempted"] is False
    assert monitor["consumed_source_node"] == "watch_multi"

    target = result.action_targets["target_from_multi"]
    metadata = target["metadata"]
    assert metadata["source_monitor_node"] == "monitor_poll"
    assert metadata["source_monitor_name"] == "multi_color_report_monitor"
    assert metadata["source_watcher_node"] == "watch_multi"
    assert metadata["source_watcher_name"] == "multi_color_report_watcher"
    assert metadata["consumption_accepted"] is True

    payloads = build_watcher_monitor_payloads(result, project_path="examples/watcher_report_preview_demo.blueprint_v2.json")
    monitor_payload = payloads["monitor_events.json"]
    monitor_event = monitor_payload["items"][0]
    assert monitor_payload["consumption_contract"] == WATCHER_MONITOR_CONSUMPTION_CONTRACT
    assert monitor_event["consumption_contract"] == WATCHER_MONITOR_CONSUMPTION_CONTRACT
    assert monitor_event["consumption_accepted"] is True
    assert monitor_event["source_node"] == "watch_multi"
    assert monitor_event["source_watcher_name"] == "multi_color_report_watcher"

    summary = payloads["watcher_monitor_summary.json"]
    assert summary["monitor_consumed_count"] == 1
    assert summary["monitor_rejected_count"] == 0
    assert summary["monitor_terminal_reason_counts"] == {"event_consumed": 1}
    assert summary["monitor_op_counts"] == {"monitor_poll_once": 1}
    assert summary["monitor_outcome_counts"] == {"event": 1}
    assert summary["consumption_routes"][0]["source_node"] == "watch_multi"
    assert summary["last_action_target"]["watcher_monitor_provenance"]["source_monitor_node"] == "monitor_poll"

    text = render_watcher_monitor_summary_text(
        summary,
        payloads["watcher_events.json"]["items"],
        monitor_payload["items"],
    )
    assert "consumes=watch_multi:watcher_multi_color_match" in text
    assert "monitor=multi_color_report_monitor watcher=multi_color_report_watcher producer=watch_multi" in text


def test_monitor_consumption_report_explains_stale_rejection():
    stale_created_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(timespec="milliseconds")
    result = run_minimal_runtime_plan(
        _compile_preview(monitor_updates={"max_age_ms": 100}),
        watcher_probe_executor=_watcher_executor(created_at=stale_created_at),
    )
    assert result.ok is True
    monitor = result.data_outputs["monitor_poll"]
    assert monitor["event_found"] is False
    assert monitor["consumption_accepted"] is False
    assert monitor["consumption_rejection_reason"] == "event_stale_or_expired"
    assert "target_from_multi" not in result.action_targets

    event = build_monitor_events(result)[0]
    assert event["freshness_gate_accepted"] is False
    assert event["consumption_rejection_reason"] == "event_stale_or_expired"
    assert event["terminal_reason"] == "event_stale_or_expired"
    assert event["wait_attempted"] is False


def test_monitor_consumption_report_explains_scope_rejection():
    result = run_minimal_runtime_plan(
        _compile_preview(monitor_updates={"scope": "menu", "scope_policy": "explicit_or_any"}),
        watcher_probe_executor=_watcher_executor(),
    )
    assert result.ok is True
    monitor = result.data_outputs["monitor_poll"]
    assert monitor["event_found"] is False
    assert monitor["scope_gate_accepted"] is False
    assert monitor["consumption_accepted"] is False
    assert monitor["consumption_rejection_reason"] == "scope_mismatch"
    assert "target_from_multi" not in result.action_targets

    event = build_monitor_events(result)[0]
    assert event["scope_gate_accepted"] is False
    assert event["consumption_rejection_reason"] == "scope_mismatch"
    assert event["terminal_reason"] == "scope_mismatch"
    assert event["wait_attempted"] is False
