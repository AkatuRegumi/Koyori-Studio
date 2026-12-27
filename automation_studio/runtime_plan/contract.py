from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal

RUNTIME_PLAN_CONTRACT = "runtime_plan_contract_v1"
RUNTIME_RESULT_SCHEMA = "runtime_result_v1"

RuntimeTaskType = Literal[
    "action",
    "probe",
    "wait",
    "branch",
    "variable",
    "timer",
    "target",
    "diagnostic",
    "watcher",
    "monitor",
    "state",
    "controller",
]

ALLOWED_TASK_TYPES: set[str] = {
    "action",
    "probe",
    "wait",
    "branch",
    "variable",
    "timer",
    "target",
    "diagnostic",
    "watcher",
    "monitor",
    "state",
    "controller",
}

CANONICAL_PORT_TYPES: set[str] = {
    "exec",
    "any",
    "bool",
    "number",
    "int",
    "float",
    "string",
    "region",
    "point",
    "box",
    "image",
    "template_image",
    "color",
    "color_set",
    "capture_source",
    "recognition_result",
    "action_target",
    "condition_result",
    "coordinate_space",
    "capture_source_ref",
    "region_ref",
    "coordinate_transform",
    "input_result",
    "controller_result",
    "intent_candidate_list",
    "active_intent",
    "intent_arbitration_result",
    "scene_state",
    "condition_evaluation_result",
    "active_goal",
    "goal_result_feedback",
    "active_goal_lifecycle_result",
    "executor_binding_list",
    "active_goal_dispatch_envelope",
    "goal_dispatch_receipt",
    "active_goal_dispatch_result",
    "scene_state_source_result",
    "bounded_cycle_state",
    "timer",
    "variable_ref",
}

RUNTIME_CONTEXT_SERVICES: tuple[str, ...] = (
    "variable_store",
    "timer_store",
    "result_store",
    "capture_cache",
    "diagnostics_store",
)

TASK_TYPE_BY_OP: dict[str, str] = {
    "noop": "diagnostic",
    "log": "diagnostic",
    "wait": "wait",
    "template_match": "probe",
    "wait_template_match": "probe",
    "color_match": "probe",
    "wait_color_match": "probe",
    "multi_color_match": "probe",
    "wait_multi_color_match": "probe",
    "watcher_template_match": "watcher",
    "watcher_color_match": "watcher",
    "watcher_multi_color_match": "watcher",
    "monitor_poll_once": "monitor",
    "monitor_wait_event": "monitor",
    "monitor_scope_status": "monitor",
    "state_set": "state",
    "state_transition": "state",
    "state_assert": "state",
    "key_press": "action",
    "key_down": "action",
    "key_up": "action",
    "mouse_move": "action",
    "mouse_click": "action",
    "compare": "branch",
    "branch": "branch",
    "selector": "branch",
    "wait_until": "wait",
    "variable_set": "variable",
    "variable_get": "variable",
    "variable_add": "variable",
    "timer_start": "timer",
    "timer_read": "timer",
    "timer_check": "branch",
    "expression": "branch",
    "condition_group": "branch",
    "flow_sequence": "branch",
    "condition_from_recognition": "branch",
    "condition_score_check": "branch",
    "condition_action_target_exists": "branch",
    "logic_bool_and": "branch",
    "logic_bool_or": "branch",
    "logic_bool_not": "branch",
    "condition_debug_log": "diagnostic",
    "target_point": "target",
    "target_from_resource_point": "target",
    "target_from_recognition": "target",
    "target_from_event_bus": "target",
    "target_offset": "target",
    "target_convert_space": "target",
    "target_debug_log": "diagnostic",
    "visual_aim_step": "diagnostic",
    "camera_navigation_step": "diagnostic",
    "click_target": "action",
    "move_to_target": "action",
    "click_target_adv": "action",
    "double_click_target": "action",
    "press_target": "action",
    "drag_target": "action",
    "scroll_target": "action",
    "hotkey": "action",
    "key_sequence": "action",
    "type_text": "action",
    "external_capability_invoke": "action",
    "controller_task": "controller",
    "scene_condition_evaluator": "diagnostic",
    "intent_arbiter": "branch",
    "active_goal_lifecycle": "state",
    "active_goal_dispatch": "state",
    "scene_state_source": "diagnostic",
    "bounded_cycle_gate": "branch",
}


@dataclass(frozen=True)
class RuntimeResultV1:
    """Unified runtime result envelope for modular RuntimePlan execution.

    This is a contract object, not a legacy PipelineRunner status dict.  Future
    Runner v2 should emit this shape for every task.  V4.13.5.5 only defines and
    validates the contract boundary; it does not add new business nodes.
    """

    ok: bool
    status: str
    node_id: str
    task_type: str
    elapsed_ms: float = 0.0
    outputs: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
    schema: str = RUNTIME_RESULT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RuntimeContractIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class RuntimeContractReport:
    issues: list[RuntimeContractIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[RuntimeContractIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[RuntimeContractIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(RuntimeContractIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(RuntimeContractIssue("WARN", code, message, str(path)))

    def extend(self, other: "RuntimeContractReport") -> None:
        self.issues.extend(other.issues)

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def infer_task_type(op: str, capabilities: Iterable[str] = (), role_tags: Iterable[str] = ()) -> str:
    """Infer a runtime task type without importing UI or legacy runner logic."""

    if op in TASK_TYPE_BY_OP:
        return TASK_TYPE_BY_OP[op]
    caps = set(capabilities)
    tags = set(role_tags)
    if "vision_probe" in caps or "probe" in tags or "recognition" in tags:
        return "probe"
    if "input_action" in caps or "action" in tags:
        return "action"
    if "wait" in tags or op.startswith("wait"):
        return "wait"
    if "debug" in caps or "debug" in tags:
        return "diagnostic"
    return "action"


def runtime_result_schema_template() -> dict[str, Any]:
    """Return a stable machine-readable RuntimeResult v1 shape."""

    return RuntimeResultV1(ok=True, status="success", node_id="example", task_type="diagnostic").to_dict()


def _check_node_task(report: RuntimeContractReport, node: Any, path: str) -> None:
    task_type = getattr(node, "task_type", "")
    if not task_type:
        report.error("RUNTIME_NODE_TASK_TYPE_MISSING", f"runtime node {getattr(node, 'id', '<unknown>')!r} has no task_type", path)
        return
    if task_type not in ALLOWED_TASK_TYPES:
        report.error("RUNTIME_NODE_TASK_TYPE_INVALID", f"runtime node {getattr(node, 'id', '<unknown>')!r} task_type={task_type!r} is not allowed", path)


def validate_runtime_plan_contract(plan: Any, *, path: str | Path = "") -> RuntimeContractReport:
    """Validate RuntimePlan v1 contract boundaries for generated plans."""

    report = RuntimeContractReport()
    schema = getattr(plan, "schema", "")
    if schema != "runtime_plan_v1":
        report.error("RUNTIME_PLAN_SCHEMA", f"expected runtime_plan_v1, got {schema!r}", path)
    if not getattr(plan, "entry_node", ""):
        report.error("RUNTIME_PLAN_ENTRY_MISSING", "RuntimePlan must have an entry_node", path)
    node_ids = set()
    for node in getattr(plan, "nodes", []):
        if not getattr(node, "id", ""):
            report.error("RUNTIME_NODE_ID_MISSING", "runtime node without id", path)
            continue
        if node.id in node_ids:
            report.error("RUNTIME_NODE_ID_DUPLICATE", f"duplicate runtime node id: {node.id}", path)
        node_ids.add(node.id)
        _check_node_task(report, node, str(path))
        if not getattr(node, "op", ""):
            report.error("RUNTIME_NODE_OP_MISSING", f"runtime node {node.id!r} has no op", path)
    call_ids: set[str] = set()
    call_plans = list(getattr(plan, "subblueprint_calls", []) or [])
    if call_plans and int(getattr(plan, "schema_version", 0) or 0) < 4:
        report.error(
            "RUNTIME_PLAN_SUBBLUEPRINT_SCHEMA_VERSION",
            f"SubBlueprint call plans require schema_version >= 4, got {getattr(plan, 'schema_version', None)!r}",
            path,
        )
    for call in call_plans:
        call_id = str(getattr(call, "id", "") or "")
        if not call_id:
            report.error("RUNTIME_SUBBLUEPRINT_CALL_ID_MISSING", "SubBlueprint call plan without id", path)
            continue
        if call_id in call_ids:
            report.error("RUNTIME_SUBBLUEPRINT_CALL_ID_DUPLICATE", f"duplicate SubBlueprint call id: {call_id}", path)
        call_ids.add(call_id)
        if str(getattr(call, "contract", "") or "") != "subblueprint_runtime_call_plan_v0_1":
            report.error("RUNTIME_SUBBLUEPRINT_CALL_CONTRACT", f"call {call_id!r} has unsupported contract", path)
        if bool(getattr(call, "execution_enabled", False)):
            report.error("RUNTIME_SUBBLUEPRINT_CALL_EXECUTION_ENABLED", f"call {call_id!r} must remain non-executable", path)
        if not str(getattr(call, "reference_id", "") or ""):
            report.error("RUNTIME_SUBBLUEPRINT_CALL_REFERENCE_MISSING", f"call {call_id!r} has no reference_id", path)
        if not str(getattr(call, "resolved_path", "") or ""):
            report.error("RUNTIME_SUBBLUEPRINT_CALL_PATH_MISSING", f"call {call_id!r} has no resolved child path", path)
        if not str(getattr(call, "child_entry_node", "") or ""):
            report.error("RUNTIME_SUBBLUEPRINT_CALL_ENTRY_MISSING", f"call {call_id!r} has no child entry node", path)

    endpoint_ids = node_ids | call_ids
    for edge in getattr(plan, "edges", []):
        if edge.kind == "exec":
            if edge.src_node not in node_ids:
                report.error("RUNTIME_EDGE_SRC_MISSING", f"edge {edge.id!r} src_node not in runtime nodes: {edge.src_node}", path)
            if edge.dst_node not in node_ids:
                report.error("RUNTIME_EDGE_DST_MISSING", f"edge {edge.id!r} dst_node not in runtime nodes: {edge.dst_node}", path)
    for call in call_plans:
        routes = []
        for name in (
            "incoming_exec_routes",
            "success_routes",
            "failure_routes",
            "argument_routes",
            "result_routes",
        ):
            routes.extend(list(getattr(call, name, []) or []))
        for route in routes:
            if str(getattr(route, "src_node", "") or "") not in endpoint_ids:
                report.error(
                    "RUNTIME_SUBBLUEPRINT_ROUTE_SRC_MISSING",
                    f"route {getattr(route, 'edge_id', '')!r} source is not a runtime node/call: {getattr(route, 'src_node', '')}",
                    path,
                )
            if str(getattr(route, "dst_node", "") or "") not in endpoint_ids:
                report.error(
                    "RUNTIME_SUBBLUEPRINT_ROUTE_DST_MISSING",
                    f"route {getattr(route, 'edge_id', '')!r} target is not a runtime node/call: {getattr(route, 'dst_node', '')}",
                    path,
                )
    if getattr(plan, "entry_node", "") and plan.entry_node not in endpoint_ids:
        report.error(
            "RUNTIME_PLAN_ENTRY_NOT_RUNTIME_ENDPOINT",
            f"entry_node {plan.entry_node!r} is not a runtime node or SubBlueprint call site",
            path,
        )
    return report


def describe_runtime_contract() -> str:
    lines = [
        "RuntimePlan Contract v1",
        "=======================",
        "",
        f"contract={RUNTIME_PLAN_CONTRACT}",
        "",
        "Task types:",
    ]
    for name in sorted(ALLOWED_TASK_TYPES):
        lines.append(f"  - {name}")
    lines.extend(["", "Canonical port/data types:"])
    for name in sorted(CANONICAL_PORT_TYPES):
        lines.append(f"  - {name}")
    lines.extend(["", "RuntimeContext service boundaries:"])
    for name in RUNTIME_CONTEXT_SERVICES:
        lines.append(f"  - {name}")
    lines.extend(["", "RuntimeResult v1 shape:"])
    for key in runtime_result_schema_template().keys():
        lines.append(f"  - {key}")
    return "\n".join(lines)
