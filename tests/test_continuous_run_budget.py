"""Saved Blueprint execution and retention through the canonical product path."""

from dataclasses import asdict
import json
from pathlib import Path
from threading import Thread
import time

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project,
    make_color_match_binding_demo_project, make_state_machine_scope_event_bus_demo_project, save_blueprint_v2,
)
from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.run_reports import CANONICAL_RUN_EVIDENCE_JSON, read_canonical_run_evidence, read_run_battle_report, write_run_reports
from automation_studio.run_battle_report import KEY_EVENT_LIMIT
from automation_studio.runtime_plan.run_history import DETECTION_HISTORY_LIMIT, RUN_HISTORY_LIMIT
from automation_studio.runtime_plan.runner import RuntimeProbeResult


def saved_loop(tmp_path: Path, *, continuous: bool, seconds: float, width: int, budget: int,
               timeout_ms: int = 0) -> Path:
    nodes = [
        BlueprintV2Node("start", "core.start", "Start"),
        BlueprintV2Node("wait", "core.wait", "Cooperate", params={"seconds": seconds}),
        *[BlueprintV2Node(f"work_{i}", "core.log", f"Work {i}", params={"message": "cycle work"})
          for i in range(width)],
    ]
    route = [node.id for node in nodes] + ["wait"]
    edges = [
        BlueprintV2Edge(f"step_{i}", "exec", previous, "success", following, "exec_in")
        for i, (previous, following) in enumerate(zip(route, route[1:]))
    ]
    path = tmp_path / "loop.blueprint_v2.json"
    settings = {"max_steps": budget, "run_timeout_ms": timeout_ms}
    if continuous:
        settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(BlueprintV2Project(name="Cooperative loop", entry_node="start",
                                       nodes=nodes, edges=edges, settings=settings), path)
    return path


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))


@pytest.mark.parametrize("continuous,seconds,skip_wait,timeout_ms,expected", [
    (False, .002, False, 0, "failed"),
    (True, 0, False, 0, "failed"),
    (True, .002, True, 0, "failed"),
    (True, .02, False, 200, "timeout"),
])
def test_saved_budgets_preserve_finite_limits_and_reject_spins(
        tmp_path, continuous, seconds, skip_wait, timeout_ms, expected):
    path = saved_loop(tmp_path, continuous=continuous, seconds=seconds, width=3,
                      budget=20, timeout_ms=timeout_ms)
    service = CanonicalApplicationRunService()
    outcome = service.run(CanonicalApplicationRunRequest(path, skip_wait=skip_wait))
    assert outcome.result.run_state == expected
    assert outcome.receipt.runner_started and outcome.receipt.unique_runner
    if expected == "failed":
        assert outcome.result.run_control["tick_index"] == 20
        reason = "without a cooperative wait" if continuous else "max_steps exceeded"
        assert reason in outcome.result.error
    else:
        assert outcome.result.run_control["tick_index"] > 20
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


@pytest.mark.parametrize("target_steps", [16_000, 105_000])
def test_same_canonical_run_keeps_bounded_history_and_can_stop(tmp_path, target_steps):
    path = saved_loop(tmp_path, continuous=True, seconds=.001, width=80, budget=100)
    service = CanonicalApplicationRunService()
    ticket = service.reserve(CanonicalApplicationRunRequest(path))
    outcomes = []
    control = service._active[ticket.run_id].control
    worker = Thread(target=lambda: outcomes.append(service.execute(ticket)), daemon=True)
    started = time.perf_counter()
    worker.start()
    try:
        deadline = started + 90
        while worker.is_alive() and control.snapshot()["tick_index"] < target_steps and time.perf_counter() < deadline:
            worker.join(.01)
        snapshot = control.snapshot()
        assert snapshot["tick_index"] >= target_steps and worker.is_alive()
        assert snapshot["run_id"] == ticket.run_id
        assert len(control.events) == RUN_HISTORY_LIMIT
    finally:
        service.command(ticket.run_id, "stop", reason="focused acceptance")
        worker.join(10)
    assert not worker.is_alive()
    outcome, = outcomes
    result = outcome.result
    assert outcome.run_id == result.run_id == ticket.run_id
    assert outcome.receipt.runner_started and outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    assert result.run_state == "stopped"
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert result.history_retention["visited"]["total"] >= target_steps
    assert result.history_retention["visited"]["total"] == result.run_control["tick_index"]
    assert len(result.visited) == len(result.trace) == len(result.log_lines) == RUN_HISTORY_LIMIT
    assert len(result.control_events) == RUN_HISTORY_LIMIT + result.run_control["earlier_lifecycle_event_count"]
    assert result.control_events[-RUN_HISTORY_LIMIT]["sequence"] == result.run_control["recent_event_start_sequence"]
    assert result.control_events[0]["event"] == "created"
    assert result.control_events[-1]["event"] == "finished"
    assert any(event["event"] == "stop_requested" for event in result.control_events)
    paths = write_run_reports(result, output_dir=tmp_path / "reports", canonical_outcome=outcome,
                              include_project_mirror=False)
    archive_bytes = paths[CANONICAL_RUN_EVIDENCE_JSON].stat().st_size
    summary = json.loads(paths["run_summary.json"].read_text(encoding="utf-8"))
    assert guard_blueprint_file(path).ok
    assert summary["entry_node"] == "start"
    assert summary["visited_count"] == result.run_control["tick_index"]
    assert summary["terminal_input_release_confirmed"]
    battle = read_run_battle_report(paths[CANONICAL_RUN_EVIDENCE_JSON])
    assert battle["steps"] == summary["visited_count"]
    assert battle["omitted_visits"] == battle["steps"] - RUN_HISTORY_LIMIT
    assert battle["dropped_trace_entries"] > 0
    assert len(battle["timeline"]) <= KEY_EVENT_LIMIT + 2
    assert battle["state"] == "stopped"
    result_payload = asdict(result)
    print(json.dumps({"run_id": outcome.run_id, "steps": summary["visited_count"], "archive_bytes": archive_bytes,
        "retained_counts": result.history_retention,
        "retained_history_json_bytes": len(json.dumps({key: result_payload[key]
            for key in ("visited", "log_lines", "trace", "control_events")}).encode("utf-8")),
        "wall_ms": round((time.perf_counter() - started) * 1000)}))


def test_canonical_archive_stores_identical_detection_history_once(tmp_path):
    path = tmp_path / "color.blueprint_v2.json"
    save_blueprint_v2(make_color_match_binding_demo_project(), path)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(path))
    assert outcome.result is not None
    assert outcome.result.detection_events == outcome.result.event_bus["events"]
    assert outcome.result.detection_events
    paths = write_run_reports(outcome.result, output_dir=tmp_path / "reports", canonical_outcome=outcome,
                              include_project_mirror=False)
    payload = json.loads(paths[CANONICAL_RUN_EVIDENCE_JSON].read_text(encoding="utf-8"))
    assert payload["schema"] == "canonical_run_evidence_v0_2"
    assert "events" not in payload["result"]["event_bus"]
    assert payload["result"]["event_bus"]["events_ref"] == "#/result/detection_events"
    expanded = read_canonical_run_evidence(paths[CANONICAL_RUN_EVIDENCE_JSON])
    assert expanded["result"] == json.loads(json.dumps(asdict(outcome.result)))


def test_recognition_only_continuous_run_retains_recent_detections(tmp_path):
    project = make_color_match_binding_demo_project()
    project.nodes = [node for node in project.nodes if node.id in {"start", "color_match", "capture_screen"}]
    project.nodes.extend((
        BlueprintV2Node("gate", "orchestrator.bounded_cycle_gate", params={"max_cycles": 300}),
        BlueprintV2Node("wait", "core.wait", params={"seconds": .001}),
    ))
    project.edges = [edge for edge in project.edges if edge.id == "e_capture_color"] + [
        BlueprintV2Edge("begin", "exec", "start", "success", "gate", "exec_in"),
        BlueprintV2Edge("probe", "exec", "gate", "continue", "color_match", "exec_in"),
        BlueprintV2Edge("wait", "exec", "color_match", "success", "wait", "exec_in"),
        BlueprintV2Edge("miss", "exec", "color_match", "failure", "wait", "exec_in"),
        BlueprintV2Edge("cycle", "exec", "wait", "success", "gate", "exec_in"),
    ]
    project.settings.update(run_budget_mode="continuous", max_steps=10)
    path = tmp_path / "observe.blueprint_v2.json"
    save_blueprint_v2(project, path)
    frame = 0

    def observe(node, plan):
        nonlocal frame
        frame += 1
        matched = frame != 151
        return RuntimeProbeResult(True, matched, "recording probe", {
            "matched": matched, "score": .94 if matched else .12, "point": {"x": frame, "y": 180},
            "frame_id": f"frame-{frame}", "metadata": {
                "headless_template_candidate": {"template_revision": 1 if frame <= 150 else 2},
                "headless_template_probe_request": {"source": "recording", "region": {"x": 0, "y": 0}},
                "routing_report": {"candidates": ["recording"]},
                "frame_manifest": {"frame_id": f"frame-{frame}"},
                "wait_attempt_summaries": [{"attempt": frame}],
            },
        })

    services = RuntimeServiceBundle(probe_executor=observe)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(path), services=services)
    assert outcome.receipt.ok, outcome.receipt.error
    bus = outcome.result.event_bus
    assert bus["history_retention"] == {"total": 300, "retained": DETECTION_HISTORY_LIMIT,
                                        "omitted": 300 - DETECTION_HISTORY_LIMIT}
    assert bus["matched_event_total"] == 299
    assert len(outcome.result.detection_events) == DETECTION_HISTORY_LIMIT
    paths = write_run_reports(outcome.result, output_dir=tmp_path / "reports", canonical_outcome=outcome,
                              include_project_mirror=False)
    path = paths[CANONICAL_RUN_EVIDENCE_JSON]
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema"] == "canonical_run_evidence_v0_3"
    candidates = [row for row in raw["shared_detection_metadata"] if row["key"] == "headless_template_candidate"]
    assert [row["value"]["template_revision"] for row in candidates] == [1, 2]
    assert sum(len(row["events"]) for row in candidates) == DETECTION_HISTORY_LIMIT
    assert all("frame_manifest" in event["payload"]["metadata"] for event in raw["result"]["detection_events"])
    expanded = read_canonical_run_evidence(path)
    assert expanded["result"] == json.loads(json.dumps(asdict(outcome.result)))
    assert expanded["receipt"] == outcome.receipt.to_dict()
    assert [event["frame_id"] for event in expanded["result"]["detection_events"] if not event["matched"]] == ["frame-151"]


def test_continuous_keeps_legacy_unbounded_event_lookup_out_of_the_runner(tmp_path):
    project = make_state_machine_scope_event_bus_demo_project()
    project.settings["run_budget_mode"] = "continuous"
    path = tmp_path / "legacy_consumer.blueprint_v2.json"
    save_blueprint_v2(project, path)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(path))
    assert not outcome.receipt.runner_started
    assert "target.from_event_bus requires the full legacy event history" in outcome.receipt.error
