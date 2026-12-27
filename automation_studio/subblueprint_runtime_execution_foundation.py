from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import BlueprintV2Node, Position
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_limited_runtime_candidate import (
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS,
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS,
    SubBlueprintLimitedRuntimeAudit,
    audit_subblueprint_limited_runtime_graph,
)
from automation_studio.subblueprint_cross_document_debug import attach_subblueprint_cross_document_debug
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    create_subblueprint_recursive_dry_run_demo,
    run_subblueprint_recursive_dry_run,
)

SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT = "subblueprint_runtime_execution_foundation_v0_1"
SUBBLUEPRINT_RUNTIME_FOUNDATION_ENABLED = True
SUBBLUEPRINT_RUNTIME_FOUNDATION_DEFAULT_ON = False
SUBBLUEPRINT_RUNTIME_FOUNDATION_NORMAL_MODE = True
SUBBLUEPRINT_RUNTIME_FOUNDATION_SAFE_NODE_ONLY = True
SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_PROBE_ENABLED = False
SUBBLUEPRINT_RUNTIME_FOUNDATION_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_RUNTIME_FOUNDATION_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_RUNTIME_FOUNDATION_PRODUCTION_DEFAULT_ON = False


@dataclass
class SubBlueprintRuntimeFoundationScenario:
    name: str
    expected: str
    passed: bool
    error: str = ""
    audit: SubBlueprintLimitedRuntimeAudit | None = None
    runtime: RuntimeRunResult | None = None

    def to_dict(self) -> dict[str, Any]:
        runtime_payload: dict[str, Any] | None = None
        if self.runtime is not None:
            runtime_payload = {
                "ok": self.runtime.ok,
                "mode": self.runtime.mode,
                "run_state": self.runtime.run_state,
                "visited": list(self.runtime.visited),
                "error": self.runtime.error,
                "variable_store": dict(self.runtime.variable_store),
                "call_results": list(self.runtime.subblueprint_call_results),
                "stack_events": list(self.runtime.subblueprint_call_stack_events),
                "control_diagnostics": list(self.runtime.subblueprint_control_diagnostics),
                "stack_empty": bool(self.runtime.subblueprint_call_stack_empty),
            }
        return {
            "name": self.name,
            "expected": self.expected,
            "passed": self.passed,
            "error": self.error,
            "audit": None if self.audit is None else self.audit.to_dict(),
            "runtime": runtime_payload,
        }


@dataclass
class SubBlueprintRuntimeFoundationResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintRuntimeFoundationScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT
    foundation_enabled: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_ENABLED
    default_on: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_DEFAULT_ON
    normal_mode: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_NORMAL_MODE
    safe_node_only: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_SAFE_NODE_ONLY
    real_input_enabled: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_INPUT_ENABLED
    real_probe_enabled: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_PROBE_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_GLOBAL_WATCHER_SCHEDULER_ENABLED
    production_default_on: bool = SUBBLUEPRINT_RUNTIME_FOUNDATION_PRODUCTION_DEFAULT_ON
    runtime_foundation_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "runtime_foundation_ready": self.runtime_foundation_ready,
            "foundation_enabled": self.foundation_enabled,
            "default_on": self.default_on,
            "normal_mode": self.normal_mode,
            "safe_node_only": self.safe_node_only,
            "real_input_enabled": self.real_input_enabled,
            "real_probe_enabled": self.real_probe_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "production_default_on": self.production_default_on,
            "safe_specs": sorted(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS),
            "safe_ops": sorted(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
            "project": self.project,
            "errors": list(self.errors),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _foundation_rejection(error: str) -> RuntimeRunResult:
    return RuntimeRunResult(
        ok=False,
        error=error,
        mode="subblueprint_runtime_foundation_rejected",
        run_state="failed",
        log_lines=[f"[RUN_BLOCKED] {error}"],
    )


def _run_foundation_once(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable_foundation: bool,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    run_control: RunControl | None = None,
    fault_call_id: str = "",
) -> tuple[SubBlueprintLimitedRuntimeAudit, RuntimeRunResult]:
    audit = audit_subblueprint_limited_runtime_graph(project_path, registry, max_depth=max_depth)
    if not enable_foundation:
        return audit, _foundation_rejection("SUBBLUEPRINT_RUNTIME_FOUNDATION_DISABLED")
    if not audit.ok:
        first = audit.issues[0]
        detail = (
            f"{first.code}: project={first.project} node={first.node_id or '-'} "
            f"spec={first.spec or '-'} {first.detail}"
        ).rstrip()
        return audit, _foundation_rejection("SUBBLUEPRINT_RUNTIME_FOUNDATION_GRAPH_REJECTED: " + detail)

    plan = compile_controlled_subblueprint_project(project_path, registry, max_depth=max_depth)
    control = run_control or create_run_control()

    def executor(*, call_plan, parent_store, run_control) -> dict[str, Any]:
        recursive = run_subblueprint_recursive_dry_run(
            plan,
            registry,
            call_id=str(call_plan.id),
            parent_store=dict(parent_store),
            max_depth=max_depth,
            max_steps=max_steps,
            fault_call_id=str(fault_call_id or ""),
            run_control=run_control,
            limited_runtime_candidate=True,
            allowed_specs=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS),
        )
        return {
            "ok": recursive.ok,
            "error": recursive.error,
            "interrupt": recursive.interrupt_state,
            "interruption_point": recursive.interruption_point,
            "detail": (
                f"foundation=normal safe_nodes_only=True frames={len(recursive.frames)} "
                f"max_depth={recursive.max_observed_stack_depth} "
                f"stack_empty={recursive.stack_empty_at_end}"
            ),
            "parent_store_after": dict(recursive.parent_store_after),
            "child_visited": list(recursive.node_visits),
            "frames": [item.to_dict() for item in recursive.frames],
            "stack_events": [item.to_dict() for item in recursive.stack_events],
            "control_diagnostics": list(recursive.control_checkpoints),
        }

    run = run_minimal_runtime_plan(
        plan,
        max_steps=max(1, int(max_steps)),
        self_check=False,
        skip_wait=False,
        initial_variable_store=dict(initial_variable_store or {}),
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=executor,
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
        run_control=control,
    )
    attach_subblueprint_cross_document_debug(
        run,
        root_project=project_path,
        name="runtime_foundation",
    )
    return audit, run


def run_subblueprint_runtime_execution_foundation(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable_foundation: bool = False,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    fault_call_id: str = "",
) -> SubBlueprintRuntimeFoundationResult:
    path = Path(project_path).resolve(strict=False)
    audit, run = _run_foundation_once(
        path,
        registry,
        enable_foundation=enable_foundation,
        initial_variable_store=initial_variable_store,
        max_depth=max_depth,
        max_steps=max_steps,
        fault_call_id=str(fault_call_id or ""),
    )
    scenario = SubBlueprintRuntimeFoundationScenario(
        name="project_foundation",
        expected="explicit safe-node normal-mode foundation run completes with a balanced temporary stack",
        passed=bool(
            run.ok
            and audit.ok
            and run.mode == "subblueprint_runtime_execution_foundation"
            and run.subblueprint_call_stack_empty
        ),
        error=run.error,
        audit=audit,
        runtime=run,
    )
    result = SubBlueprintRuntimeFoundationResult(ok=False, project=str(path), scenarios=[scenario])
    result.errors = validate_subblueprint_runtime_execution_foundation(result)
    result.runtime_foundation_ready = not result.errors
    result.ok = result.runtime_foundation_ready
    return result


def create_subblueprint_runtime_execution_foundation_demo(output_dir: str | Path) -> Path:
    return create_subblueprint_recursive_dry_run_demo(output_dir)


def run_subblueprint_runtime_execution_foundation_matrix(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintRuntimeFoundationResult:
    root = create_subblueprint_runtime_execution_foundation_demo(output_dir)
    parent_store = {"root_count": 3, "source": "runtime_foundation_self_test"}
    scenarios: list[SubBlueprintRuntimeFoundationScenario] = []

    audit, run = _run_foundation_once(
        root,
        registry,
        enable_foundation=True,
        initial_variable_store=parent_store,
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "baseline_formal_runtime",
        "formal normal-mode entry executes the recursively audited safe graph",
        bool(
            run.ok
            and audit.ok
            and run.mode == "subblueprint_runtime_execution_foundation"
            and run.visited == ["start", "call_middle", "root_success"]
            and run.variable_store.get("final_done") is True
            and run.subblueprint_call_stack_empty
        ),
        run.error,
        audit,
        run,
    ))

    audit, run = _run_foundation_once(
        root,
        registry,
        enable_foundation=False,
        initial_variable_store=parent_store,
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "default_off",
        "formal runtime entry remains blocked unless explicitly enabled",
        run.error == "SUBBLUEPRINT_RUNTIME_FOUNDATION_DISABLED",
        run.error,
        audit,
        run,
    ))

    leaf_path = Path(root).parent / "leaf.json"
    leaf_original = load_blueprint_v2(leaf_path)
    try:
        unsafe_input = load_blueprint_v2(leaf_path)
        unsafe_input.nodes.append(
            BlueprintV2Node(
                "unsafe_key",
                "input.key_press",
                "unsafe",
                Position(800, 0),
                {"key": "F4"},
            )
        )
        save_blueprint_v2(unsafe_input, leaf_path)
        audit, run = _run_foundation_once(
            root,
            registry,
            enable_foundation=True,
            initial_variable_store=parent_store,
        )
        scenarios.append(SubBlueprintRuntimeFoundationScenario(
            "unsafe_graph_rejected",
            "input authority is rejected by recursive graph audit before the first Runtime node",
            bool(
                not run.ok
                and "SUBBLUEPRINT_RUNTIME_FOUNDATION_GRAPH_REJECTED" in run.error
                and "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE" in run.error
                and not run.visited
            ),
            run.error,
            audit,
            run,
        ))
    finally:
        save_blueprint_v2(leaf_original, leaf_path)

    plan = compile_controlled_subblueprint_project(root, registry, max_depth=8)
    direct = run_minimal_runtime_plan(
        plan,
        self_check=True,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "self_check_mode_rejected",
        "formal runtime foundation is a normal-mode entry, not the old structural self-check gate",
        direct.error == "SUBBLUEPRINT_RUNTIME_FOUNDATION_REQUIRES_NORMAL_MODE",
        direct.error,
        runtime=direct,
    ))

    direct = run_minimal_runtime_plan(
        plan,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        subblueprint_runtime_execution_foundation=True,
        subblueprint_runtime_foundation_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
        probe_executor=lambda *_: None,
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "real_executor_rejected",
        "real probe/watcher/input executors cannot enter the V4.35.0 foundation",
        direct.error == "SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_EXECUTOR_FORBIDDEN",
        direct.error,
        runtime=direct,
    ))

    direct = run_minimal_runtime_plan(
        plan,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        subblueprint_runtime_execution_foundation=True,
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "allowlist_required",
        "formal foundation refuses execution without an explicit Runtime-op allowlist",
        direct.error == "SUBBLUEPRINT_RUNTIME_FOUNDATION_ALLOWLIST_REQUIRED",
        direct.error,
        runtime=direct,
    ))

    audit, run = _run_foundation_once(
        root,
        registry,
        enable_foundation=True,
        initial_variable_store=parent_store,
        fault_call_id="call_leaf",
    )
    scenarios.append(SubBlueprintRuntimeFoundationScenario(
        "child_failure_contained",
        "nested failure unwinds to the parent failure route and leaves no temporary frame",
        bool(
            run.ok
            and audit.ok
            and run.mode == "subblueprint_runtime_execution_foundation"
            and run.visited == ["start", "call_middle", "root_failure"]
            and run.subblueprint_call_stack_empty
            and run.variable_store.get("final_done") is not True
        ),
        run.error,
        audit,
        run,
    ))

    result = SubBlueprintRuntimeFoundationResult(ok=False, project=str(root), scenarios=scenarios)
    result.errors = validate_subblueprint_runtime_execution_foundation(result, matrix=True)
    result.runtime_foundation_ready = not result.errors
    result.ok = result.runtime_foundation_ready
    return result


def validate_subblueprint_runtime_execution_foundation(
    result: SubBlueprintRuntimeFoundationResult,
    *,
    matrix: bool = False,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT_INVALID")
    if not result.foundation_enabled:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_MUST_BE_ENABLED")
    if result.default_on:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_MUST_DEFAULT_OFF")
    if not result.normal_mode:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_NORMAL_MODE_REQUIRED")
    if not result.safe_node_only:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_SAFE_NODE_ONLY_REQUIRED")
    if result.real_input_enabled or result.real_probe_enabled:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_REAL_EXECUTION_AUTHORITY_MUST_BE_DISABLED")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if result.production_default_on:
        errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_PRODUCTION_MUST_DEFAULT_OFF")
    if matrix:
        required = {
            "baseline_formal_runtime",
            "default_off",
            "unsafe_graph_rejected",
            "self_check_mode_rejected",
            "real_executor_rejected",
            "allowlist_required",
            "child_failure_contained",
        }
        missing = sorted(required - {item.name for item in result.scenarios})
        if missing:
            errors.append("SUBBLUEPRINT_RUNTIME_FOUNDATION_SCENARIOS_MISSING: " + ",".join(missing))
    for scenario in result.scenarios:
        if not scenario.passed:
            errors.append(f"SUBBLUEPRINT_RUNTIME_FOUNDATION_SCENARIO_FAILED: {scenario.name}: {scenario.error}")
        if scenario.runtime is not None and not scenario.runtime.subblueprint_call_stack_empty:
            errors.append(f"SUBBLUEPRINT_RUNTIME_FOUNDATION_STACK_NOT_EMPTY: {scenario.name}")
    return errors


def render_subblueprint_runtime_execution_foundation(
    result: SubBlueprintRuntimeFoundationResult,
) -> str:
    lines = [
        "SubBlueprint Runtime Execution Foundation v0.1",
        "================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"runtime_foundation_ready={result.runtime_foundation_ready}",
        f"foundation_enabled={result.foundation_enabled}",
        f"default_on={result.default_on}",
        f"normal_mode={result.normal_mode}",
        f"safe_node_only={result.safe_node_only}",
        f"production_default_on={result.production_default_on}",
        f"real_input_enabled={result.real_input_enabled}",
        f"real_probe_enabled={result.real_probe_enabled}",
        f"persistent_stack_enabled={result.persistent_stack_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        f"safe_specs={len(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS)}",
        f"safe_ops={len(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS)}",
        f"project={result.project}",
        f"scenarios={len(result.scenarios)} errors={len(result.errors)}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        mode = item.runtime.mode if item.runtime is not None else "-"
        visited = ",".join(item.runtime.visited) if item.runtime is not None else "-"
        lines.append(
            f"  - [{'OK' if item.passed else 'FAIL'}] {item.name}: "
            f"mode={mode} visited={visited or '-'} error={item.error or '-'}"
        )
        lines.append(f"      expected={item.expected}")
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    lines.extend([
        "",
        "Boundary:",
        "  - V4.35.0 introduces a stable formal entry but it remains explicit and default-off.",
        "  - Exact recursive NodeSpec and Runtime-op allowlists remain mandatory.",
        "  - Real input/probe executors, persistent stacks and Global Watcher Scheduler remain disabled.",
        "  - This foundation is the base for later controlled input inheritance; it is not unrestricted production execution.",
    ])
    return "\n".join(lines) + "\n"


def write_subblueprint_runtime_execution_foundation(
    result: SubBlueprintRuntimeFoundationResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_runtime_execution_foundation.json"
    text_path = output / "subblueprint_runtime_execution_foundation.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_runtime_execution_foundation(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT",
    "SubBlueprintRuntimeFoundationScenario",
    "SubBlueprintRuntimeFoundationResult",
    "create_subblueprint_runtime_execution_foundation_demo",
    "run_subblueprint_runtime_execution_foundation",
    "run_subblueprint_runtime_execution_foundation_matrix",
    "validate_subblueprint_runtime_execution_foundation",
    "render_subblueprint_runtime_execution_foundation",
    "write_subblueprint_runtime_execution_foundation",
]
