from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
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
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.models import RuntimePlan, RuntimeSubBlueprintCallPlan
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.runner import (
    InputExecutor,
    RuntimeInputResult,
    run_minimal_runtime_plan,
)
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.subblueprint_call_frame_dry_run import (
    SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH,
    SubBlueprintCallFrame,
    SubBlueprintCallFrameBinding,
)
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.subblueprint_runtime_call_plan import validate_runtime_subblueprint_call_plan

SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT = "subblueprint_recursive_dry_run_v0_1"
SUBBLUEPRINT_RECURSIVE_DRY_RUN_ENABLED = True
SUBBLUEPRINT_RECURSIVE_TEMPORARY_CALL_STACK_ENABLED = True
SUBBLUEPRINT_RECURSIVE_PERSISTENT_RUNNER_STACK_ENABLED = False
SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_ENABLED = False
SUBBLUEPRINT_RECURSIVE_REAL_INPUT_ENABLED = False
SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_SCHEDULER_ENABLED = False
SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH = 8
SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS = 256
SUBBLUEPRINT_DETECTION_CLAIM_LEASE_FLOOR_MS = 5_000


@dataclass(frozen=True)
class SubBlueprintRecursiveStackEvent:
    index: int
    event: str
    frame_id: str
    call_id: str
    depth: int
    parent_project: str
    child_project: str
    stack_size: int
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubBlueprintRecursiveDryRunResult:
    ok: bool
    root_project: str
    root_call_id: str = ""
    parent_store_before: dict[str, Any] = field(default_factory=dict)
    parent_store_after: dict[str, Any] = field(default_factory=dict)
    frames: list[SubBlueprintCallFrame] = field(default_factory=list)
    stack_events: list[SubBlueprintRecursiveStackEvent] = field(default_factory=list)
    project_visits: list[str] = field(default_factory=list)
    node_visits: list[str] = field(default_factory=list)
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH
    max_observed_stack_depth: int = 0
    stack_empty_at_end: bool = True
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    control_propagation_enabled: bool = False
    interrupt_state: str = ""
    interruption_point: str = ""
    control_checkpoints: list[dict[str, Any]] = field(default_factory=list)
    control_snapshot: dict[str, Any] = field(default_factory=dict)
    control_events: list[dict[str, Any]] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT
    recursive_dry_run_enabled: bool = SUBBLUEPRINT_RECURSIVE_DRY_RUN_ENABLED
    temporary_call_stack_enabled: bool = SUBBLUEPRINT_RECURSIVE_TEMPORARY_CALL_STACK_ENABLED
    persistent_runner_stack_enabled: bool = SUBBLUEPRINT_RECURSIVE_PERSISTENT_RUNNER_STACK_ENABLED
    real_execution_enabled: bool = SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_ENABLED
    real_input_enabled: bool = SUBBLUEPRINT_RECURSIVE_REAL_INPUT_ENABLED
    global_watcher_scheduler_enabled: bool = SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_SCHEDULER_ENABLED
    limited_runtime_candidate: bool = False
    watcher_monitor_limited_enablement: bool = False
    controlled_real_input_across_boundary: bool = False
    controlled_input_records: list[dict[str, Any]] = field(default_factory=list)
    controlled_input_dispatch_count: int = 0
    temporary_input_state_empty: bool = True
    watcher_monitor_event_records: list[dict[str, Any]] = field(default_factory=list)
    watcher_monitor_scope_summaries: list[dict[str, Any]] = field(default_factory=list)
    temporary_monitor_state_empty: bool = True
    node_execution_mode: str = "self_check"

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract,
            "ok": self.ok,
            "recursive_dry_run_enabled": self.recursive_dry_run_enabled,
            "temporary_call_stack_enabled": self.temporary_call_stack_enabled,
            "persistent_runner_stack_enabled": self.persistent_runner_stack_enabled,
            "real_execution_enabled": self.real_execution_enabled,
            "real_input_enabled": self.real_input_enabled,
            "global_watcher_scheduler_enabled": self.global_watcher_scheduler_enabled,
            "limited_runtime_candidate": self.limited_runtime_candidate,
            "watcher_monitor_limited_enablement": self.watcher_monitor_limited_enablement,
            "controlled_real_input_across_boundary": self.controlled_real_input_across_boundary,
            "controlled_input_records": list(self.controlled_input_records),
            "controlled_input_dispatch_count": self.controlled_input_dispatch_count,
            "temporary_input_state_empty": self.temporary_input_state_empty,
            "watcher_monitor_event_records": list(self.watcher_monitor_event_records),
            "watcher_monitor_scope_summaries": list(self.watcher_monitor_scope_summaries),
            "temporary_monitor_state_empty": self.temporary_monitor_state_empty,
            "node_execution_mode": self.node_execution_mode,
            "root_project": self.root_project,
            "root_call_id": self.root_call_id,
            "parent_store_before": dict(self.parent_store_before),
            "parent_store_after": dict(self.parent_store_after),
            "max_depth": self.max_depth,
            "max_observed_stack_depth": self.max_observed_stack_depth,
            "stack_empty_at_end": self.stack_empty_at_end,
            "error": self.error,
            "warnings": list(self.warnings),
            "control_propagation_enabled": self.control_propagation_enabled,
            "interrupt_state": self.interrupt_state,
            "interruption_point": self.interruption_point,
            "control_checkpoints": list(self.control_checkpoints),
            "control_snapshot": dict(self.control_snapshot),
            "control_events": list(self.control_events),
            "project_visits": list(self.project_visits),
            "node_visits": list(self.node_visits),
            "frames": [frame.to_dict() for frame in self.frames],
            "stack_events": [event.to_dict() for event in self.stack_events],
        }


@dataclass
class _ProjectExecutionResult:
    ok: bool
    variable_store: dict[str, Any]
    visited: list[str] = field(default_factory=list)
    error: str = ""
    interrupt_state: str = ""
    interruption_point: str = ""


@dataclass
class _RecursiveContext:
    registry: NodeRegistry
    result: SubBlueprintRecursiveDryRunResult
    max_steps: int
    fault_call_id: str = ""
    stack: list[SubBlueprintCallFrame] = field(default_factory=list)
    active_projects: list[str] = field(default_factory=list)
    event_index: int = 0
    run_control: RunControl | None = None
    control_injection: str = ""
    control_injection_fired: bool = False
    limited_runtime_candidate: bool = False
    allowed_specs: frozenset[str] = frozenset()
    watcher_monitor_limited_enablement: bool = False
    watcher_monitor_fault_injection: str = ""
    root_project: str = ""
    active_monitor_scopes: list[str] = field(default_factory=list)
    controlled_real_input_across_boundary: bool = False
    controlled_input_executor: InputExecutor | None = None
    active_input_dispatches: list[str] = field(default_factory=list)

    def _maybe_inject_control(
        self,
        *,
        phase: str,
        project: str,
        node_id: str,
        call_id: str,
        depth: int,
    ) -> None:
        if self.run_control is None or self.control_injection_fired:
            return
        injection = str(self.control_injection or "").strip()
        should_fire = False
        if injection in {"stop_at_nested_call", "pause_resume_at_nested_call"}:
            should_fire = phase == "before_call" and depth >= 1
        elif injection in {"cancel_at_leaf_node", "stop_at_leaf_node", "timeout_at_leaf_node"}:
            should_fire = phase == "before_node" and Path(project).name.lower() == "leaf.json"
        if not should_fire:
            return
        self.control_injection_fired = True
        detail = (
            f"subblueprint control injection={injection} phase={phase} "
            f"project={project} node={node_id or '-'} call={call_id or '-'} depth={depth}"
        )
        if injection == "stop_at_nested_call":
            self.run_control.request_stop(detail)
        elif injection == "cancel_at_leaf_node":
            self.run_control.request_cancel(detail)
        elif injection == "stop_at_leaf_node":
            self.run_control.request_stop(detail)
        elif injection == "timeout_at_leaf_node":
            self.run_control.request_timeout(detail)
        elif injection == "pause_resume_at_nested_call":
            self.run_control.request_pause(detail)

            def _resume() -> None:
                time.sleep(0.04)
                self.run_control.resume("subblueprint pause/resume injection completed")

            threading.Thread(target=_resume, name="SubBlueprintPauseResume", daemon=True).start()

    def checkpoint(
        self,
        phase: str,
        *,
        project: str = "",
        child_project: str = "",
        node_id: str = "",
        call_id: str = "",
        depth: int = 0,
    ) -> str:
        if self.run_control is None:
            return ""
        self._maybe_inject_control(
            phase=phase,
            project=project,
            node_id=node_id,
            call_id=call_id,
            depth=depth,
        )
        before = self.run_control.snapshot()
        interrupt = self.run_control.checkpoint(
            node_id=str(node_id or call_id or ""),
            detail=(
                f"subblueprint_control_checkpoint phase={phase} project={project or '-'} "
                f"call={call_id or '-'} depth={depth}"
            ),
        )
        after = self.run_control.snapshot()
        record = {
            "index": len(self.result.control_checkpoints) + 1,
            "phase": phase,
            "project": project,
            "child_project": child_project,
            "node_id": node_id,
            "call_id": call_id,
            "depth": depth,
            "state_before": str(before.get("state", "")),
            "state_after": str(after.get("state", "")),
            "interrupt": str(interrupt or ""),
        }
        self.result.control_checkpoints.append(record)
        if interrupt:
            self.result.interrupt_state = str(interrupt)
            self.result.interruption_point = (
                f"{phase}:project={project or '-'}:child={child_project or '-'}:"
                f"node={node_id or '-'}:call={call_id or '-'}:depth={depth}"
            )
        return str(interrupt or "")

    def event(self, event: str, frame: SubBlueprintCallFrame, detail: str = "") -> None:
        self.event_index += 1
        self.result.stack_events.append(
            SubBlueprintRecursiveStackEvent(
                index=self.event_index,
                event=event,
                frame_id=frame.frame_id,
                call_id=frame.call_id,
                depth=frame.depth,
                parent_project=frame.parent_project,
                child_project=frame.child_project,
                stack_size=len(self.stack),
                detail=detail,
            )
        )
        self.result.max_observed_stack_depth = max(
            self.result.max_observed_stack_depth,
            len(self.stack),
        )


def _value_matches_type(value: Any, port_type: str, layer: str) -> bool:
    if value is None:
        return True
    if str(layer or "data") == "resource":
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


def _continuation_nodes(call: RuntimeSubBlueprintCallPlan, port: str) -> list[str]:
    routes = call.success_routes if port == "success" else call.failure_routes
    return [str(route.dst_node) for route in routes if route.enabled]


def _select_call(plan: RuntimePlan, call_id: str) -> RuntimeSubBlueprintCallPlan:
    calls = list(plan.subblueprint_calls or [])
    selected = str(call_id or "").strip()
    if selected:
        for call in calls:
            if call.id == selected:
                return call
        raise ValueError(f"SUBBLUEPRINT_RECURSIVE_CALL_ID_MISSING: {selected}")
    if len(calls) != 1:
        raise ValueError(
            "SUBBLUEPRINT_RECURSIVE_CALL_ID_REQUIRED: "
            f"plan contains {len(calls)} calls"
        )
    return calls[0]


def _bind_inputs(
    call: RuntimeSubBlueprintCallPlan,
    parent_store: dict[str, Any],
    frame: SubBlueprintCallFrame,
) -> tuple[dict[str, Any], str]:
    child_inputs: dict[str, Any] = {}
    bindings: list[SubBlueprintCallFrameBinding] = []
    for binding in call.input_bindings:
        parent_field = str(binding.parent_field or "")
        source = "unbound_optional"
        value: Any = None
        if parent_field and parent_field in parent_store:
            value = parent_store[parent_field]
            source = "parent_store"
        elif binding.has_default:
            value = binding.default
            source = "default"
        elif binding.required:
            frame.input_bindings = bindings
            return {}, (
                "SUBBLUEPRINT_RECURSIVE_REQUIRED_INPUT_MISSING: "
                f"call={call.id} child_port={binding.child_port} parent_field={parent_field or '-'}"
            )
        if source != "unbound_optional" and not _value_matches_type(
            value, binding.port_type, binding.layer
        ):
            frame.input_bindings = bindings
            return {}, (
                "SUBBLUEPRINT_RECURSIVE_INPUT_TYPE_MISMATCH: "
                f"call={call.id} child_port={binding.child_port} "
                f"expected={binding.layer}/{binding.port_type} actual={type(value).__name__}"
            )
        if source != "unbound_optional":
            child_inputs[binding.child_port] = value
        bindings.append(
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
    frame.input_bindings = bindings
    frame.child_store_before = dict(child_inputs)
    return child_inputs, ""


def _project_outputs(
    call: RuntimeSubBlueprintCallPlan,
    parent_store: dict[str, Any],
    child_store: dict[str, Any],
    frame: SubBlueprintCallFrame,
) -> tuple[dict[str, Any], str, list[str]]:
    parent_after = dict(parent_store)
    bindings: list[SubBlueprintCallFrameBinding] = []
    warnings: list[str] = []
    for binding in call.output_bindings:
        parent_field = str(binding.parent_field or "")
        if not parent_field:
            bindings.append(
                SubBlueprintCallFrameBinding(
                    child_port=binding.child_port,
                    parent_field="",
                    source="unbound_output",
                    value=None,
                    port_type=binding.port_type,
                    layer=binding.layer,
                )
            )
            continue
        if binding.child_port not in child_store:
            warning = (
                "SUBBLUEPRINT_RECURSIVE_OUTPUT_MISSING: "
                f"call={call.id} child_port={binding.child_port} parent_field={parent_field}"
            )
            warnings.append(warning)
            bindings.append(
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
        value = child_store[binding.child_port]
        if not _value_matches_type(value, binding.port_type, binding.layer):
            frame.output_bindings = bindings
            return parent_after, (
                "SUBBLUEPRINT_RECURSIVE_OUTPUT_TYPE_MISMATCH: "
                f"call={call.id} child_port={binding.child_port} "
                f"expected={binding.layer}/{binding.port_type} actual={type(value).__name__}"
            ), warnings
        parent_after[parent_field] = value
        bindings.append(
            SubBlueprintCallFrameBinding(
                child_port=binding.child_port,
                parent_field=parent_field,
                source="child_variable_store",
                value=value,
                port_type=binding.port_type,
                layer=binding.layer,
            )
        )
    frame.output_bindings = bindings
    return parent_after, "", warnings


def _runtime_successors(plan: RuntimePlan, node_id: str, port: str) -> list[str]:
    successors = [edge.dst_node for edge in plan.outgoing_exec_edges(node_id, port)]
    for call in plan.subblueprint_calls:
        for route in call.incoming_exec_routes:
            if route.enabled and route.src_node == node_id and route.src_port == port:
                successors.append(call.id)
    return successors


def _choose_successor(
    candidates: list[str],
    *,
    project_path: str,
    node_id: str,
    warnings: list[str],
) -> str:
    unique: list[str] = []
    for item in candidates:
        if item not in unique:
            unique.append(item)
    if not unique:
        return ""
    if len(unique) > 1:
        warnings.append(
            "SUBBLUEPRINT_RECURSIVE_MULTIPLE_ROUTES_FIRST_SELECTED: "
            f"project={project_path} node={node_id} candidates={','.join(unique)}"
        )
    return unique[0]


def _single_node_plan(plan: RuntimePlan, node_id: str) -> RuntimePlan:
    node = plan.node_map()[node_id]
    return RuntimePlan(
        project_name=plan.project_name,
        entry_node=node_id,
        nodes=[node],
        resources=list(plan.resources),
        settings=dict(plan.settings),
        meta={
            "mode": "subblueprint_recursive_single_node_self_check",
            "global_watcher_scheduler_enabled": False,
        },
    )


def _execute_project(
    project_path: str | Path,
    variable_store: dict[str, Any],
    *,
    depth: int,
    context: _RecursiveContext,
) -> _ProjectExecutionResult:
    resolved = str(Path(project_path).resolve(strict=False))
    interrupt = context.checkpoint("project_enter", project=resolved, depth=depth)
    if interrupt:
        point = context.result.interruption_point
        return _ProjectExecutionResult(
            ok=False,
            variable_store=dict(variable_store),
            error=f"SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: state={interrupt} point={point}",
            interrupt_state=interrupt,
            interruption_point=point,
        )
    if resolved in context.active_projects:
        return _ProjectExecutionResult(
            ok=False,
            variable_store=dict(variable_store),
            error="SUBBLUEPRINT_RECURSIVE_PROJECT_CYCLE: " + " -> ".join(context.active_projects + [resolved]),
        )
    if depth > context.result.max_depth:
        return _ProjectExecutionResult(
            ok=False,
            variable_store=dict(variable_store),
            error=(
                "SUBBLUEPRINT_RECURSIVE_MAX_DEPTH_EXCEEDED: "
                f"depth={depth} max_depth={context.result.max_depth}"
            ),
        )

    project_scope_bus: DetectionBusPrototype | None = None
    project_scope_id = ""
    project_scope_run_id = ""
    project_scope_frame_id = ""
    project_scope_call_id = ""
    project_recognition_results: dict[str, dict[str, Any]] = {}
    project_data_outputs: dict[str, dict[str, Any]] = {}

    context.active_projects.append(resolved)
    context.result.project_visits.append(resolved)
    try:
        project = load_blueprint_v2(resolved)
        if context.limited_runtime_candidate:
            for source_node in project.nodes:
                if not source_node.enabled:
                    continue
                if source_node.spec == SUBBLUEPRINT_CALL_SPEC:
                    continue
                try:
                    source_spec = context.registry.get(source_node.spec)
                except KeyError:
                    return _ProjectExecutionResult(
                        ok=False,
                        variable_store=dict(variable_store),
                        error=(
                            "SUBBLUEPRINT_LIMITED_RUNTIME_UNKNOWN_NODE_SPEC: "
                            f"project={resolved} node={source_node.id} spec={source_node.spec}"
                        ),
                    )
                if "resource_node" in source_spec.capabilities and "not_runtime_node" in source_spec.capabilities:
                    continue
                if source_node.spec not in context.allowed_specs:
                    return _ProjectExecutionResult(
                        ok=False,
                        variable_store=dict(variable_store),
                        error=(
                            "SUBBLUEPRINT_LIMITED_RUNTIME_UNSAFE_NODE: "
                            f"project={resolved} node={source_node.id} spec={source_node.spec}"
                        ),
                    )
            if any(item.enabled for item in project.watchers):
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=dict(variable_store),
                    error=f"SUBBLUEPRINT_LIMITED_RUNTIME_WATCHER_FORBIDDEN: project={resolved}",
                )
        has_calls = any(node.spec == SUBBLUEPRINT_CALL_SPEC for node in project.nodes)
        plan = compile_blueprint_v2_to_runtime_plan(
            project,
            context.registry,
            source_path=resolved,
            include_subblueprint_call_plan=has_calls,
            subblueprint_max_depth=context.result.max_depth,
        )
        if context.watcher_monitor_limited_enablement:
            active_frame = context.stack[-1] if context.stack else None
            project_scope_call_id = str(active_frame.call_id if active_frame is not None else "")
            project_scope_frame_id = str(
                active_frame.frame_id if active_frame is not None
                else f"subblueprint-wm-root:{len(context.result.watcher_monitor_scope_summaries) + 1}"
            )
            project_scope_id = (
                f"subblueprint-wm-scope:{project_scope_frame_id}:"
                f"{Path(resolved).name}:{len(context.result.watcher_monitor_scope_summaries) + 1}"
            )
            run_token = "".join(
                char if char.isalnum() else "_"
                for char in f"{project_scope_call_id}_{project_scope_frame_id}_{Path(resolved).stem}"
            ).strip("_")
            project_scope_run_id = f"subblueprint_wm_{run_token or 'scope'}"
            default_ttl_ms = max(1, int(plan.settings.get("event_ttl_ms", 1000) or 1000))
            # A child-scoped poll_once claim is acknowledged synchronously, but
            # first-run imports, debug tracing and large provenance payload copies
            # can legitimately exceed the global prototype's 250 ms lease on a
            # heavily loaded host. Keep this override local to the disposable
            # SubBlueprint scope; the global DetectionBus default is unchanged.
            project_scope_bus = DetectionBusPrototype(
                run_id=project_scope_run_id,
                default_ttl_ms=default_ttl_ms,
                default_claim_lease_ms=max(
                    SUBBLUEPRINT_DETECTION_CLAIM_LEASE_FLOOR_MS, default_ttl_ms
                ),
            )
            context.active_monitor_scopes.append(project_scope_id)

        call_map = plan.subblueprint_call_map()
        runtime_map = plan.node_map()
        current = str(plan.entry_node)
        store = dict(variable_store)
        visited: list[str] = []
        node_visit_counts: dict[str, int] = {}
        steps = 0

        while current:
            interrupt = context.checkpoint(
                "before_node",
                project=resolved,
                node_id=current,
                call_id=current if current in call_map else "",
                depth=depth,
            )
            if interrupt:
                point = context.result.interruption_point
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=f"SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: state={interrupt} point={point}",
                    interrupt_state=interrupt,
                    interruption_point=point,
                )
            steps += 1
            if steps > context.max_steps:
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=(
                        "SUBBLUEPRINT_RECURSIVE_MAX_STEPS_EXCEEDED: "
                        f"project={resolved} max_steps={context.max_steps}"
                    ),
                )
            node_visit_counts[current] = node_visit_counts.get(current, 0) + 1
            if node_visit_counts[current] > 2:
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=(
                        "SUBBLUEPRINT_RECURSIVE_NODE_CYCLE_GUARD: "
                        f"project={resolved} node={current}"
                    ),
                )

            qualified = f"{Path(resolved).name}::{current}"
            visited.append(qualified)
            context.result.node_visits.append(qualified)

            if current in call_map:
                call_result = _execute_call(
                    call_map[current],
                    store,
                    depth=depth,
                    context=context,
                )
                if not call_result.ok or call_result.frame is None:
                    return _ProjectExecutionResult(
                        ok=False,
                        variable_store=(
                            dict(call_result.frame.parent_store_after)
                            if call_result.frame is not None
                            else store
                        ),
                        visited=visited,
                        error=call_result.error or "SUBBLUEPRINT_RECURSIVE_NESTED_CALL_FAILED",
                    )
                store = dict(call_result.frame.parent_store_after)
                current = _choose_successor(
                    call_result.frame.continuation_nodes,
                    project_path=resolved,
                    node_id=current,
                    warnings=context.result.warnings,
                )
                continue

            if current not in runtime_map:
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=(
                        "SUBBLUEPRINT_RECURSIVE_ENDPOINT_MISSING: "
                        f"project={resolved} node={current}"
                    ),
                )

            node_control = (
                create_run_control(run_id=project_scope_run_id)
                if project_scope_bus is not None
                else None
            )
            scoped_input_executor: InputExecutor | None = None
            if (
                context.controlled_real_input_across_boundary
                and runtime_map[current].op == "click_target"
                and context.controlled_input_executor is not None
            ):
                def _scoped_input_executor(
                    runtime_node,
                    runtime_plan,
                    recognition_results=None,
                    *,
                    _project=resolved,
                    _node_id=current,
                    _depth=depth,
                    _call_id=project_scope_call_id,
                    _frame_id=project_scope_frame_id,
                    _scope_id=project_scope_id,
                    _run_id=project_scope_run_id,
                ) -> RuntimeInputResult:
                    dispatch_token = (
                        f"{_frame_id or 'root'}:{Path(_project).name}:{_node_id}:"
                        f"{len(context.result.controlled_input_records) + 1}"
                    )
                    context.active_input_dispatches.append(dispatch_token)
                    provenance = {
                        "schema_version": "subblueprint_input_provenance_v0_1",
                        "root_project": str(context.root_project or context.result.root_project),
                        "current_project": _project,
                        "call_node": _call_id,
                        "call_depth": int(_depth),
                        "call_frame_id": _frame_id,
                        "scope_id": _scope_id,
                        "run_id": _run_id,
                        "node_id": _node_id,
                        "node_op": "click_target",
                        "dispatch_token": dispatch_token,
                    }
                    metadata = runtime_node.params.get("__output_metadata")
                    merged = dict(metadata) if isinstance(metadata, dict) else {}
                    merged["subblueprint_input_provenance"] = provenance
                    runtime_node.params["__output_metadata"] = merged
                    record = dict(provenance)
                    record.update({
                        "provenance": dict(provenance),
                        "record_type": "controlled_input_bridge",
                        "entered": True,
                        "completed": False,
                        "ok": False,
                    })
                    try:
                        try:
                            bridge = context.controlled_input_executor(
                                runtime_node, runtime_plan, recognition_results or {}
                            )
                        except TypeError:
                            bridge = context.controlled_input_executor(runtime_node, runtime_plan)
                        payload = dict(bridge.input_result or {})
                        record.update({
                            "completed": True,
                            "ok": bool(bridge.ok),
                            "detail": str(bridge.detail or ""),
                            "input_result": payload,
                        })
                        context.result.controlled_input_dispatch_count += int(
                            payload.get("dispatcher_call_count", 0) or 0
                        )
                        return bridge
                    except Exception as exc:
                        record.update({
                            "completed": True,
                            "ok": False,
                            "detail": f"{type(exc).__name__}: {exc}",
                        })
                        raise
                    finally:
                        context.result.controlled_input_records.append(record)
                        if dispatch_token in context.active_input_dispatches:
                            context.active_input_dispatches.remove(dispatch_token)

                scoped_input_executor = _scoped_input_executor

            node_result = run_minimal_runtime_plan(
                _single_node_plan(plan, current),
                max_steps=1,
                self_check=not context.limited_runtime_candidate,
                skip_wait=not context.limited_runtime_candidate,
                initial_variable_store=store,
                initial_recognition_results=project_recognition_results,
                initial_data_outputs=project_data_outputs,
                run_control=node_control,
                input_executor=scoped_input_executor,
                detection_bus_v2=project_scope_bus,
                detection_bus_v2_monitor_query_claim=bool(project_scope_bus is not None),
                detection_bus_v2_monitor_ack_on_legacy_accept=bool(project_scope_bus is not None),
                detection_bus_v2_monitor_controlled_route_fault_injection=(
                    context.watcher_monitor_fault_injection
                ),
            )
            store = dict(node_result.variable_store or store)
            project_recognition_results = {
                str(key): dict(value)
                for key, value in node_result.recognition_results.items()
                if isinstance(value, dict)
            }
            project_data_outputs = {
                str(key): dict(value)
                for key, value in node_result.data_outputs.items()
                if isinstance(value, dict)
            }
            if project_scope_bus is not None:
                provenance = {
                    "root_project": str(context.root_project or context.result.root_project),
                    "current_project": resolved,
                    "call_node": project_scope_call_id,
                    "call_depth": int(depth),
                    "call_frame_id": project_scope_frame_id,
                    "scope_id": project_scope_id,
                    "run_id": project_scope_run_id,
                    "node_id": current,
                    "node_op": str(runtime_map[current].op),
                }
                for publish in node_result.detection_bus_v2_publish_results:
                    record = dict(provenance)
                    record["record_type"] = "watcher_publish"
                    record["detail"] = dict(publish)
                    envelope = publish.get("detection_bus_publish", {}).get("envelope", {}) if isinstance(publish, dict) else {}
                    record["frame_id"] = str(envelope.get("frame_id", "") or project_scope_frame_id)
                    record["event_id"] = str(envelope.get("event_id", "") or "")
                    context.result.watcher_monitor_event_records.append(record)
                for monitor in node_result.detection_bus_v2_monitor_results:
                    record = dict(provenance)
                    record["record_type"] = "monitor_consume"
                    record["detail"] = dict(monitor)
                    candidate = monitor.get("candidate", {}) if isinstance(monitor, dict) else {}
                    record["frame_id"] = str(candidate.get("frame_id", "") or project_scope_frame_id)
                    record["event_id"] = str(candidate.get("event_id", "") or "")
                    context.result.watcher_monitor_event_records.append(record)
            interrupt = context.checkpoint(
                "after_node",
                project=resolved,
                node_id=current,
                depth=depth,
            )
            if interrupt:
                point = context.result.interruption_point
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=f"SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: state={interrupt} point={point}",
                    interrupt_state=interrupt,
                    interruption_point=point,
                )
            route_port = "success" if node_result.ok else "failure"
            if context.watcher_monitor_limited_enablement and runtime_map[current].op == "monitor_poll_once":
                monitor_output = node_result.data_outputs.get(current, {})
                route_port = "event" if bool(monitor_output.get("event_found", False)) else "no_event"
            candidates = _runtime_successors(plan, current, route_port)
            if not node_result.ok and not candidates:
                return _ProjectExecutionResult(
                    ok=False,
                    variable_store=store,
                    visited=visited,
                    error=node_result.error or (
                        "SUBBLUEPRINT_RECURSIVE_CHILD_NODE_FAILED: "
                        f"project={resolved} node={current}"
                    ),
                )
            current = _choose_successor(
                candidates,
                project_path=resolved,
                node_id=current,
                warnings=context.result.warnings,
            )

        return _ProjectExecutionResult(ok=True, variable_store=store, visited=visited)
    except Exception as exc:
        return _ProjectExecutionResult(
            ok=False,
            variable_store=dict(variable_store),
            error=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if project_scope_bus is not None:
            before_cleanup = project_scope_bus.snapshot()
            cleanup_results: list[dict[str, Any]] = []
            acked_event_ids = {str(item.get("event_id", "")) for item in before_cleanup.get("acks", []) if isinstance(item, dict)}
            for claim in list(before_cleanup.get("claims", [])):
                if not isinstance(claim, dict):
                    continue
                event_id = str(claim.get("event_id", "") or "")
                if not event_id or event_id in acked_event_ids:
                    continue
                cleanup_results.append(project_scope_bus.abandon(
                    event_id,
                    claim_id=str(claim.get("claim_id", "") or ""),
                    consumer_id=str(claim.get("consumer_id", "") or ""),
                    run_id=project_scope_run_id,
                    reason="subblueprint_call_scope_disposed",
                ))
            after_cleanup = project_scope_bus.snapshot()
            claim_count = int(before_cleanup.get("claimed_event_count", 0) or 0)
            ack_count = int(before_cleanup.get("acked_event_count", 0) or 0)
            released_claim_count = int(
                after_cleanup.get("released_claim_count", 0) or 0
            )
            live_unacked_claims = [
                item for item in after_cleanup.get("claims", [])
                if isinstance(item, dict) and str(item.get("event_id", "")) not in {
                    str(ack.get("event_id", "")) for ack in after_cleanup.get("acks", []) if isinstance(ack, dict)
                }
            ]
            if project_scope_id in context.active_monitor_scopes:
                context.active_monitor_scopes.remove(project_scope_id)
            context.result.watcher_monitor_scope_summaries.append({
                "schema_version": "subblueprint_watcher_monitor_scope_summary_v0_1",
                "root_project": str(context.root_project or context.result.root_project),
                "current_project": resolved,
                "call_node": project_scope_call_id,
                "call_depth": int(depth),
                "call_frame_id": project_scope_frame_id,
                "scope_id": project_scope_id,
                "run_id": project_scope_run_id,
                "event_count": int(before_cleanup.get("event_count", 0) or 0),
                "claim_count": claim_count,
                "ack_count": ack_count,
                "released_claim_count": released_claim_count,
                "claim_balance_ok": claim_count == ack_count + released_claim_count,
                "cleanup_results": cleanup_results,
                "live_unacked_claim_count_after_cleanup": len(live_unacked_claims),
                "scope_disposed": True,
                "background_task_count": 0,
                "subscription_count": 0,
                "active_scope_count_after": len(context.active_monitor_scopes),
            })
            project_scope_bus = None

        if context.active_projects and context.active_projects[-1] == resolved:
            context.active_projects.pop()
        elif resolved in context.active_projects:
            context.active_projects.remove(resolved)


def _execute_call(
    call: RuntimeSubBlueprintCallPlan,
    parent_store: dict[str, Any],
    *,
    depth: int,
    context: _RecursiveContext,
) -> "_CallExecutionResult":
    effective_max_depth = min(
        max(1, int(call.max_depth or context.result.max_depth)),
        context.result.max_depth,
        SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH,
    )
    frame = SubBlueprintCallFrame(
        frame_id=f"recursive-frame:{call.id}:{depth}:{len(context.result.frames)}",
        call_id=call.id,
        depth=depth,
        max_depth=effective_max_depth,
        parent_project=call.parent_project,
        child_project=call.resolved_path,
        child_project_name=call.child_project_name,
        child_entry_node=call.child_entry_node,
        parent_store_before=dict(parent_store),
        parent_store_after=dict(parent_store),
    )
    context.result.frames.append(frame)

    interrupt = context.checkpoint(
        "before_call",
        project=call.parent_project,
        child_project=call.resolved_path,
        node_id=call.id,
        call_id=call.id,
        depth=depth,
    )
    if interrupt:
        error = (
            "SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: "
            f"state={interrupt} point={context.result.interruption_point}"
        )
        frame.outcome = "failure"
        frame.continuation_port = "failure"
        frame.continuation_nodes = _continuation_nodes(call, "failure")
        frame.child_error = error
        frame.transition("interrupted")
        context.event("interrupt", frame, error)
        return _CallExecutionResult(False, frame, error, interrupt)

    if depth >= effective_max_depth:
        error = (
            "SUBBLUEPRINT_RECURSIVE_MAX_DEPTH_EXCEEDED: "
            f"call={call.id} depth={depth} max_depth={effective_max_depth}"
        )
        frame.outcome = "failure"
        frame.continuation_port = "failure"
        frame.continuation_nodes = _continuation_nodes(call, "failure")
        frame.child_error = error
        frame.transition("rejected")
        context.event("reject", frame, error)
        return _CallExecutionResult(False, frame, error)

    child_inputs, error = _bind_inputs(call, parent_store, frame)
    if error:
        frame.outcome = "failure"
        frame.continuation_port = "failure"
        frame.continuation_nodes = _continuation_nodes(call, "failure")
        frame.child_error = error
        frame.transition("input_rejected")
        context.event("reject", frame, error)
        return _CallExecutionResult(False, frame, error)
    frame.transition("inputs_bound")

    context.stack.append(frame)
    context.event("push", frame)
    try:
        interrupt = context.checkpoint(
            "before_child_project",
            project=call.parent_project,
            child_project=call.resolved_path,
            node_id=call.child_entry_node,
            call_id=call.id,
            depth=depth + 1,
        )
        if interrupt:
            error = (
                "SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: "
                f"state={interrupt} point={context.result.interruption_point}"
            )
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = error
            frame.transition("interrupted")
            context.event("interrupt", frame, error)
            context.event("unwind", frame, error)
            return _CallExecutionResult(False, frame, error, interrupt)
        if context.fault_call_id and context.fault_call_id == call.id:
            child_result = _ProjectExecutionResult(
                ok=False,
                variable_store=dict(child_inputs),
                error=f"SUBBLUEPRINT_RECURSIVE_FAULT_INJECTED: call={call.id}",
            )
        else:
            frame.transition("child_running")
            child_result = _execute_project(
                call.resolved_path,
                child_inputs,
                depth=depth + 1,
                context=context,
            )

        frame.child_run_ok = bool(child_result.ok)
        frame.child_visited = list(child_result.visited)
        frame.child_error = str(child_result.error or "")
        frame.child_store_after = dict(child_result.variable_store)

        if not child_result.ok:
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            if child_result.interrupt_state:
                frame.transition("interrupted")
                context.event("interrupt", frame, frame.child_error)
            else:
                frame.transition("child_failed")
            context.event("unwind", frame, frame.child_error)
            return _CallExecutionResult(
                False,
                frame,
                frame.child_error,
                child_result.interrupt_state,
            )

        interrupt = context.checkpoint(
            "after_child_project",
            project=call.parent_project,
            child_project=call.resolved_path,
            node_id=call.child_entry_node,
            call_id=call.id,
            depth=depth + 1,
        )
        if interrupt:
            error = (
                "SUBBLUEPRINT_RECURSIVE_CONTROL_INTERRUPTED: "
                f"state={interrupt} point={context.result.interruption_point}"
            )
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = error
            frame.transition("interrupted")
            context.event("interrupt", frame, error)
            context.event("unwind", frame, error)
            return _CallExecutionResult(False, frame, error, interrupt)

        frame.transition("child_completed")
        parent_after, projection_error, warnings = _project_outputs(
            call,
            parent_store,
            frame.child_store_after,
            frame,
        )
        context.result.warnings.extend(warnings)
        if projection_error:
            frame.outcome = "failure"
            frame.continuation_port = "failure"
            frame.continuation_nodes = _continuation_nodes(call, "failure")
            frame.child_error = projection_error
            frame.transition("output_rejected")
            context.event("unwind", frame, projection_error)
            return _CallExecutionResult(False, frame, projection_error)

        frame.parent_store_after = parent_after
        frame.transition("outputs_projected")
        frame.outcome = "success"
        frame.continuation_port = "success"
        frame.continuation_nodes = _continuation_nodes(call, "success")
        frame.transition("returned")
        context.event("return", frame)
        return _CallExecutionResult(True, frame, "")
    finally:
        if context.stack and context.stack[-1] is frame:
            context.stack.pop()
        elif frame in context.stack:
            context.stack.remove(frame)
        context.event("pop", frame)


@dataclass
class _CallExecutionResult:
    ok: bool
    frame: SubBlueprintCallFrame | None
    error: str = ""
    interrupt_state: str = ""


def run_subblueprint_recursive_dry_run(
    plan: RuntimePlan,
    registry: NodeRegistry,
    *,
    call_id: str = "",
    parent_store: dict[str, Any] | None = None,
    max_depth: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_DEPTH,
    max_steps: int = SUBBLUEPRINT_RECURSIVE_DEFAULT_MAX_STEPS,
    fault_call_id: str = "",
    run_control: RunControl | None = None,
    control_injection: str = "",
    limited_runtime_candidate: bool = False,
    allowed_specs: set[str] | frozenset[str] | None = None,
    watcher_monitor_limited_enablement: bool = False,
    watcher_monitor_fault_injection: str = "",
    controlled_real_input_across_boundary: bool = False,
    controlled_input_executor: InputExecutor | None = None,
) -> SubBlueprintRecursiveDryRunResult:
    root_project = ""
    if plan.subblueprint_calls:
        root_project = str(plan.subblueprint_calls[0].parent_project)
    result = SubBlueprintRecursiveDryRunResult(
        ok=False,
        root_project=root_project,
        parent_store_before=dict(parent_store or {}),
        parent_store_after=dict(parent_store or {}),
        max_depth=min(
            max(1, int(max_depth)),
            SUBBLUEPRINT_CALL_FRAME_DEFAULT_MAX_DEPTH,
        ),
        control_propagation_enabled=run_control is not None,
        limited_runtime_candidate=bool(limited_runtime_candidate),
        watcher_monitor_limited_enablement=bool(watcher_monitor_limited_enablement),
        controlled_real_input_across_boundary=bool(controlled_real_input_across_boundary),
        node_execution_mode=(
            "controlled_real_input_across_boundary"
            if controlled_real_input_across_boundary
            else (
                "watcher_monitor_limited_runtime"
                if watcher_monitor_limited_enablement
                else ("limited_runtime" if limited_runtime_candidate else "self_check")
            )
        ),
    )

    contract_errors = validate_runtime_subblueprint_call_plan(plan)
    if contract_errors:
        result.error = "SUBBLUEPRINT_RECURSIVE_PLAN_INVALID: " + "; ".join(contract_errors[:8])
        return result

    try:
        call = _select_call(plan, call_id)
    except ValueError as exc:
        result.error = str(exc)
        return result
    result.root_call_id = call.id

    context = _RecursiveContext(
        registry=registry,
        result=result,
        max_steps=max(1, int(max_steps)),
        fault_call_id=str(fault_call_id or "").strip(),
        active_projects=[str(Path(call.parent_project).resolve(strict=False))],
        run_control=run_control,
        control_injection=str(control_injection or "").strip(),
        limited_runtime_candidate=bool(limited_runtime_candidate),
        allowed_specs=frozenset(str(item) for item in (allowed_specs or set())),
        watcher_monitor_limited_enablement=bool(watcher_monitor_limited_enablement),
        watcher_monitor_fault_injection=str(
            watcher_monitor_fault_injection or ""
        ).strip(),
        root_project=root_project,
        controlled_real_input_across_boundary=bool(controlled_real_input_across_boundary),
        controlled_input_executor=controlled_input_executor,
    )
    call_result = _execute_call(
        call,
        dict(parent_store or {}),
        depth=0,
        context=context,
    )
    result.ok = bool(call_result.ok)
    result.error = str(call_result.error or "")
    result.interrupt_state = str(call_result.interrupt_state or result.interrupt_state or "")
    if call_result.frame is not None:
        result.parent_store_after = dict(call_result.frame.parent_store_after)
    result.stack_empty_at_end = not context.stack
    result.temporary_monitor_state_empty = not context.active_monitor_scopes
    result.temporary_input_state_empty = not context.active_input_dispatches
    if not result.temporary_monitor_state_empty:
        result.ok = False
        result.error = result.error or "SUBBLUEPRINT_RECURSIVE_MONITOR_STATE_NOT_EMPTY"
    if not result.temporary_input_state_empty:
        result.ok = False
        result.error = result.error or "SUBBLUEPRINT_RECURSIVE_INPUT_STATE_NOT_EMPTY"
    if not result.stack_empty_at_end:
        result.ok = False
        result.error = result.error or "SUBBLUEPRINT_RECURSIVE_STACK_NOT_EMPTY"
    if run_control is not None:
        result.control_snapshot = run_control.snapshot()
        result.control_events = run_control.events_as_dicts()
    return result


def create_subblueprint_recursive_dry_run_demo(output_dir: str | Path) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    leaf = BlueprintV2Project(
        name="Recursive Leaf",
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("leaf_count", "number", "data", required=True)],
            outputs=[BlueprintV2InterfacePort("leaf_done", "bool", "data")],
        ),
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "set_leaf_done",
                "variable.set",
                "叶子完成",
                Position(240, 0),
                {"name": "leaf_done", "value": "true", "value_type": "bool"},
            ),
        ],
        edges=[
            BlueprintV2Edge("leaf_start_done", "exec", "start", "success", "set_leaf_done", "exec_in")
        ],
    )
    leaf_path = output / "leaf.json"
    save_blueprint_v2(leaf, leaf_path)

    middle = BlueprintV2Project(
        name="Recursive Middle",
        entry_node="start",
        interface=BlueprintV2Interface(
            inputs=[BlueprintV2InterfacePort("middle_count", "number", "data", required=True)],
            outputs=[BlueprintV2InterfacePort("middle_done", "bool", "data")],
        ),
        subblueprints=[BlueprintV2SubBlueprintRef("leaf", "leaf.json", "Leaf")],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "call_leaf",
                SUBBLUEPRINT_CALL_SPEC,
                "调用叶子",
                Position(240, 0),
                {
                    "reference_id": "leaf",
                    "input_bindings": {"leaf_count": "middle_count"},
                    "output_bindings": {"leaf_done": "leaf_done_local"},
                },
            ),
            BlueprintV2Node(
                "set_middle_done",
                "variable.set",
                "中层完成",
                Position(480, 0),
                {"name": "middle_done", "value": "true", "value_type": "bool"},
            ),
            BlueprintV2Node(
                "middle_failure",
                "core.log",
                "中层失败",
                Position(480, 180),
                {"message": "leaf failed"},
            ),
        ],
        edges=[
            BlueprintV2Edge("middle_start_call", "exec", "start", "success", "call_leaf", "exec_in"),
            BlueprintV2Edge("middle_call_success", "exec", "call_leaf", "success", "set_middle_done", "exec_in"),
            BlueprintV2Edge("middle_call_failure", "exec", "call_leaf", "failure", "middle_failure", "exec_in"),
        ],
    )
    middle_path = output / "middle.json"
    save_blueprint_v2(middle, middle_path)

    root = BlueprintV2Project(
        name="Recursive Root",
        entry_node="start",
        subblueprints=[BlueprintV2SubBlueprintRef("middle", "middle.json", "Middle")],
        nodes=[
            BlueprintV2Node("start", "core.start", "开始", Position(0, 0)),
            BlueprintV2Node(
                "call_middle",
                SUBBLUEPRINT_CALL_SPEC,
                "调用中层",
                Position(240, 0),
                {
                    "reference_id": "middle",
                    "input_bindings": {"middle_count": "root_count"},
                    "output_bindings": {"middle_done": "final_done"},
                },
            ),
            BlueprintV2Node("root_success", "core.log", "根成功", Position(480, 0), {"message": "done"}),
            BlueprintV2Node("root_failure", "core.log", "根失败", Position(480, 180), {"message": "failed"}),
        ],
        edges=[
            BlueprintV2Edge("root_start_call", "exec", "start", "success", "call_middle", "exec_in"),
            BlueprintV2Edge("root_call_success", "exec", "call_middle", "success", "root_success", "exec_in"),
            BlueprintV2Edge("root_call_failure", "exec", "call_middle", "failure", "root_failure", "exec_in"),
        ],
    )
    root_path = output / "root.json"
    save_blueprint_v2(root, root_path)
    return root_path


def validate_subblueprint_recursive_dry_run(
    result: SubBlueprintRecursiveDryRunResult,
) -> list[str]:
    errors: list[str] = []
    if result.contract != SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT:
        errors.append("SUBBLUEPRINT_RECURSIVE_CONTRACT_INVALID")
    if not result.recursive_dry_run_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_DRY_RUN_MUST_BE_ENABLED")
    if not result.temporary_call_stack_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_TEMP_STACK_MUST_BE_ENABLED")
    if result.persistent_runner_stack_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_PERSISTENT_STACK_MUST_BE_DISABLED")
    if result.real_execution_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_MUST_BE_DISABLED")
    if result.real_input_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_REAL_INPUT_MUST_BE_DISABLED")
    if result.global_watcher_scheduler_enabled:
        errors.append("SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_MUST_BE_DISABLED")
    if not result.temporary_input_state_empty:
        result.ok = False
        result.error = result.error or "SUBBLUEPRINT_RECURSIVE_INPUT_STATE_NOT_EMPTY"
    if not result.stack_empty_at_end:
        errors.append("SUBBLUEPRINT_RECURSIVE_STACK_MUST_BE_EMPTY")
    if result.max_observed_stack_depth > result.max_depth:
        errors.append("SUBBLUEPRINT_RECURSIVE_STACK_DEPTH_INVALID")
    pushes = sum(1 for item in result.stack_events if item.event == "push")
    pops = sum(1 for item in result.stack_events if item.event == "pop")
    if pushes != pops:
        errors.append(
            f"SUBBLUEPRINT_RECURSIVE_PUSH_POP_IMBALANCE: pushes={pushes} pops={pops}"
        )
    if result.ok and not result.frames:
        errors.append("SUBBLUEPRINT_RECURSIVE_SUCCESS_WITHOUT_FRAMES")
    for frame in result.frames:
        if frame.outcome not in {"success", "failure"}:
            errors.append(f"SUBBLUEPRINT_RECURSIVE_FRAME_PENDING: {frame.frame_id}")
    return errors


def render_subblueprint_recursive_dry_run(
    result: SubBlueprintRecursiveDryRunResult,
) -> str:
    lines = [
        "SubBlueprint Recursive Dry-run & Call Stack Readiness v0.1",
        "==========================================================",
        f"contract={result.contract}",
        f"ok={result.ok}",
        f"recursive_dry_run_enabled={result.recursive_dry_run_enabled}",
        f"temporary_call_stack_enabled={result.temporary_call_stack_enabled}",
        f"persistent_runner_stack_enabled={result.persistent_runner_stack_enabled}",
        f"real_execution_enabled={result.real_execution_enabled}",
        f"real_input_enabled={result.real_input_enabled}",
        f"global_watcher_scheduler_enabled={result.global_watcher_scheduler_enabled}",
        f"root_project={result.root_project}",
        f"root_call_id={result.root_call_id}",
        f"frames={len(result.frames)} stack_events={len(result.stack_events)}",
        f"max_observed_stack_depth={result.max_observed_stack_depth}/{result.max_depth}",
        f"stack_empty_at_end={result.stack_empty_at_end}",
        f"project_visits={len(result.project_visits)} node_visits={len(result.node_visits)}",
    ]
    if result.frames:
        lines.append("")
        lines.append("Frames:")
        for frame in result.frames:
            lines.append(
                "  - "
                f"depth={frame.depth} call={frame.call_id} outcome={frame.outcome} "
                f"state={frame.state} child={frame.child_project_name!r} "
                f"route={frame.continuation_port}:{','.join(frame.continuation_nodes) or '-'}"
            )
    if result.stack_events:
        lines.append("")
        lines.append("Stack events:")
        for event in result.stack_events:
            detail = f" detail={event.detail}" if event.detail else ""
            lines.append(
                f"  - #{event.index} {event.event} depth={event.depth} "
                f"call={event.call_id} stack={event.stack_size}{detail}"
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
            "  - The call stack exists only inside this deterministic structural dry-run.",
            "  - Child nodes run one-at-a-time in self-check mode with waits skipped.",
            "  - Nested calls may push temporary frames; failures unwind all active frames.",
            "  - No parent Runner cursor, real input authorization or mutable live context is reused.",
            "  - Persistent Runner call stacks and Global Watcher Scheduler remain disabled.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_subblueprint_recursive_dry_run(
    result: SubBlueprintRecursiveDryRunResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_recursive_dry_run.json"
    text_path = output / "subblueprint_recursive_dry_run.txt"
    json_path.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    text_path.write_text(render_subblueprint_recursive_dry_run(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT",
    "SUBBLUEPRINT_RECURSIVE_DRY_RUN_ENABLED",
    "SUBBLUEPRINT_RECURSIVE_TEMPORARY_CALL_STACK_ENABLED",
    "SUBBLUEPRINT_RECURSIVE_PERSISTENT_RUNNER_STACK_ENABLED",
    "SUBBLUEPRINT_RECURSIVE_REAL_EXECUTION_ENABLED",
    "SUBBLUEPRINT_RECURSIVE_REAL_INPUT_ENABLED",
    "SUBBLUEPRINT_RECURSIVE_GLOBAL_WATCHER_SCHEDULER_ENABLED",
    "SUBBLUEPRINT_DETECTION_CLAIM_LEASE_FLOOR_MS",
    "SubBlueprintRecursiveStackEvent",
    "SubBlueprintRecursiveDryRunResult",
    "run_subblueprint_recursive_dry_run",
    "create_subblueprint_recursive_dry_run_demo",
    "validate_subblueprint_recursive_dry_run",
    "render_subblueprint_recursive_dry_run",
    "write_subblueprint_recursive_dry_run",
]
