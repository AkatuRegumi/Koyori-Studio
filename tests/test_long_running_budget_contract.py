from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import json
import threading
import time

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    load_blueprint_v2,
    make_blank_project,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.bounded_cycle_gate import (
    BOUNDED_CYCLE_COUNT_COMPLETED,
    BOUNDED_CYCLE_ELAPSED_COMPLETED,
    MAX_BOUNDED_CYCLE_ELAPSED_MS,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_LIVE_AUTO,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
    DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW,
    resolve_saved_blueprint_execution_bounds,
)
from automation_studio.canonical_product_run_service import (
    PRODUCT_RUN_BOUNDED_CYCLE_COMPLETED,
    PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED,
    PRODUCT_RUN_COMPLETED,
    PRODUCT_RUN_CONTINUOUS_NO_WAIT_EXCEEDED,
    PRODUCT_RUN_STEP_BUDGET_EXCEEDED,
)
from automation_studio.nodes import default_registry
from automation_studio.run_battle_report import (
    format_terminal_reason,
    project_run_battle_report,
)
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON,
    RUN_SUMMARY_JSON,
    RUN_SUMMARY_TXT,
    write_run_reports,
)
from automation_studio.runtime_plan.run_history import RUN_HISTORY_LIMIT
from tests.test_scoped_watcher_handoff import (
    _double_tap_project,
    PanelPixels,
    recording_services,
)
from tests.test_task_flow_timed_directional_action import isolated_inputs, owner

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "long_running_budget_contract",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ORIGINAL_DNF_98_BLUEPRINT = Path(
    r"<optional-local-fixture-dir>\start_unified_live_io_budget100k_goal_driven.blueprint_v2.json"
)


def _save_bounded_cycle_loop(
    path: Path,
    *,
    continuous: bool,
    max_cycles: int,
    max_elapsed_ms: int,
    wait_seconds: float = 0.001,
    max_steps: int | None = None,
    run_timeout_ms: int | None = None,
) -> Path:
    project = make_blank_project()
    project.name = "Bounded Cycle Budget Contract"
    project.entry_node = "start"
    if continuous:
        project.settings["run_budget_mode"] = "continuous"
    if max_steps is not None:
        project.settings["max_steps"] = max_steps
    if run_timeout_ms is not None:
        project.settings["run_timeout_ms"] = run_timeout_ms
    project.nodes = [
        BlueprintV2Node("start", "core.start", "开始", params={}),
        BlueprintV2Node(
            "gate",
            "orchestrator.bounded_cycle_gate",
            "循环闸门",
            params={
                "max_cycles": max_cycles,
                "max_elapsed_ms": max_elapsed_ms,
                "max_dispatches": 0,
            },
        ),
        BlueprintV2Node("wait", "core.wait", "协作等待", params={"seconds": wait_seconds}),
        BlueprintV2Node("done", "core.log", "预算结束出口", params={"message": "gate completed"}),
        BlueprintV2Node("fail", "core.log", "失败出口", params={"message": "gate failed"}),
    ]
    project.edges = [
        BlueprintV2Edge("e1", "exec", "start", "success", "gate", "exec_in"),
        BlueprintV2Edge("e2", "exec", "gate", "continue", "wait", "exec_in"),
        BlueprintV2Edge("e3", "exec", "wait", "success", "gate", "exec_in"),
        BlueprintV2Edge("e4", "exec", "gate", "completed", "done", "exec_in"),
        BlueprintV2Edge("e5", "exec", "gate", "failure", "fail", "exec_in"),
    ]
    save_blueprint_v2(project, path)
    return path


def _save_pure_loop(
    path: Path,
    *,
    continuous: bool,
    wait_seconds: float,
    max_steps: int | None = None,
    step_nodes: int = 3,
) -> Path:
    project = make_blank_project()
    project.name = "Continuous Step Loop"
    project.entry_node = "start"
    if continuous:
        project.settings["run_budget_mode"] = "continuous"
    if max_steps is not None:
        project.settings["max_steps"] = max_steps
    nodes = [
        BlueprintV2Node("start", "core.start", "开始", params={}),
        BlueprintV2Node("wait", "core.wait", "等待", params={"seconds": wait_seconds}),
    ]
    edges = [BlueprintV2Edge("e_start", "exec", "start", "success", "wait", "exec_in")]
    prev = "wait"
    for i in range(step_nodes):
        nid = f"step_{i}"
        nodes.append(BlueprintV2Node(nid, "core.log", nid, params={"message": nid}))
        edges.append(BlueprintV2Edge(f"e_{i}", "exec", prev, "success", nid, "exec_in"))
        prev = nid
    edges.append(BlueprintV2Edge("e_loop", "exec", prev, "success", "wait", "exec_in"))
    project.nodes = nodes
    project.edges = edges
    save_blueprint_v2(project, path)
    return path


# ---------------------------------------------------------------------------
# Test 1: Time budget (1h, 2h, 6h, 10h, 24h finite + 0 disabled, controllable clock)
# ---------------------------------------------------------------------------


def test_bounded_cycle_gate_nodespec_allows_multi_hour_up_to_24h_and_rejects_above():
    registry = default_registry()
    spec = registry.get("orchestrator.bounded_cycle_gate")
    param = next(p for p in spec.params if p.name == "max_elapsed_ms")
    assert param.default == 0
    assert param.min_value == 0
    assert param.max_value == MAX_BOUNDED_CYCLE_ELAPSED_MS == 86_400_000

    for valid_ms in (0, 3_600_000, 7_200_000, 21_600_000, 36_000_000, 86_400_000):
        project = make_blank_project()
        project.name = f"Valid {valid_ms}"
        project.entry_node = "start"
        project.nodes = [
            BlueprintV2Node("start", "core.start", "开始", params={}),
            BlueprintV2Node(
                "gate",
                "orchestrator.bounded_cycle_gate",
                "闸门",
                params={"max_cycles": 100, "max_elapsed_ms": valid_ms, "max_dispatches": 0},
            ),
        ]
        project.edges = [BlueprintV2Edge("e1", "exec", "start", "success", "gate", "exec_in")]
        validation = validate_blueprint_v2(project, registry)
        assert validation.errors == [], f"expected valid max_elapsed_ms={valid_ms}, got {validation.errors}"

    for invalid_ms in (-1, 86_400_001):
        project = make_blank_project()
        project.name = f"Invalid {invalid_ms}"
        project.entry_node = "start"
        project.nodes = [
            BlueprintV2Node("start", "core.start", "开始", params={}),
            BlueprintV2Node(
                "gate",
                "orchestrator.bounded_cycle_gate",
                "闸门",
                params={"max_cycles": 100, "max_elapsed_ms": invalid_ms, "max_dispatches": 0},
            ),
        ]
        project.edges = [BlueprintV2Edge("e1", "exec", "start", "success", "gate", "exec_in")]
        validation = validate_blueprint_v2(project, registry)
        assert validation.errors, f"expected rejection for max_elapsed_ms={invalid_ms}"


@pytest.mark.parametrize(
    "budget_ms,step_seconds,expected_cycles",
    [
        (3_600_000, 1200.0, 3),    # 1h: 0s -> 20m -> 40m -> 60m
        (7_200_000, 1800.0, 4),    # 2h: 0s -> 30m -> 60m -> 90m -> 120m
        (21_600_000, 3600.0, 6),   # 6h: 0s -> 1h -> 2h -> ... -> 6h
    ],
)
def test_multi_hour_elapsed_budget_completes_deterministically_with_truthful_reason(
    tmp_path, monkeypatch, budget_ms, step_seconds, expected_cycles
):
    path = _save_bounded_cycle_loop(
        tmp_path / f"budget_{budget_ms}.blueprint_v2.json",
        continuous=True,
        max_cycles=100_000,
        max_elapsed_ms=budget_ms,
        wait_seconds=0.001,
    )
    clock = {"now": 1_000.0}

    def fake_monotonic() -> float:
        value = clock["now"]
        clock["now"] += step_seconds
        return value

    monkeypatch.setattr("automation_studio.bounded_cycle_gate.time.monotonic", fake_monotonic)

    service = CanonicalApplicationRunService()
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.receipt.run_state == "completed"
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED
    assert outcome.receipt.terminal_reason == BOUNDED_CYCLE_ELAPSED_COMPLETED
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    assert outcome.result is not None
    assert "done" in outcome.result.visited
    gate_state = outcome.result.variable_store["__bounded_cycle_gate__:gate"]
    assert gate_state["started_cycles"] == expected_cycles
    assert gate_state["max_elapsed_ms"] == budget_ms
    assert gate_state["elapsed_ms"] >= budget_ms
    assert gate_state["detail"] == BOUNDED_CYCLE_ELAPSED_COMPLETED

    report_dir = tmp_path / f"reports_{budget_ms}"
    written = write_run_reports(
        outcome.result,
        output_dir=report_dir,
        project_path=str(path),
        canonical_outcome=outcome,
        include_project_mirror=False,
    )
    summary = json.loads(written[RUN_SUMMARY_JSON].read_text(encoding="utf-8"))
    summary_txt = written[RUN_SUMMARY_TXT].read_text(encoding="utf-8")
    evidence = json.loads(written[CANONICAL_RUN_EVIDENCE_JSON].read_text(encoding="utf-8"))
    battle = project_run_battle_report(evidence, evidence_path=written[CANONICAL_RUN_EVIDENCE_JSON])

    assert summary["terminal_reason"] == PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED
    assert "循环时间预算已到" in summary["terminal_reason_label"]
    assert summary["budget_termination"]["gate_id"] == "gate"
    assert summary["budget_termination"]["max_elapsed_ms"] == budget_ms
    assert "mode=continuous total_step_limit=unbounded" in summary_txt
    assert battle["terminal_reason"] == PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED
    assert battle["budget_termination"]["gate_id"] == "gate"
    assert "非业务目标完成" in battle["terminal_reason_label"]


def test_disabled_elapsed_budget_zero_does_not_stop_past_six_hours_simulated_clock(tmp_path, monkeypatch):
    path = _save_bounded_cycle_loop(
        tmp_path / "budget_disabled.blueprint_v2.json",
        continuous=True,
        max_cycles=8,
        max_elapsed_ms=0,
        wait_seconds=0.001,
    )
    # Each cycle advances simulated monotonic time by 1 hour -> 8 hours total (> 6h, >> 1h).
    clock = {"now": 500.0}

    def fake_monotonic() -> float:
        value = clock["now"]
        clock["now"] += 3600.0
        return value

    monkeypatch.setattr("automation_studio.bounded_cycle_gate.time.monotonic", fake_monotonic)

    service = CanonicalApplicationRunService()
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.receipt.run_state == "completed"
    # Must NOT have triggered elapsed budget even though elapsed_ms == 28,800,000 (8 hours)!
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_BOUNDED_CYCLE_COMPLETED
    assert outcome.receipt.terminal_reason == BOUNDED_CYCLE_COUNT_COMPLETED
    gate_state = outcome.result.variable_store["__bounded_cycle_gate__:gate"]
    assert gate_state["started_cycles"] == 8
    assert gate_state["max_elapsed_ms"] == 0
    assert gate_state["elapsed_ms"] >= 21_600_000


def test_runtime_debug_panel_distinguishes_budget_completion_from_normal_completion():
    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel

    app = QApplication.instance() or QApplication([])
    panel = RuntimeDebugPanel()

    panel.show_current_run_battle_report(
        {
            "run_id": "run_budget_1h",
            "blueprint": "DNF Loop",
            "state": "completed",
            "started_at": "2026-11-23T00:00:00Z",
            "elapsed_ms": 3_602_437,
            "steps": 93_970,
            "budget_mode": "continuous",
            "execution_ok": True,
            "input_release": True,
            "effect_state": "UNVERIFIED",
            "terminal_reason": PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED,
            "terminal_reason_label": format_terminal_reason(PRODUCT_RUN_BOUNDED_ELAPSED_COMPLETED),
            "budget_termination": {
                "gate_id": "loop_gate_copy",
                "elapsed_ms": 3_602_156,
                "max_elapsed_ms": 3_600_000,
                "started_cycles": 8856,
                "max_cycles": 100_000,
            },
        }
    )
    budget_text = panel.battle_summary.toPlainText()
    assert "本次运行因循环时间预算达到而结束，输入已释放" in budget_text
    assert "本次运行正常结束，输入已释放" not in budget_text
    assert "loop_gate_copy" in budget_text
    assert "bounded_elapsed_budget_completed" in budget_text

    panel.show_current_run_battle_report(
        {
            "run_id": "run_normal_ok",
            "blueprint": "Goal Flow",
            "state": "completed",
            "started_at": "2026-11-23T00:00:00Z",
            "elapsed_ms": 500,
            "steps": 5,
            "budget_mode": "finite",
            "execution_ok": True,
            "input_release": True,
            "effect_state": "VERIFIED",
            "terminal_reason": PRODUCT_RUN_COMPLETED,
            "terminal_reason_label": format_terminal_reason(PRODUCT_RUN_COMPLETED),
        }
    )
    normal_text = panel.battle_summary.toPlainText()
    assert "本次运行正常结束，输入已释放" in normal_text
    panel.close()
    app.processEvents()


# ---------------------------------------------------------------------------
# Test 2: Step budget (finite hard cap vs continuous >100,000 steps + anti-spin + user stop)
# ---------------------------------------------------------------------------


def test_step_budget_distinguishes_finite_cap_antispin_and_continuous_over_100k_steps(tmp_path):
    # (a) Finite mode stops at explicit total step limit with truthful terminal_reason.
    finite_path = _save_pure_loop(
        tmp_path / "finite_cap.blueprint_v2.json",
        continuous=False,
        wait_seconds=0.001,
        max_steps=40,
    )
    service = CanonicalApplicationRunService()
    finite_outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=finite_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert finite_outcome.receipt.ok is False
    assert finite_outcome.receipt.run_state == "failed"
    assert finite_outcome.receipt.terminal_reason == PRODUCT_RUN_STEP_BUDGET_EXCEEDED
    assert finite_outcome.result.run_budget == {
        "mode": "finite",
        "total_step_limit": 40,
        "max_steps": 40,
        "entry_node": "start",
    }

    # (b) Continuous mode with zero cooperative wait triggers anti-spin protection.
    spin_path = _save_pure_loop(
        tmp_path / "continuous_spin.blueprint_v2.json",
        continuous=True,
        wait_seconds=0.0,
        max_steps=60,
    )
    spin_outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=spin_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert spin_outcome.receipt.ok is False
    assert spin_outcome.receipt.run_state == "failed"
    assert spin_outcome.receipt.terminal_reason == PRODUCT_RUN_CONTINUOUS_NO_WAIT_EXCEEDED
    assert spin_outcome.result.run_budget["mode"] == "continuous"
    assert spin_outcome.result.run_budget["total_step_limit"] is None
    assert spin_outcome.result.run_budget["max_steps_between_waits"] == 60

    # (c) Continuous mode with cooperative waits crosses 100,000+ total steps in one run,
    # stops cleanly on explicit user stop, and never fakes business success.
    long_path = _save_pure_loop(
        tmp_path / "continuous_over_100k.blueprint_v2.json",
        continuous=True,
        wait_seconds=0.001,
        max_steps=None,
        step_nodes=400,
    )

    resolved_req = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(
            project_path=long_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert resolved_req.max_steps == DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW

    target_steps = 105_000
    ticket = service.reserve(
        CanonicalApplicationRunRequest(
            project_path=long_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            requested_run_id="run_continuous_over_105k",
            strategy_memory_commit_authorized=False,
        )
    )
    control = service._active[ticket.run_id].control
    outcome_box: list = []
    worker = threading.Thread(target=lambda: outcome_box.append(service.execute(ticket)), daemon=True)
    worker.start()
    try:
        deadline = time.perf_counter() + 60.0
        while worker.is_alive() and control.snapshot()["tick_index"] < target_steps and time.perf_counter() < deadline:
            worker.join(0.01)
        assert control.snapshot()["tick_index"] >= target_steps and worker.is_alive()
    finally:
        service.command(ticket.run_id, "stop", reason="user_stop_after_105k")
        worker.join(timeout=10.0)
    assert not worker.is_alive(), "continuous 105k run failed to stop cleanly"
    outcome = outcome_box[0]

    assert outcome.receipt.run_state == "stopped", f"error={outcome.receipt.error!r} reason={outcome.receipt.terminal_reason!r}"
    assert outcome.receipt.ok is False
    assert outcome.receipt.terminal_reason == "canonical_product_run_stopped"
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True
    assert outcome.result.run_budget["mode"] == "continuous"
    assert outcome.result.run_budget["total_step_limit"] is None
    assert outcome.result.history_retention["visited"]["total"] >= target_steps
    assert len(outcome.result.visited) <= RUN_HISTORY_LIMIT
    assert len(outcome.result.trace) <= RUN_HISTORY_LIMIT
    assert len(outcome.result.log_lines) <= RUN_HISTORY_LIMIT
    assert len(outcome.result.control_events) <= RUN_HISTORY_LIMIT + 4


# ---------------------------------------------------------------------------
# Test 3 & Test 4: Long-run resource stability + H3 / Event-Driven Orchestrator compatibility
# ---------------------------------------------------------------------------


def _observe_runner_emission(monkeypatch, callback):
    # The product observer drains a queue on a different thread. Measure emission,
    # not delivery of pre-stop records from that queue.
    from automation_studio.runtime_plan._runner_state import _RunnerContext
    emit = _RunnerContext.emit_runtime_event

    def observed(ctx, event, **kwargs):
        emit(ctx, event, **kwargs)
        callback({"event": event, **kwargs})

    monkeypatch.setattr(_RunnerContext, "emit_runtime_event", observed)


@pytest.mark.parametrize("trigger", ["node_enter", "active_goal_dispatch_started", "node_exit"])
def test_h3_stop_at_dispatch_boundary(owner, tmp_path, monkeypatch, trigger):
    path = _double_tap_project(tmp_path, direction="右", arrows=True, hold_ms=15,
        tap_hold_ms=5, tap_gap_ms=5, execution_mode="continuous", run_budget_mode="continuous")
    service, ports = isolated_inputs(monkeypatch)
    ticket = owner.reserve(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
        run_timeout_ms=3000, strategy_memory_commit_authorized=False))
    stops, starts = [], []

    def on_event(event):
        if event["event"] == "active_goal_dispatch_started":
            starts.append(time.perf_counter_ns())
        if (not stops and event["event"] == trigger and event.get("node_id") == "invoke"
                and len(ports.events) >= 4):
            assert owner.command(ticket.run_id, "stop", reason="h3_boundary").accepted
            stops.append(time.perf_counter_ns())

    _observe_runner_emission(monkeypatch, on_event)
    run = owner.execute(ticket, services=recording_services(service, PanelPixels("none")))
    assert stops and starts and max(starts) < stops[0]
    assert not [e for e in ports.events if e["action"] == "key_down" and e["ns"] >= stops[0]]
    assert run.receipt.run_state == "stopped" and not ports.held
    assert run.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True


def test_h3_event_driven_continuous_orchestrator_bounded_memory_and_clean_stop(
    owner, tmp_path, monkeypatch
):
    """Verify continuous H3 default action (double_tap_hold) + Scoped Watcher handoffs +
    resumes, bounded controller_task_results retention, and zero post-stop default dispatch."""
    path = _double_tap_project(
        tmp_path,
        direction="右",
        arrows=True,
        hold_ms=15,
        tap_hold_ms=5,
        tap_gap_ms=5,
        execution_mode="continuous",
        run_budget_mode="continuous",
    )
    project = load_blueprint_v2(path)
    project.settings.pop("max_steps", None)
    policy = next(r for r in project.resources if r.id == "policy")
    policy.value["max_actions"] = 400
    policy.value["max_actions_per_second"] = 100
    policy.value["max_action_burst"] = 100
    project.watchers[0].interval_ms = 50
    project.watchers[0].cooldown_ms = 50
    save_blueprint_v2(project, path)

    service, ports = isolated_inputs(monkeypatch)
    pixels = PanelPixels("none")
    services = recording_services(service, pixels)

    handoff_returns = {"count": 0}
    default_dispatches_after_stop = {"count": 0}
    stop_issued = threading.Event()
    run_id = "run_h3_continuous_budget"

    def on_event(event: dict) -> None:
        ev = event.get("event")
        if ev == "default_handoff_return":
            handoff_returns["count"] += 1
            if handoff_returns["count"] >= 2 and not stop_issued.is_set():
                stop_issued.set()
                owner.command(run_id, "stop", reason="operator_stop_h3_continuous")
        elif ev == "active_goal_dispatch_started" and stop_issued.is_set():
            default_dispatches_after_stop["count"] += 1

    def script_watcher_events() -> None:
        time.sleep(0.10)
        pixels.mode = "orange"
        time.sleep(0.25)
        pixels.mode = "none"
        time.sleep(0.15)
        pixels.mode = "orange"
        for _ in range(50):
            if stop_issued.is_set():
                return
            time.sleep(0.1)
        if not stop_issued.is_set():
            stop_issued.set()
            owner.command(run_id, "stop", reason="fallback_stop_h3")

    driver = threading.Thread(target=script_watcher_events, daemon=True)
    driver.start()
    request = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=True,
        run_timeout_ms=0,
        requested_run_id=run_id,
        strategy_memory_commit_authorized=False,
    )
    ticket = owner.reserve(request)
    _observe_runner_emission(monkeypatch, on_event)
    outcome = owner.execute(ticket, services=services)
    driver.join(timeout=5.0)

    assert outcome.receipt.run_state == "stopped", f"error={outcome.receipt.error!r} reason={outcome.receipt.terminal_reason!r}"
    assert outcome.receipt.terminal_reason == "canonical_product_run_stopped"
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True
    assert not ports.held
    assert default_dispatches_after_stop["count"] == 0
    assert outcome.result is not None
    assert outcome.result.run_budget["mode"] == "continuous"
    assert outcome.result.run_budget["total_step_limit"] is None
    assert "controller_task_results" in outcome.result.history_retention
    assert len(outcome.result.controller_task_results) <= RUN_HISTORY_LIMIT
    assert outcome.result.history_retention["controller_task_results"]["total"] >= 2


def test_continuous_history_retention_and_report_size_stay_bounded(tmp_path):
    """Prove that over > RUN_HISTORY_LIMIT continuous cycles, visited/trace/logs/control_events
    and controller_task_results all stay bounded at <= RUN_HISTORY_LIMIT and report output stays compact."""
    path = _save_bounded_cycle_loop(
        tmp_path / "bounded_history_1150.blueprint_v2.json",
        continuous=True,
        max_cycles=RUN_HISTORY_LIMIT + 150,
        max_elapsed_ms=0,
        wait_seconds=0.0002,
    )
    service = CanonicalApplicationRunService()
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            run_timeout_ms=0,
            strategy_memory_commit_authorized=False,
        )
    )
    assert outcome.receipt.ok is True, outcome.receipt.error
    assert outcome.receipt.run_state == "completed"
    assert outcome.receipt.terminal_reason == PRODUCT_RUN_BOUNDED_CYCLE_COMPLETED
    result = outcome.result
    assert result is not None
    assert result.history_retention["visited"]["total"] > RUN_HISTORY_LIMIT * 2
    assert len(result.visited) <= RUN_HISTORY_LIMIT
    assert len(result.trace) <= RUN_HISTORY_LIMIT
    assert len(result.log_lines) <= RUN_HISTORY_LIMIT
    assert len(result.control_events) <= RUN_HISTORY_LIMIT + 4
    assert result.history_retention["controller_task_results"]["limit"] == RUN_HISTORY_LIMIT
    assert len(result.controller_task_results) <= RUN_HISTORY_LIMIT

    bundle_dir = tmp_path / "compact_bundle"
    written = write_run_reports(
        result,
        output_dir=bundle_dir,
        project_path=str(path),
        canonical_outcome=outcome,
        include_project_mirror=False,
    )
    assert written[RUN_SUMMARY_JSON].stat().st_size < 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# Test 5: Real DNF blueprints compatibility (read-only verification)
# ---------------------------------------------------------------------------


def test_new_dnf_event_driven_orchestrator_has_no_hidden_one_hour_cutoff():
    fixture = pytest.importorskip("tests.test_event_driven_orchestrator_closure",
                                  reason="Requires private orchestrator assets")
    source = fixture.DNF_ORCHESTRATOR_PATH
    assert source.exists()
    registry = default_registry()
    project = load_blueprint_v2(source)
    validation = validate_blueprint_v2(project, registry, source_path=source)
    assert validation.errors == []
    compiled = compile_saved_blueprint_product(source, registry=registry)
    assert compiled.plan is not None
    assert project.settings.get("run_budget_mode") == "continuous"
    assert int(project.settings.get("run_timeout_ms", 0) or 0) == 0
    for node in compiled.plan.nodes:
        if node.enabled and node.op == "bounded_cycle_gate":
            assert int(node.params.get("max_elapsed_ms", 0) or 0) == 0
    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(
            project_path=source,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            strategy_memory_commit_authorized=False,
        )
    )
    assert resolved.max_steps == DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW


def test_original_desktop_dnf_98_node_blueprint_compiles_readonly_without_mutation():
    if not ORIGINAL_DNF_98_BLUEPRINT.exists():
        pytest.skip("Original user Desktop DNF 98-node blueprint not present on this machine")

    before_sha = sha256(ORIGINAL_DNF_98_BLUEPRINT.read_bytes()).hexdigest()
    registry = default_registry()
    project = load_blueprint_v2(ORIGINAL_DNF_98_BLUEPRINT)
    assert len(project.nodes) >= 90
    assert project.settings.get("run_budget_mode") == "continuous"
    compiled = compile_saved_blueprint_product(ORIGINAL_DNF_98_BLUEPRINT, registry=registry)
    assert compiled.plan is not None

    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(
            project_path=ORIGINAL_DNF_98_BLUEPRINT,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            strategy_memory_commit_authorized=False,
        )
    )
    assert 1 <= int(resolved.max_steps or 0) <= DEFAULT_CONTINUOUS_NO_WAIT_STEP_WINDOW

    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.dialogs.composition_authoring_dialogs import ExecutionBudgetDialog

    app = QApplication.instance() or QApplication([])
    dialog = ExecutionBudgetDialog(project, ORIGINAL_DNF_98_BLUEPRINT)
    report_text = dialog.report.toPlainText()
    assert "累计总步数不限" in report_text
    assert "loop_gate_copy" in report_text
    dialog.close()
    app.processEvents()

    after_sha = sha256(ORIGINAL_DNF_98_BLUEPRINT.read_bytes()).hexdigest()
    assert after_sha == before_sha, "Original Desktop DNF blueprint must never be modified"


def test_inflight_terminal_history_archive_deduplicates_losslessly(tmp_path):
    from automation_studio.run_reports import (
        expand_inflight_terminal_history_metadata,
        read_canonical_run_evidence,
        share_inflight_terminal_history_metadata,
    )

    static_caps = {"backend_id": "bound_foreground_sendinput_scancode_pyautogui", "blob": "x" * 1200}
    static_parity = {"schema": "parity_v1", "status": "ok", "blob": "y" * 700}
    static_window = {"hwnd": 133492, "title": "DNF"}

    history = []
    for idx in range(12):
        task_result = {
            "ok": False,
            "outcome": "cancelled",
            "detail": f"cancelled_{idx}",
            "controller_result": {
                "controller_kind": "timed_directional_action",
                "input_receipts": [
                    {
                        "phase": phase,
                        "dispatch_started_monotonic": 100.0 + idx + step * 0.05,
                        "input_result": {
                            "ok": True,
                            "action": phase,
                            "key": "right",
                            "backend_capabilities": dict(static_caps),
                            "resolved_window": dict(static_window),
                            "metadata": {
                                "process_integrity_parity": dict(static_parity),
                                "dispatch_id": f"d_{idx}_{step}",
                            },
                        },
                    }
                    for step, phase in enumerate(("key_down", "key_up", "key_down", "key_up"))
                ],
            },
        }
        history.append(
            {
                "task_identity": {"task_id": f"task_{idx}"},
                "task_result": task_result,
                "cancellation_receipt": {
                    "request_id": f"req_{idx}",
                    "status": "CANCELLED",
                    "task_result": json.loads(json.dumps(task_result)),
                },
            }
        )

    original = {"terminal_history": history, "terminal_history_count": len(history)}
    raw_bytes = len(json.dumps(original, ensure_ascii=False).encode("utf-8"))

    compact, shared_table, deduped = share_inflight_terminal_history_metadata(original)
    assert deduped is True
    assert len(shared_table) >= 3
    compact_bytes = len(
        json.dumps({"inflight_task": compact, "shared": shared_table}, ensure_ascii=False).encode("utf-8")
    )
    assert compact_bytes < raw_bytes * 0.40

    # Verify full archive file round-trip through read_canonical_run_evidence
    archive_path = tmp_path / CANONICAL_RUN_EVIDENCE_JSON
    archive_path.write_text(
        json.dumps(
            {
                "schema": "canonical_run_evidence_v0_4",
                "run_id": "run_inflight_dedup",
                "receipt": {"run_id": "run_inflight_dedup"},
                "result": {
                    "run_id": "run_inflight_dedup",
                    "event_bus": {},
                    "detection_events": [],
                    "inflight_task": compact,
                },
                "shared_inflight_receipt_metadata": shared_table,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    restored_archive = read_canonical_run_evidence(archive_path)
    assert "shared_inflight_receipt_metadata" not in restored_archive
    assert restored_archive["result"]["inflight_task"] == original
    # Also test direct expand helper idempotency
    direct_restored = expand_inflight_terminal_history_metadata(
        json.loads(json.dumps(compact)),
        json.loads(json.dumps(shared_table)),
    )
    assert direct_restored == original
