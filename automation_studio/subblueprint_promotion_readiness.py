from __future__ import annotations

import json
import threading
import time
import tracemalloc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, Position
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_recursive_dry_run import (
    create_subblueprint_recursive_dry_run_demo,
    run_subblueprint_recursive_dry_run,
)

SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT = "subblueprint_promotion_readiness_safety_budgets_v0_1"
SUBBLUEPRINT_PROMOTION_READINESS_ENABLED = True
SUBBLUEPRINT_PROMOTION_READINESS_DEFAULT_ON = False
SUBBLUEPRINT_PROMOTION_READINESS_SELF_CHECK_ONLY = True
SUBBLUEPRINT_PROMOTION_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_PROMOTION_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_PROMOTION_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_PROMOTION_DEFAULT_MAX_CALLS = 8
SUBBLUEPRINT_PROMOTION_DEFAULT_MAX_NESTED_STEPS = 512
SUBBLUEPRINT_PROMOTION_DEFAULT_PER_CALL_TIMEOUT_MS = 1000
SUBBLUEPRINT_PROMOTION_DEFAULT_RUN_TIMEOUT_MS = 5000
SUBBLUEPRINT_PROMOTION_DEFAULT_REPEAT_RUNS = 24


@dataclass(frozen=True)
class SubBlueprintSafetyBudget:
    max_calls: int = SUBBLUEPRINT_PROMOTION_DEFAULT_MAX_CALLS
    max_nested_steps: int = SUBBLUEPRINT_PROMOTION_DEFAULT_MAX_NESTED_STEPS
    per_call_timeout_ms: int = SUBBLUEPRINT_PROMOTION_DEFAULT_PER_CALL_TIMEOUT_MS
    run_timeout_ms: int = SUBBLUEPRINT_PROMOTION_DEFAULT_RUN_TIMEOUT_MS

    def normalized(self) -> "SubBlueprintSafetyBudget":
        return SubBlueprintSafetyBudget(
            max_calls=max(0, int(self.max_calls)),
            max_nested_steps=max(0, int(self.max_nested_steps)),
            per_call_timeout_ms=max(0, int(self.per_call_timeout_ms)),
            run_timeout_ms=max(0, int(self.run_timeout_ms)),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "max_calls": self.max_calls,
            "max_nested_steps": self.max_nested_steps,
            "per_call_timeout_ms": self.per_call_timeout_ms,
            "run_timeout_ms": self.run_timeout_ms,
        }


@dataclass
class SubBlueprintPromotionScenario:
    name: str
    expected: str
    passed: bool
    run: RuntimeRunResult | None = None
    violation_code: str = ""
    budget_events: list[dict[str, Any]] = field(default_factory=list)
    detail: str = ""
    repetitions: int = 1
    thread_delta: int = 0
    tracemalloc_peak: int = 0

    def to_dict(self) -> dict[str, Any]:
        run = self.run
        return {
            "name": self.name,
            "expected": self.expected,
            "passed": self.passed,
            "violation_code": self.violation_code,
            "budget_events": list(self.budget_events),
            "detail": self.detail,
            "repetitions": self.repetitions,
            "thread_delta": self.thread_delta,
            "tracemalloc_peak": self.tracemalloc_peak,
            "runtime": None if run is None else {
                "ok": run.ok,
                "mode": run.mode,
                "run_state": run.run_state,
                "visited": list(run.visited),
                "error": run.error,
                "variable_store": dict(run.variable_store),
                "call_results": list(run.subblueprint_call_results),
                "stack_events": list(run.subblueprint_call_stack_events),
                "stack_empty": bool(run.subblueprint_call_stack_empty),
                "run_control": dict(run.run_control),
            },
        }


@dataclass
class SubBlueprintPromotionReadinessResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintPromotionScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT
    readiness_enabled: bool = SUBBLUEPRINT_PROMOTION_READINESS_ENABLED
    default_on: bool = SUBBLUEPRINT_PROMOTION_READINESS_DEFAULT_ON
    self_check_only: bool = SUBBLUEPRINT_PROMOTION_READINESS_SELF_CHECK_ONLY
    real_input_enabled: bool = SUBBLUEPRINT_PROMOTION_REAL_INPUT_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_PROMOTION_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_PROMOTION_GLOBAL_WATCHER_SCHEDULER_ENABLED
    promotion_candidate_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "readiness_enabled": self.readiness_enabled,
            "default_on": self.default_on,
            "self_check_only": self.self_check_only,
            "real_input_enabled": self.real_input_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "promotion_candidate_ready": self.promotion_candidate_ready,
            "project": self.project,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _value_matches_type(value: Any, port_type: str, layer: str) -> bool:
    if value is None:
        return True
    if str(layer or "data") == "resource":
        return isinstance(value, (dict, str, Path))
    kind = str(port_type or "any").strip().lower()
    if kind in {"", "any", "json", "object"}:
        return True
    if kind in {"number", "float", "int", "integer"}:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind in {"bool", "boolean"}:
        return isinstance(value, bool)
    if kind in {"string", "str", "text"}:
        return isinstance(value, str)
    if kind in {"list", "array"}:
        return isinstance(value, list)
    if kind in {"dict", "map"}:
        return isinstance(value, dict)
    return True


def create_subblueprint_promotion_readiness_demo(output_dir: str | Path) -> Path:
    output = Path(output_dir)
    root_path = create_subblueprint_recursive_dry_run_demo(output)
    root = load_blueprint_v2(root_path)
    root.nodes = [
        BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
        BlueprintV2Node(
            "call_middle_a", SUBBLUEPRINT_CALL_SPEC, "调用中层 A", Position(220, 0),
            {
                "reference_id": "middle",
                "input_bindings": {"middle_count": "root_count"},
                "output_bindings": {"middle_done": "first_done"},
            },
        ),
        BlueprintV2Node(
            "call_middle_b", SUBBLUEPRINT_CALL_SPEC, "调用中层 B", Position(440, 0),
            {
                "reference_id": "middle",
                "input_bindings": {"middle_count": "root_count"},
                "output_bindings": {"middle_done": "final_done"},
            },
        ),
        BlueprintV2Node("root_success", "core.log", "根成功", Position(680, 0), {"message": "done"}),
        BlueprintV2Node("root_failure", "core.log", "根失败", Position(440, 180), {"message": "failed"}),
    ]
    root.edges = [
        BlueprintV2Edge("root_start_a", "exec", "start", "success", "call_middle_a", "exec_in"),
        BlueprintV2Edge("root_a_b", "exec", "call_middle_a", "success", "call_middle_b", "exec_in"),
        BlueprintV2Edge("root_a_failure", "exec", "call_middle_a", "failure", "root_failure", "exec_in"),
        BlueprintV2Edge("root_b_success", "exec", "call_middle_b", "success", "root_success", "exec_in"),
        BlueprintV2Edge("root_b_failure", "exec", "call_middle_b", "failure", "root_failure", "exec_in"),
    ]
    root.name = "Promotion Readiness Root"
    save_blueprint_v2(root, root_path)
    return root_path


def _run_budgeted(
    plan,
    registry: NodeRegistry,
    *,
    budget: SubBlueprintSafetyBudget,
    fault: str = "",
    delay_ms: int = 0,
    initial_store: dict[str, Any] | None = None,
) -> tuple[RuntimeRunResult, list[dict[str, Any]]]:
    budget = budget.normalized()
    stats = {"calls_used": 0, "nested_steps_used": 0}
    events: list[dict[str, Any]] = []
    control = create_run_control(
        run_timeout_ms=budget.run_timeout_ms,
        run_id=f"subbp_readiness_{fault or 'normal'}",
    )

    def violation(code: str, *, call_id: str, detail: str, parent_store: dict[str, Any]) -> dict[str, Any]:
        events.append({
            "index": len(events) + 1,
            "event": "budget_violation",
            "code": code,
            "call_id": call_id,
            "detail": detail,
            **stats,
            **budget.to_dict(),
        })
        return {"ok": False, "error": f"{code}: {detail}", "parent_store_after": dict(parent_store)}

    def executor(*, call_plan, parent_store, run_control) -> dict[str, Any]:
        call_id = str(call_plan.id)
        if stats["calls_used"] >= budget.max_calls:
            return violation(
                "SUBBLUEPRINT_SAFETY_CALL_BUDGET_EXCEEDED",
                call_id=call_id,
                detail=f"used={stats['calls_used']} max={budget.max_calls}",
                parent_store=parent_store,
            )
        stats["calls_used"] += 1
        started = time.monotonic()
        events.append({
            "index": len(events) + 1,
            "event": "call_started",
            "call_id": call_id,
            **stats,
            **budget.to_dict(),
        })
        if fault == "executor_exception":
            raise RuntimeError("injected executor exception")
        if fault == "global_timeout":
            # Arm the timeout only after the Runner has entered the controlled
            # call boundary.  The former 1 ms whole-run deadline could expire
            # at the parent ``before_node`` checkpoint on slower Windows hosts,
            # making this readiness scenario machine-speed dependent instead
            # of validating timeout propagation across the call boundary.
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)
            run_control.finish("timeout", "injected global timeout at controlled call boundary")
            interrupt = "timeout"
            events.append({
                "index": len(events) + 1,
                "event": "control_interrupt",
                "call_id": call_id,
                "interrupt": interrupt,
                "injected_at_call_boundary": True,
                **stats,
            })
            return {
                "ok": False,
                "interrupt": interrupt,
                "error": "SUBBLUEPRINT_SAFETY_RUN_TIMEOUT: timeout",
                "parent_store_after": dict(parent_store),
            }
        if delay_ms > 0:
            interrupt = run_control.sleep(delay_ms / 1000.0, node_id=call_id, detail="promotion readiness delay")
            if interrupt:
                events.append({
                    "index": len(events) + 1,
                    "event": "control_interrupt",
                    "call_id": call_id,
                    "interrupt": interrupt,
                    **stats,
                })
                return {
                    "ok": False,
                    "interrupt": interrupt,
                    "error": f"SUBBLUEPRINT_SAFETY_RUN_TIMEOUT: {interrupt}",
                    "parent_store_after": dict(parent_store),
                }
        recursive = run_subblueprint_recursive_dry_run(
            plan,
            registry,
            call_id=call_id,
            parent_store=dict(parent_store),
            max_depth=8,
            max_steps=max(1, budget.max_nested_steps or 1),
            run_control=run_control,
        )
        nested_steps = len(recursive.node_visits)
        stats["nested_steps_used"] += nested_steps
        elapsed_ms = int(round((time.monotonic() - started) * 1000))
        if "SUBBLUEPRINT_RECURSIVE_MAX_STEPS_EXCEEDED" in str(recursive.error or ""):
            return violation(
                "SUBBLUEPRINT_SAFETY_STEP_BUDGET_EXCEEDED",
                call_id=call_id,
                detail=f"used={stats['nested_steps_used']} max={budget.max_nested_steps}",
                parent_store=parent_store,
            )
        if stats["nested_steps_used"] > budget.max_nested_steps:
            return violation(
                "SUBBLUEPRINT_SAFETY_STEP_BUDGET_EXCEEDED",
                call_id=call_id,
                detail=f"used={stats['nested_steps_used']} max={budget.max_nested_steps}",
                parent_store=parent_store,
            )
        if budget.per_call_timeout_ms and elapsed_ms > budget.per_call_timeout_ms:
            return violation(
                "SUBBLUEPRINT_SAFETY_PER_CALL_TIMEOUT",
                call_id=call_id,
                detail=f"elapsed_ms={elapsed_ms} max={budget.per_call_timeout_ms}",
                parent_store=parent_store,
            )
        parent_after = dict(recursive.parent_store_after)
        stack_events = [item.to_dict() for item in recursive.stack_events]
        if fault == "invalid_output_type" and call_plan.output_bindings:
            parent_after[str(call_plan.output_bindings[0].parent_field)] = "invalid_bool"
        if fault == "stack_imbalance":
            stack_events.append({"event": "push", "call_id": "injected", "runner_owned": False})
        for binding in call_plan.output_bindings:
            field_name = str(binding.parent_field or "")
            if field_name and field_name in parent_after and not _value_matches_type(
                parent_after[field_name], binding.port_type, binding.layer
            ):
                return violation(
                    "SUBBLUEPRINT_SAFETY_OUTPUT_TYPE_INVALID",
                    call_id=call_id,
                    detail=f"field={field_name} expected={binding.layer}/{binding.port_type}",
                    parent_store=parent_store,
                )
        pushes = sum(1 for item in stack_events if item.get("event") == "push")
        pops = sum(1 for item in stack_events if item.get("event") == "pop")
        if pushes != pops:
            return violation(
                "SUBBLUEPRINT_SAFETY_NESTED_STACK_IMBALANCE",
                call_id=call_id,
                detail=f"pushes={pushes} pops={pops}",
                parent_store=parent_store,
            )
        events.append({
            "index": len(events) + 1,
            "event": "call_completed",
            "call_id": call_id,
            "ok": recursive.ok,
            "elapsed_ms": elapsed_ms,
            "nested_steps": nested_steps,
            **stats,
        })
        return {
            "ok": recursive.ok,
            "error": recursive.error,
            "interrupt": recursive.interrupt_state,
            "interruption_point": recursive.interruption_point,
            "detail": f"elapsed_ms={elapsed_ms} nested_steps={nested_steps}",
            "parent_store_after": parent_after,
            "child_visited": list(recursive.node_visits),
            "frames": [item.to_dict() for item in recursive.frames],
            "stack_events": stack_events,
            "control_diagnostics": list(recursive.control_checkpoints),
        }

    run = run_minimal_runtime_plan(
        plan,
        max_steps=max(4, budget.max_nested_steps + 8),
        self_check=True,
        skip_wait=True,
        initial_variable_store=dict(initial_store or {"root_count": 3}),
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=executor,
        run_control=control,
    )
    events.append({
        "index": len(events) + 1,
        "event": "run_finished",
        "run_state": run.run_state,
        "stack_empty": run.subblueprint_call_stack_empty,
        **stats,
    })
    return run, events


def _first_violation(events: list[dict[str, Any]]) -> str:
    for item in events:
        if item.get("event") == "budget_violation":
            return str(item.get("code", ""))
    return ""


def run_subblueprint_promotion_readiness(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    repeat_runs: int = SUBBLUEPRINT_PROMOTION_DEFAULT_REPEAT_RUNS,
) -> SubBlueprintPromotionReadinessResult:
    path = Path(project_path).resolve(strict=False)
    plan = compile_controlled_subblueprint_project(path, registry, max_depth=8)
    scenarios: list[SubBlueprintPromotionScenario] = []

    def add_runtime(name: str, expected: str, budget: SubBlueprintSafetyBudget, *, fault: str = "", delay_ms: int = 0, check: Callable[[RuntimeRunResult, list[dict[str, Any]], str], bool]) -> None:
        run, events = _run_budgeted(plan, registry, budget=budget, fault=fault, delay_ms=delay_ms)
        code = _first_violation(events)
        scenarios.append(SubBlueprintPromotionScenario(
            name=name,
            expected=expected,
            passed=bool(check(run, events, code)),
            run=run,
            violation_code=code,
            budget_events=events,
            detail=run.error,
        ))

    generous = SubBlueprintSafetyBudget(max_calls=4, max_nested_steps=128, per_call_timeout_ms=1000, run_timeout_ms=3000)
    add_runtime(
        "baseline_success", "two sequential calls complete and stack returns to zero", generous,
        check=lambda run, events, code: run.ok and run.visited == ["start", "call_middle_a", "call_middle_b", "root_success"] and len(run.subblueprint_call_results) == 2 and run.subblueprint_call_stack_empty and not code,
    )
    add_runtime(
        "call_budget_exceeded", "second call is rejected by max-call budget and routes to handled failure", SubBlueprintSafetyBudget(max_calls=1, max_nested_steps=128, per_call_timeout_ms=1000, run_timeout_ms=3000),
        check=lambda run, events, code: code == "SUBBLUEPRINT_SAFETY_CALL_BUDGET_EXCEEDED" and run.visited[-1:] == ["root_failure"] and run.subblueprint_call_stack_empty,
    )
    add_runtime(
        "step_budget_exceeded", "nested step budget rejects the call without committing child outputs", SubBlueprintSafetyBudget(max_calls=4, max_nested_steps=1, per_call_timeout_ms=1000, run_timeout_ms=3000),
        check=lambda run, events, code: code == "SUBBLUEPRINT_SAFETY_STEP_BUDGET_EXCEEDED" and run.visited[-1:] == ["root_failure"] and run.subblueprint_call_stack_empty,
    )
    add_runtime(
        "per_call_timeout", "per-call elapsed budget rejects a delayed structural executor", SubBlueprintSafetyBudget(max_calls=4, max_nested_steps=128, per_call_timeout_ms=1, run_timeout_ms=3000), delay_ms=8,
        check=lambda run, events, code: code == "SUBBLUEPRINT_SAFETY_PER_CALL_TIMEOUT" and run.visited[-1:] == ["root_failure"] and run.subblueprint_call_stack_empty,
    )
    add_runtime(
        "global_timeout", "RunControl timeout interrupts the call and skips the parent failure route", SubBlueprintSafetyBudget(max_calls=4, max_nested_steps=128, per_call_timeout_ms=1000, run_timeout_ms=0), fault="global_timeout", delay_ms=8,
        check=lambda run, events, code: (not run.ok) and run.run_state == "timeout" and run.visited == ["start", "call_middle_a"] and run.subblueprint_call_stack_empty and any(bool(item.get("injected_at_call_boundary")) for item in events),
    )
    add_runtime(
        "executor_exception", "executor exceptions are contained and route through the parent failure edge", generous, fault="executor_exception",
        check=lambda run, events, code: run.visited[-1:] == ["root_failure"] and "EXECUTOR_ERROR" in str(run.subblueprint_call_results[0].get("error", "")) and run.subblueprint_call_stack_empty,
    )
    add_runtime(
        "invalid_output_type", "invalid projected output types are rejected", generous, fault="invalid_output_type",
        check=lambda run, events, code: code == "SUBBLUEPRINT_SAFETY_OUTPUT_TYPE_INVALID" and run.visited[-1:] == ["root_failure"] and run.subblueprint_call_stack_empty,
    )
    add_runtime(
        "nested_stack_imbalance", "unbalanced nested stack evidence is rejected and the Runner stack is cleared", generous, fault="stack_imbalance",
        check=lambda run, events, code: code == "SUBBLUEPRINT_SAFETY_NESTED_STACK_IMBALANCE" and run.visited[-1:] == ["root_failure"] and run.subblueprint_call_stack_empty,
    )

    repeat_runs = max(1, int(repeat_runs))
    threads_before = threading.active_count()
    tracemalloc.start()
    repeat_ok = True
    last_run: RuntimeRunResult | None = None
    repeat_events: list[dict[str, Any]] = []
    try:
        for index in range(repeat_runs):
            last_run, events = _run_budgeted(plan, registry, budget=generous)
            repeat_events.extend({**item, "repetition": index + 1} for item in events[-2:])
            if not (last_run.ok and last_run.subblueprint_call_stack_empty and len(last_run.subblueprint_call_results) == 2):
                repeat_ok = False
                break
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    thread_delta = threading.active_count() - threads_before
    scenarios.append(SubBlueprintPromotionScenario(
        name="repeated_run_leak_guard",
        expected="repeated controlled runs keep stacks balanced and do not grow threads",
        passed=bool(repeat_ok and thread_delta == 0),
        run=last_run,
        budget_events=repeat_events,
        repetitions=repeat_runs,
        thread_delta=thread_delta,
        tracemalloc_peak=int(peak),
        detail=f"repeat_ok={repeat_ok} thread_delta={thread_delta}",
    ))

    report = SubBlueprintPromotionReadinessResult(ok=False, project=str(path), scenarios=scenarios)
    report.errors = validate_subblueprint_promotion_readiness(report)
    report.promotion_candidate_ready = not report.errors
    report.ok = report.promotion_candidate_ready
    return report


def validate_subblueprint_promotion_readiness(result: SubBlueprintPromotionReadinessResult) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT_INVALID")
    if not result.readiness_enabled:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_MUST_BE_ENABLED")
    if result.default_on:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_MUST_DEFAULT_OFF")
    if not result.self_check_only:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_MUST_BE_SELF_CHECK_ONLY")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_REAL_INPUT_MUST_BE_DISABLED")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_GLOBAL_WATCHER_MUST_BE_DISABLED")
    required = {
        "baseline_success", "call_budget_exceeded", "step_budget_exceeded",
        "per_call_timeout", "global_timeout", "executor_exception",
        "invalid_output_type", "nested_stack_imbalance", "repeated_run_leak_guard",
    }
    by_name = {item.name: item for item in result.scenarios}
    missing = sorted(required - set(by_name))
    if missing:
        errors.append("SUBBLUEPRINT_PROMOTION_READINESS_SCENARIOS_MISSING: " + ",".join(missing))
    for item in result.scenarios:
        if not item.passed:
            errors.append(f"SUBBLUEPRINT_PROMOTION_SCENARIO_FAILED: {item.name}: {item.detail}")
        if item.run is not None and not item.run.subblueprint_call_stack_empty:
            errors.append(f"SUBBLUEPRINT_PROMOTION_STACK_NOT_EMPTY: {item.name}")
    return errors


def render_subblueprint_promotion_readiness(result: SubBlueprintPromotionReadinessResult) -> str:
    lines = [
        "SubBlueprint Promotion Readiness & Safety Budgets v0.1",
        "======================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"promotion_candidate_ready={result.promotion_candidate_ready}",
        f"readiness_enabled={result.readiness_enabled}",
        f"default_on={result.default_on}",
        f"self_check_only={result.self_check_only}",
        f"real_input_enabled={result.real_input_enabled}",
        f"persistent_stack_enabled={result.persistent_stack_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        f"project={result.project}",
        f"scenarios={len(result.scenarios)} errors={len(result.errors)} warnings={len(result.warnings)}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        state = item.run.run_state if item.run is not None else "-"
        visited = ",".join(item.run.visited) if item.run is not None else "-"
        lines.append(
            f"  - [{'OK' if item.passed else 'FAIL'}] {item.name}: state={state} "
            f"violation={item.violation_code or '-'} visited={visited or '-'} "
            f"repetitions={item.repetitions} thread_delta={item.thread_delta}"
        )
        lines.append(f"      expected={item.expected}")
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    lines.extend([
        "",
        "Boundary:",
        "  - Readiness is explicit, default-off and self-check-only.",
        "  - Call-count, nested-step, per-call and whole-run budgets are enforced before promotion.",
        "  - Executor exceptions, invalid outputs and stack imbalance remain contained at the call boundary.",
        "  - Real input, persistent Runner stacks and Global Watcher Scheduler remain disabled.",
    ])
    return "\n".join(lines) + "\n"


def write_subblueprint_promotion_readiness(
    result: SubBlueprintPromotionReadinessResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_promotion_readiness.json"
    text_path = output / "subblueprint_promotion_readiness.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_promotion_readiness(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_PROMOTION_READINESS_CONTRACT",
    "SUBBLUEPRINT_PROMOTION_READINESS_ENABLED",
    "SUBBLUEPRINT_PROMOTION_READINESS_DEFAULT_ON",
    "SUBBLUEPRINT_PROMOTION_READINESS_SELF_CHECK_ONLY",
    "SUBBLUEPRINT_PROMOTION_REAL_INPUT_ENABLED",
    "SUBBLUEPRINT_PROMOTION_PERSISTENT_STACK_ENABLED",
    "SUBBLUEPRINT_PROMOTION_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    "SubBlueprintSafetyBudget",
    "SubBlueprintPromotionScenario",
    "SubBlueprintPromotionReadinessResult",
    "create_subblueprint_promotion_readiness_demo",
    "run_subblueprint_promotion_readiness",
    "validate_subblueprint_promotion_readiness",
    "render_subblueprint_promotion_readiness",
    "write_subblueprint_promotion_readiness",
]
