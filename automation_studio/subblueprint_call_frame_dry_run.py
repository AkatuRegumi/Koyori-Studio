from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.demo import make_minimal_demo_project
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
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.models import RuntimePlan, RuntimeSubBlueprintCallPlan
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.subblueprint_runtime_call_plan import validate_runtime_subblueprint_call_plan

SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT = "subblueprint_call_frame_dry_run_v0_1"
SUBBLUEPRINT_CALL_FRAME_DRY_RUN_ENABLED = True
SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_ENABLED = False
SUBBLUEPRINT_RUNNER_CALL_STACK_ENABLED = False
SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_ENABLED = False
SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH = 8


@dataclass(frozen=True)
class SubBlueprintCallFrameBinding:
    child_port: str
    parent_field: str
    source: str
    value: Any = None
    port_type: str = "any"
    layer: str = "data"
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubBlueprintCallFrame:
    frame_id: str
    call_id: str
    depth: int
    max_depth: int
    parent_project: str
    child_project: str
    child_project_name: str
    child_entry_node: str
    state: str = "created"
    outcome: str = "pending"
    continuation_port: str = ""
    continuation_nodes: list[str] = field(default_factory=list)
    parent_store_before: dict[str, Any] = field(default_factory=dict)
    parent_store_after: dict[str, Any] = field(default_factory=dict)
    child_store_before: dict[str, Any] = field(default_factory=dict)
    child_store_after: dict[str, Any] = field(default_factory=dict)
    input_bindings: list[SubBlueprintCallFrameBinding] = field(default_factory=list)
    output_bindings: list[SubBlueprintCallFrameBinding] = field(default_factory=list)
    child_run_ok: bool = False
    child_visited: list[str] = field(default_factory=list)
    child_error: str = ""
    state_history: list[str] = field(default_factory=lambda: ["created"])

    def transition(self, state: str) -> None:
        self.state = str(state)
        self.state_history.append(self.state)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["input_bindings"] = [item.to_dict() for item in self.input_bindings]
        data["output_bindings"] = [item.to_dict() for item in self.output_bindings]
        return data


@dataclass
class SubBlueprintCallFrameDryRunResult:
    ok: bool
    frame: SubBlueprintCallFrame | None = None
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT
    dry_run_enabled: bool = SUBBLUEPRINT_CALL_FRAME_DRY_RUN_ENABLED
    real_execution_enabled: bool = SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_ENABLED
    runner_call_stack_enabled: bool = SUBBLUEPRINT_RUNNER_CALL_STACK_ENABLED
    nested_call_enabled: bool = SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_ENABLED
    global_watcher_scheduler_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "dry_run_enabled": self.dry_run_enabled,
            "real_execution_enabled": self.real_execution_enabled,
            "runner_call_stack_enabled": self.runner_call_stack_enabled,
            "nested_call_enabled": self.nested_call_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "error": self.error,
            "warnings": list(self.warnings),
            "frame": self.frame.to_dict() if self.frame is not None else None,
        }


def _continuation_nodes(call: RuntimeSubBlueprintCallPlan, port: str) -> list[str]:
    routes = call.success_routes if port == "success" else call.failure_routes
    return [str(route.dst_node) for route in routes if route.enabled]


def _value_matches_type(value: Any, port_type: str, layer: str) -> bool:
    if value is None:
        return True
    if layer == "resource":
        return isinstance(value, (dict, str, Path))
    normalized = str(port_type or "any").strip().lower()
    if normalized in {"", "any", "json", "object"}:
        return True
    if normalized in {"number", "float", "int", "integer"}:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if normalized in {"bool", "boolean"}:
        return isinstance(value, bool)
    if normalized in {"string", "str", "text"}:
        return isinstance(value, str)
    if normalized in {"list", "array"}:
        return isinstance(value, list)
    if normalized in {"dict", "map"}:
        return isinstance(value, dict)
    return True


def _select_call(plan: RuntimePlan, call_id: str) -> RuntimeSubBlueprintCallPlan:
    calls = list(plan.subblueprint_calls or [])
    if not calls:
        raise ValueError("SUBBLUEPRINT_CALL_FRAME_CALL_PLAN_MISSING")
    selected_id = str(call_id or "").strip()
    if selected_id:
        for item in calls:
            if item.id == selected_id:
                return item
        raise ValueError(f"SUBBLUEPRINT_CALL_FRAME_CALL_ID_MISSING: {selected_id}")
    if len(calls) != 1:
        raise ValueError(
            "SUBBLUEPRINT_CALL_FRAME_CALL_ID_REQUIRED: "
            f"plan contains {len(calls)} calls"
        )
    return calls[0]


def run_subblueprint_call_frame_dry_run(
    plan: RuntimePlan,
    registry: NodeRegistry,
    *,
    call_id: str = "",
    parent_store: dict[str, Any] | None = None,
    child_output_overrides: dict[str, Any] | None = None,
    depth: int = 0,
    max_steps: int = 100,
    fault_injection: str = "",
) -> SubBlueprintCallFrameDryRunResult:
    """Run one isolated SubBlueprint frame without enabling Runner call stacks.

    The child is compiled independently and executed in the existing minimal
    runner's structural ``self_check`` mode with waits skipped and no input
    executor. Inputs are injected through an explicit initial variable store;
    outputs are projected from child variables that share the declared output
    port names. The parent graph cursor is never advanced here: only candidate
    success/failure continuation node IDs are reported.
    """

    contract_errors = validate_runtime_subblueprint_call_plan(plan)
    if contract_errors:
        return SubBlueprintCallFrameDryRunResult(
            ok=False,
            error="SUBBLUEPRINT_CALL_FRAME_PLAN_INVALID: " + "; ".join(contract_errors[:8]),
        )

    try:
        call = _select_call(plan, call_id)
    except ValueError as exc:
        return SubBlueprintCallFrameDryRunResult(ok=False, error=str(exc))

    effective_depth = max(0, int(depth))
    effective_max_depth = min(
        max(1, int(call.max_depth or SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH)),
        SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH,
    )
    parent_before = dict(parent_store or {})
    frame = SubBlueprintCallFrame(
        frame_id=f"frame:{call.id}:{effective_depth}",
        call_id=call.id,
        depth=effective_depth,
        max_depth=effective_max_depth,
        parent_project=call.parent_project,
        child_project=call.resolved_path,
        child_project_name=call.child_project_name,
        child_entry_node=call.child_entry_node,
        parent_store_before=parent_before,
        parent_store_after=dict(parent_before),
    )

    if effective_depth >= effective_max_depth:
        frame.outcome = "failure"
        frame.continuation_port = "failure"
        frame.continuation_nodes = _continuation_nodes(call, "failure")
        frame.child_error = (
            "SUBBLUEPRINT_CALL_FRAME_MAX_DEPTH_EXCEEDED: "
            f"depth={effective_depth} max_depth={effective_max_depth}"
        )
        frame.transition("rejected")
        return SubBlueprintCallFrameDryRunResult(ok=False, frame=frame, error=frame.child_error)

    child_inputs: dict[str, Any] = {}
    input_bindings: list[SubBlueprintCallFrameBinding] = []
    for binding in call.input_bindings:
        source = "unbound_optional"
        value: Any = None
        parent_field = str(binding.parent_field or "")
        if parent_field and parent_field in parent_before:
            value = parent_before[parent_field]
            source = "parent_store"
        elif binding.has_default:
            value = binding.default
            source = "default"
        elif binding.required:
            error = (
                "SUBBLUEPRINT_CALL_FRAME_REQUIRED_INPUT_MISSING: "
                f"call={call.id} child_port={binding.child_port} parent_field={parent_field or '-'}"
            )
            frame.input_bindings = input_bindings
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = error
            frame.transition("input_rejected")
            return SubBlueprintCallFrameDryRunResult(ok=False, frame=frame, error=error)
        if source != "unbound_optional" and not _value_matches_type(value, binding.port_type, binding.layer):
            error = (
                "SUBBLUEPRINT_CALL_FRAME_INPUT_TYPE_MISMATCH: "
                f"call={call.id} child_port={binding.child_port} expected={binding.layer}/{binding.port_type} "
                f"actual={type(value).__name__}"
            )
            frame.input_bindings = input_bindings
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = error
            frame.transition("input_rejected")
            return SubBlueprintCallFrameDryRunResult(ok=False, frame=frame, error=error)
        if source != "unbound_optional":
            child_inputs[binding.child_port] = value
        input_bindings.append(
            SubBlueprintCallFrameBinding(
                child_port=binding.child_port,
                parent_field=parent_field,
                source=source,
                value=value,
                port_type=binding.port_type,
                layer=binding.layer,
                required=binding.required,
            )
        )

    frame.input_bindings = input_bindings
    frame.child_store_before = dict(child_inputs)
    frame.transition("inputs_bound")

    fault = str(fault_injection or "").strip().lower()
    if fault == "child_failure":
        child_result = RuntimeRunResult(
            ok=False,
            error="SUBBLUEPRINT_CALL_FRAME_FAULT_INJECTED_CHILD_FAILURE",
            mode="subblueprint_call_frame_dry_run",
            run_state="failed",
            variable_store=dict(child_inputs),
        )
    else:
        try:
            child_project = load_blueprint_v2(call.resolved_path)
            nested_calls = [node.id for node in child_project.nodes if node.spec == SUBBLUEPRINT_CALL_SPEC]
            if nested_calls:
                raise ValueError(
                    "SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_DISABLED: " + ", ".join(nested_calls)
                )
            child_plan = compile_blueprint_v2_to_runtime_plan(child_project, registry)
            frame.transition("child_running")
            child_result = run_minimal_runtime_plan(
                child_plan,
                max_steps=max(1, int(max_steps)),
                self_check=True,
                skip_wait=True,
                initial_variable_store=child_inputs,
            )
        except Exception as exc:
            child_result = RuntimeRunResult(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                mode="subblueprint_call_frame_dry_run",
                run_state="failed",
                variable_store=dict(child_inputs),
            )

    frame.child_run_ok = bool(child_result.ok)
    frame.child_visited = list(child_result.visited)
    frame.child_error = str(child_result.error or "")
    frame.child_store_after = dict(child_result.variable_store or {})

    if not child_result.ok:
        frame.outcome = "failure"
        frame.continuation_port = "failure"
        frame.continuation_nodes = _continuation_nodes(call, "failure")
        frame.transition("child_failed")
        return SubBlueprintCallFrameDryRunResult(
            ok=False,
            frame=frame,
            error=frame.child_error or "SUBBLUEPRINT_CALL_FRAME_CHILD_FAILED",
        )

    frame.transition("child_completed")
    child_outputs = dict(frame.child_store_after)
    child_outputs.update(dict(child_output_overrides or {}))
    parent_after = dict(parent_before)
    output_bindings: list[SubBlueprintCallFrameBinding] = []
    warnings: list[str] = []
    for binding in call.output_bindings:
        parent_field = str(binding.parent_field or "")
        if not parent_field:
            output_bindings.append(
                SubBlueprintCallFrameBinding(
                    child_port=binding.child_port,
                    parent_field="",
                    source="unbound_output",
                    value=None,
                    port_type=binding.port_type,
                    layer=binding.layer,
                    required=False,
                )
            )
            continue
        if binding.child_port not in child_outputs:
            warnings.append(
                "SUBBLUEPRINT_CALL_FRAME_OUTPUT_MISSING: "
                f"call={call.id} child_port={binding.child_port} parent_field={parent_field}"
            )
            output_bindings.append(
                SubBlueprintCallFrameBinding(
                    child_port=binding.child_port,
                    parent_field=parent_field,
                    source="missing_child_output",
                    value=None,
                    port_type=binding.port_type,
                    layer=binding.layer,
                )
            )
            continue
        value = child_outputs[binding.child_port]
        if not _value_matches_type(value, binding.port_type, binding.layer):
            error = (
                "SUBBLUEPRINT_CALL_FRAME_OUTPUT_TYPE_MISMATCH: "
                f"call={call.id} child_port={binding.child_port} expected={binding.layer}/{binding.port_type} "
                f"actual={type(value).__name__}"
            )
            frame.output_bindings = output_bindings
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = error
            frame.transition("output_rejected")
            return SubBlueprintCallFrameDryRunResult(ok=False, frame=frame, error=error, warnings=warnings)
        parent_after[parent_field] = value
        output_bindings.append(
            SubBlueprintCallFrameBinding(
                child_port=binding.child_port,
                parent_field=parent_field,
                source="child_variable_store",
                value=value,
                port_type=binding.port_type,
                layer=binding.layer,
            )
        )

    frame.output_bindings = output_bindings
    frame.parent_store_after = parent_after
    frame.transition("outputs_projected")
    frame.outcome = "success"
    frame.continuation_port = "success"
    frame.continuation_nodes = _continuation_nodes(call, "success")
    frame.transition("returned")
    return SubBlueprintCallFrameDryRunResult(ok=True, frame=frame, warnings=warnings)


def create_subblueprint_call_frame_demo(output_dir: str | Path) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    child = BlueprintV2Project(
        name="SubBlueprint Dry-run Child",
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[
                BlueprintV2InterfacePort("required_count", "number", "data", required=True),
                BlueprintV2InterfacePort("optional_mode", "string", "data", default="safe"),
            ],
            outputs=[BlueprintV2InterfacePort("completed", "bool", "data")],
        ),
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "increment",
                "variable.add",
                "计数加一",
                Position(240, 0),
                {"name": "required_count", "delta": 1.0, "initial": 0.0},
            ),
            BlueprintV2Node(
                "set_completed",
                "variable.set",
                "完成输出",
                Position(480, 0),
                {"name": "completed", "value": "true", "value_type": "bool"},
            ),
        ],
        edges=[
            BlueprintV2Edge("child_start_increment", "exec", "start", "success", "increment", "exec_in"),
            BlueprintV2Edge("child_increment_complete", "exec", "increment", "success", "set_completed", "exec_in"),
        ],
    )
    child_path = output / "child.json"
    save_blueprint_v2(child, child_path)

    parent = make_minimal_demo_project()
    parent.name = "SubBlueprint Dry-run Parent"
    parent.subblueprints = [BlueprintV2SubBlueprintRef("child", "child.json", "Dry-run Child")]
    parent.nodes.extend(
        [
            BlueprintV2Node(
                "call_child",
                SUBBLUEPRINT_CALL_SPEC,
                "调用子蓝图",
                Position(520, 180),
                {
                    "reference_id": "child",
                    "input_bindings": {"required_count": "enemy_count"},
                    "output_bindings": {"completed": "child_done"},
                },
            ),
            BlueprintV2Node("call_success", "core.log", "调用成功", Position(780, 180), {"message": "child success"}),
            BlueprintV2Node("call_failure", "core.log", "调用失败", Position(780, 340), {"message": "child failure"}),
        ]
    )
    # Keep the original minimal chain intact while providing explicit call-frame
    # routes for the isolated prototype.
    parent.edges.extend(
        [
            BlueprintV2Edge("call_in", "exec", "wait_1", "success", "call_child", "exec_in"),
            BlueprintV2Edge("call_out_success", "exec", "call_child", "success", "call_success", "exec_in"),
            BlueprintV2Edge("call_out_failure", "exec", "call_child", "failure", "call_failure", "exec_in"),
        ]
    )
    parent_path = output / "parent.json"
    save_blueprint_v2(parent, parent_path)
    return parent_path


def validate_subblueprint_call_frame_dry_run(result: SubBlueprintCallFrameDryRunResult) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT:
        errors.append("SUBBLUEPRINT_CALL_FRAME_CONTRACT_INVALID")
    if result.real_execution_enabled:
        errors.append("SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_MUST_BE_DISABLED")
    if result.runner_call_stack_enabled:
        errors.append("SUBBLUEPRINT_CALL_FRAME_RUNNER_STACK_MUST_BE_DISABLED")
    if result.nested_call_enabled:
        errors.append("SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_CALL_FRAME_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if result.ok and result.frame is None:
        errors.append("SUBBLUEPRINT_CALL_FRAME_SUCCESS_WITHOUT_FRAME")
    if result.frame is not None:
        frame = result.frame
        if frame.outcome == "success" and frame.continuation_port != "success":
            errors.append("SUBBLUEPRINT_CALL_FRAME_SUCCESS_ROUTE_INVALID")
        if frame.outcome == "failure" and frame.continuation_port != "failure":
            errors.append("SUBBLUEPRINT_CALL_FRAME_FAILURE_ROUTE_INVALID")
        if frame.depth >= frame.max_depth and frame.state != "rejected":
            errors.append("SUBBLUEPRINT_CALL_FRAME_DEPTH_GUARD_INVALID")
    return errors


def render_subblueprint_call_frame_dry_run(result: SubBlueprintCallFrameDryRunResult) -> str:
    frame = result.frame
    lines = [
        "SubBlueprint Call Frame Dry-run Prototype v0.1",
        "================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"dry_run_enabled={result.dry_run_enabled}",
        f"real_execution_enabled={result.real_execution_enabled}",
        f"runner_call_stack_enabled={result.runner_call_stack_enabled}",
        f"nested_call_enabled={result.nested_call_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
    ]
    if frame is not None:
        lines.extend(
            [
                f"frame_id={frame.frame_id}",
                f"call_id={frame.call_id}",
                f"depth={frame.depth}/{frame.max_depth}",
                f"child={frame.child_project_name!r} entry={frame.child_entry_node}",
                f"state={frame.state} outcome={frame.outcome}",
                f"continuation_port={frame.continuation_port}",
                f"continuation_nodes={','.join(frame.continuation_nodes) or '-'}",
                f"inputs={len(frame.input_bindings)} outputs={len(frame.output_bindings)}",
                f"child_visited={','.join(frame.child_visited) or '-'}",
                f"state_history={' -> '.join(frame.state_history)}",
            ]
        )
    if result.error:
        lines.append(f"error={result.error}")
    if result.warnings:
        lines.append("Warnings:")
        lines.extend(f"  - {item}" for item in result.warnings)
    lines.extend(
        [
            "",
            "Boundary:",
            "  - The child plan runs only in isolated self-check mode with waits skipped.",
            "  - No real input executor, parent cursor transfer or persistent Runner call stack is used.",
            "  - Child interface inputs/outputs are mapped through dedicated variable-store snapshots.",
            "  - Nested SubBlueprint calls and Global Watcher Scheduler remain disabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_call_frame_dry_run(
    result: SubBlueprintCallFrameDryRunResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_call_frame_dry_run.json"
    text_path = output / "subblueprint_call_frame_dry_run.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_call_frame_dry_run(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_CONTRACT",
    "SUBBLUEPRINT_CALL_FRAME_DRY_RUN_ENABLED",
    "SUBBLUEPRINT_CALL_FRAME_REAL_EXECUTION_ENABLED",
    "SUBBLUEPRINT_RUNNER_CALL_STACK_ENABLED",
    "SUBBLUEPRINT_CALL_FRAME_NESTED_CALL_ENABLED",
    "SubBlueprintCallFrameBinding",
    "SubBlueprintCallFrame",
    "SubBlueprintCallFrameDryRunResult",
    "run_subblueprint_call_frame_dry_run",
    "create_subblueprint_call_frame_demo",
    "validate_subblueprint_call_frame_dry_run",
    "render_subblueprint_call_frame_dry_run",
    "write_subblueprint_call_frame_dry_run",
]
