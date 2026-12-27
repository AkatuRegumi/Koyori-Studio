from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from automation_studio.blueprint_v2.models import BlueprintV2Node, Position
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    create_subblueprint_recursive_dry_run_demo,
    run_subblueprint_recursive_dry_run,
)

SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT = "subblueprint_limited_runtime_candidate_v0_1"
SUBBLUEPRINT_LIMITED_RUNTIME_ENABLED = True
SUBBLUEPRINT_LIMITED_RUNTIME_DEFAULT_ON = False
SUBBLUEPRINT_LIMITED_RUNTIME_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_LIMITED_RUNTIME_REAL_PROBE_ENABLED = False
SUBBLUEPRINT_LIMITED_RUNTIME_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_LIMITED_RUNTIME_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_LIMITED_RUNTIME_PRODUCTION_ENABLED = False

# Conservative v0.1 allowlist. Exact NodeSpec IDs are the authority; capabilities
# alone are intentionally not broad enough to promote new nodes automatically.
SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS = frozenset({
    "core.start",
    "core.log",
    "core.wait",
    "flow.sequence",
    "logic.compare",
    "logic.branch",
    "logic.selector",
    "logic.bool_and",
    "logic.bool_or",
    "logic.bool_not",
    "logic.expression",
    "condition.debug_log",
    "variable.set",
    "variable.get",
    "variable.add",
    "timer.start",
    "timer.read",
    "timer.check",
    "state.set",
    "state.assert",
    "state.transition",
})

SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS = frozenset({
    "noop",
    "log",
    "wait",
    "flow_sequence",
    "compare",
    "branch",
    "selector",
    "logic_bool_and",
    "logic_bool_or",
    "logic_bool_not",
    "expression",
    "condition_debug_log",
    "variable_set",
    "variable_get",
    "variable_add",
    "timer_start",
    "timer_read",
    "timer_check",
    "state_set",
    "state_assert",
    "state_transition",
})


@dataclass(frozen=True)
class SubBlueprintLimitedRuntimeIssue:
    code: str
    project: str
    node_id: str = ""
    spec: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "project": self.project,
            "node_id": self.node_id,
            "spec": self.spec,
            "detail": self.detail,
        }


@dataclass
class SubBlueprintLimitedRuntimeAudit:
    root_project: str
    ok: bool = False
    projects: list[str] = field(default_factory=list)
    allowed_nodes: list[dict[str, str]] = field(default_factory=list)
    inert_resources: list[dict[str, str]] = field(default_factory=list)
    call_nodes: list[dict[str, str]] = field(default_factory=list)
    issues: list[SubBlueprintLimitedRuntimeIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_project": self.root_project,
            "ok": self.ok,
            "project_count": len(self.projects),
            "allowed_node_count": len(self.allowed_nodes),
            "inert_resource_count": len(self.inert_resources),
            "call_count": len(self.call_nodes),
            "projects": list(self.projects),
            "allowed_nodes": list(self.allowed_nodes),
            "inert_resources": list(self.inert_resources),
            "call_nodes": list(self.call_nodes),
            "issues": [item.to_dict() for item in self.issues],
        }


@dataclass
class SubBlueprintLimitedRuntimeScenario:
    name: str
    expected: str
    passed: bool
    error: str = ""
    audit: SubBlueprintLimitedRuntimeAudit | None = None
    runtime: RuntimeRunResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "expected": self.expected,
            "passed": self.passed,
            "error": self.error,
            "audit": None if self.audit is None else self.audit.to_dict(),
            "runtime": None if self.runtime is None else {
                "ok": self.runtime.ok,
                "mode": self.runtime.mode,
                "run_state": self.runtime.run_state,
                "visited": list(self.runtime.visited),
                "error": self.runtime.error,
                "variable_store": dict(self.runtime.variable_store),
                "call_results": list(self.runtime.subblueprint_call_results),
                "stack_events": list(self.runtime.subblueprint_call_stack_events),
                "stack_empty": bool(self.runtime.subblueprint_call_stack_empty),
            },
        }


@dataclass
class SubBlueprintLimitedRuntimeResult:
    ok: bool
    project: str
    scenarios: list[SubBlueprintLimitedRuntimeScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT
    candidate_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_ENABLED
    default_on: bool = SUBBLUEPRINT_LIMITED_RUNTIME_DEFAULT_ON
    real_input_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_REAL_INPUT_ENABLED
    real_probe_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_REAL_PROBE_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_GLOBAL_WATCHER_SCHEDULER_ENABLED
    production_enabled: bool = SUBBLUEPRINT_LIMITED_RUNTIME_PRODUCTION_ENABLED
    limited_runtime_candidate_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "candidate_enabled": self.candidate_enabled,
            "default_on": self.default_on,
            "real_input_enabled": self.real_input_enabled,
            "real_probe_enabled": self.real_probe_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "production_enabled": self.production_enabled,
            "limited_runtime_candidate_ready": self.limited_runtime_candidate_ready,
            "safe_specs": sorted(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS),
            "safe_ops": sorted(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
            "project": self.project,
            "errors": list(self.errors),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _resolve_child(parent_path: Path, declared: str) -> Path:
    return (parent_path.parent / str(declared or "").replace("\\", "/")).resolve(strict=False)


def audit_subblueprint_limited_runtime_graph(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    allowed_specs: set[str] | frozenset[str] | None = None,
    allowed_ops: set[str] | frozenset[str] | None = None,
) -> SubBlueprintLimitedRuntimeAudit:
    root = Path(project_path).resolve(strict=False)
    audit = SubBlueprintLimitedRuntimeAudit(root_project=str(root))
    effective_allowed_specs = frozenset(
        str(item) for item in (allowed_specs or SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS)
    )
    effective_allowed_ops = frozenset(
        str(item) for item in (allowed_ops or SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS)
    )
    seen: set[str] = set()
    active: list[str] = []

    def issue(code: str, path: Path, *, node_id: str = "", spec: str = "", detail: str = "") -> None:
        audit.issues.append(SubBlueprintLimitedRuntimeIssue(code, str(path), node_id, spec, detail))

    def walk(path: Path, depth: int) -> None:
        resolved = str(path.resolve(strict=False))
        if depth > max(1, int(max_depth)):
            issue("SUBBLUEPRINT_LIMITED_RUNTIME_MAX_DEPTH_EXCEEDED", path, detail=f"depth={depth} max_depth={max_depth}")
            return
        if resolved in active:
            issue("SUBBLUEPRINT_LIMITED_RUNTIME_PROJECT_CYCLE", path, detail=" -> ".join(active + [resolved]))
            return
        if resolved in seen:
            return
        if not path.exists():
            issue("SUBBLUEPRINT_LIMITED_RUNTIME_PROJECT_MISSING", path)
            return
        try:
            project = load_blueprint_v2(path)
        except Exception as exc:
            issue("SUBBLUEPRINT_LIMITED_RUNTIME_PROJECT_INVALID", path, detail=f"{type(exc).__name__}: {exc}")
            return

        seen.add(resolved)
        active.append(resolved)
        audit.projects.append(resolved)
        try:
            if any(bool(item.enabled) for item in project.watchers):
                issue("SUBBLUEPRINT_LIMITED_RUNTIME_WATCHER_FORBIDDEN", path)

            refs = {item.id: item for item in project.subblueprints}
            for node in project.nodes:
                if not node.enabled:
                    continue
                if node.spec == SUBBLUEPRINT_CALL_SPEC:
                    reference_id = str(node.params.get("reference_id", "") or "").strip()
                    record = {"project": resolved, "node_id": node.id, "reference_id": reference_id}
                    audit.call_nodes.append(record)
                    ref = refs.get(reference_id)
                    if not reference_id or ref is None:
                        issue("SUBBLUEPRINT_LIMITED_RUNTIME_CALL_REFERENCE_MISSING", path, node_id=node.id, spec=node.spec, detail=reference_id or "-")
                        continue
                    if not ref.enabled:
                        issue("SUBBLUEPRINT_LIMITED_RUNTIME_CALL_REFERENCE_DISABLED", path, node_id=node.id, spec=node.spec, detail=reference_id)
                        continue
                    child = _resolve_child(path, ref.path)
                    walk(child, depth + 1)
                    continue
                try:
                    spec = registry.get(node.spec)
                except KeyError:
                    issue("SUBBLUEPRINT_LIMITED_RUNTIME_UNKNOWN_NODE_SPEC", path, node_id=node.id, spec=node.spec)
                    continue
                if "resource_node" in spec.capabilities and "not_runtime_node" in spec.capabilities:
                    audit.inert_resources.append({"project": resolved, "node_id": node.id, "spec": node.spec})
                    continue
                runtime_op = str(spec.runtime.op) if spec.runtime is not None else ""
                if node.spec not in effective_allowed_specs or runtime_op not in effective_allowed_ops:
                    issue(
                        "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE",
                        path,
                        node_id=node.id,
                        spec=node.spec,
                        detail=f"op={runtime_op or '-'} capabilities={','.join(spec.capabilities)}",
                    )
                    continue
                audit.allowed_nodes.append({"project": resolved, "node_id": node.id, "spec": node.spec, "op": runtime_op})
        finally:
            active.pop()

    walk(root, 0)
    audit.ok = not audit.issues
    return audit


def _run_candidate_once(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable_candidate: bool,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    run_control: RunControl | None = None,
) -> tuple[SubBlueprintLimitedRuntimeAudit, RuntimeRunResult]:
    audit = audit_subblueprint_limited_runtime_graph(project_path, registry, max_depth=max_depth)
    if not enable_candidate:
        return audit, RuntimeRunResult(
            ok=False,
            error="SUBBLUEPRINT_LIMITED_RUNTIME_CANDIDATE_DISABLED",
            mode="subblueprint_limited_runtime_rejected",
            run_state="failed",
            log_lines=["[RUN_BLOCKED] SUBBLUEPRINT_LIMITED_RUNTIME_CANDIDATE_DISABLED"],
        )
    if not audit.ok:
        first = audit.issues[0]
        return audit, RuntimeRunResult(
            ok=False,
            error=f"{first.code}: project={first.project} node={first.node_id or '-'} spec={first.spec or '-'} {first.detail}".rstrip(),
            mode="subblueprint_limited_runtime_rejected",
            run_state="failed",
        )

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
                f"mode={recursive.node_execution_mode} frames={len(recursive.frames)} "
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
        limited_subblueprint_runtime_candidate=True,
        limited_subblueprint_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
        run_control=control,
    )
    return audit, run


def run_subblueprint_limited_runtime_candidate(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    enable_candidate: bool = False,
    initial_variable_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
) -> SubBlueprintLimitedRuntimeResult:
    path = Path(project_path).resolve(strict=False)
    audit, run = _run_candidate_once(
        path,
        registry,
        enable_candidate=enable_candidate,
        initial_variable_store=initial_variable_store,
        max_depth=max_depth,
        max_steps=max_steps,
    )
    scenario = SubBlueprintLimitedRuntimeScenario(
        name="project_candidate",
        expected="allowlisted no-real-input graph completes with a balanced temporary stack",
        passed=bool(run.ok and audit.ok and run.mode == "subblueprint_limited_runtime_candidate" and run.subblueprint_call_stack_empty),
        error=run.error,
        audit=audit,
        runtime=run,
    )
    result = SubBlueprintLimitedRuntimeResult(ok=False, project=str(path), scenarios=[scenario])
    result.errors = validate_subblueprint_limited_runtime_candidate(result)
    result.limited_runtime_candidate_ready = not result.errors
    result.ok = result.limited_runtime_candidate_ready
    return result


def create_subblueprint_limited_runtime_demo(output_dir: str | Path) -> Path:
    return create_subblueprint_recursive_dry_run_demo(output_dir)


def run_subblueprint_limited_runtime_matrix(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintLimitedRuntimeResult:
    root = create_subblueprint_limited_runtime_demo(output_dir)
    parent_store = {"root_count": 3, "source": "limited_runtime_self_test"}
    scenarios: list[SubBlueprintLimitedRuntimeScenario] = []

    audit, run = _run_candidate_once(root, registry, enable_candidate=True, initial_variable_store=parent_store)
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "baseline_safe_runtime",
        "normal-mode execution of allowlisted nodes completes across nested calls",
        bool(run.ok and audit.ok and run.mode == "subblueprint_limited_runtime_candidate" and run.visited == ["start", "call_middle", "root_success"] and run.subblueprint_call_stack_empty),
        run.error, audit, run,
    ))

    audit, run = _run_candidate_once(root, registry, enable_candidate=False, initial_variable_store=parent_store)
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "default_off",
        "candidate remains blocked unless explicitly enabled",
        run.error == "SUBBLUEPRINT_LIMITED_RUNTIME_CANDIDATE_DISABLED",
        run.error, audit, run,
    ))

    leaf_path = Path(root).parent / "leaf.json"
    leaf_original = load_blueprint_v2(leaf_path)

    unsafe_input = load_blueprint_v2(leaf_path)
    unsafe_input.nodes.append(BlueprintV2Node("unsafe_key", "input.key_press", "unsafe", Position(800, 0), {"key": "F4"}))
    save_blueprint_v2(unsafe_input, leaf_path)
    audit, run = _run_candidate_once(root, registry, enable_candidate=True, initial_variable_store=parent_store)
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "input_node_rejected",
        "input nodes are rejected before any runtime node is visited",
        (not run.ok) and "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE" in run.error and not run.visited,
        run.error, audit, run,
    ))

    unsafe_vision = load_blueprint_v2(leaf_path)
    unsafe_vision.nodes = list(leaf_original.nodes) + [BlueprintV2Node("unsafe_probe", "vision.template_match", "unsafe", Position(800, 0), {})]
    save_blueprint_v2(unsafe_vision, leaf_path)
    audit, run = _run_candidate_once(root, registry, enable_candidate=True, initial_variable_store=parent_store)
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "probe_node_rejected",
        "vision/probe nodes are rejected before any runtime node is visited",
        (not run.ok) and "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE" in run.error and not run.visited,
        run.error, audit, run,
    ))
    save_blueprint_v2(leaf_original, leaf_path)

    plan = compile_controlled_subblueprint_project(root, registry, max_depth=8)
    direct = run_minimal_runtime_plan(
        plan,
        self_check=True,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        limited_subblueprint_runtime_candidate=True,
        limited_subblueprint_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
    )
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "self_check_mode_rejected",
        "limited runtime candidate is distinct from the previous self-check-only gate",
        direct.error == "SUBBLUEPRINT_LIMITED_RUNTIME_REQUIRES_NORMAL_MODE",
        direct.error, runtime=direct,
    ))

    direct = run_minimal_runtime_plan(
        plan,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        limited_subblueprint_runtime_candidate=True,
        limited_subblueprint_allowed_ops=set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS),
        probe_executor=lambda *_: None,
    )
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "real_executor_rejected",
        "real probe/watcher/input executors cannot enter the limited candidate",
        direct.error == "SUBBLUEPRINT_LIMITED_RUNTIME_REAL_EXECUTOR_FORBIDDEN",
        direct.error, runtime=direct,
    ))

    direct = run_minimal_runtime_plan(
        plan,
        self_check=False,
        controlled_subblueprint_call_stack=True,
        subblueprint_call_executor=lambda **_: {"ok": True},
        limited_subblueprint_runtime_candidate=True,
    )
    scenarios.append(SubBlueprintLimitedRuntimeScenario(
        "allowlist_required",
        "Runner refuses a limited candidate without an explicit op allowlist",
        direct.error == "SUBBLUEPRINT_LIMITED_RUNTIME_ALLOWLIST_REQUIRED",
        direct.error, runtime=direct,
    ))

    result = SubBlueprintLimitedRuntimeResult(ok=False, project=str(root), scenarios=scenarios)
    result.errors = validate_subblueprint_limited_runtime_candidate(result, matrix=True)
    result.limited_runtime_candidate_ready = not result.errors
    result.ok = result.limited_runtime_candidate_ready
    return result


def validate_subblueprint_limited_runtime_candidate(
    result: SubBlueprintLimitedRuntimeResult,
    *,
    matrix: bool = False,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT_INVALID")
    if not result.candidate_enabled:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_MUST_BE_ENABLED")
    if result.default_on:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_MUST_DEFAULT_OFF")
    if result.real_input_enabled or result.real_probe_enabled:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_REAL_EXECUTION_AUTHORITY_MUST_BE_DISABLED")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if result.production_enabled:
        errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_PRODUCTION_MUST_BE_DISABLED")
    if matrix:
        required = {
            "baseline_safe_runtime",
            "default_off",
            "input_node_rejected",
            "probe_node_rejected",
            "self_check_mode_rejected",
            "real_executor_rejected",
            "allowlist_required",
        }
        missing = sorted(required - {item.name for item in result.scenarios})
        if missing:
            errors.append("SUBBLUEPRINT_LIMITED_RUNTIME_SCENARIOS_MISSING: " + ",".join(missing))
    for scenario in result.scenarios:
        if not scenario.passed:
            errors.append(f"SUBBLUEPRINT_LIMITED_RUNTIME_SCENARIO_FAILED: {scenario.name}: {scenario.error}")
        if scenario.runtime is not None and not scenario.runtime.subblueprint_call_stack_empty:
            errors.append(f"SUBBLUEPRINT_LIMITED_RUNTIME_STACK_NOT_EMPTY: {scenario.name}")
    return errors


def render_subblueprint_limited_runtime_candidate(result: SubBlueprintLimitedRuntimeResult) -> str:
    lines = [
        "SubBlueprint Limited Runtime Candidate v0.1",
        "===========================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"limited_runtime_candidate_ready={result.limited_runtime_candidate_ready}",
        f"candidate_enabled={result.candidate_enabled}",
        f"default_on={result.default_on}",
        f"production_enabled={result.production_enabled}",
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
        lines.append(f"  - [{'OK' if item.passed else 'FAIL'}] {item.name}: mode={mode} visited={visited or '-'} error={item.error or '-'}")
        lines.append(f"      expected={item.expected}")
    if result.errors:
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in result.errors)
    lines.extend([
        "",
        "Boundary:",
        "  - The feature gate is explicit and defaults off.",
        "  - Exact NodeSpec and Runtime op allowlists are required at every project level.",
        "  - Input, vision, watcher and monitor execution authority is not inherited.",
        "  - Real executors, persistent stacks, production enablement and Global Watcher Scheduler remain disabled.",
    ])
    return "\n".join(lines) + "\n"


def write_subblueprint_limited_runtime_candidate(
    result: SubBlueprintLimitedRuntimeResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_limited_runtime_candidate.json"
    text_path = output / "subblueprint_limited_runtime_candidate.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_limited_runtime_candidate(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT",
    "SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS",
    "SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS",
    "SubBlueprintLimitedRuntimeIssue",
    "SubBlueprintLimitedRuntimeAudit",
    "SubBlueprintLimitedRuntimeScenario",
    "SubBlueprintLimitedRuntimeResult",
    "audit_subblueprint_limited_runtime_graph",
    "create_subblueprint_limited_runtime_demo",
    "run_subblueprint_limited_runtime_candidate",
    "run_subblueprint_limited_runtime_matrix",
    "validate_subblueprint_limited_runtime_candidate",
    "render_subblueprint_limited_runtime_candidate",
    "write_subblueprint_limited_runtime_candidate",
]
