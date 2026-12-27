from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    Position,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.models import RuntimePlan
from automation_studio.runtime_plan.runner import RuntimeRunResult
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_CALL_SPEC,
    SubBlueprintContractReport,
    audit_subblueprint_graph,
)
from automation_studio.subblueprint_controlled_runner import compile_controlled_subblueprint_project
from automation_studio.subblueprint_limited_runtime_candidate import (
    SubBlueprintLimitedRuntimeAudit,
    audit_subblueprint_limited_runtime_graph,
)
from automation_studio.subblueprint_runtime_execution_foundation import (
    run_subblueprint_runtime_execution_foundation,
)

SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT = "subblueprint_large_dry_run_project_closure_v0_1"
SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_ENABLED = True
SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_DEFAULT_ON = False
SUBBLUEPRINT_LARGE_DRY_RUN_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_LARGE_DRY_RUN_REAL_PROBE_ENABLED = False
SUBBLUEPRINT_LARGE_DRY_RUN_PERSISTENT_STACK_ENABLED = False
SUBBLUEPRINT_LARGE_DRY_RUN_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_PROJECTS = 8
SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_DEPENDENCIES = 7
SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_CALLS = 7
SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_CHILD_NODE_VISITS = 20
SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_FRAMES = 7


@dataclass(frozen=True)
class SubBlueprintLargeDryRunProjectRecord:
    relative_path: str
    sha256: str
    node_count: int
    edge_count: int
    call_count: int
    input_count: int
    output_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "sha256": self.sha256,
            "node_count": self.node_count,
            "edge_count": self.edge_count,
            "call_count": self.call_count,
            "input_count": self.input_count,
            "output_count": self.output_count,
        }


@dataclass
class SubBlueprintLargeDryRunScenario:
    name: str
    expected: str
    passed: bool
    error: str = ""
    runtime: RuntimeRunResult | None = None
    detail: dict[str, Any] = field(default_factory=dict)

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
            "detail": dict(self.detail),
            "runtime": runtime_payload,
        }


@dataclass
class SubBlueprintLargeDryRunClosureResult:
    ok: bool
    project: str
    project_root: str
    manifest: list[SubBlueprintLargeDryRunProjectRecord] = field(default_factory=list)
    dependency_audit: SubBlueprintContractReport | None = None
    runtime_audit: SubBlueprintLimitedRuntimeAudit | None = None
    runtime_plan_schema_version: int = 0
    runtime_plan_root_call_count: int = 0
    scenarios: list[SubBlueprintLargeDryRunScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT
    closure_enabled: bool = SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_ENABLED
    default_on: bool = SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_DEFAULT_ON
    real_input_enabled: bool = SUBBLUEPRINT_LARGE_DRY_RUN_REAL_INPUT_ENABLED
    real_probe_enabled: bool = SUBBLUEPRINT_LARGE_DRY_RUN_REAL_PROBE_ENABLED
    persistent_stack_enabled: bool = SUBBLUEPRINT_LARGE_DRY_RUN_PERSISTENT_STACK_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_LARGE_DRY_RUN_GLOBAL_WATCHER_SCHEDULER_ENABLED
    large_project_closure_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "large_project_closure_ready": self.large_project_closure_ready,
            "closure_enabled": self.closure_enabled,
            "default_on": self.default_on,
            "real_input_enabled": self.real_input_enabled,
            "real_probe_enabled": self.real_probe_enabled,
            "persistent_stack_enabled": self.persistent_stack_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "project": self.project,
            "project_root": self.project_root,
            "project_count": len(self.manifest),
            "dependency_count": 0 if self.dependency_audit is None else len(self.dependency_audit.dependencies),
            "call_count": 0 if self.dependency_audit is None else len(self.dependency_audit.calls),
            "runtime_plan_schema_version": self.runtime_plan_schema_version,
            "runtime_plan_root_call_count": self.runtime_plan_root_call_count,
            "manifest": [item.to_dict() for item in self.manifest],
            "dependency_audit": None if self.dependency_audit is None else self.dependency_audit.to_dict(),
            "runtime_audit": None if self.runtime_audit is None else self.runtime_audit.to_dict(),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "scenarios": [item.to_dict() for item in self.scenarios],
        }


def _edge(edge_id: str, src: str, src_port: str, dst: str) -> BlueprintV2Edge:
    return BlueprintV2Edge(edge_id, "exec", src, src_port, dst, "exec_in")


def _call_node(
    node_id: str,
    reference_id: str,
    *,
    title: str,
    x: float,
    input_field: str = "score",
    output_field: str = "score",
    done_child_port: str = "",
    done_parent_field: str = "",
) -> BlueprintV2Node:
    outputs = {"value": output_field}
    if done_child_port and done_parent_field:
        outputs[done_child_port] = done_parent_field
    return BlueprintV2Node(
        node_id,
        SUBBLUEPRINT_CALL_SPEC,
        title,
        Position(x, 0),
        {
            "reference_id": reference_id,
            "input_bindings": {"value": input_field},
            "output_bindings": outputs,
            "navigation_label": title,
        },
    )


def _transform_leaf(name: str, delta: float) -> BlueprintV2Project:
    return BlueprintV2Project(
        name=name,
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("value", "number", "data", required=True)],
            outputs=[BlueprintV2InterfacePort("value", "number", "data")],
        ),
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "add_value",
                "variable.add",
                f"value += {delta:g}",
                Position(240, 0),
                {"name": "value", "delta": delta, "initial": 0.0},
            ),
        ],
        edges=[_edge("start_add", "start", "success", "add_value")],
    )


def _simple_stage(name: str, delta: float, done_port: str) -> BlueprintV2Project:
    return BlueprintV2Project(
        name=name,
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("value", "number", "data", required=True)],
            outputs=[
                BlueprintV2InterfacePort("value", "number", "data"),
                BlueprintV2InterfacePort(done_port, "bool", "data"),
            ],
        ),
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "add_value",
                "variable.add",
                f"value += {delta:g}",
                Position(240, 0),
                {"name": "value", "delta": delta, "initial": 0.0},
            ),
            BlueprintV2Node(
                "set_done",
                "variable.set",
                "完成",
                Position(480, 0),
                {"name": done_port, "value": "true", "value_type": "bool"},
            ),
        ],
        edges=[
            _edge("start_add", "start", "success", "add_value"),
            _edge("add_done", "add_value", "success", "set_done"),
        ],
    )


def create_subblueprint_large_dry_run_project(output_dir: str | Path) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    projects: dict[str, BlueprintV2Project] = {
        "stage_a.json": _simple_stage("Large Closure Stage A", 2, "stage_a_done"),
        "leaf_b1.json": _transform_leaf("Large Closure Leaf B1", 3),
        "leaf_b2.json": _transform_leaf("Large Closure Leaf B2", 4),
        "leaf_c1.json": _transform_leaf("Large Closure Leaf C1", 5),
        "finalize.json": _simple_stage("Large Closure Finalize", 10, "final_done"),
    }

    projects["stage_b.json"] = BlueprintV2Project(
        name="Large Closure Stage B",
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("value", "number", "data", required=True)],
            outputs=[
                BlueprintV2InterfacePort("value", "number", "data"),
                BlueprintV2InterfacePort("stage_b_done", "bool", "data"),
            ],
        ),
        subblueprints=[
            BlueprintV2SubBlueprintRef("leaf_b1", "leaf_b1.json", "Leaf B1"),
            BlueprintV2SubBlueprintRef("leaf_b2", "leaf_b2.json", "Leaf B2"),
        ],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            _call_node("call_leaf_b1", "leaf_b1", title="调用 Leaf B1", x=240, input_field="value", output_field="value"),
            _call_node("call_leaf_b2", "leaf_b2", title="调用 Leaf B2", x=480, input_field="value", output_field="value"),
            BlueprintV2Node(
                "set_done",
                "variable.set",
                "Stage B 完成",
                Position(720, 0),
                {"name": "stage_b_done", "value": "true", "value_type": "bool"},
            ),
        ],
        edges=[
            _edge("start_b1", "start", "success", "call_leaf_b1"),
            _edge("b1_b2", "call_leaf_b1", "success", "call_leaf_b2"),
            _edge("b2_done", "call_leaf_b2", "success", "set_done"),
        ],
    )

    projects["stage_c.json"] = BlueprintV2Project(
        name="Large Closure Stage C",
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("value", "number", "data", required=True)],
            outputs=[
                BlueprintV2InterfacePort("value", "number", "data"),
                BlueprintV2InterfacePort("stage_c_done", "bool", "data"),
            ],
        ),
        subblueprints=[BlueprintV2SubBlueprintRef("leaf_c1", "leaf_c1.json", "Leaf C1")],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            _call_node("call_leaf_c1", "leaf_c1", title="调用 Leaf C1", x=240, input_field="value", output_field="value"),
            BlueprintV2Node(
                "add_local",
                "variable.add",
                "value += 1",
                Position(480, 0),
                {"name": "value", "delta": 1.0, "initial": 0.0},
            ),
            BlueprintV2Node(
                "set_done",
                "variable.set",
                "Stage C 完成",
                Position(720, 0),
                {"name": "stage_c_done", "value": "true", "value_type": "bool"},
            ),
        ],
        edges=[
            _edge("start_c1", "start", "success", "call_leaf_c1"),
            _edge("c1_add", "call_leaf_c1", "success", "add_local"),
            _edge("add_done", "add_local", "success", "set_done"),
        ],
    )

    for filename, project in projects.items():
        save_blueprint_v2(project, output / filename)

    root = BlueprintV2Project(
        name="Large Dry-run Project Closure Root",
        entry_node="start",
        settings={
            "description": "Eight-document deterministic SubBlueprint large-project closure fixture.",
            "global_watcher_scheduler_enabled": False,
        },
        subblueprints=[
            BlueprintV2SubBlueprintRef("stage_a", "stage_a.json", "Stage A"),
            BlueprintV2SubBlueprintRef("stage_b", "stage_b.json", "Stage B"),
            BlueprintV2SubBlueprintRef("stage_c", "stage_c.json", "Stage C"),
            BlueprintV2SubBlueprintRef("finalize", "finalize.json", "Finalize"),
        ],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            _call_node("call_stage_a", "stage_a", title="调用 Stage A", x=240, done_child_port="stage_a_done", done_parent_field="stage_a_done"),
            _call_node("call_stage_b", "stage_b", title="调用 Stage B", x=480, done_child_port="stage_b_done", done_parent_field="stage_b_done"),
            _call_node("call_stage_c", "stage_c", title="调用 Stage C", x=720, done_child_port="stage_c_done", done_parent_field="stage_c_done"),
            _call_node("call_finalize", "finalize", title="调用 Finalize", x=960, done_child_port="final_done", done_parent_field="final_done"),
            BlueprintV2Node("root_success", "core.log", "根成功", Position(1200, -80), {"message": "large closure completed"}),
            BlueprintV2Node("root_failure", "core.log", "根失败", Position(1200, 160), {"message": "large closure failed"}),
        ],
        edges=[
            _edge("start_a", "start", "success", "call_stage_a"),
            _edge("a_b", "call_stage_a", "success", "call_stage_b"),
            _edge("b_c", "call_stage_b", "success", "call_stage_c"),
            _edge("c_finalize", "call_stage_c", "success", "call_finalize"),
            _edge("final_success", "call_finalize", "success", "root_success"),
            _edge("a_failure", "call_stage_a", "failure", "root_failure"),
            _edge("b_failure", "call_stage_b", "failure", "root_failure"),
            _edge("c_failure", "call_stage_c", "failure", "root_failure"),
            _edge("final_failure", "call_finalize", "failure", "root_failure"),
        ],
    )
    root_path = output / "root.json"
    save_blueprint_v2(root, root_path)
    return root_path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _build_manifest(root_dir: Path, paths: list[Path]) -> list[SubBlueprintLargeDryRunProjectRecord]:
    records: list[SubBlueprintLargeDryRunProjectRecord] = []
    for path in sorted(paths, key=lambda item: item.name.casefold()):
        project = load_blueprint_v2(path)
        records.append(
            SubBlueprintLargeDryRunProjectRecord(
                relative_path=path.resolve(strict=False).relative_to(root_dir.resolve(strict=False)).as_posix(),
                sha256=_sha256(path),
                node_count=len(project.nodes),
                edge_count=len(project.edges),
                call_count=sum(1 for node in project.nodes if node.spec == SUBBLUEPRINT_CALL_SPEC),
                input_count=len(project.interface.inputs),
                output_count=len(project.interface.outputs),
            )
        )
    return records


def _runtime_from_foundation(result: Any) -> RuntimeRunResult:
    if not result.scenarios or result.scenarios[0].runtime is None:
        return RuntimeRunResult(
            ok=False,
            error="SUBBLUEPRINT_LARGE_CLOSURE_FOUNDATION_RESULT_MISSING",
            mode="subblueprint_large_dry_run_closure_rejected",
            run_state="failed",
        )
    return result.scenarios[0].runtime


def _aggregate_nested(runtime: RuntimeRunResult) -> tuple[int, int, int]:
    frame_count = 0
    child_node_visits = 0
    child_project_visits = 0
    for item in runtime.subblueprint_call_results:
        frames = item.get("frames", []) if isinstance(item, dict) else []
        child_visited = item.get("child_visited", []) if isinstance(item, dict) else []
        frame_count += len(frames) if isinstance(frames, list) else 0
        child_node_visits += len(child_visited) if isinstance(child_visited, list) else 0
        if isinstance(frames, list):
            child_project_visits += sum(1 for frame in frames if isinstance(frame, dict))
    return frame_count, child_node_visits, child_project_visits


def _runtime_signature(runtime: RuntimeRunResult) -> dict[str, Any]:
    frame_count, child_node_visits, _ = _aggregate_nested(runtime)
    return {
        "ok": runtime.ok,
        "mode": runtime.mode,
        "run_state": runtime.run_state,
        "visited": list(runtime.visited),
        "variable_store": dict(runtime.variable_store),
        "root_call_results": len(runtime.subblueprint_call_results),
        "runner_stack_events": len(runtime.subblueprint_call_stack_events),
        "nested_frames": frame_count,
        "child_node_visits": child_node_visits,
        "stack_empty": runtime.subblueprint_call_stack_empty,
    }


def run_subblueprint_large_dry_run_project_closure(
    project_path: str | Path,
    registry: NodeRegistry,
    *,
    initial_variable_store: dict[str, Any] | None = None,
    expected_variable_store: dict[str, Any] | None = None,
    repeat_runs: int = 2,
    max_depth: int = 8,
    max_steps: int = 512,
    failure_call_id: str = "",
) -> SubBlueprintLargeDryRunClosureResult:
    root = Path(project_path).resolve(strict=False)
    root_dir = root.parent
    dependency_audit = audit_subblueprint_graph(root, registry, max_depth=max_depth)
    runtime_audit = audit_subblueprint_limited_runtime_graph(root, registry, max_depth=max_depth)
    project_paths = [Path(item.path).resolve(strict=False) for item in dependency_audit.projects]
    manifest = _build_manifest(root_dir, project_paths) if project_paths else []
    before_hashes = {item.relative_path: item.sha256 for item in manifest}

    try:
        plan: RuntimePlan = compile_controlled_subblueprint_project(root, registry, max_depth=max_depth)
        plan_schema = int(plan.schema_version)
        root_call_count = len(plan.subblueprint_calls)
    except Exception as exc:
        result = SubBlueprintLargeDryRunClosureResult(
            ok=False,
            project=str(root),
            project_root=str(root_dir),
            manifest=manifest,
            dependency_audit=dependency_audit,
            runtime_audit=runtime_audit,
            errors=[f"SUBBLUEPRINT_LARGE_CLOSURE_COMPILE_FAILED: {type(exc).__name__}: {exc}"],
        )
        return result

    parent_store = dict(initial_variable_store or {})
    expected_store = dict(expected_variable_store or {})
    scenarios: list[SubBlueprintLargeDryRunScenario] = []
    signatures: list[dict[str, Any]] = []
    baseline_runtime: RuntimeRunResult | None = None

    for index in range(max(1, int(repeat_runs))):
        foundation = run_subblueprint_runtime_execution_foundation(
            root,
            registry,
            enable_foundation=True,
            initial_variable_store=parent_store,
            max_depth=max_depth,
            max_steps=max_steps,
        )
        runtime = _runtime_from_foundation(foundation)
        if baseline_runtime is None:
            baseline_runtime = runtime
        signatures.append(_runtime_signature(runtime))
        expected_matches = all(runtime.variable_store.get(key) == value for key, value in expected_store.items())
        scenarios.append(
            SubBlueprintLargeDryRunScenario(
                name=f"large_success_run_{index + 1}",
                expected="large project completes through the formal normal-mode foundation with deterministic outputs",
                passed=bool(
                    dependency_audit.ok
                    and runtime_audit.ok
                    and runtime.ok
                    and runtime.mode == "subblueprint_runtime_execution_foundation"
                    and runtime.subblueprint_call_stack_empty
                    and expected_matches
                ),
                error=runtime.error,
                runtime=runtime,
                detail={"expected_store": expected_store, "signature": signatures[-1]},
            )
        )

    deterministic = bool(signatures) and all(item == signatures[0] for item in signatures[1:])
    scenarios.append(
        SubBlueprintLargeDryRunScenario(
            name="repeatability_and_source_immutability",
            expected="repeated runs are deterministic and no project source file is mutated",
            passed=deterministic,
            detail={"repeat_runs": len(signatures), "signatures_equal": deterministic},
        )
    )

    if failure_call_id:
        failure_foundation = run_subblueprint_runtime_execution_foundation(
            root,
            registry,
            enable_foundation=True,
            initial_variable_store=parent_store,
            max_depth=max_depth,
            max_steps=max_steps,
            fault_call_id=failure_call_id,
        )
        failure_runtime = _runtime_from_foundation(failure_foundation)
        scenarios.append(
            SubBlueprintLargeDryRunScenario(
                name="deep_failure_contained",
                expected="a deep nested failure unwinds without committing partial child outputs and reaches root failure",
                passed=bool(
                    failure_runtime.ok
                    and failure_runtime.subblueprint_call_stack_empty
                    and failure_runtime.visited
                    and failure_runtime.visited[-1] == "root_failure"
                ),
                error=failure_runtime.error,
                runtime=failure_runtime,
                detail={"failure_call_id": failure_call_id},
            )
        )

    after_manifest = _build_manifest(root_dir, project_paths) if project_paths else []
    after_hashes = {item.relative_path: item.sha256 for item in after_manifest}
    source_unchanged = before_hashes == after_hashes
    for scenario in scenarios:
        if scenario.name == "repeatability_and_source_immutability":
            scenario.passed = bool(scenario.passed and source_unchanged)
            scenario.detail["source_unchanged"] = source_unchanged

    result = SubBlueprintLargeDryRunClosureResult(
        ok=False,
        project=str(root),
        project_root=str(root_dir),
        manifest=after_manifest,
        dependency_audit=dependency_audit,
        runtime_audit=runtime_audit,
        runtime_plan_schema_version=plan_schema,
        runtime_plan_root_call_count=root_call_count,
        scenarios=scenarios,
    )
    result.errors = validate_subblueprint_large_dry_run_project_closure(result)
    result.large_project_closure_ready = not result.errors
    result.ok = result.large_project_closure_ready
    return result


def run_subblueprint_large_dry_run_project_closure_self_test(
    output_dir: str | Path,
    registry: NodeRegistry,
) -> SubBlueprintLargeDryRunClosureResult:
    root = create_subblueprint_large_dry_run_project(Path(output_dir) / "large_project")
    result = run_subblueprint_large_dry_run_project_closure(
        root,
        registry,
        initial_variable_store={"score": 10, "source": "large_closure_self_test"},
        expected_variable_store={
            "score": 35,
            "stage_a_done": True,
            "stage_b_done": True,
            "stage_c_done": True,
            "final_done": True,
        },
        repeat_runs=2,
        max_depth=8,
        max_steps=512,
        failure_call_id="call_leaf_b2",
    )
    return result


def validate_subblueprint_large_dry_run_project_closure(
    result: SubBlueprintLargeDryRunClosureResult,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_CONTRACT_INVALID")
    if not result.closure_enabled:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_MUST_BE_ENABLED")
    if result.default_on:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_MUST_DEFAULT_OFF")
    if result.real_input_enabled or result.real_probe_enabled:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_REAL_AUTHORITY_MUST_BE_DISABLED")
    if result.persistent_stack_enabled:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if result.dependency_audit is None or not result.dependency_audit.ok:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_DEPENDENCY_AUDIT_FAILED")
    if result.runtime_audit is None or not result.runtime_audit.ok:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_RUNTIME_AUDIT_FAILED")
    if result.runtime_plan_schema_version != 4:
        errors.append(
            f"SUBBLUEPRINT_LARGE_CLOSURE_RUNTIME_PLAN_SCHEMA_INVALID: {result.runtime_plan_schema_version}"
        )
    if not result.scenarios:
        errors.append("SUBBLUEPRINT_LARGE_CLOSURE_SCENARIOS_MISSING")
    for scenario in result.scenarios:
        if not scenario.passed:
            errors.append(f"SUBBLUEPRINT_LARGE_CLOSURE_SCENARIO_FAILED: {scenario.name}: {scenario.error}")

    is_self_test_shape = len(result.manifest) == SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_PROJECTS
    if is_self_test_shape:
        dependency_count = 0 if result.dependency_audit is None else len(result.dependency_audit.dependencies)
        call_count = 0 if result.dependency_audit is None else len(result.dependency_audit.calls)
        if dependency_count != SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_DEPENDENCIES:
            errors.append(
                f"SUBBLUEPRINT_LARGE_CLOSURE_DEPENDENCY_COUNT_INVALID: {dependency_count}"
            )
        if call_count != SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_CALLS:
            errors.append(f"SUBBLUEPRINT_LARGE_CLOSURE_CALL_COUNT_INVALID: {call_count}")
        if result.runtime_plan_root_call_count != 4:
            errors.append(
                f"SUBBLUEPRINT_LARGE_CLOSURE_ROOT_CALL_COUNT_INVALID: {result.runtime_plan_root_call_count}"
            )
        baseline = next((item for item in result.scenarios if item.name == "large_success_run_1"), None)
        if baseline is None or baseline.runtime is None:
            errors.append("SUBBLUEPRINT_LARGE_CLOSURE_BASELINE_MISSING")
        else:
            frame_count, child_visits, _ = _aggregate_nested(baseline.runtime)
            if frame_count != SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_FRAMES:
                errors.append(f"SUBBLUEPRINT_LARGE_CLOSURE_FRAME_COUNT_INVALID: {frame_count}")
            if child_visits != SUBBLUEPRINT_LARGE_DRY_RUN_EXPECTED_CHILD_NODE_VISITS:
                errors.append(f"SUBBLUEPRINT_LARGE_CLOSURE_CHILD_VISIT_COUNT_INVALID: {child_visits}")
            if baseline.runtime.visited != [
                "start",
                "call_stage_a",
                "call_stage_b",
                "call_stage_c",
                "call_finalize",
                "root_success",
            ]:
                errors.append(
                    "SUBBLUEPRINT_LARGE_CLOSURE_ROOT_VISITED_INVALID: "
                    + ",".join(baseline.runtime.visited)
                )
    return errors


def render_subblueprint_large_dry_run_project_closure(
    result: SubBlueprintLargeDryRunClosureResult,
) -> str:
    dependency_count = 0 if result.dependency_audit is None else len(result.dependency_audit.dependencies)
    call_count = 0 if result.dependency_audit is None else len(result.dependency_audit.calls)
    lines = [
        "SubBlueprint Large Dry-run Project Closure v0.1",
        "================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"large_project_closure_ready={result.large_project_closure_ready}",
        f"project={result.project}",
        f"project_root={result.project_root}",
        f"projects={len(result.manifest)} dependencies={dependency_count} calls={call_count}",
        f"runtime_plan_schema_version={result.runtime_plan_schema_version}",
        f"runtime_plan_root_call_count={result.runtime_plan_root_call_count}",
        f"default_on={result.default_on}",
        f"real_input_enabled={result.real_input_enabled}",
        f"real_probe_enabled={result.real_probe_enabled}",
        f"persistent_stack_enabled={result.persistent_stack_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        "",
        "Projects:",
    ]
    for item in result.manifest:
        lines.append(
            f"  - {item.relative_path}: nodes={item.node_count} edges={item.edge_count} "
            f"calls={item.call_count} interface={item.input_count}/{item.output_count} "
            f"sha256={item.sha256[:12]}"
        )
    lines.append("")
    lines.append("Scenarios:")
    for scenario in result.scenarios:
        status = "OK" if scenario.passed else "FAILED"
        runtime_detail = ""
        if scenario.runtime is not None:
            frames, child_visits, _ = _aggregate_nested(scenario.runtime)
            runtime_detail = (
                f" visited={','.join(scenario.runtime.visited) or '-'} "
                f"frames={frames} child_visits={child_visits} stack_empty={scenario.runtime.subblueprint_call_stack_empty}"
            )
        lines.append(f"  [{status}] {scenario.name}: {scenario.expected}{runtime_detail}")
        if scenario.error:
            lines.append(f"      error={scenario.error}")
    if result.errors:
        lines.append("")
        lines.append("Errors:")
        lines.extend(f"  - {item}" for item in result.errors)
    if result.warnings:
        lines.append("")
        lines.append("Warnings:")
        lines.extend(f"  - {item}" for item in result.warnings)
    lines.extend(
        [
            "",
            "Boundary:",
            "  - This closes a large deterministic no-real-input project graph only.",
            "  - Formal Runtime foundation remains explicit and default-off.",
            "  - Source blueprints must remain byte-identical across repeated runs.",
            "  - Deep failures must unwind without committing partial child outputs.",
            "  - Persistent call stacks, real executors and Global Watcher Scheduler remain disabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_large_dry_run_project_closure(
    result: SubBlueprintLargeDryRunClosureResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_large_dry_run_project_closure.json"
    text_path = output / "subblueprint_large_dry_run_project_closure.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_large_dry_run_project_closure(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT",
    "SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_ENABLED",
    "SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_DEFAULT_ON",
    "SUBBLUEPRINT_LARGE_DRY_RUN_REAL_INPUT_ENABLED",
    "SUBBLUEPRINT_LARGE_DRY_RUN_REAL_PROBE_ENABLED",
    "SUBBLUEPRINT_LARGE_DRY_RUN_PERSISTENT_STACK_ENABLED",
    "SUBBLUEPRINT_LARGE_DRY_RUN_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    "SubBlueprintLargeDryRunProjectRecord",
    "SubBlueprintLargeDryRunScenario",
    "SubBlueprintLargeDryRunClosureResult",
    "create_subblueprint_large_dry_run_project",
    "run_subblueprint_large_dry_run_project_closure",
    "run_subblueprint_large_dry_run_project_closure_self_test",
    "validate_subblueprint_large_dry_run_project_closure",
    "render_subblueprint_large_dry_run_project_closure",
    "write_subblueprint_large_dry_run_project_closure",
]
