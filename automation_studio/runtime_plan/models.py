from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal

from .contract import RuntimeTaskType

RUNTIME_PLAN_SCHEMA = "runtime_plan_v1"
RUNTIME_PLAN_VERSION = 3
RUNTIME_PLAN_SUBBLUEPRINT_CALL_PLAN_VERSION = 4
RUNTIME_HIERARCHICAL_PROVENANCE_SCHEMA = "runtime_hierarchical_provenance_v0_1"

RuntimeEdgeKind = Literal["exec", "data", "resource", "event"]


@dataclass
class RuntimeInputBinding:
    """Binding from a RuntimeNode input port to a resource/data source.

    This is the clean runtime-side connection record. It is not a legacy
    DataLink. It records only explicit Blueprint v2 edges that passed PortSpec
    validation.
    """

    port: str
    source_node: str
    source_port: str
    source_type: str
    resource_id: str = ""
    edge_id: str = ""
    options: Dict[str, Any] = field(default_factory=dict)
    provenance: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("options"):
            data.pop("options", None)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeNode:
    id: str
    op: str
    task_type: RuntimeTaskType = "action"
    params: Dict[str, Any] = field(default_factory=dict)
    source_node: str = ""
    spec: str = ""
    enabled: bool = True
    input_bindings: Dict[str, Any] = field(default_factory=dict)
    provenance: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        def _binding_to_dict(value: Any) -> Any:
            if isinstance(value, list):
                return [item.to_dict() if hasattr(item, "to_dict") else item for item in value]
            return value.to_dict() if hasattr(value, "to_dict") else value
        data["input_bindings"] = {k: _binding_to_dict(v) for k, v in self.input_bindings.items()}
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeEdge:
    id: str
    kind: RuntimeEdgeKind
    src_node: str
    src_port: str
    dst_node: str
    dst_port: str
    enabled: bool = True
    label: str = ""
    provenance: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeResource:
    id: str
    resource_type: str
    value: Dict[str, Any] = field(default_factory=dict)
    source: str = "blueprint_v2"
    source_node: str = ""
    source_port: str = ""
    provenance: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeSubBlueprintPortBinding:
    child_port: str
    parent_field: str
    port_type: str = "any"
    layer: str = "data"
    required: bool = False
    has_default: bool = False
    default: Any = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimeSubBlueprintRoute:
    edge_id: str
    kind: RuntimeEdgeKind
    src_node: str
    src_port: str
    dst_node: str
    dst_port: str
    enabled: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimeSubBlueprintCallPlan:
    id: str
    source_node: str
    parent_project: str
    reference_id: str
    declared_path: str
    resolved_path: str
    child_project_name: str
    child_entry_node: str
    input_bindings: List[RuntimeSubBlueprintPortBinding] = field(default_factory=list)
    output_bindings: List[RuntimeSubBlueprintPortBinding] = field(default_factory=list)
    incoming_exec_routes: List[RuntimeSubBlueprintRoute] = field(default_factory=list)
    success_routes: List[RuntimeSubBlueprintRoute] = field(default_factory=list)
    failure_routes: List[RuntimeSubBlueprintRoute] = field(default_factory=list)
    argument_routes: List[RuntimeSubBlueprintRoute] = field(default_factory=list)
    result_routes: List[RuntimeSubBlueprintRoute] = field(default_factory=list)
    return_policy: str = "resume_parent_success_route"
    failure_policy: str = "resume_parent_failure_route"
    max_depth: int = 32
    contract: str = "subblueprint_runtime_call_plan_v0_1"
    execution_enabled: bool = False

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["input_bindings"] = [item.to_dict() for item in self.input_bindings]
        data["output_bindings"] = [item.to_dict() for item in self.output_bindings]
        for key in (
            "incoming_exec_routes",
            "success_routes",
            "failure_routes",
            "argument_routes",
            "result_routes",
        ):
            data[key] = [item.to_dict() for item in getattr(self, key)]
        return data


@dataclass
class RuntimeCapabilityDefinition:
    capability_id: str
    import_id: str
    instance_path: str
    definition_document_id: str
    interface_id: str
    interface_revision_or_hash: str
    capability_revision_or_hash: str
    lifecycle_model: str
    entry_runtime_node_id: str
    exit_runtime_node_ids: Dict[str, str] = field(default_factory=dict)
    port_contracts: Dict[str, str] = field(default_factory=dict)
    input_port_bindings: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    output_port_bindings: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    invocation_timeout_ms: int = 10000
    cancel_propagation: bool = True
    local_state_policy: str = "invocation_local_v0_1"
    result_policy: str = "typed_terminal_result_v0_1"
    cleanup_policy: str = "terminal_once_cleanup_v0_1"
    provenance: Dict[str, str] = field(default_factory=dict)
    schema: str = "runtime_capability_definition_v0_2"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeCapabilityServiceDescriptor:
    service_id: str
    capability_id: str
    capability_revision_or_hash: str
    interface_id: str
    interface_revision_or_hash: str
    lifecycle_model: str
    service_contract_hash: str
    port_contracts: Dict[str, str] = field(default_factory=dict)
    side_effect_policy: str = "OBSERVE"
    schema: str = "runtime_capability_service_descriptor_v0_1"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimeCapabilityServiceBinding:
    binding_id: str
    service_id: str
    service_contract_hash: str
    import_id: str
    instance_path: str
    definition_document_id: str
    invocation_timeout_ms: int
    provenance: Dict[str, str] = field(default_factory=dict)
    schema: str = "runtime_capability_service_binding_v0_1"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimeCapabilityInvocationInputs:
    import_id: str
    capability_id: str
    instance_path: str
    inputs: List[Dict[str, Any]] = field(default_factory=list)
    schema: str = "blueprint_invocation_inputs_v0_1"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "import_id": self.import_id,
            "capability_id": self.capability_id,
            "instance_path": self.instance_path,
            "inputs": [dict(item) for item in self.inputs],
        }


@dataclass
class RuntimeWatcher:
    id: str
    name: str
    watch_node: str = ""
    action: str = "jump"
    target_node: str = ""
    enabled: bool = True
    priority: int = 50
    scope: str = "global"
    interval_ms: int = 300
    stable_hits: int = 1
    cooldown_ms: int = 2000
    rearm_on_disappear: bool = True
    max_event_age_ms: int = 1000
    startup_policy: str = "with_run"
    contract: str = "global_watcher_contract_v0_1"
    scheduler_enabled: bool = False
    provenance: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("provenance"):
            data.pop("provenance", None)
        return data


@dataclass
class RuntimePlan:
    project_name: str
    entry_node: str
    schema: str = RUNTIME_PLAN_SCHEMA
    schema_version: int = RUNTIME_PLAN_VERSION
    nodes: List[RuntimeNode] = field(default_factory=list)
    edges: List[RuntimeEdge] = field(default_factory=list)
    resources: List[RuntimeResource] = field(default_factory=list)
    watchers: List[RuntimeWatcher] = field(default_factory=list)
    subblueprint_calls: List[RuntimeSubBlueprintCallPlan] = field(default_factory=list)
    capability_definitions: List[RuntimeCapabilityDefinition] = field(default_factory=list)
    capability_invocation_inputs: List[RuntimeCapabilityInvocationInputs] = field(default_factory=list)
    capability_services: List[RuntimeCapabilityServiceDescriptor] = field(default_factory=list)
    capability_service_bindings: List[RuntimeCapabilityServiceBinding] = field(default_factory=list)
    settings: Dict[str, Any] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "project_name": self.project_name,
            "entry_node": self.entry_node,
            "settings": dict(self.settings),
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "resources": [r.to_dict() for r in self.resources],
            "watchers": [w.to_dict() for w in self.watchers],
            **({"subblueprint_calls": [item.to_dict() for item in self.subblueprint_calls]} if self.subblueprint_calls else {}),
            **({"capability_definitions": [item.to_dict() for item in self.capability_definitions]} if self.capability_definitions else {}),
            **({"capability_invocation_inputs": [item.to_dict() for item in self.capability_invocation_inputs]} if self.capability_invocation_inputs else {}),
            **({"capability_services": [item.to_dict() for item in self.capability_services]} if self.capability_services else {}),
            **({"capability_service_bindings": [item.to_dict() for item in self.capability_service_bindings]} if self.capability_service_bindings else {}),
            "meta": dict(self.meta),
        }

    def node_map(self) -> Dict[str, RuntimeNode]:
        return {node.id: node for node in self.nodes}

    def resource_map(self) -> Dict[str, RuntimeResource]:
        return {resource.id: resource for resource in self.resources}

    def subblueprint_call_map(self) -> Dict[str, RuntimeSubBlueprintCallPlan]:
        return {item.id: item for item in self.subblueprint_calls}

    def capability_definition_map(self) -> Dict[str, RuntimeCapabilityDefinition]:
        return {item.import_id: item for item in self.capability_definitions}

    def capability_invocation_input_map(self) -> Dict[str, RuntimeCapabilityInvocationInputs]:
        return {item.import_id: item for item in self.capability_invocation_inputs}

    def capability_service_map(self) -> Dict[str, RuntimeCapabilityServiceDescriptor]:
        return {item.service_id: item for item in self.capability_services}

    def capability_service_binding_map(self) -> Dict[str, RuntimeCapabilityServiceBinding]:
        return {item.import_id: item for item in self.capability_service_bindings}

    def provenance_for_node(self, node_id: str) -> Dict[str, str]:
        node = self.node_map().get(str(node_id or ""))
        if node is not None and node.provenance:
            return dict(node.provenance)
        source_map = self.meta.get("canonical_hierarchical_source_map", {})
        if isinstance(source_map, dict):
            value = source_map.get(str(node_id or ""), {})
            if isinstance(value, dict):
                return {str(key): str(item) for key, item in value.items() if item is not None}
        return {}

    def root_provenance(self) -> Dict[str, str]:
        root_document_id = str(self.meta.get("canonical_hierarchical_root_document_id", "") or "")
        if not root_document_id:
            return {}
        return {
            "schema": RUNTIME_HIERARCHICAL_PROVENANCE_SCHEMA,
            "root_document_id": root_document_id,
            "instance_path": "",
            "definition_document_id": str(
                self.meta.get("canonical_hierarchical_root_definition_document_id", "") or ""
            ),
            "source_node_id": "",
            "source_port_id": "",
            "source_edge_id": "",
        }

    def outgoing_exec_edges(self, node_id: str, port: str = "success") -> List[RuntimeEdge]:
        return [
            edge for edge in self.edges
            if edge.kind == "exec" and edge.enabled and edge.src_node == node_id and edge.src_port == port
        ]


def explicit_float_value(value: Any, default: float) -> float:
    """Parse an explicit numeric value while preserving legal 0/0.0."""
    if value is None or isinstance(value, bool):
        return float(default)
    if isinstance(value, str) and not value.strip():
        return float(default)
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return float(default)
    return parsed


def explicit_int_value(value: Any, default: int) -> int:
    """Parse an explicit integer value while preserving legal 0."""
    if value is None or isinstance(value, bool):
        return int(default)
    if isinstance(value, str) and not value.strip():
        return int(default)
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return int(default)
    return int(parsed)
