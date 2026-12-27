from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal, Optional

from automation_studio.project_module_authoring import (
    PROJECT_MODULE_SCHEMA,
    PROJECT_MODULE_SCHEMA_VERSION,
    PROJECT_MODULE_SUPPORTED_SCHEMA_IDENTITIES,
    ProjectModuleDefinition,
    has_explicit_project_module_definitions,
    migrate_project_modules_to_instance_projection,
    parse_project_module_definitions,
)
from automation_studio.project_editing_identity import (
    PROJECT_EDITING_IDENTITY_SCHEMA,
    PROJECT_EDITING_IDENTITY_SCHEMA_VERSION,
    ProjectEditingIdentity,
    has_explicit_project_editing_identity,
    validate_project_editing_identity_bindings,
)

from automation_studio.project_spatial_layout import (
    PROJECT_SPATIAL_LAYOUT_SCHEMA,
    PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION,
    ProjectSpatialLayout,
    has_explicit_project_spatial_layout,
    parse_project_spatial_layout,
    validate_project_spatial_layout_bindings,
)

BLUEPRINT_V2_SCHEMA = "blueprint_v2"
BLUEPRINT_V2_VERSION = 1

EdgeKind = Literal["exec", "data", "resource", "event"]


SUBBLUEPRINT_CONTRACT = "subblueprint_contract_v0_1"
SUBBLUEPRINT_INTERFACE_VERSION = 1


CANONICAL_BLUEPRINT_INTERFACE_CONTRACT = "canonical_blueprint_interface_v0_1"
CANONICAL_BLUEPRINT_INTERFACE_VERSION = 1
CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY = "exact_one_to_one"
CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE = "exact_endpoint"


CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT = "canonical_subblueprint_instance_v0_1"
CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION = 1


PROJECT_CAPABILITY_EXPORT_CONTRACT = "project_capability_export_v0_1"
PROJECT_CAPABILITY_IMPORT_CONTRACT = "project_capability_import_v0_1"
PROJECT_CAPABILITY_CONTRACT_VERSION = 1
PROJECT_CAPABILITY_STATIC_INLINE_LIFECYCLE = "static_inline_v0_1"
PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE = "invocation_local_v0_1"
PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT = "typed_terminal_result_v0_1"
PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP = "terminal_once_cleanup_v0_1"
PROJECT_CAPABILITY_DEFAULT_TIMEOUT_MS = 10000


@dataclass
class ProjectCapabilityExport:
    capability_id: str
    interface_id: str
    interface_revision_or_hash: str
    capability_revision_or_hash: str
    port_contracts: Dict[str, str] = field(default_factory=dict)
    display_name: str = ""
    description: str = ""
    lifecycle_model: str = PROJECT_CAPABILITY_STATIC_INLINE_LIFECYCLE
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)
    contract: str = PROJECT_CAPABILITY_EXPORT_CONTRACT
    version: int = PROJECT_CAPABILITY_CONTRACT_VERSION

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProjectCapabilityExport":
        if not isinstance(data, dict):
            raise ValueError("project capability export must be an object")
        port_contracts = data.get("port_contracts", {})
        metadata = data.get("metadata", {})
        if not isinstance(port_contracts, dict):
            raise ValueError("project capability export port_contracts must be an object")
        if not isinstance(metadata, dict):
            raise ValueError("project capability export metadata must be an object")
        return cls(
            capability_id=str(data.get("capability_id", "")),
            interface_id=str(data.get("interface_id", "")),
            interface_revision_or_hash=str(data.get("interface_revision_or_hash", "")),
            capability_revision_or_hash=str(data.get("capability_revision_or_hash", "")),
            port_contracts={str(key): str(value) for key, value in port_contracts.items()},
            display_name=str(data.get("display_name", "")),
            description=str(data.get("description", "")),
            lifecycle_model=str(
                data.get("lifecycle_model", PROJECT_CAPABILITY_STATIC_INLINE_LIFECYCLE)
            ),
            enabled=bool(data.get("enabled", True)),
            metadata=dict(metadata),
            contract=str(data.get("contract", PROJECT_CAPABILITY_EXPORT_CONTRACT)),
            version=int(data.get("version", PROJECT_CAPABILITY_CONTRACT_VERSION)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "capability_id": self.capability_id,
            "interface_id": self.interface_id,
            "interface_revision_or_hash": self.interface_revision_or_hash,
            "capability_revision_or_hash": self.capability_revision_or_hash,
            "display_name": self.display_name,
            "description": self.description,
            "lifecycle_model": self.lifecycle_model,
            "enabled": self.enabled,
            "port_contracts": dict(self.port_contracts),
            "metadata": dict(self.metadata),
        }


@dataclass
class ProjectCapabilityImport:
    import_id: str
    capability_id: str
    instance_id: str
    pinned_capability_revision_or_hash: str
    expected_port_contracts: Dict[str, str] = field(default_factory=dict)
    invocation_timeout_ms: int = PROJECT_CAPABILITY_DEFAULT_TIMEOUT_MS
    cancel_propagation: bool = True
    local_state_policy: str = PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE
    result_policy: str = PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT
    cleanup_policy: str = PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP
    enabled: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)
    contract: str = PROJECT_CAPABILITY_IMPORT_CONTRACT
    version: int = PROJECT_CAPABILITY_CONTRACT_VERSION

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProjectCapabilityImport":
        if not isinstance(data, dict):
            raise ValueError("project capability import must be an object")
        expected = data.get("expected_port_contracts", {})
        metadata = data.get("metadata", {})
        if not isinstance(expected, dict):
            raise ValueError("project capability import expected_port_contracts must be an object")
        if not isinstance(metadata, dict):
            raise ValueError("project capability import metadata must be an object")
        return cls(
            import_id=str(data.get("import_id", "")),
            capability_id=str(data.get("capability_id", "")),
            instance_id=str(data.get("instance_id", "")),
            pinned_capability_revision_or_hash=str(
                data.get("pinned_capability_revision_or_hash", "")
            ),
            expected_port_contracts={str(key): str(value) for key, value in expected.items()},
            invocation_timeout_ms=int(
                data.get("invocation_timeout_ms", PROJECT_CAPABILITY_DEFAULT_TIMEOUT_MS)
            ),
            cancel_propagation=bool(data.get("cancel_propagation", True)),
            local_state_policy=str(
                data.get("local_state_policy", PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE)
            ),
            result_policy=str(
                data.get("result_policy", PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT)
            ),
            cleanup_policy=str(
                data.get("cleanup_policy", PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP)
            ),
            enabled=bool(data.get("enabled", True)),
            metadata=dict(metadata),
            contract=str(data.get("contract", PROJECT_CAPABILITY_IMPORT_CONTRACT)),
            version=int(data.get("version", PROJECT_CAPABILITY_CONTRACT_VERSION)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "import_id": self.import_id,
            "capability_id": self.capability_id,
            "instance_id": self.instance_id,
            "pinned_capability_revision_or_hash": self.pinned_capability_revision_or_hash,
            "invocation_timeout_ms": self.invocation_timeout_ms,
            "cancel_propagation": self.cancel_propagation,
            "local_state_policy": self.local_state_policy,
            "result_policy": self.result_policy,
            "cleanup_policy": self.cleanup_policy,
            "enabled": self.enabled,
            "expected_port_contracts": dict(self.expected_port_contracts),
            "metadata": dict(self.metadata),
        }


@dataclass
class BlueprintInterfacePort:
    interface_port_id: str
    display_name: str = ""
    direction: str = "input"
    edge_kind: EdgeKind = "data"
    port_type: str = "any"
    required: bool = False
    multiple: bool = False
    default: Any = None
    binding_policy: str = CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintInterfacePort":
        if not isinstance(data, dict):
            raise ValueError("blueprint_interface port must be an object")
        return cls(
            interface_port_id=str(data.get("interface_port_id", "")),
            display_name=str(data.get("display_name", "")),
            direction=str(data.get("direction", "input")),
            edge_kind=data.get("edge_kind", "data"),
            port_type=str(data.get("port_type", "any")),
            required=bool(data.get("required", False)),
            multiple=bool(data.get("multiple", False)),
            default=data.get("default"),
            binding_policy=str(
                data.get(
                    "binding_policy",
                    CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY,
                )
            ),
            description=str(data.get("description", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "interface_port_id": self.interface_port_id,
            "display_name": self.display_name,
            "direction": self.direction,
            "edge_kind": self.edge_kind,
            "port_type": self.port_type,
            "required": self.required,
            "multiple": self.multiple,
            "default": self.default,
            "binding_policy": self.binding_policy,
            "description": self.description,
        }


@dataclass
class BlueprintInterfaceBinding:
    interface_port_id: str
    internal_node_id: str
    internal_port_id: str
    binding_mode: str = CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintInterfaceBinding":
        if not isinstance(data, dict):
            raise ValueError("blueprint_interface binding must be an object")
        return cls(
            interface_port_id=str(data.get("interface_port_id", "")),
            internal_node_id=str(data.get("internal_node_id", "")),
            internal_port_id=str(data.get("internal_port_id", "")),
            binding_mode=str(
                data.get(
                    "binding_mode",
                    CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE,
                )
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "interface_port_id": self.interface_port_id,
            "internal_node_id": self.internal_node_id,
            "internal_port_id": self.internal_port_id,
            "binding_mode": self.binding_mode,
        }


@dataclass
class BlueprintInterfaceDefinition:
    interface_id: str
    definition_document_id: str
    revision_or_hash: str
    ports: List[BlueprintInterfacePort] = field(default_factory=list)
    bindings: List[BlueprintInterfaceBinding] = field(default_factory=list)
    description: str = ""
    contract: str = CANONICAL_BLUEPRINT_INTERFACE_CONTRACT
    version: int = CANONICAL_BLUEPRINT_INTERFACE_VERSION

    @classmethod
    def from_dict(
        cls, data: Dict[str, Any] | None
    ) -> "BlueprintInterfaceDefinition":
        data = data or {}
        if not isinstance(data, dict):
            raise ValueError("blueprint_interface must be an object")
        ports_payload = data.get("ports", [])
        bindings_payload = data.get("bindings", [])
        if not isinstance(ports_payload, list):
            raise ValueError("blueprint_interface.ports must be an array")
        if not isinstance(bindings_payload, list):
            raise ValueError("blueprint_interface.bindings must be an array")
        return cls(
            interface_id=str(data.get("interface_id", "")),
            definition_document_id=str(data.get("definition_document_id", "")),
            revision_or_hash=str(data.get("revision_or_hash", "")),
            ports=[BlueprintInterfacePort.from_dict(x) for x in ports_payload],
            bindings=[
                BlueprintInterfaceBinding.from_dict(x)
                for x in bindings_payload
            ],
            description=str(data.get("description", "")),
            contract=str(
                data.get(
                    "contract",
                    CANONICAL_BLUEPRINT_INTERFACE_CONTRACT,
                )
            ),
            version=int(
                data.get(
                    "version",
                    CANONICAL_BLUEPRINT_INTERFACE_VERSION,
                )
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "interface_id": self.interface_id,
            "definition_document_id": self.definition_document_id,
            "revision_or_hash": self.revision_or_hash,
            "description": self.description,
            "ports": [item.to_dict() for item in self.ports],
            "bindings": [item.to_dict() for item in self.bindings],
        }


@dataclass
class BlueprintV2InterfacePort:
    name: str
    port_type: str = "any"
    layer: str = "data"
    required: bool = False
    default: Any = None
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2InterfacePort":
        return cls(
            name=str(data.get("name", "")),
            port_type=str(data.get("port_type", "any")),
            layer=str(data.get("layer", "data")),
            required=bool(data.get("required", False)),
            default=data.get("default"),
            description=str(data.get("description", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "port_type": self.port_type,
            "layer": self.layer,
            "required": self.required,
            "default": self.default,
            "description": self.description,
        }


@dataclass
class BlueprintV2Interface:
    inputs: List[BlueprintV2InterfacePort] = field(default_factory=list)
    outputs: List[BlueprintV2InterfacePort] = field(default_factory=list)
    description: str = ""
    contract: str = SUBBLUEPRINT_CONTRACT
    version: int = SUBBLUEPRINT_INTERFACE_VERSION

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "BlueprintV2Interface":
        data = data or {}
        return cls(
            inputs=[BlueprintV2InterfacePort.from_dict(x) for x in data.get("inputs", [])],
            outputs=[BlueprintV2InterfacePort.from_dict(x) for x in data.get("outputs", [])],
            description=str(data.get("description", "")),
            contract=str(data.get("contract", SUBBLUEPRINT_CONTRACT)),
            version=int(data.get("version", SUBBLUEPRINT_INTERFACE_VERSION)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "description": self.description,
            "inputs": [item.to_dict() for item in self.inputs],
            "outputs": [item.to_dict() for item in self.outputs],
        }

    @property
    def is_empty(self) -> bool:
        return (
            not self.inputs
            and not self.outputs
            and not self.description
            and self.contract == SUBBLUEPRINT_CONTRACT
            and self.version == SUBBLUEPRINT_INTERFACE_VERSION
        )


@dataclass
class BlueprintV2SubBlueprintRef:
    id: str
    path: str
    alias: str = ""
    enabled: bool = True
    note: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2SubBlueprintRef":
        return cls(
            id=str(data.get("id", "")),
            path=str(data.get("path", "")),
            alias=str(data.get("alias", "")),
            enabled=bool(data.get("enabled", True)),
            note=str(data.get("note", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Position:
    x: float = 0.0
    y: float = 0.0

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "Position":
        data = data or {}
        return cls(float(data.get("x", 0.0)), float(data.get("y", 0.0)))

    def to_dict(self) -> Dict[str, Any]:
        return {"x": self.x, "y": self.y}


@dataclass
class SubBlueprintInstance:
    instance_id: str
    definition_ref: str
    resolved_definition_document_id: str
    pinned_interface_revision_or_hash: str
    pinned_interface_snapshot: Optional[BlueprintInterfaceDefinition] = None
    parameter_overrides: Dict[str, Any] = field(default_factory=dict)
    resource_overrides: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    position: Position = field(default_factory=Position)
    inline_detail_offset: Position = field(default_factory=Position)
    semantic_role_metadata: Dict[str, Any] = field(default_factory=dict)
    contract: str = CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT
    version: int = CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SubBlueprintInstance":
        if not isinstance(data, dict):
            raise ValueError("subblueprint instance must be an object")
        parameter_overrides = data.get("parameter_overrides", {})
        resource_overrides = data.get("resource_overrides", {})
        semantic_role_metadata = data.get("semantic_role_metadata", {})
        if not isinstance(parameter_overrides, dict):
            raise ValueError("subblueprint instance parameter_overrides must be an object")
        if not isinstance(resource_overrides, dict):
            raise ValueError("subblueprint instance resource_overrides must be an object")
        if not isinstance(semantic_role_metadata, dict):
            raise ValueError("subblueprint instance semantic_role_metadata must be an object")
        return cls(
            instance_id=str(data.get("instance_id", "")),
            definition_ref=str(data.get("definition_ref", "")),
            resolved_definition_document_id=str(
                data.get("resolved_definition_document_id", "")
            ),
            pinned_interface_revision_or_hash=str(
                data.get("pinned_interface_revision_or_hash", "")
            ),
            pinned_interface_snapshot=(
                BlueprintInterfaceDefinition.from_dict(data.get("pinned_interface_snapshot"))
                if data.get("pinned_interface_snapshot") is not None
                else None
            ),
            parameter_overrides=dict(parameter_overrides),
            resource_overrides=dict(resource_overrides),
            enabled=bool(data.get("enabled", True)),
            position=Position.from_dict(data.get("position")),
            inline_detail_offset=Position.from_dict(data.get("inline_detail_offset")),
            semantic_role_metadata=dict(semantic_role_metadata),
            contract=str(
                data.get(
                    "contract",
                    CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT,
                )
            ),
            version=int(
                data.get(
                    "version",
                    CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION,
                )
            ),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contract": self.contract,
            "version": self.version,
            "instance_id": self.instance_id,
            "definition_ref": self.definition_ref,
            "resolved_definition_document_id": self.resolved_definition_document_id,
            "pinned_interface_revision_or_hash": self.pinned_interface_revision_or_hash,
            **(
                {"pinned_interface_snapshot": self.pinned_interface_snapshot.to_dict()}
                if self.pinned_interface_snapshot is not None
                else {}
            ),
            "parameter_overrides": dict(self.parameter_overrides),
            "resource_overrides": dict(self.resource_overrides),
            "enabled": self.enabled,
            "position": self.position.to_dict(),
            "inline_detail_offset": self.inline_detail_offset.to_dict(),
            "semantic_role_metadata": dict(self.semantic_role_metadata),
        }


@dataclass
class BlueprintV2Node:
    id: str
    spec: str
    title: str = ""
    position: Position = field(default_factory=Position)
    params: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    note: str = ""
    ui: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Node":
        return cls(
            id=str(data["id"]),
            spec=str(data["spec"]),
            title=str(data.get("title", "")),
            position=Position.from_dict(data.get("position")),
            params=dict(data.get("params", {})),
            enabled=bool(data.get("enabled", True)),
            note=str(data.get("note", "")),
            ui=dict(data.get("ui", {})),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "spec": self.spec,
            "title": self.title,
            "position": self.position.to_dict(),
            "params": dict(self.params),
            "enabled": self.enabled,
            "note": self.note,
            "ui": dict(self.ui),
        }


@dataclass
class BlueprintV2Edge:
    id: str
    kind: EdgeKind
    src_node: str
    src_port: str
    dst_node: str
    dst_port: str
    enabled: bool = True
    label: str = ""
    note: str = ""
    binding_options: Dict[str, Any] = field(default_factory=dict)
    ui: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Edge":
        raw_ui = data.get("ui")
        return cls(
            id=str(data["id"]),
            kind=data.get("kind", "exec"),
            src_node=str(data["src_node"]),
            src_port=str(data["src_port"]),
            dst_node=str(data["dst_node"]),
            dst_port=str(data["dst_port"]),
            enabled=bool(data.get("enabled", True)),
            label=str(data.get("label", "")),
            note=str(data.get("note", "")),
            binding_options=dict(data.get("binding_options", {}) or {}),
            ui=dict(raw_ui) if isinstance(raw_ui, dict) else {},
        )

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if not data.get("binding_options"):
            data.pop("binding_options", None)
        if not data.get("ui"):
            data.pop("ui", None)
        return data


@dataclass
class BlueprintV2Resource:
    id: str
    resource_type: str
    name: str = ""
    value: Dict[str, Any] = field(default_factory=dict)
    note: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Resource":
        return cls(
            id=str(data["id"]),
            resource_type=str(data["resource_type"]),
            name=str(data.get("name", "")),
            value=dict(data.get("value", {})),
            note=str(data.get("note", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BlueprintV2Group:
    id: str
    title: str = ""
    position: Position = field(default_factory=Position)
    width: float = 480.0
    height: float = 300.0
    color: str = "#2D3A4A"
    collapsed: bool = False
    node_ids: List[str] = field(default_factory=list)
    ui: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Group":
        return cls(
            id=str(data["id"]),
            title=str(data.get("title", "")),
            position=Position.from_dict(data.get("position")),
            width=float(data.get("width", 480.0)),
            height=float(data.get("height", 300.0)),
            color=str(data.get("color", "#2D3A4A")),
            collapsed=bool(data.get("collapsed", False)),
            node_ids=list(data.get("node_ids", [])),
            ui=dict(data.get("ui", {})),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "position": self.position.to_dict(),
            "width": self.width,
            "height": self.height,
            "color": self.color,
            "collapsed": self.collapsed,
            "node_ids": list(self.node_ids),
            "ui": dict(self.ui),
        }


@dataclass
class BlueprintV2Watcher:
    id: str
    name: str
    enabled: bool = True
    watch_node: str = ""
    action: str = "jump"
    target_node: str = ""
    priority: int = 50
    scope: str = "global"
    interval_ms: int = 300
    stable_hits: int = 1
    cooldown_ms: int = 2000
    rearm_on_disappear: bool = True
    max_event_age_ms: int = 1000
    startup_policy: str = "with_run"
    note: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Watcher":
        return cls(
            id=str(data["id"]),
            name=str(data.get("name", data["id"])),
            enabled=bool(data.get("enabled", True)),
            watch_node=str(data.get("watch_node", "")),
            action=str(data.get("action", "jump")),
            target_node=str(data.get("target_node", "")),
            priority=int(data.get("priority", 50)),
            scope=str(data.get("scope", "global")),
            interval_ms=int(data.get("interval_ms", 300)),
            stable_hits=int(data.get("stable_hits", 1)),
            cooldown_ms=int(data.get("cooldown_ms", 2000)),
            rearm_on_disappear=bool(data.get("rearm_on_disappear", True)),
            max_event_age_ms=int(data.get("max_event_age_ms", 1000)),
            startup_policy=str(data.get("startup_policy", "with_run")),
            note=str(data.get("note", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BlueprintV2Project:
    name: str
    entry_node: str
    schema: str = BLUEPRINT_V2_SCHEMA
    schema_version: int = BLUEPRINT_V2_VERSION
    nodes: List[BlueprintV2Node] = field(default_factory=list)
    edges: List[BlueprintV2Edge] = field(default_factory=list)
    resources: List[BlueprintV2Resource] = field(default_factory=list)
    groups: List[BlueprintV2Group] = field(default_factory=list)
    watchers: List[BlueprintV2Watcher] = field(default_factory=list)
    interface: BlueprintV2Interface = field(default_factory=BlueprintV2Interface)
    subblueprints: List[BlueprintV2SubBlueprintRef] = field(default_factory=list)
    subblueprint_instances: List[SubBlueprintInstance] = field(default_factory=list)
    blueprint_interface: BlueprintInterfaceDefinition | None = None
    project_capability_exports: List[ProjectCapabilityExport] = field(default_factory=list)
    project_capability_imports: List[ProjectCapabilityImport] = field(default_factory=list)
    project_editing_identity_schema: str = ""
    project_editing_identity_schema_version: int = 0
    project_editing_identity: ProjectEditingIdentity | None = None
    project_module_schema: str = ""
    project_module_schema_version: int = 0
    project_modules: List[ProjectModuleDefinition] = field(default_factory=list)
    project_spatial_layout_schema: str = ""
    project_spatial_layout_schema_version: int = 0
    project_spatial_layout: ProjectSpatialLayout | None = None
    settings: Dict[str, Any] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BlueprintV2Project":
        if data.get("schema") != BLUEPRINT_V2_SCHEMA:
            raise ValueError(f"not a blueprint_v2 project: schema={data.get('schema')!r}")
        if "blueprint_interface" in data:
            canonical_interface_payload = data.get("blueprint_interface")
            if not isinstance(canonical_interface_payload, dict):
                raise ValueError("blueprint_interface must be an object")
            canonical_interface = BlueprintInterfaceDefinition.from_dict(
                canonical_interface_payload
            )
        else:
            canonical_interface = None
        identity_fields_present = any(
            key in data
            for key in (
                "project_editing_identity_schema",
                "project_editing_identity_schema_version",
                "project_editing_identity",
            )
        )
        if identity_fields_present:
            identity_schema = str(
                data.get(
                    "project_editing_identity_schema",
                    PROJECT_EDITING_IDENTITY_SCHEMA,
                )
            )
            identity_version = int(
                data.get(
                    "project_editing_identity_schema_version",
                    PROJECT_EDITING_IDENTITY_SCHEMA_VERSION,
                )
            )
            if (
                identity_schema != PROJECT_EDITING_IDENTITY_SCHEMA
                or identity_version != PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
            ):
                raise ValueError(
                    "unsupported project editing identity schema: "
                    f"schema={identity_schema!r} version={identity_version!r}"
                )
            identity_payload = data.get("project_editing_identity")
            if not isinstance(identity_payload, dict):
                raise ValueError("project_editing_identity must be an object")
            editing_identity = ProjectEditingIdentity.from_dict(identity_payload)
        else:
            identity_schema = ""
            identity_version = 0
            editing_identity = None
        module_fields_present = any(
            key in data
            for key in ("project_module_schema", "project_module_schema_version", "project_modules")
        )
        module_payloads = data.get("project_modules", []) or []
        layout_fields_present = any(
            key in data
            for key in (
                "project_spatial_layout_schema",
                "project_spatial_layout_schema_version",
                "project_spatial_layout",
            )
        )
        if module_fields_present:
            module_schema = str(data.get("project_module_schema", PROJECT_MODULE_SCHEMA))
            module_version = int(data.get("project_module_schema_version", PROJECT_MODULE_SCHEMA_VERSION))
            if (module_schema, module_version) not in PROJECT_MODULE_SUPPORTED_SCHEMA_IDENTITIES:
                raise ValueError(
                    "unsupported project module schema: "
                    f"schema={module_schema!r} version={module_version!r}"
                )
        else:
            module_schema = ""
            module_version = 0
        if layout_fields_present:
            layout_schema = str(
                data.get("project_spatial_layout_schema", PROJECT_SPATIAL_LAYOUT_SCHEMA)
            )
            layout_version = int(
                data.get(
                    "project_spatial_layout_schema_version",
                    PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION,
                )
            )
            if (
                layout_schema != PROJECT_SPATIAL_LAYOUT_SCHEMA
                or layout_version != PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION
            ):
                raise ValueError(
                    "unsupported project spatial layout schema: "
                    f"schema={layout_schema!r} version={layout_version!r}"
                )
            layout_payload = data.get("project_spatial_layout")
            if not isinstance(layout_payload, dict):
                raise ValueError("project_spatial_layout must be an object")
            spatial_layout = parse_project_spatial_layout(layout_payload)
        else:
            layout_schema = ""
            layout_version = 0
            spatial_layout = None
        project = cls(
            name=str(data.get("name", "Untitled Blueprint v2")),
            entry_node=str(data.get("entry_node", "")),
            schema=str(data.get("schema", BLUEPRINT_V2_SCHEMA)),
            schema_version=int(data.get("schema_version", BLUEPRINT_V2_VERSION)),
            nodes=[BlueprintV2Node.from_dict(x) for x in data.get("nodes", [])],
            edges=[BlueprintV2Edge.from_dict(x) for x in data.get("edges", [])],
            resources=[BlueprintV2Resource.from_dict(x) for x in data.get("resources", [])],
            groups=[BlueprintV2Group.from_dict(x) for x in data.get("groups", [])],
            watchers=[BlueprintV2Watcher.from_dict(x) for x in data.get("watchers", [])],
            interface=BlueprintV2Interface.from_dict(data.get("interface")),
            subblueprints=[BlueprintV2SubBlueprintRef.from_dict(x) for x in data.get("subblueprints", [])],
            subblueprint_instances=[
                SubBlueprintInstance.from_dict(x)
                for x in data.get("subblueprint_instances", [])
            ],
            blueprint_interface=canonical_interface,
            project_capability_exports=[
                ProjectCapabilityExport.from_dict(x)
                for x in data.get("project_capability_exports", [])
            ],
            project_capability_imports=[
                ProjectCapabilityImport.from_dict(x)
                for x in data.get("project_capability_imports", [])
            ],
            project_editing_identity_schema=identity_schema,
            project_editing_identity_schema_version=identity_version,
            project_editing_identity=editing_identity,
            project_module_schema=module_schema,
            project_module_schema_version=module_version,
            project_modules=parse_project_module_definitions(module_payloads),
            project_spatial_layout_schema=layout_schema,
            project_spatial_layout_schema_version=layout_version,
            project_spatial_layout=spatial_layout,
            settings=dict(data.get("settings", {})),
            meta=dict(data.get("meta", {})),
        )
        if module_fields_present:
            migrate_project_modules_to_instance_projection(
                project,
                source_schema=module_schema,
                source_version=module_version,
            )
        identity_errors = validate_project_editing_identity_bindings(project)
        if identity_errors:
            raise ValueError("invalid project editing identity: " + "; ".join(identity_errors))
        layout_errors = validate_project_spatial_layout_bindings(project)
        if layout_errors:
            raise ValueError("invalid project spatial layout: " + "; ".join(layout_errors))
        return project

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "name": self.name,
            "entry_node": self.entry_node,
            "settings": dict(self.settings),
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "resources": [r.to_dict() for r in self.resources],
            "groups": [g.to_dict() for g in self.groups],
            "watchers": [w.to_dict() for w in self.watchers],
            "meta": dict(self.meta),
        }
        # Preserve byte-stable legacy Blueprint v2 serialization when no
        # composition contract is declared. V4.34.6 adds optional fields only.
        if not self.interface.is_empty:
            data["interface"] = self.interface.to_dict()
        if self.subblueprints:
            data["subblueprints"] = [item.to_dict() for item in self.subblueprints]
        if self.subblueprint_instances:
            data["subblueprint_instances"] = [
                item.to_dict() for item in self.subblueprint_instances
            ]
        if self.blueprint_interface is not None:
            data["blueprint_interface"] = self.blueprint_interface.to_dict()
        if self.project_capability_exports:
            data["project_capability_exports"] = [
                item.to_dict() for item in self.project_capability_exports
            ]
        if self.project_capability_imports:
            data["project_capability_imports"] = [
                item.to_dict() for item in self.project_capability_imports
            ]
        # Project identity is optional editing-domain metadata. Legacy files
        # preserve their original byte shape until identity is explicitly
        # materialized by project/workspace authoring.
        if has_explicit_project_editing_identity(self):
            if self.project_editing_identity is None:
                raise ValueError("explicit project editing identity is missing")
            data["project_editing_identity_schema"] = (
                self.project_editing_identity_schema
                or PROJECT_EDITING_IDENTITY_SCHEMA
            )
            data["project_editing_identity_schema_version"] = (
                self.project_editing_identity_schema_version
                or PROJECT_EDITING_IDENTITY_SCHEMA_VERSION
            )
            data["project_editing_identity"] = self.project_editing_identity.to_dict()
        # Project/module authoring is optional editing-domain metadata. Legacy
        # files remain byte-shape compatible until the first explicit module
        # authoring operation materializes the deterministic default catalog.
        if has_explicit_project_module_definitions(self):
            data["project_module_schema"] = self.project_module_schema or PROJECT_MODULE_SCHEMA
            data["project_module_schema_version"] = (
                self.project_module_schema_version or PROJECT_MODULE_SCHEMA_VERSION
            )
            data["project_modules"] = [item.to_dict() for item in self.project_modules]
        if has_explicit_project_spatial_layout(self):
            if self.project_spatial_layout is None:
                raise ValueError("explicit project spatial layout is missing")
            data["project_spatial_layout_schema"] = (
                self.project_spatial_layout_schema or PROJECT_SPATIAL_LAYOUT_SCHEMA
            )
            data["project_spatial_layout_schema_version"] = (
                self.project_spatial_layout_schema_version
                or PROJECT_SPATIAL_LAYOUT_SCHEMA_VERSION
            )
            data["project_spatial_layout"] = self.project_spatial_layout.to_dict()
        return data

    def node_map(self) -> Dict[str, BlueprintV2Node]:
        return {node.id: node for node in self.nodes}

    def edge_map(self) -> Dict[str, BlueprintV2Edge]:
        return {edge.id: edge for edge in self.edges}

    def subblueprint_instance_map(self) -> Dict[str, SubBlueprintInstance]:
        return {item.instance_id: item for item in self.subblueprint_instances}
