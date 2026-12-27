from __future__ import annotations

import gc
import hashlib
import json
import random
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.runner import RuntimeInputResult
from automation_studio.subblueprint_controlled_real_input import (
    _collect_call_facts as _collect_controlled_call_facts,
    _fake_input_executor,
    _run_once as _run_controlled_once,
    _simulated_parent_authority,
    create_subblueprint_controlled_real_input_demo,
)
from automation_studio.subblueprint_watcher_monitor_limited_enablement import (
    _collect_call_facts as _collect_watcher_call_facts,
    _run_once as _run_watcher_once,
    create_subblueprint_watcher_monitor_limited_demo,
)

SUBBLUEPRINT_LONG_RUN_STABILITY_CONTRACT = (
    "subblueprint_long_run_stability_recovery_torture_matrix_v0_1"
)
SUBBLUEPRINT_LONG_RUN_STABILITY_SCHEMA = (
    "subblueprint_long_run_stability_report_v0_1"
)
SUBBLUEPRINT_LONG_RUN_REPORT_JSON = "subblueprint_long_run_stability.json"
SUBBLUEPRINT_LONG_RUN_REPORT_TEXT = "subblueprint_long_run_stability.txt"


@dataclass(slots=True)
class SubBlueprintLongRunScenario:
    name: str
    ok: bool
    runs: int = 0
    failures_expected: int = 0
    recoveries: int = 0
    detail: str = ""
    error: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SubBlueprintLongRunResult:
    project: str
    seed: int
    cycles: int
    elapsed_ms: int
    ok: bool
    scenarios: list[SubBlueprintLongRunScenario]
    source_immutable: bool
    call_stack_empty: bool
    temporary_monitor_state_empty: bool
    temporary_input_state_empty: bool
    claim_ledger_balanced: bool
    global_watcher_scheduler_enabled: bool = False
    persistent_runner_stack_enabled: bool = False
    real_probe_enabled: bool = False
    unrestricted_real_input_enabled: bool = False
    thread_delta: int = 0
    errors: list[str] = field(default_factory=list)
    schema_version: str = SUBBLUEPRINT_LONG_RUN_STABILITY_SCHEMA
    contract: str = SUBBLUEPRINT_LONG_RUN_STABILITY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "project": self.project,
            "seed": self.seed,
            "cycles": self.cycles,
            "elapsed_ms": self.elapsed_ms,
            "ok": self.ok,
            "source_immutable": self.source_immutable,
            "call_stack_empty": self.call_stack_empty,
            "temporary_monitor_state_empty": self.temporary_monitor_state_empty,
            "temporary_input_state_empty": self.temporary_input_state_empty,
            "claim_ledger_balanced": self.claim_ledger_balanced,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "persistent_runner_stack_enabled": self.persistent_runner_stack_enabled,
            "real_probe_enabled": self.real_probe_enabled,
            "unrestricted_real_input_enabled": self.unrestricted_real_input_enabled,
            "thread_delta": self.thread_delta,
            "errors": list(self.errors),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


class _FailingTransport:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _node, _plan, _results=None) -> RuntimeInputResult:
        self.calls += 1
        return RuntimeInputResult(
            ok=False,
            detail="deterministic long-run transport failure",
            input_result={
                "schema_version": "input_result_v0",
                "ok": False,
                "dry_run": True,
                "error": "deterministic_long_run_transport_failure",
            },
        )


def _tree_hashes(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*.json")):
        if path.name in {
            SUBBLUEPRINT_LONG_RUN_REPORT_JSON,
        }:
            continue
        hashes[str(path.relative_to(root)).replace("\\", "/")] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return hashes


def _all_scopes_disposed(scopes: list[dict[str, Any]]) -> bool:
    return bool(scopes) and all(
        bool(item.get("scope_disposed", False))
        and int(item.get("background_task_count", 0) or 0) == 0
        and int(item.get("subscription_count", 0) or 0) == 0
        and int(item.get("active_scope_count_after", 0) or 0) == 0
        and int(item.get("live_unacked_claim_count_after_cleanup", 0) or 0) == 0
        for item in scopes
    )


def _claim_ledger_ok(scopes: list[dict[str, Any]]) -> bool:
    return bool(scopes) and all(bool(item.get("claim_balance_ok", False)) for item in scopes)


def _controlled_success(root: Path, registry: NodeRegistry) -> tuple[bool, dict[str, Any]]:
    audit, run, session = _run_controlled_once(
        root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
    )
    _events, scopes, records, monitor_empty, input_empty = _collect_controlled_call_facts(run)
    ok = bool(
        audit.ok
        and run.ok
        and session is not None
        and session.dispatch_count == 1
        and len(records) == 1
        and run.subblueprint_call_stack_empty
        and monitor_empty
        and input_empty
        and not session.active
        and _all_scopes_disposed(scopes)
        and _claim_ledger_ok(scopes)
    )
    return ok, {
        "run_state": run.run_state,
        "dispatch_count": 0 if session is None else session.dispatch_count,
        "record_count": len(records),
        "scope_count": len(scopes),
        "stack_empty": bool(run.subblueprint_call_stack_empty),
        "monitor_empty": monitor_empty,
        "input_empty": input_empty,
        "claim_ledger_ok": _claim_ledger_ok(scopes),
        "error": run.error,
    }


def _controlled_interrupt(
    root: Path,
    registry: NodeRegistry,
    injection: str,
    expected_state: str,
) -> tuple[bool, dict[str, Any]]:
    audit, run, session = _run_controlled_once(
        root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=_fake_input_executor,
        control_injection=injection,
    )
    _events, scopes, records, monitor_empty, input_empty = _collect_controlled_call_facts(run)
    ok = bool(
        audit.ok
        and not run.ok
        and run.run_state == expected_state
        and session is not None
        and session.dispatch_count == 0
        and not records
        and run.subblueprint_call_stack_empty
        and monitor_empty
        and input_empty
        and not session.active
        and _all_scopes_disposed(scopes)
        and _claim_ledger_ok(scopes)
    )
    return ok, {
        "run_state": run.run_state,
        "dispatch_count": 0 if session is None else session.dispatch_count,
        "record_count": len(records),
        "scope_count": len(scopes),
        "stack_empty": bool(run.subblueprint_call_stack_empty),
        "monitor_empty": monitor_empty,
        "input_empty": input_empty,
        "claim_ledger_ok": _claim_ledger_ok(scopes),
        "error": run.error,
    }


def _controlled_delegate_failure_recovery(
    root: Path,
    registry: NodeRegistry,
) -> tuple[bool, dict[str, Any]]:
    failing = _FailingTransport()
    audit, run, session = _run_controlled_once(
        root,
        registry,
        enable=True,
        parent_authority=_simulated_parent_authority(),
        input_executor=failing,
    )
    _events, scopes, records, monitor_empty, input_empty = _collect_controlled_call_facts(run)
    failure_trace = list(
        (run.subblueprint_cross_document_debug or {}).get("failure_trace", []) or []
    )
    failure_ok = bool(
        audit.ok
        and not run.ok
        and session is not None
        and failing.calls == 1
        and session.dispatch_count == 1
        and len(records) == 1
        and run.subblueprint_call_stack_empty
        and monitor_empty
        and input_empty
        and not session.active
        and _all_scopes_disposed(scopes)
        and _claim_ledger_ok(scopes)
        and len(failure_trace) >= 2
    )
    recovery_ok, recovery = _controlled_success(root, registry)
    return bool(failure_ok and recovery_ok), {
        "failure_run_state": run.run_state,
        "failure_dispatch_count": 0 if session is None else session.dispatch_count,
        "failure_trace_depth": len(failure_trace),
        "failure_stack_empty": bool(run.subblueprint_call_stack_empty),
        "failure_monitor_empty": monitor_empty,
        "failure_input_empty": input_empty,
        "recovery": recovery,
        "error": run.error,
    }


def _watcher_ack_loss_recovery(
    root: Path,
    registry: NodeRegistry,
) -> tuple[bool, dict[str, Any]]:
    audit, run = _run_watcher_once(
        root,
        registry,
        enable=True,
        monitor_fault_injection="ack_lost",
    )
    events, scopes, temporary_empty = _collect_watcher_call_facts(run)
    released = sum(int(item.get("released_claim_count", 0) or 0) for item in scopes)
    ack_count = sum(int(item.get("ack_count", 0) or 0) for item in scopes)
    fault_ok = bool(
        audit.ok
        and run.ok
        and temporary_empty
        and run.subblueprint_call_stack_empty
        and _all_scopes_disposed(scopes)
        and _claim_ledger_ok(scopes)
        and released >= 1
        and ack_count == 0
    )
    recovery_audit, recovery_run = _run_watcher_once(root, registry, enable=True)
    _recovery_events, recovery_scopes, recovery_empty = _collect_watcher_call_facts(
        recovery_run
    )
    recovery_ok = bool(
        recovery_audit.ok
        and recovery_run.ok
        and recovery_run.subblueprint_call_stack_empty
        and recovery_empty
        and _all_scopes_disposed(recovery_scopes)
        and _claim_ledger_ok(recovery_scopes)
    )
    return bool(fault_ok and recovery_ok), {
        "fault_event_count": len(events),
        "fault_scope_count": len(scopes),
        "released_claim_count": released,
        "ack_count": ack_count,
        "fault_stack_empty": bool(run.subblueprint_call_stack_empty),
        "recovery_stack_empty": bool(recovery_run.subblueprint_call_stack_empty),
        "error": run.error or recovery_run.error,
    }


def run_subblueprint_long_run_stability(
    output_dir: str | Path,
    registry: NodeRegistry,
    *,
    cycles: int = 100,
    seed: int = 20260615,
    operation_recorder: Callable[[str, dict[str, Any]], None] | None = None,
) -> SubBlueprintLongRunResult:
    started = time.perf_counter()
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    controlled_root = create_subblueprint_controlled_real_input_demo(
        destination / "controlled"
    )
    watcher_root = create_subblueprint_watcher_monitor_limited_demo(
        destination / "watcher"
    )
    source_before = _tree_hashes(destination)
    rng = random.Random(int(seed))
    cycle_count = max(6, int(cycles))
    initial_threads = threading.active_count()

    counts: dict[str, int] = {}
    failures: dict[str, int] = {}
    recoveries: dict[str, int] = {}
    last_metrics: dict[str, dict[str, Any]] = {}
    all_ok = True
    stack_empty = True
    monitor_empty = True
    input_empty = True
    claim_balanced = True

    actions = (
        "controlled_success",
        "controlled_cancel",
        "controlled_stop",
        "controlled_timeout",
        "delegate_failure_recovery",
        "watcher_ack_loss_recovery",
    )
    # Guarantee every path at least once, then replay a deterministic mixed load.
    schedule = list(actions)
    while len(schedule) < cycle_count:
        schedule.append(rng.choice(actions))
    schedule = schedule[:cycle_count]

    for index, action in enumerate(schedule):
        counts[action] = counts.get(action, 0) + 1
        if action == "controlled_success":
            ok, metrics = _controlled_success(controlled_root, registry)
        elif action == "controlled_cancel":
            ok, metrics = _controlled_interrupt(
                controlled_root, registry, "cancel_at_leaf_node", "cancelled"
            )
            failures[action] = failures.get(action, 0) + 1
        elif action == "controlled_stop":
            ok, metrics = _controlled_interrupt(
                controlled_root, registry, "stop_at_leaf_node", "stopped"
            )
            failures[action] = failures.get(action, 0) + 1
        elif action == "controlled_timeout":
            ok, metrics = _controlled_interrupt(
                controlled_root, registry, "timeout_at_leaf_node", "timeout"
            )
            failures[action] = failures.get(action, 0) + 1
        elif action == "delegate_failure_recovery":
            ok, metrics = _controlled_delegate_failure_recovery(
                controlled_root, registry
            )
            failures[action] = failures.get(action, 0) + 1
            recoveries[action] = recoveries.get(action, 0) + 1
        else:
            ok, metrics = _watcher_ack_loss_recovery(watcher_root, registry)
            failures[action] = failures.get(action, 0) + 1
            recoveries[action] = recoveries.get(action, 0) + 1

        last_metrics[action] = metrics
        all_ok = all_ok and ok
        stack_empty = stack_empty and bool(
            metrics.get("stack_empty", metrics.get("failure_stack_empty", metrics.get("fault_stack_empty", True)))
        )
        monitor_empty = monitor_empty and bool(
            metrics.get("monitor_empty", metrics.get("failure_monitor_empty", True))
        )
        input_empty = input_empty and bool(
            metrics.get("input_empty", metrics.get("failure_input_empty", True))
        )
        claim_balanced = claim_balanced and bool(
            metrics.get("claim_ledger_ok", True)
        )
        if operation_recorder is not None:
            operation_recorder(
                action,
                {
                    "cycle": index,
                    "ok": ok,
                    "run_state": metrics.get(
                        "run_state", metrics.get("failure_run_state", "")
                    ),
                    "dispatch_count": metrics.get(
                        "dispatch_count",
                        metrics.get("failure_dispatch_count", 0),
                    ),
                },
            )
        if not ok:
            break

    gc.collect()
    final_threads = threading.active_count()
    source_after = _tree_hashes(destination)
    source_immutable = source_before == source_after
    thread_delta = final_threads - initial_threads

    scenarios: list[SubBlueprintLongRunScenario] = []
    for action in actions:
        runs = counts.get(action, 0)
        scenario_ok = runs > 0 and action in last_metrics
        metrics = dict(last_metrics.get(action, {}))
        if metrics:
            if action == "controlled_success":
                scenario_ok = scenario_ok and metrics.get("run_state") == "completed" and not metrics.get("error")
            elif action in {"controlled_cancel", "controlled_stop", "controlled_timeout"}:
                expected = {
                    "controlled_cancel": "cancelled",
                    "controlled_stop": "stopped",
                    "controlled_timeout": "timeout",
                }[action]
                scenario_ok = scenario_ok and metrics.get("run_state") == expected
            elif action == "delegate_failure_recovery":
                recovery = dict(metrics.get("recovery", {}) or {})
                scenario_ok = scenario_ok and metrics.get("failure_run_state") == "failed" and bool(recovery.get("stack_empty")) and recovery.get("run_state") == "completed" and not recovery.get("error")
            elif action == "watcher_ack_loss_recovery":
                scenario_ok = scenario_ok and int(metrics.get("released_claim_count", 0) or 0) >= 1 and bool(metrics.get("recovery_stack_empty")) and not metrics.get("error")
        scenarios.append(
            SubBlueprintLongRunScenario(
                name=action,
                ok=bool(scenario_ok),
                runs=runs,
                failures_expected=failures.get(action, 0),
                recoveries=recoveries.get(action, 0),
                detail=f"runs={runs} expected_failures={failures.get(action, 0)} recoveries={recoveries.get(action, 0)}",
                metrics=metrics,
            )
        )

    errors: list[str] = []
    if not all_ok:
        errors.append("one or more long-run cycles failed")
    if not source_immutable:
        errors.append("saved Blueprint v2 fixture changed during execution")
    if not stack_empty:
        errors.append("temporary SubBlueprint call stack leaked")
    if not monitor_empty:
        errors.append("temporary Watcher/Monitor scope leaked")
    if not input_empty:
        errors.append("temporary controlled-input state leaked")
    if not claim_balanced:
        errors.append("DetectionBus claim ledger became unbalanced")
    if thread_delta > 2:
        errors.append(f"thread count grew unexpectedly: delta={thread_delta}")
    if any(not item.ok for item in scenarios):
        errors.append("one or more required scenario classes did not pass")

    result = SubBlueprintLongRunResult(
        project=str(controlled_root),
        seed=int(seed),
        cycles=cycle_count,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        ok=not errors,
        scenarios=scenarios,
        source_immutable=source_immutable,
        call_stack_empty=stack_empty,
        temporary_monitor_state_empty=monitor_empty,
        temporary_input_state_empty=input_empty,
        claim_ledger_balanced=claim_balanced,
        thread_delta=thread_delta,
        errors=errors,
    )
    write_subblueprint_long_run_stability(result, destination)
    return result


def validate_subblueprint_long_run_stability(
    result: SubBlueprintLongRunResult,
) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != SUBBLUEPRINT_LONG_RUN_STABILITY_SCHEMA:
        errors.append(f"unexpected schema_version: {result.schema_version}")
    if result.contract != SUBBLUEPRINT_LONG_RUN_STABILITY_CONTRACT:
        errors.append(f"unexpected contract: {result.contract}")
    if result.cycles < 6:
        errors.append("long-run matrix must execute at least six cycles")
    if len(result.scenarios) != 6:
        errors.append(f"expected six scenario classes, got {len(result.scenarios)}")
    if result.global_watcher_scheduler_enabled:
        errors.append("Global Watcher Scheduler must remain disabled")
    if result.persistent_runner_stack_enabled:
        errors.append("persistent Runner call stack must remain disabled")
    if result.real_probe_enabled:
        errors.append("real probe must remain disabled")
    if result.unrestricted_real_input_enabled:
        errors.append("unrestricted real input must remain disabled")
    return list(dict.fromkeys(errors))


def render_subblueprint_long_run_stability(
    result: SubBlueprintLongRunResult,
) -> str:
    lines = [
        "Automation Studio V4.35.5 SubBlueprint Long-run Stability / Recovery / Torture Matrix",
        "=" * 86,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"OK: {result.ok}",
        f"Seed: {result.seed}",
        f"Cycles: {result.cycles}",
        f"Elapsed: {result.elapsed_ms / 1000:.3f}s",
        f"Source immutable: {result.source_immutable}",
        f"Call stack empty: {result.call_stack_empty}",
        f"Monitor state empty: {result.temporary_monitor_state_empty}",
        f"Input state empty: {result.temporary_input_state_empty}",
        f"Claim ledger balanced: {result.claim_ledger_balanced}",
        f"Thread delta: {result.thread_delta}",
        "",
        "Scenarios:",
    ]
    for scenario in result.scenarios:
        status = "OK" if scenario.ok else "FAILED"
        lines.append(
            f"  [{status}] {scenario.name}: runs={scenario.runs}, "
            f"expected_failures={scenario.failures_expected}, recoveries={scenario.recoveries}"
        )
    lines.extend(
        [
            "",
            "Safety boundaries:",
            "  global_watcher_scheduler_enabled=False",
            "  persistent_runner_stack_enabled=False",
            "  real_probe_enabled=False",
            "  unrestricted_real_input_enabled=False",
        ]
    )
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    return "\n".join(lines) + "\n"


def write_subblueprint_long_run_stability(
    result: SubBlueprintLongRunResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / SUBBLUEPRINT_LONG_RUN_REPORT_JSON
    text_path = destination / SUBBLUEPRINT_LONG_RUN_REPORT_TEXT
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    text_path.write_text(
        render_subblueprint_long_run_stability(result), encoding="utf-8"
    )
    return json_path, text_path
