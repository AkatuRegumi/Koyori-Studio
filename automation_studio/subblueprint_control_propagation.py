from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.subblueprint_controlled_runner import (
    SubBlueprintControlledRunnerResult,
    compile_controlled_subblueprint_project,
    create_subblueprint_controlled_runner_demo,
    run_subblueprint_controlled_runner,
    validate_subblueprint_controlled_runner,
)

SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT = "subblueprint_control_propagation_diagnostics_v0_1"
SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED = True
SUBBLUEPRINT_CONTROL_PROPAGATION_DEFAULT_ON = False
SUBBLUEPRINT_CONTROL_PROPAGATION_SELF_CHECK_ONLY = True
SUBBLUEPRINT_CONTROL_PROPAGATION_PAUSE_ENABLED = True
SUBBLUEPRINT_CONTROL_PROPAGATION_STOP_ENABLED = True
SUBBLUEPRINT_CONTROL_PROPAGATION_CANCEL_ENABLED = True
SUBBLUEPRINT_CONTROL_PROPAGATION_FORCED_STACK_CLEANUP = True
SUBBLUEPRINT_CONTROL_PROPAGATION_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_CONTROL_PROPAGATION_GLOBAL_WATCHER_SCHEDULER_ENABLED = False


@dataclass
class SubBlueprintControlScenario:
    name: str
    injection: str
    expected_run_state: str
    expected_ok: bool
    result: SubBlueprintControlledRunnerResult

    def to_dict(self) -> dict[str, Any]:
        payload = self.result.to_dict()
        run = self.result.runtime_result
        return {
            "name": self.name,
            "injection": self.injection,
            "expected_run_state": self.expected_run_state,
            "expected_ok": self.expected_ok,
            "actual_ok": self.result.ok,
            "actual_run_state": run.run_state,
            "visited": list(run.visited),
            "stack_empty": bool(run.subblueprint_call_stack_empty),
            "call_results": list(run.subblueprint_call_results),
            "stack_events": list(run.subblueprint_call_stack_events),
            "control_diagnostics": list(run.subblueprint_control_diagnostics),
            "control_events": list(run.control_events),
            "error": self.result.error or run.error,
            "full_result": payload,
        }


@dataclass
class SubBlueprintControlPropagationResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintControlScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT
    propagation_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED
    default_on: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_DEFAULT_ON
    self_check_only: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_SELF_CHECK_ONLY
    pause_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_PAUSE_ENABLED
    stop_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_STOP_ENABLED
    cancel_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_CANCEL_ENABLED
    forced_stack_cleanup: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_FORCED_STACK_CLEANUP
    real_input_enabled: bool = SUBBLUEPRINT_CONTROL_PROPAGATION_REAL_INPUT_ENABLED
    global_watcher_scheduler_enabled: bool = (
        SUBBLUEPRINT_CONTROL_PROPAGATION_GLOBAL_WATCHER_SCHEDULER_ENABLED
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "propagation_enabled": self.propagation_enabled,
            "default_on": self.default_on,
            "self_check_only": self.self_check_only,
            "pause_enabled": self.pause_enabled,
            "stop_enabled": self.stop_enabled,
            "cancel_enabled": self.cancel_enabled,
            "forced_stack_cleanup": self.forced_stack_cleanup,
            "real_input_enabled": self.real_input_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "project": self.project,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def create_subblueprint_control_propagation_demo(output_dir: str | Path) -> Path:
    return create_subblueprint_controlled_runner_demo(output_dir)


def run_subblueprint_control_propagation(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    max_depth: int = 8,
    max_steps: int = 256,
) -> SubBlueprintControlPropagationResult:
    path = Path(project_path).resolve(strict=False)
    plan = compile_controlled_subblueprint_project(path, registry, max_depth=max_depth)
    scenario_specs = (
        ("baseline_success", "", "completed", True),
        ("pause_resume_nested", "pause_resume_at_nested_call", "completed", True),
        ("stop_nested", "stop_at_nested_call", "stopped", False),
        ("cancel_leaf", "cancel_at_leaf_node", "cancelled", False),
    )
    scenarios: list[SubBlueprintControlScenario] = []
    for name, injection, expected_state, expected_ok in scenario_specs:
        control = create_run_control(run_id=f"subbp_ctrl_{name}")
        result = run_subblueprint_controlled_runner(
            plan,
            registry,
            initial_variable_store={"root_count": 3, "scenario": name},
            max_depth=max_depth,
            max_steps=max_steps,
            run_control=control,
            control_injection=injection,
        )
        scenarios.append(
            SubBlueprintControlScenario(
                name=name,
                injection=injection,
                expected_run_state=expected_state,
                expected_ok=expected_ok,
                result=result,
            )
        )

    report = SubBlueprintControlPropagationResult(
        ok=False,
        project=str(path),
        scenarios=scenarios,
    )
    report.errors = validate_subblueprint_control_propagation(report)
    report.ok = not report.errors
    return report


def _event_names(scenario: SubBlueprintControlScenario) -> list[str]:
    return [str(item.get("event", "")) for item in scenario.result.runtime_result.control_events]


def _runner_stack_events(scenario: SubBlueprintControlScenario) -> list[str]:
    return [
        str(item.get("event", ""))
        for item in scenario.result.runtime_result.subblueprint_call_stack_events
        if item.get("runner_owned")
    ]


def validate_subblueprint_control_propagation(
    result: SubBlueprintControlPropagationResult,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT_INVALID")
    if not result.propagation_enabled:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_MUST_BE_ENABLED")
    if result.default_on:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_MUST_DEFAULT_OFF")
    if not result.self_check_only:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_MUST_BE_SELF_CHECK_ONLY")
    if not result.pause_enabled or not result.stop_enabled or not result.cancel_enabled:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_CONTROL_SURFACE_INCOMPLETE")
    if not result.forced_stack_cleanup:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_STACK_CLEANUP_REQUIRED")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_REAL_INPUT_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_GLOBAL_WATCHER_MUST_BE_DISABLED")

    by_name = {item.name: item for item in result.scenarios}
    required = {"baseline_success", "pause_resume_nested", "stop_nested", "cancel_leaf"}
    missing = sorted(required - set(by_name))
    if missing:
        errors.append("SUBBLUEPRINT_CONTROL_PROPAGATION_SCENARIOS_MISSING: " + ",".join(missing))
        return errors

    for scenario in result.scenarios:
        run = scenario.result.runtime_result
        contract_errors = validate_subblueprint_controlled_runner(scenario.result)
        if contract_errors:
            errors.extend(f"{scenario.name}:{item}" for item in contract_errors)
        if run.run_state != scenario.expected_run_state:
            errors.append(
                f"{scenario.name}:RUN_STATE_MISMATCH expected={scenario.expected_run_state} actual={run.run_state}"
            )
        if scenario.result.ok != scenario.expected_ok:
            errors.append(
                f"{scenario.name}:OUTCOME_MISMATCH expected={scenario.expected_ok} actual={scenario.result.ok}"
            )
        if not run.subblueprint_call_stack_empty:
            errors.append(f"{scenario.name}:STACK_NOT_EMPTY")
        events = _runner_stack_events(scenario)
        if events.count("push") != events.count("pop"):
            errors.append(f"{scenario.name}:RUNNER_STACK_IMBALANCE events={events}")

    baseline = by_name["baseline_success"]
    if baseline.result.runtime_result.visited != ["start", "call_middle", "root_success"]:
        errors.append("baseline_success:PARENT_SUCCESS_ROUTE_INVALID")

    pause = by_name["pause_resume_nested"]
    pause_events = _event_names(pause)
    for expected in ("pause_requested", "pause_wait", "resumed"):
        if expected not in pause_events:
            errors.append(f"pause_resume_nested:MISSING_CONTROL_EVENT {expected}")
    if pause.result.runtime_result.visited != ["start", "call_middle", "root_success"]:
        errors.append("pause_resume_nested:PARENT_RESUME_ROUTE_INVALID")

    for name, expected_interrupt in (("stop_nested", "stopped"), ("cancel_leaf", "cancelled")):
        scenario = by_name[name]
        run = scenario.result.runtime_result
        if run.visited != ["start", "call_middle"]:
            errors.append(f"{name}:PARENT_CONTINUED_AFTER_INTERRUPT visited={run.visited}")
        runner_events = _runner_stack_events(scenario)
        if runner_events != ["push", "control_interrupt", "pop"]:
            errors.append(f"{name}:INTERRUPT_STACK_SEQUENCE_INVALID events={runner_events}")
        if not run.subblueprint_call_results:
            errors.append(f"{name}:CALL_RESULT_MISSING")
        else:
            interrupt = str(run.subblueprint_call_results[0].get("interrupt", ""))
            if interrupt != expected_interrupt:
                errors.append(
                    f"{name}:INTERRUPT_STATE_MISMATCH expected={expected_interrupt} actual={interrupt}"
                )
        interruption_diags = [
            item
            for item in run.subblueprint_control_diagnostics
            if str(item.get("interrupt", "")) == expected_interrupt
        ]
        if not interruption_diags:
            errors.append(f"{name}:INTERRUPTION_DIAGNOSTIC_MISSING")
        if not any(item.get("phase") == "call_stack_cleared" for item in run.subblueprint_control_diagnostics):
            errors.append(f"{name}:STACK_CLEANUP_DIAGNOSTIC_MISSING")

    return errors


def render_subblueprint_control_propagation(
    result: SubBlueprintControlPropagationResult,
) -> str:
    lines = [
        "SubBlueprint Control Propagation & Diagnostics v0.1",
        "===================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"propagation_enabled={result.propagation_enabled}",
        f"default_on={result.default_on}",
        f"self_check_only={result.self_check_only}",
        f"pause_enabled={result.pause_enabled}",
        f"stop_enabled={result.stop_enabled}",
        f"cancel_enabled={result.cancel_enabled}",
        f"forced_stack_cleanup={result.forced_stack_cleanup}",
        f"real_input_enabled={result.real_input_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        f"project={result.project}",
        f"scenarios={len(result.scenarios)} errors={len(result.errors)} warnings={len(result.warnings)}",
        "",
        "Scenarios:",
    ]
    for scenario in result.scenarios:
        run = scenario.result.runtime_result
        interrupts = [
            str(item.get("interrupt", ""))
            for item in run.subblueprint_control_diagnostics
            if item.get("interrupt")
        ]
        lines.append(
            "  - "
            f"{scenario.name}: ok={scenario.result.ok} state={run.run_state} "
            f"visited={','.join(run.visited) or '-'} stack_empty={run.subblueprint_call_stack_empty} "
            f"interrupts={','.join(interrupts) or '-'}"
        )
        for item in run.subblueprint_control_diagnostics:
            if item.get("interrupt") or item.get("phase") in {"call_interrupt", "call_stack_cleared"}:
                lines.append(
                    "      "
                    f"phase={item.get('phase', '-')} call={item.get('call_id', '-') or '-'} "
                    f"depth={item.get('depth', '-')} state={item.get('run_state', '-') or '-'} "
                    f"interrupt={item.get('interrupt', '-') or '-'} "
                    f"point={item.get('interruption_point', '-') or '-'}"
                )
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    if result.warnings:
        lines.extend(["", "Warnings:"])
        lines.extend(f"  - {item}" for item in result.warnings)
    lines.extend(
        [
            "",
            "Boundary:",
            "  - The controlled Runner gate remains explicit, default-off and self-check-only.",
            "  - Pause waits cooperatively at nested checkpoints and resumes the same parent run.",
            "  - Stop/cancel unwind all temporary frames and never follow the parent failure edge.",
            "  - Real input, persistent Runner stacks and Global Watcher Scheduler remain disabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_control_propagation(
    result: SubBlueprintControlPropagationResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_control_propagation.json"
    text_path = output / "subblueprint_control_propagation.txt"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    text_path.write_text(render_subblueprint_control_propagation(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_DEFAULT_ON",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_SELF_CHECK_ONLY",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_PAUSE_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_STOP_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_CANCEL_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_FORCED_STACK_CLEANUP",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_REAL_INPUT_ENABLED",
    "SUBBLUEPRINT_CONTROL_PROPAGATION_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    "SubBlueprintControlScenario",
    "SubBlueprintControlPropagationResult",
    "create_subblueprint_control_propagation_demo",
    "run_subblueprint_control_propagation",
    "validate_subblueprint_control_propagation",
    "render_subblueprint_control_propagation",
    "write_subblueprint_control_propagation",
]
