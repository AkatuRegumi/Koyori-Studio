from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.models import RuntimePlan
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    create_subblueprint_recursive_dry_run_demo,
    run_subblueprint_recursive_dry_run,
)
from automation_studio.subblueprint_runtime_call_plan import validate_runtime_subblueprint_call_plan

SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT = "subblueprint_controlled_runner_call_stack_v0_1"
SUBBLUEPRINT_CONTROLLED_RUNNER_ENABLED = True
SUBBLUEPRINT_CONTROLLED_RUNNER_DEFAULT_ON = False
SUBBLUEPRINT_CONTROLLED_RUNNER_SELF_CHECK_ONLY = True
SUBBLUEPRINT_CONTROLLED_RUNNER_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_CONTROLLED_RUNNER_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_CONTROLLED_RUNNER_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED = True
SUBBLUEPRINT_CONTROL_FORCED_STACK_CLEANUP_ENABLED = True


@dataclass
class SubBlueprintControlledRunnerResult:
    ok: bool
    project: str
    runtime_result: RuntimeRunResult
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT
    controlled_runner_enabled: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_ENABLED
    controlled_runner_default_on: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_DEFAULT_ON
    self_check_only: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_SELF_CHECK_ONLY
    real_input_enabled: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_REAL_INPUT_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_CONTROLLED_RUNNER_GLOBAL_WATCHER_SCHEDULER_ENABLED
    control_propagation_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED
    forced_stack_cleanup_enabled: bool = SUBBLUEPRINT_CONTROL_FORCED_STACK_CLEANUP_ENABLED

    def to_dict(self) -> dict[str, Any]:
        run = self.runtime_result
        return {
            "contract": self.contract,
            "ok": self.ok,
            "controlled_runner_enabled": self.controlled_runner_enabled,
            "controlled_runner_default_on": self.controlled_runner_default_on,
            "self_check_only": self.self_check_only,
            "real_input_enabled": self.real_input_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "control_propagation_enabled": self.control_propagation_enabled,
            "forced_stack_cleanup_enabled": self.forced_stack_cleanup_enabled,
            "project": self.project,
            "error": self.error,
            "warnings": list(self.warnings),
            "runtime": {
                "ok": run.ok,
                "mode": run.mode,
                "visited": list(run.visited),
                "log_lines": list(run.log_lines),
                "trace": [item.to_dict() for item in run.trace],
                "error": run.error,
                "variable_store": dict(run.variable_store),
                "run_state": run.run_state,
                "run_control": dict(run.run_control),
                "control_events": list(run.control_events),
                "subblueprint_call_results": list(run.subblueprint_call_results),
                "subblueprint_call_stack_events": list(run.subblueprint_call_stack_events),
                "subblueprint_control_diagnostics": list(run.subblueprint_control_diagnostics),
                "subblueprint_call_stack_empty": bool(run.subblueprint_call_stack_empty),
            },
        }


def compile_controlled_subblueprint_project(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
) -> RuntimePlan:
    path = Path(project_path).resolve(strict=False)
    project = load_blueprint_v2(path)
    return compile_blueprint_v2_to_runtime_plan(
        project,
        registry,
        source_path=path,
        include_subblueprint_call_plan=True,
        subblueprint_max_depth=max(1, int(max_depth)),
    )


def run_subblueprint_controlled_runner(
    plan: RuntimePlan,
    registry: NodeRegistry,
    *,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    fault_call_id: str = "",
    run_control: RunControl | None = None,
    control_injection: str = "",
) -> SubBlueprintControlledRunnerResult:
    errors = validate_runtime_subblueprint_call_plan(plan)
    if errors:
        run = RuntimeRunResult(
            ok=False,
            error="SUBBLUEPRINT_CONTROLLED_RUNNER_PLAN_INVALID: " + "; ".join(errors[:8]),
            mode="subblueprint_controlled_rejected",
            run_state="failed",
        )
        return SubBlueprintControlledRunnerResult(
            ok=False,
            project=str(plan.meta.get("source_path", "") or plan.project_name),
            runtime_result=run,
            error=run.error,
        )

    project_path = ""
    if plan.subblueprint_calls:
        project_path = str(plan.subblueprint_calls[0].parent_project)
    control = run_control or create_run_control()

    def _executor(*, call_plan, parent_store, run_control) -> dict[str, Any]:
        interrupt = run_control.checkpoint(
            node_id=str(call_plan.id),
            detail="before_controlled_subblueprint_call",
        )
        if interrupt:
            return {
                "ok": False,
                "error": f"SUBBLUEPRINT_CONTROLLED_RUNNER_INTERRUPTED: {interrupt}",
                "parent_store_after": dict(parent_store),
            }
        recursive = run_subblueprint_recursive_dry_run(
            plan,
            registry,
            call_id=str(call_plan.id),
            parent_store=dict(parent_store),
            max_depth=max_depth,
            max_steps=max_steps,
            fault_call_id=str(fault_call_id or ""),
            run_control=run_control,
            control_injection=str(control_injection or ""),
        )
        return {
            "ok": recursive.ok,
            "error": recursive.error,
            "interrupt": recursive.interrupt_state,
            "interruption_point": recursive.interruption_point,
            "detail": (
                f"frames={len(recursive.frames)} max_depth={recursive.max_observed_stack_depth} "
                f"stack_empty={recursive.stack_empty_at_end}"
            ),
            "parent_store_after": dict(recursive.parent_store_after),
            "child_visited": list(recursive.node_visits),
            "frames": [item.to_dict() for item in recursive.frames],
            "stack_events": [item.to_dict() for item in recursive.stack_events],
            "control_diagnostics": list(recursive.control_checkpoints),
            "control_snapshot": dict(recursive.control_snapshot),
            "control_events": list(recursive.control_events),
        }

    run = run_minimal_runtime_plan(
        plan,
        max_steps=max(1, int(max_steps)),
        self_check=True,
        skip_wait=True,
        initial_variable_store=dict(initial_variable_store or {}),
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=_executor,
        run_control=control,
    )
    error = str(run.error or "")
    ok = bool(run.ok and run.subblueprint_call_stack_empty)
    if not run.subblueprint_call_stack_empty:
        error = error or "SUBBLUEPRINT_CONTROLLED_RUNNER_STACK_NOT_EMPTY"
    return SubBlueprintControlledRunnerResult(
        ok=ok,
        project=project_path or str(plan.project_name),
        runtime_result=run,
        error=error,
    )


def create_subblueprint_controlled_runner_demo(output_dir: str | Path) -> Path:
    return create_subblueprint_recursive_dry_run_demo(output_dir)


def validate_subblueprint_controlled_runner(
    result: SubBlueprintControlledRunnerResult,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT_INVALID")
    if not result.controlled_runner_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_MUST_BE_ENABLED")
    if result.controlled_runner_default_on:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_MUST_DEFAULT_OFF")
    if not result.self_check_only:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_MUST_BE_SELF_CHECK_ONLY")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_REAL_INPUT_MUST_BE_DISABLED")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if not result.control_propagation_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_CONTROL_PROPAGATION_REQUIRED")
    if not result.forced_stack_cleanup_enabled:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_FORCED_STACK_CLEANUP_REQUIRED")
    if not result.runtime_result.subblueprint_call_stack_empty:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_STACK_MUST_BE_EMPTY")
    pushes = sum(
        1
        for item in result.runtime_result.subblueprint_call_stack_events
        if item.get("runner_owned") and item.get("event") == "push"
    )
    pops = sum(
        1
        for item in result.runtime_result.subblueprint_call_stack_events
        if item.get("runner_owned") and item.get("event") == "pop"
    )
    if pushes != pops:
        errors.append(
            f"SUBBLUEPRINT_CONTROLLED_RUNNER_PUSH_POP_IMBALANCE: pushes={pushes} pops={pops}"
        )
    if result.ok and not result.runtime_result.subblueprint_call_results:
        errors.append("SUBBLUEPRINT_CONTROLLED_RUNNER_SUCCESS_WITHOUT_CALLS")
    return errors


def render_subblueprint_controlled_runner(
    result: SubBlueprintControlledRunnerResult,
) -> str:
    run = result.runtime_result
    lines = [
        "SubBlueprint Controlled Runner Call Stack Prototype v0.1",
        "========================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"controlled_runner_enabled={result.controlled_runner_enabled}",
        f"controlled_runner_default_on={result.controlled_runner_default_on}",
        f"self_check_only={result.self_check_only}",
        f"real_input_enabled={result.real_input_enabled}",
        f"persistent_stack_enabled={result.persistent_stack_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        f"control_propagation_enabled={result.control_propagation_enabled}",
        f"forced_stack_cleanup_enabled={result.forced_stack_cleanup_enabled}",
        f"project={result.project}",
        f"runtime_mode={run.mode}",
        f"runtime_ok={run.ok}",
        f"runtime_state={run.run_state}",
        f"visited={','.join(run.visited) or '-'}",
        f"calls={len(run.subblueprint_call_results)}",
        f"stack_events={len(run.subblueprint_call_stack_events)}",
        f"stack_empty_at_end={run.subblueprint_call_stack_empty}",
    ]
    if run.subblueprint_call_results:
        lines.append("")
        lines.append("Calls:")
        for item in run.subblueprint_call_results:
            lines.append(
                f"  - call={item.get('call_id', '')} ok={item.get('ok', False)} "
                f"child_visited={len(item.get('child_visited', []) or [])} "
                f"error={item.get('error', '') or '-'}"
            )
    if run.subblueprint_call_stack_events:
        lines.append("")
        lines.append("Stack events:")
        for item in run.subblueprint_call_stack_events:
            owner = "runner" if item.get("runner_owned") else "recursive"
            lines.append(
                f"  - {owner}:{item.get('event', '')} call={item.get('call_id', '')} "
                f"depth={item.get('depth', 0)} stack={item.get('stack_size', 0)}"
            )
    if run.subblueprint_control_diagnostics:
        lines.append("")
        lines.append("Control diagnostics:")
        for item in run.subblueprint_control_diagnostics:
            lines.append(
                f"  - phase={item.get('phase', '')} call={item.get('call_id', '') or '-'} "
                f"depth={item.get('depth', 0)} state={item.get('run_state', '') or '-'} "
                f"interrupt={item.get('interrupt', '') or '-'} "
                f"parent={item.get('parent_project', '') or '-'} "
                f"child={item.get('child_project', '') or '-'} "
                f"point={item.get('interruption_point', '') or '-'}"
            )
    if result.error:
        lines.append(f"error={result.error}")
    lines.extend(
        [
            "",
            "Boundary:",
            "  - The gate is explicit and defaults off in run_minimal_runtime_plan.",
            "  - The controlled path requires self-check and rejects real probe/input executors.",
            "  - Parent routing is performed by the Runner across virtual call endpoints.",
            "  - Nested children remain delegated to the isolated recursive structural executor.",
            "  - No persistent Runner stack, real input or Global Watcher Scheduler is enabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_controlled_runner(
    result: SubBlueprintControlledRunnerResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_controlled_runner.json"
    text_path = output / "subblueprint_controlled_runner.txt"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    text_path.write_text(render_subblueprint_controlled_runner(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_CONTROLLED_RUNNER_CONTRACT",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_ENABLED",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_DEFAULT_ON",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_SELF_CHECK_ONLY",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_REAL_INPUT_ENABLED",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_PERSISTENT_STACK_ENABLED",
    "SUBBLUEPRINT_CONTROLLED_RUNNER_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED",
    "SUBBLUEPRINT_CONTROL_FORCED_STACK_CLEANUP_ENABLED",
    "SubBlueprintControlledRunnerResult",
    "compile_controlled_subblueprint_project",
    "run_subblueprint_controlled_runner",
    "create_subblueprint_controlled_runner_demo",
    "validate_subblueprint_controlled_runner",
    "render_subblueprint_controlled_runner",
    "write_subblueprint_controlled_runner",
]
