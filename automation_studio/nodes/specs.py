from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal, Optional

PortDirection = Literal["input", "output"]
PortLayer = Literal["exec", "data", "resource", "event"]
PortAuthoringRole = Literal[
    "connectable",
    "connectable_optional",
    "terminal_observable",
    "diagnostic_only",
    "receipt_or_result_terminal",
    "deprecated",
    "internal_hidden",
]
NodeAuthoringVisibility = Literal["active", "legacy_hidden", "internal_hidden"]
PortTypePolicy = Literal["strict", "dynamic_source"]

EXECUTION_CONTEXT_CANONICAL_COMPILE = "canonical_compile"
EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT = "canonical_live_product"
EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION = "canonical_subblueprint_composition"
EXECUTION_CONTEXT_SELF_CHECK = "self_check"
EXECUTION_CONTEXT_MANUAL_PREVIEW = "manual_preview"

KNOWN_EXECUTION_CONTEXTS = frozenset(
    {
        EXECUTION_CONTEXT_CANONICAL_COMPILE,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
        EXECUTION_CONTEXT_SELF_CHECK,
        EXECUTION_CONTEXT_MANUAL_PREVIEW,
    }
)

NODE_EXECUTION_COMPATIBILITY_SCHEMA = "node_execution_compatibility_v0_1"
NODE_EXECUTION_COMPATIBILITY_CONTRACT = (
    "nodespec_owned_execution_context_support_and_host_requirement_metadata_only_"
    "no_runtime_authority_no_ui_private_matrix_no_hidden_fallback_v0_1"
)


@dataclass(frozen=True)
class ExecutionContextCompatibility:
    """Machine-readable NodeSpec execution-context facts.

    This object is descriptive metadata owned by NodeSpec. It does not select a
    backend, materialize a service, mutate a Blueprint, or grant execution/input
    authority. Empty support/unsupported sets mean "not classified yet", never
    implicit support.
    """

    supported_contexts: tuple[str, ...] = ()
    unsupported_contexts: tuple[str, ...] = ()
    required_host_capabilities_by_context: Dict[str, tuple[str, ...]] = field(default_factory=dict)
    unsupported_reasons: Dict[str, str] = field(default_factory=dict)
    schema: str = NODE_EXECUTION_COMPATIBILITY_SCHEMA
    contract: str = NODE_EXECUTION_COMPATIBILITY_CONTRACT

    def __post_init__(self) -> None:
        supported = tuple(dict.fromkeys(str(item or "").strip() for item in self.supported_contexts if str(item or "").strip()))
        unsupported = tuple(dict.fromkeys(str(item or "").strip() for item in self.unsupported_contexts if str(item or "").strip()))
        overlap = sorted(set(supported) & set(unsupported))
        if overlap:
            raise ValueError(
                "NODE_EXECUTION_CONTEXT_SUPPORT_CONFLICT:" + ",".join(overlap)
            )
        unknown = sorted((set(supported) | set(unsupported)) - KNOWN_EXECUTION_CONTEXTS)
        if unknown:
            raise ValueError(
                "NODE_EXECUTION_CONTEXT_UNKNOWN:" + ",".join(unknown)
            )

        requirements: Dict[str, tuple[str, ...]] = {}
        for raw_context, raw_capabilities in dict(self.required_host_capabilities_by_context or {}).items():
            context = str(raw_context or "").strip()
            if context not in KNOWN_EXECUTION_CONTEXTS:
                raise ValueError(f"NODE_EXECUTION_CONTEXT_UNKNOWN:{context}")
            if context not in supported:
                raise ValueError(
                    f"NODE_EXECUTION_REQUIREMENT_CONTEXT_NOT_SUPPORTED:{context}"
                )
            requirements[context] = tuple(
                dict.fromkeys(
                    str(item or "").strip()
                    for item in tuple(raw_capabilities or ())
                    if str(item or "").strip()
                )
            )

        reasons: Dict[str, str] = {}
        for raw_context, raw_reason in dict(self.unsupported_reasons or {}).items():
            context = str(raw_context or "").strip()
            reason = str(raw_reason or "").strip()
            if context not in unsupported:
                raise ValueError(
                    f"NODE_EXECUTION_UNSUPPORTED_REASON_CONTEXT_NOT_UNSUPPORTED:{context}"
                )
            if reason:
                reasons[context] = reason

        object.__setattr__(self, "supported_contexts", supported)
        object.__setattr__(self, "unsupported_contexts", unsupported)
        object.__setattr__(self, "required_host_capabilities_by_context", requirements)
        object.__setattr__(self, "unsupported_reasons", reasons)

    @property
    def declared(self) -> bool:
        return bool(self.supported_contexts or self.unsupported_contexts)

    def status_for(self, context: str) -> str:
        key = str(context or "").strip()
        if key in self.supported_contexts:
            return "supported"
        if key in self.unsupported_contexts:
            return "unsupported"
        return "unspecified"

    def requirements_for(self, context: str) -> tuple[str, ...]:
        return tuple(
            self.required_host_capabilities_by_context.get(
                str(context or "").strip(),
                (),
            )
        )

    def reason_for(self, context: str) -> str:
        return str(
            self.unsupported_reasons.get(str(context or "").strip(), "") or ""
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "supported_contexts": list(self.supported_contexts),
            "unsupported_contexts": list(self.unsupported_contexts),
            "required_host_capabilities_by_context": {
                key: list(value)
                for key, value in sorted(
                    self.required_host_capabilities_by_context.items()
                )
            },
            "unsupported_reasons": dict(sorted(self.unsupported_reasons.items())),
            "declared": self.declared,
        }


def _infer_runtime_task_type(op: str, capabilities: list[str] | None = None, role_tags: list[str] | None = None) -> str:
    if op in {"noop", "log"}:
        return "diagnostic"
    if op == "controller_task":
        return "controller"
    if op in {"active_goal_lifecycle", "active_goal_dispatch"}:
        return "state"
    if op == "intent_arbiter":
        return "branch"
    if op in {"scene_condition_evaluator", "declarative_candidate_evaluator", "route_profile_candidate_evaluator"}:
        return "diagnostic"
    if op == "wait":
        return "wait"
    if op in {"template_match", "wait_template_match", "multi_template_match", "wait_multi_template_match", "color_match", "wait_color_match", "multi_color_match", "wait_multi_color_match"}:
        return "probe"
    if op in {"watcher_template_match", "watcher_multi_template_match", "watcher_color_match", "watcher_multi_color_match"}:
        return "watcher"
    if op in {"monitor_poll_once", "monitor_wait_event"}:
        return "monitor"
    if op in {"key_press", "key_down", "key_up", "mouse_move", "mouse_move_relative", "mouse_click", "click_target", "move_to_target", "click_target_adv", "double_click_target", "press_target", "drag_target", "scroll_target", "hotkey", "key_sequence", "type_text", "external_capability_invoke"}:
        return "action"
    if op in {"compare", "branch", "selector", "timer_check", "expression", "flow_sequence", "condition_from_recognition", "condition_score_check", "condition_action_target_exists", "logic_bool_and", "logic_bool_or", "logic_bool_not"}:
        return "branch"
    if op == "wait_until":
        return "wait"
    if op in {"variable_set", "variable_get", "variable_add"}:
        return "variable"
    if op in {"timer_start", "timer_read"}:
        return "timer"
    if op in {"target_point", "target_from_resource_point", "target_from_recognition", "target_from_watcher_event", "target_offset", "target_convert_space"}:
        return "target"
    if op in {"target_debug_log", "condition_debug_log"}:
        return "diagnostic"
    caps = set(capabilities or [])
    tags = set(role_tags or [])
    if "vision_probe" in caps or "probe" in tags or "recognition" in tags:
        return "probe"
    if "input_action" in caps or "action" in tags:
        return "action"
    if "wait" in tags or op.startswith("wait"):
        return "wait"
    if "debug" in caps or "debug" in tags:
        return "diagnostic"
    return "action"


@dataclass(frozen=True)
class AuthoringRequirement:
    """Machine-readable authoring requirement owned by NodeSpec.

    This metadata is descriptive only. It never grants execution authority,
    chooses a backend, mutates a Blueprint or bypasses validator/compiler/runtime
    admission. It exists so a Brain can discover conditional wiring obligations
    that cannot be represented by PortSpec.required alone.
    """

    kind: str
    condition: str
    port_name: str = ""
    resource_type: str = ""
    cardinality: str = ""
    required: bool = True
    fallback_policy: str = ""
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        return {key: value for key, value in data.items() if value not in ("", None)}

@dataclass(frozen=True)
class PortSpec:
    name: str
    label: str
    port_type: str
    direction: PortDirection
    layer: PortLayer
    required: bool = False
    multiple: bool = False
    description: str = ""
    authoring_role: PortAuthoringRole = "connectable"
    type_policy: PortTypePolicy = "strict"

    @property
    def authoring_connectable(self) -> bool:
        return self.authoring_role in {"connectable", "connectable_optional"}

    @property
    def authoring_visible(self) -> bool:
        return self.authoring_role != "internal_hidden"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if data.get("authoring_role") == "connectable":
            data.pop("authoring_role", None)
        if data.get("type_policy") == "strict":
            data.pop("type_policy", None)
        return data


@dataclass(frozen=True)
class ParamSpec:
    name: str
    label: str
    param_type: str
    default: Any = None
    required: bool = False
    description: str = ""
    choices: Optional[List[Any]] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if data.get("choices") is None:
            data.pop("choices", None)
        if data.get("min_value") is None:
            data.pop("min_value", None)
        if data.get("max_value") is None:
            data.pop("max_value", None)
        return data


@dataclass(frozen=True)
class RuntimeMapping:
    """A clean compile hint from a NodeSpec to RuntimePlan.

    This mapping is NOT the legacy runner schema. It is the first stable runtime
    contract for the modular branch. Legacy adapters may translate RuntimePlan
    later, but NodeSpec and BlueprintV2 never depend on old PipelineNode fields.
    """

    op: str
    task_type: str = ""
    input_exec: str = "exec_in"
    output_success: str = "success"
    output_failure: str = "failure"

    def resolved_task_type(self, capabilities: list[str] | None = None, role_tags: list[str] | None = None) -> str:
        return self.task_type or _infer_runtime_task_type(self.op, capabilities or [], role_tags or [])

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("task_type"):
            data["task_type"] = _infer_runtime_task_type(self.op)
        return data


@dataclass(frozen=True)
class NodeSpec:
    spec_id: str
    label: str
    category: str
    version: int = 1
    description: str = ""
    inputs: List[PortSpec] = field(default_factory=list)
    outputs: List[PortSpec] = field(default_factory=list)
    params: List[ParamSpec] = field(default_factory=list)
    capabilities: List[str] = field(default_factory=list)
    role_tags: List[str] = field(default_factory=list)
    runtime: Optional[RuntimeMapping] = None
    card_rows: List[str] = field(default_factory=list)
    authoring_visibility: NodeAuthoringVisibility = "active"
    execution_compatibility: ExecutionContextCompatibility = field(
        default_factory=ExecutionContextCompatibility
    )
    authoring_requirements: List[AuthoringRequirement] = field(default_factory=list)

    def input_port_names(self) -> set[str]:
        return {p.name for p in self.inputs}

    def output_port_names(self) -> set[str]:
        return {p.name for p in self.outputs}

    def param_defaults(self) -> Dict[str, Any]:
        return {p.name: p.default for p in self.params}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "spec_id": self.spec_id,
            "label": self.label,
            "category": self.category,
            "version": self.version,
            "description": self.description,
            "inputs": [p.to_dict() for p in self.inputs],
            "outputs": [p.to_dict() for p in self.outputs],
            "params": [p.to_dict() for p in self.params],
            "capabilities": list(self.capabilities),
            "role_tags": list(self.role_tags),
            **(
                {"authoring_requirements": [item.to_dict() for item in self.authoring_requirements]}
                if self.authoring_requirements
                else {}
            ),
            "runtime": self.runtime.to_dict() if self.runtime else None,
            "card_rows": list(self.card_rows),
            **(
                {"authoring_visibility": self.authoring_visibility}
                if self.authoring_visibility != "active"
                else {}
            ),
            **(
                {"execution_compatibility": self.execution_compatibility.to_dict()}
                if self.execution_compatibility.declared
                else {}
            ),
        }
