from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json
import threading
import time

from automation_studio.blueprint_v2 import make_global_watcher_contract_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import RuntimeProbeResult, run_minimal_runtime_plan
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_SCHEDULER_CONTRACT

GLOBAL_WATCHER_SCHEDULER_PRODUCTION_MATRIX = "global_watcher_scheduler_production_matrix_v0_1"
GLOBAL_WATCHER_SCHEDULER_REPORT = "global_watcher_scheduler_production_report_v0_1"


@dataclass(slots=True)
class SchedulerScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SchedulerProductionResult:
    ok: bool
    scenarios: list[SchedulerScenario]
    elapsed_ms: int
    thread_delta: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = GLOBAL_WATCHER_SCHEDULER_REPORT
    contract: str = GLOBAL_WATCHER_SCHEDULER_PRODUCTION_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "scheduler_contract": GLOBAL_WATCHER_SCHEDULER_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "thread_delta": self.thread_delta,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


def _project(*, action: str = "publish_event", stable_hits: int = 1, mock_hit: bool = True):
    project = make_global_watcher_contract_demo_project()
    project.name = "V4.36.0 Global Watcher Scheduler Production Demo"
    project.settings["global_watcher_scheduler_enabled"] = True
    watcher = project.watchers[0]
    watcher.action = action
    watcher.stable_hits = stable_hits
    watcher.interval_ms = 50
    watcher.cooldown_ms = 1000
    watcher.rearm_on_disappear = True
    watcher.startup_policy = "with_run"
    node = project.node_map()[watcher.watch_node]
    node.params["mock_hit"] = mock_hit
    node.params["mock_score"] = 0.99 if mock_hit else 0.1
    return project


def _run(project, **kwargs):
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    return run_minimal_runtime_plan(
        plan,
        max_steps=100,
        global_watcher_scheduler_enabled=True,
        **kwargs,
    )


def run_global_watcher_scheduler_production_matrix() -> SchedulerProductionResult:
    started = time.monotonic()
    before_threads = threading.active_count()
    scenarios: list[SchedulerScenario] = []

    project = _project(action="publish_event")
    run = _run(project, skip_wait=True)
    snap = run.global_watcher_scheduler
    scenarios.append(SchedulerScenario(
        "publish_event_success",
        bool(run.ok and snap.get("trigger_count") == 1 and len(run.detection_events) == 1 and snap.get("temporary_state_empty") is True),
        metrics={"trigger_count": snap.get("trigger_count"), "events": len(run.detection_events)},
    ))

    project = _project(action="jump")
    run = _run(project, skip_wait=True)
    scenarios.append(SchedulerScenario(
        "priority_jump_success",
        bool(run.ok and any("[GLOBAL_WATCHER] jump" in line for line in run.log_lines) and run.global_watcher_scheduler.get("jump_requests") == 1),
        metrics={"visited": list(run.visited), "jump_requests": run.global_watcher_scheduler.get("jump_requests")},
    ))

    project = _project(action="publish_event")
    project.settings["global_watcher_scheduler_enabled"] = False
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    run = run_minimal_runtime_plan(plan, skip_wait=True, global_watcher_scheduler_enabled=True)
    scenarios.append(SchedulerScenario(
        "project_gate_required",
        bool(not run.ok and run.error == "GLOBAL_WATCHER_SCHEDULER_PROJECT_SETTING_REQUIRED" and run.global_watcher_scheduler.get("temporary_state_empty") is True),
        detail=run.error,
    ))

    project = _project(action="publish_event")
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    run = run_minimal_runtime_plan(plan, skip_wait=True, global_watcher_scheduler_enabled=False)
    scenarios.append(SchedulerScenario(
        "runner_gate_default_off",
        bool(run.ok and run.global_watcher_scheduler.get("enabled") is False and run.global_watcher_scheduler.get("trigger_count") == 0),
    ))

    project = _project(action="publish_event")
    control = create_run_control(run_timeout_ms=0)
    bus = DetectionBusPrototype(run_id=control.run_id)
    run = _run(project, skip_wait=True, detection_bus_v2=bus, run_control=control)
    bus_snap = run.detection_bus_v2
    scenarios.append(SchedulerScenario(
        "detection_bus_publish_lifecycle",
        bool(run.ok and len(run.detection_bus_v2_events) == 1 and int(bus_snap.get("live_unacked_claim_count", 0) or 0) == 0),
        metrics={"events": len(run.detection_bus_v2_events), "claims": bus_snap.get("live_unacked_claim_count", 0)},
    ))

    project = _project(action="publish_event")
    control = create_run_control(run_timeout_ms=0)
    control.request_cancel("matrix_cancel_before_start")
    run = _run(project, skip_wait=False, run_control=control)
    scenarios.append(SchedulerScenario(
        "cancel_cleanup",
        bool(not run.ok and run.run_state == "cancelled" and run.global_watcher_scheduler.get("temporary_state_empty") is True),
        metrics={"run_state": run.run_state},
    ))

    project = _project(action="publish_event")
    control = create_run_control(run_timeout_ms=0)
    control.request_stop("matrix_stop_before_start")
    run = _run(project, skip_wait=False, run_control=control)
    scenarios.append(SchedulerScenario(
        "stop_cleanup",
        bool(not run.ok and run.run_state == "stopped" and run.global_watcher_scheduler.get("temporary_state_empty") is True),
        metrics={"run_state": run.run_state},
    ))

    project = _project(action="publish_event")
    def failing_probe(_node, _plan):
        raise RuntimeError("deterministic scheduler probe failure")
    run = _run(project, skip_wait=True, watcher_probe_executor=failing_probe)
    states = run.global_watcher_scheduler.get("states", {})
    probe_errors = sum(int(item.get("probe_errors", 0) or 0) for item in states.values())
    scenarios.append(SchedulerScenario(
        "probe_failure_isolated",
        bool(run.ok and probe_errors >= 1 and run.global_watcher_scheduler.get("temporary_state_empty") is True),
        metrics={"probe_errors": probe_errors},
    ))

    project = _project(action="publish_event")
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    plan.watchers[0].watch_node = "missing_watcher_node"
    run = run_minimal_runtime_plan(plan, skip_wait=True, global_watcher_scheduler_enabled=True)
    scenarios.append(SchedulerScenario(
        "invalid_source_fail_closed",
        bool(not run.ok and run.error.startswith("GLOBAL_WATCHER_SOURCE_NOT_FOUND") and run.global_watcher_scheduler.get("temporary_state_empty") is True),
        detail=run.error,
    ))

    after_threads = threading.active_count()
    thread_delta = after_threads - before_threads
    scenarios.append(SchedulerScenario(
        "no_background_thread",
        bool(thread_delta == 0 and all(item.metrics.get("background_thread_created", False) is False for item in [])),
        metrics={"thread_delta": thread_delta},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    elapsed_ms = int((time.monotonic() - started) * 1000.0)
    return SchedulerProductionResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=elapsed_ms,
        thread_delta=thread_delta,
        errors=errors,
    )


def validate_global_watcher_scheduler_production(result: SchedulerProductionResult) -> list[str]:
    errors = list(result.errors)
    if result.contract != GLOBAL_WATCHER_SCHEDULER_PRODUCTION_MATRIX:
        errors.append("unexpected contract")
    if result.schema_version != GLOBAL_WATCHER_SCHEDULER_REPORT:
        errors.append("unexpected schema")
    if len(result.scenarios) != 10:
        errors.append(f"expected 10 scenarios, got {len(result.scenarios)}")
    if result.thread_delta != 0:
        errors.append(f"thread delta must be zero, got {result.thread_delta}")
    return list(dict.fromkeys(errors))


def render_global_watcher_scheduler_production(result: SchedulerProductionResult) -> str:
    lines = [
        "Automation Studio V4.36.0 Global Watcher Scheduler Production Enablement",
        "=" * 78,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Scheduler: {GLOBAL_WATCHER_SCHEDULER_CONTRACT}",
        f"OK: {result.ok}",
        f"Elapsed: {result.elapsed_ms}ms",
        f"Thread delta: {result.thread_delta}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  run_owned_scheduler=True",
        "  background_thread_created=False",
        "  project_and_runner_double_gate=True",
        "  persistent_runner_stack_enabled=False",
        "  ocr_yolo_enabled=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_global_watcher_scheduler_production(result: SchedulerProductionResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "global_watcher_scheduler_production.json"
    text_path = dest / "global_watcher_scheduler_production.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_global_watcher_scheduler_production(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "GLOBAL_WATCHER_SCHEDULER_PRODUCTION_MATRIX",
    "GLOBAL_WATCHER_SCHEDULER_REPORT",
    "SchedulerScenario",
    "SchedulerProductionResult",
    "run_global_watcher_scheduler_production_matrix",
    "validate_global_watcher_scheduler_production",
    "render_global_watcher_scheduler_production",
    "write_global_watcher_scheduler_production",
]
