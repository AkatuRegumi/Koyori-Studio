from __future__ import annotations

"""Phase 12C canonical machine-authored Blueprint draft materialization.

A planner may propose *authoring facts* here, but this module owns no execution
path.  It converts a Phase 12B ``CompositionProposal`` into the existing
``BlueprintV2Project`` model, validates it with the standard validator, compiles
it only through the standard compiler as an authoring preview, and persists it
only through the normal Blueprint v2 serializer.

The module intentionally cannot create RuntimePlan execution authority, a Runner,
input authority, side-effect authority, new NodeSpecs, or arbitrary code.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from typing import Any, Iterable

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    Position,
)
from automation_studio.canonical_authoring_contract import (
    atomic_compile_inputs,
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityCatalogSnapshot,
    CapabilityDescriptor,
    CompositionProposal,
    CompositionSelection,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.param_validation import validate_param_value
from automation_studio.nodes.port_compatibility import port_type_compatible
from automation_studio.action_realization_primitive_mapping import PrimitiveFragmentDraft
from automation_studio.project_capability_authoring import (
    derive_current_capability_export,
    derive_instance_capability_import,
)
from automation_studio.project_editing_identity import assign_new_project_editing_identity


BLUEPRINT_DRAFT_RECIPE_SCHEMA = "blueprint_draft_recipe_v0_1"
BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA = "blueprint_draft_materialization_v0_1"
BLUEPRINT_DRAFT_SEED_SCHEMA = "blueprint_draft_environment_seed_v0_1"
BLUEPRINT_DRAFT_AUTHORING_CONTRACT = (
    "composition_proposal_to_existing_blueprintv2_project_strict_params_exact_selected_"
    "capability_references_standard_validator_standard_compiler_preview_normal_serializer_"
    "optional_normal_blueprint_environment_seed_exact_typed_resource_autobinding_"
    "new_saved_blueprint_fresh_project_editing_identity_"
    "no_runtime_authority_no_runner_no_input_no_policy_no_new_capability_v0_3"
)
ACTION_REALIZATION_BLUEPRINT_DRAFT_SCHEMA = "action_realization_blueprint_draft_v0_1"
ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT = (
    "dr2_exact_primitive_fragment_to_normal_blueprintv2_standard_validation_compile_normal_serializer_"
    "optional_resource_only_seed_no_runtimeplan_no_runner_no_input_dispatch_no_registry_or_admission_authority_v0_1"
)
_SUPPORTED_EDGE_KINDS = frozenset({"exec", "data", "resource"})
_STABLE_OBJECT_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class BlueprintDraftAuthoringError(ValueError):
    def __init__(
        self,
        code: str,
        detail: str,
        *,
        structured_diagnostics: Iterable[dict[str, Any]] | None = None,
    ) -> None:
        self.code = str(code or "BLUEPRINT_DRAFT_AUTHORING_ERROR")
        self.detail = str(detail or "")
        self.structured_diagnostics = tuple(deepcopy(list(structured_diagnostics or ())))
        super().__init__(f"{self.code}: {self.detail}")


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(prefix: str, payload: Any, length: int = 32) -> str:
    value = sha256(_canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}.{value}"


def _stable_id(value: str, *, label: str) -> str:
    text = str(value or "").strip()
    if not _STABLE_OBJECT_ID_RE.fullmatch(text):
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_ID_INVALID",
            f"{label} must start with ASCII letter/_ and contain only ASCII letters, digits and _: {text!r}",
        )
    return text


@dataclass(frozen=True, slots=True)
class BlueprintDraftParamValue:
    name: str
    value: Any

    def __post_init__(self) -> None:
        if not str(self.name or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_PARAM_NAME_EMPTY", "draft parameter name is empty"
            )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": deepcopy(self.value)}


@dataclass(frozen=True, slots=True)
class BlueprintDraftObjectSpec:
    requirement_id: str
    object_id: str
    title: str = ""
    params: tuple[BlueprintDraftParamValue, ...] = ()
    x: float = 0.0
    y: float = 0.0

    def __post_init__(self) -> None:
        if not str(self.requirement_id or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_REQUIREMENT_ID_EMPTY", "draft object requirement_id is empty"
            )
        _stable_id(self.object_id, label="object_id")
        names = [str(item.name) for item in self.params]
        if len(names) != len(set(names)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_PARAM_DUPLICATE",
                f"object {self.object_id!r} contains duplicate parameter names",
            )
        if not isfinite(float(self.x)) or not isfinite(float(self.y)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_POSITION_INVALID",
                f"object {self.object_id!r} position must be finite",
            )

    @classmethod
    def create(
        cls,
        requirement_id: str,
        object_id: str,
        *,
        title: str = "",
        params: dict[str, Any] | Iterable[tuple[str, Any]] = (),
        x: float = 0.0,
        y: float = 0.0,
    ) -> "BlueprintDraftObjectSpec":
        items = dict(params or {})
        return cls(
            requirement_id=str(requirement_id or "").strip(),
            object_id=str(object_id or "").strip(),
            title=str(title or ""),
            params=tuple(
                BlueprintDraftParamValue(name=str(name), value=deepcopy(value))
                for name, value in sorted(items.items(), key=lambda item: str(item[0]))
            ),
            x=float(x),
            y=float(y),
        )

    def param_dict(self) -> dict[str, Any]:
        return {item.name: deepcopy(item.value) for item in self.params}

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "object_id": self.object_id,
            "title": self.title,
            "params": [item.to_dict() for item in self.params],
            "position": {"x": float(self.x), "y": float(self.y)},
        }


@dataclass(frozen=True, slots=True)
class BlueprintDraftEdgeSpec:
    edge_id: str
    kind: str
    src_requirement_id: str
    src_port: str
    dst_requirement_id: str
    dst_port: str

    def __post_init__(self) -> None:
        _stable_id(self.edge_id, label="edge_id")
        if self.kind not in _SUPPORTED_EDGE_KINDS:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_EDGE_KIND_UNSUPPORTED",
                f"edge {self.edge_id!r} kind must be one of {sorted(_SUPPORTED_EDGE_KINDS)}, got {self.kind!r}",
            )
        for label, value in (
            ("src_requirement_id", self.src_requirement_id),
            ("src_port", self.src_port),
            ("dst_requirement_id", self.dst_requirement_id),
            ("dst_port", self.dst_port),
        ):
            if not str(value or "").strip():
                raise BlueprintDraftAuthoringError(
                    "BLUEPRINT_DRAFT_EDGE_ENDPOINT_EMPTY",
                    f"edge {self.edge_id!r} {label} is empty",
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "kind": self.kind,
            "src_requirement_id": self.src_requirement_id,
            "src_port": self.src_port,
            "dst_requirement_id": self.dst_requirement_id,
            "dst_port": self.dst_port,
        }


@dataclass(frozen=True, slots=True)
class BlueprintDraftRecipe:
    recipe_id: str
    project_name: str
    entry_requirement_id: str
    objects: tuple[BlueprintDraftObjectSpec, ...]
    edges: tuple[BlueprintDraftEdgeSpec, ...] = ()
    schema: str = BLUEPRINT_DRAFT_RECIPE_SCHEMA
    contract: str = BLUEPRINT_DRAFT_AUTHORING_CONTRACT

    def __post_init__(self) -> None:
        if not str(self.recipe_id or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_RECIPE_ID_EMPTY", "recipe_id is empty"
            )
        if not str(self.project_name or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_PROJECT_NAME_EMPTY", "project_name is empty"
            )
        if not self.objects:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_OBJECTS_EMPTY", "recipe requires at least one object"
            )
        requirement_ids = [item.requirement_id for item in self.objects]
        object_ids = [item.object_id for item in self.objects]
        if len(requirement_ids) != len(set(requirement_ids)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_REQUIREMENT_DUPLICATE",
                "each proposal requirement may materialize exactly one object in Phase 12C",
            )
        if len(object_ids) != len(set(object_ids)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_OBJECT_ID_DUPLICATE", "draft object_id values must be unique"
            )
        if self.entry_requirement_id not in set(requirement_ids):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_ENTRY_UNKNOWN",
                f"entry_requirement_id {self.entry_requirement_id!r} is not present in objects",
            )
        edge_ids = [item.edge_id for item in self.edges]
        if len(edge_ids) != len(set(edge_ids)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_EDGE_ID_DUPLICATE", "draft edge_id values must be unique"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "recipe_id": self.recipe_id,
            "project_name": self.project_name,
            "entry_requirement_id": self.entry_requirement_id,
            "objects": [item.to_dict() for item in self.objects],
            "edges": [item.to_dict() for item in self.edges],
            "execution_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "side_effect_policy_granted": False,
        }


@dataclass(frozen=True, slots=True)
class BlueprintDraftSeedSnapshot:
    source_path: Path
    source_sha256: str
    project: BlueprintV2Project
    entry_node_id: str
    entry_output_port: str
    resource_providers: tuple[tuple[str, str, str], ...]
    schema: str = BLUEPRINT_DRAFT_SEED_SCHEMA

    def provider_map(self) -> dict[str, tuple[str, str]]:
        return {port_type: (node_id, port_id) for port_type, node_id, port_id in self.resource_providers}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_path": self.source_path.as_posix(),
            "source_sha256": self.source_sha256,
            "entry_node_id": self.entry_node_id,
            "entry_output_port": self.entry_output_port,
            "resource_providers": [
                {"port_type": port_type, "node_id": node_id, "port_id": port_id}
                for port_type, node_id, port_id in self.resource_providers
            ],
            "seed_is_execution_authority": False,
            "planner_may_modify_seed_resources": False,
        }


@dataclass(frozen=True, slots=True)
class BlueprintDraftSeedResourceBinding:
    """Exact product-owned binding from one authorized seed resource type to one generated input.

    The Brain-facing layer may select an opaque resource reference, but this
    materializer receives only the resolved resource type plus the exact
    generated requirement/port target.  Provider node ids and raw resource
    identities remain inside the existing environment seed.
    """

    resource_type: str
    dst_requirement_id: str
    dst_port: str

    def __post_init__(self) -> None:
        if not str(self.resource_type or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_RESOURCE_TYPE_EMPTY", "resource_type is empty"
            )
        if not str(self.dst_requirement_id or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_RESOURCE_TARGET_EMPTY", "dst_requirement_id is empty"
            )
        if not str(self.dst_port or "").strip():
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_RESOURCE_TARGET_EMPTY", "dst_port is empty"
            )

    def to_dict(self) -> dict[str, str]:
        return {
            "resource_type": str(self.resource_type),
            "dst_requirement_id": str(self.dst_requirement_id),
            "dst_port": str(self.dst_port),
        }


def load_blueprint_draft_seed(
    seed_path: str | Path,
    registry: NodeRegistry,
) -> BlueprintDraftSeedSnapshot:
    """Load one normal Blueprint v2 resource-only authoring seed.

    The seed may carry environment/resource descriptors and one ``core.start``
    entry anchor, but it may not carry an executable behavior graph.  This
    keeps input/capture policy facts host/user-authored while the machine draft
    is limited to composing already-declared capabilities on top.
    """

    source = Path(seed_path).expanduser().resolve(strict=True)
    project = load_blueprint_v2(source)
    validation = validate_blueprint_authoring_document(project, registry, source_path=source)
    if not validation.ok:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
            structured_diagnostics=(item.to_dict() for item in validation.diagnostics[:30]),
        )
    try:
        compile_blueprint_authoring_preview(project, registry, source_path=source)
    except BlueprintAuthoringCompileError as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_STANDARD_COMPILE_FAILED",
            str(exc),
            structured_diagnostics=(item.to_dict() for item in exc.diagnostics),
        ) from exc
    except Exception as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_STANDARD_COMPILE_FAILED", str(exc)
        ) from exc

    if project.subblueprint_instances or project.project_capability_imports:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_EXECUTABLE_COMPOSITION_FORBIDDEN",
            "environment seed may not contain SubBlueprint instances or capability imports",
        )
    if project.edges:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_EDGES_FORBIDDEN",
            "environment seed must contain resources only; behavior edges belong to the generated draft",
        )

    entry_node = next((node for node in project.nodes if node.id == project.entry_node), None)
    if entry_node is None or entry_node.spec != "core.start":
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_ENTRY_INVALID",
            "environment seed requires exactly one normal core.start entry anchor",
        )
    starts = [node for node in project.nodes if node.spec == "core.start"]
    if len(starts) != 1:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_ENTRY_AMBIGUOUS",
            "environment seed must contain exactly one core.start node",
        )

    provider_by_type: dict[str, tuple[str, str]] = {}
    for node in project.nodes:
        spec = registry.get(node.spec)
        if node.id == entry_node.id:
            continue
        if spec.runtime is not None or "resource_node" not in set(spec.capabilities):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_BEHAVIOR_NODE_FORBIDDEN",
                f"seed node {node.id!r} ({node.spec}) is not a resource-only NodeSpec",
            )
        resource_outputs = [port for port in spec.outputs if port.layer == "resource"]
        if len(resource_outputs) != 1:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_RESOURCE_PROVIDER_INVALID",
                f"seed resource node {node.id!r} must expose exactly one resource output",
            )
        port = resource_outputs[0]
        if port.port_type in provider_by_type:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_RESOURCE_PROVIDER_AMBIGUOUS",
                f"multiple seed providers expose resource type {port.port_type!r}",
            )
        provider_by_type[port.port_type] = (node.id, port.name)

    start_spec = registry.get(entry_node.spec)
    success_port = next(
        (port for port in start_spec.outputs if port.layer == "exec" and port.name == "success"),
        None,
    )
    if success_port is None:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_ENTRY_OUTPUT_MISSING",
            "core.start seed anchor does not expose the canonical success exec output",
        )

    return BlueprintDraftSeedSnapshot(
        source_path=source,
        source_sha256=sha256(source.read_bytes()).hexdigest(),
        project=deepcopy(project),
        entry_node_id=entry_node.id,
        entry_output_port=success_port.name,
        resource_providers=tuple(
            sorted((port_type, node_id, port_id) for port_type, (node_id, port_id) in provider_by_type.items())
        ),
    )


@dataclass(slots=True)
class MaterializedBlueprintDraft:
    draft_id: str
    proposal_id: str
    recipe_id: str
    goal_id: str
    catalog_revision: str
    target_path: Path
    project: BlueprintV2Project
    standard_validation_ok: bool
    standard_compile_preview_ok: bool
    compile_preview_runtime_node_count: int
    compile_preview_runtime_edge_count: int
    seed_source_path: str = ""
    seed_source_sha256: str = ""
    seed_resource_binding_count: int = 0
    saved: bool = False
    schema: str = BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
    contract: str = BLUEPRINT_DRAFT_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "draft_id": self.draft_id,
            "proposal_id": self.proposal_id,
            "recipe_id": self.recipe_id,
            "goal_id": self.goal_id,
            "catalog_revision": self.catalog_revision,
            "target_path": self.target_path.as_posix(),
            "standard_validation_ok": bool(self.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.standard_compile_preview_ok),
            "compile_preview_runtime_node_count": int(self.compile_preview_runtime_node_count),
            "compile_preview_runtime_edge_count": int(self.compile_preview_runtime_edge_count),
            "seed_source_path": self.seed_source_path,
            "seed_source_sha256": self.seed_source_sha256,
            "seed_resource_binding_count": int(self.seed_resource_binding_count),
            "normal_blueprint_v2_project": True,
            "saved": bool(self.saved),
            "runner_created": False,
            "dispatch_authority": False,
            "input_authority": False,
            "side_effect_policy_granted": False,
            "strategy_memory_write": False,
            "new_nodespec_created": False,
            "arbitrary_code_generated": False,
        }


def _descriptor_by_id(catalog: CapabilityCatalogSnapshot) -> dict[str, CapabilityDescriptor]:
    return {item.descriptor_id: item for item in catalog.descriptors}


def _selection_by_requirement(proposal: CompositionProposal) -> dict[str, CompositionSelection]:
    return {item.requirement_id: item for item in proposal.selections}


def _validate_proposal_recipe_alignment(
    proposal: CompositionProposal,
    catalog: CapabilityCatalogSnapshot,
    recipe: BlueprintDraftRecipe,
) -> tuple[dict[str, CompositionSelection], dict[str, CapabilityDescriptor]]:
    if proposal.catalog_revision != catalog.catalog_revision:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_CATALOG_REVISION_MISMATCH",
            "proposal and catalog must use the same immutable capability snapshot",
        )
    if proposal.gaps or not proposal.ready_for_blueprint_draft:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_PROPOSAL_NOT_READY",
            "CompositionProposal contains CapabilityGap or has no complete selection set",
        )

    selections = _selection_by_requirement(proposal)
    object_requirements = {item.requirement_id for item in recipe.objects}
    if object_requirements != set(selections):
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SELECTION_SET_MISMATCH",
            "Phase 12C recipe must materialize every and only selected proposal requirement exactly once",
        )

    descriptors = _descriptor_by_id(catalog)
    for requirement_id, selection in selections.items():
        descriptor = descriptors.get(selection.descriptor_id)
        if descriptor is None:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_DESCRIPTOR_MISSING",
                f"selected descriptor {selection.descriptor_id!r} is not present in catalog",
            )
        if (
            descriptor.capability_id != selection.capability_id
            or descriptor.source_kind != selection.source_kind
        ):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SELECTION_DESCRIPTOR_MISMATCH",
                f"selection {requirement_id!r} no longer matches immutable catalog descriptor",
            )
    return selections, descriptors


def _validate_nodespec_params(
    *,
    object_spec: BlueprintDraftObjectSpec,
    descriptor: CapabilityDescriptor,
    registry: NodeRegistry,
) -> dict[str, Any]:
    spec = registry.get(descriptor.source_identity)
    overrides = object_spec.param_dict()
    declared = {item.name: item for item in spec.params}
    unknown = sorted(set(overrides) - set(declared))
    if unknown:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_PARAM_UNDECLARED",
            f"object {object_spec.object_id!r} contains undeclared params for {spec.spec_id}: {unknown}",
        )

    params = {item.name: deepcopy(item.default) for item in spec.params}
    params.update(overrides)
    for param in spec.params:
        if param.required and params.get(param.name) is None:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_REQUIRED_PARAM_MISSING",
                f"object {object_spec.object_id!r} requires param {param.name!r}",
            )
        for diagnostic in validate_param_value(param, params.get(param.name)):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_PARAM_INVALID",
                f"object {object_spec.object_id!r}: {diagnostic}",
            )
    return params


def _find_descriptor_port(
    descriptor: CapabilityDescriptor,
    *,
    port_id: str,
    direction: str,
):
    return next(
        (
            item
            for item in descriptor.ports
            if item.port_id == port_id and item.direction == direction
        ),
        None,
    )


def _validate_draft_edges(
    *,
    recipe: BlueprintDraftRecipe,
    selection_by_requirement: dict[str, CompositionSelection],
    descriptor_by_id: dict[str, CapabilityDescriptor],
) -> None:
    incoming: dict[tuple[str, str], int] = {}
    requirements = set(selection_by_requirement)
    for edge in recipe.edges:
        if edge.src_requirement_id not in requirements or edge.dst_requirement_id not in requirements:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_EDGE_REQUIREMENT_UNKNOWN",
                f"edge {edge.edge_id!r} references requirement outside the accepted CompositionProposal",
            )
        src_desc = descriptor_by_id[selection_by_requirement[edge.src_requirement_id].descriptor_id]
        dst_desc = descriptor_by_id[selection_by_requirement[edge.dst_requirement_id].descriptor_id]
        src = _find_descriptor_port(src_desc, port_id=edge.src_port, direction="output")
        dst = _find_descriptor_port(dst_desc, port_id=edge.dst_port, direction="input")
        if src is None:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SOURCE_PORT_UNKNOWN",
                f"edge {edge.edge_id!r} source port {edge.src_port!r} is not an exact selected capability output",
            )
        if dst is None:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_DESTINATION_PORT_UNKNOWN",
                f"edge {edge.edge_id!r} destination port {edge.dst_port!r} is not an exact selected capability input",
            )
        if src.edge_kind != edge.kind or dst.edge_kind != edge.kind:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_EDGE_KIND_MISMATCH",
                f"edge {edge.edge_id!r} kind {edge.kind!r} does not match endpoint contracts {src.edge_kind!r}->{dst.edge_kind!r}",
            )
        if not port_type_compatible(src.port_type, dst.port_type):
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_EDGE_TYPE_MISMATCH",
                f"edge {edge.edge_id!r} type mismatch {src.port_type!r}->{dst.port_type!r}",
            )
        key = (edge.dst_requirement_id, edge.dst_port)
        incoming[key] = incoming.get(key, 0) + 1
        if incoming[key] > 1 and not dst.multiple and edge.kind != "exec":
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_INPUT_CARDINALITY_EXCEEDED",
                f"input {edge.dst_requirement_id}.{edge.dst_port} does not accept multiple incoming edges",
            )


def _materialize_project_capability(
    project: BlueprintV2Project,
    *,
    target_path: Path,
    object_spec: BlueprintDraftObjectSpec,
    descriptor: CapabilityDescriptor,
    registry: NodeRegistry,
) -> None:
    if object_spec.params:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_CHILD_PARAM_OVERRIDE_UNSUPPORTED",
            "Phase 12C does not infer child Blueprint parameter overrides; use a declared typed interface/resource contract",
        )
    child_path = Path(descriptor.source_path).resolve(strict=False)
    if not child_path.exists():
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_CHILD_SOURCE_MISSING",
            f"selected saved Blueprint capability is unavailable: {child_path}",
        )
    child = load_blueprint_v2(child_path)
    export = next(
        (
            item
            for item in child.project_capability_exports
            if item.enabled and item.capability_id == descriptor.capability_id
        ),
        None,
    )
    if export is None or str(export.capability_revision_or_hash or "") != str(descriptor.revision_or_hash or ""):
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_CAPABILITY_REVISION_CHANGED",
            f"selected capability {descriptor.capability_id!r} changed after catalog snapshot",
        )
    plan = plan_canonical_parent_instance_creation(
        project,
        parent_path=target_path,
        child_path=child_path,
        registry=registry,
        instance_id=object_spec.object_id,
        display_name=object_spec.title or descriptor.display_name,
        position=Position(float(object_spec.x), float(object_spec.y)),
    )
    apply_canonical_parent_instance_creation(project, plan)
    project.project_capability_imports.append(
        derive_instance_capability_import(
            project,
            target_path,
            instance_id=object_spec.object_id,
            import_id=f"import_{object_spec.object_id}",
        )
    )


def materialize_blueprint_draft(
    proposal: CompositionProposal,
    catalog: CapabilityCatalogSnapshot,
    recipe: BlueprintDraftRecipe,
    registry: NodeRegistry,
    *,
    target_path: str | Path,
    seed_blueprint_path: str | Path | None = None,
    seed_entry_handoff: bool = True,
    seed_resource_bindings: Iterable[BlueprintDraftSeedResourceBinding] | None = None,
) -> MaterializedBlueprintDraft:
    """Materialize and verify a normal Blueprint v2 draft, without executing it."""

    target = Path(target_path).expanduser().resolve(strict=False)
    if not target.name:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_TARGET_PATH_REQUIRED", "target_path must name the future Saved Blueprint"
        )
    if target.exists():
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_TARGET_ALREADY_EXISTS",
            "Phase 12C machine-authoring never overwrites an existing Blueprint; attach the draft to the normal document UI for explicit user save/update semantics",
        )
    selections, descriptors = _validate_proposal_recipe_alignment(proposal, catalog, recipe)
    _validate_draft_edges(
        recipe=recipe,
        selection_by_requirement=selections,
        descriptor_by_id=descriptors,
    )

    seed = load_blueprint_draft_seed(seed_blueprint_path, registry) if seed_blueprint_path else None
    project = deepcopy(seed.project) if seed is not None else BlueprintV2Project(name=recipe.project_name, entry_node="")
    if seed is not None and not bool(seed_entry_handoff):
        # EBA0 resource-authoring mode reuses only the product-owned resource
        # environment from the seed.  The Brain-authored core.start remains the
        # actual document entry, so the seed's helper start anchor is removed
        # from the copied project before generated object collision checks.
        project.nodes = [node for node in project.nodes if node.id != seed.entry_node_id]
        project.entry_node = ""

    # The materialized target is a NEW logical Blueprint document, not another
    # path/alias for the environment seed.  A seeded draft intentionally copies
    # environment/resource facts, but it must never inherit the seed's stable
    # editing identity.  Likewise an unseeded machine-authored draft should be
    # born with an explicit identity so opening it in the normal multi-document
    # Qt workspace does not materialize identity later and mark the fresh Saved
    # document dirty.  This is the same file-operation semantic as Duplicate /
    # Save Copy As: copied content, independent project identity.
    assign_new_project_editing_identity(project)
    project.name = recipe.project_name
    object_id_by_requirement = {item.requirement_id: item.object_id for item in recipe.objects}
    existing_node_ids = {node.id for node in project.nodes}
    collisions = sorted(existing_node_ids & set(object_id_by_requirement.values()))
    if collisions:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_OBJECT_ID_COLLISION",
            f"generated object ids collide with seed nodes: {collisions}",
        )

    for object_spec in recipe.objects:
        selection = selections[object_spec.requirement_id]
        descriptor = descriptors[selection.descriptor_id]
        if descriptor.source_kind == SOURCE_NODE_SPEC:
            params = _validate_nodespec_params(
                object_spec=object_spec,
                descriptor=descriptor,
                registry=registry,
            )
            spec = registry.get(descriptor.source_identity)
            project.nodes.append(
                BlueprintV2Node(
                    id=object_spec.object_id,
                    spec=spec.spec_id,
                    title=object_spec.title or spec.label,
                    position=Position(float(object_spec.x), float(object_spec.y)),
                    params=params,
                    note=f"Phase 12C draft selection: {object_spec.requirement_id}",
                )
            )
        elif descriptor.source_kind == SOURCE_PROJECT_CAPABILITY:
            _materialize_project_capability(
                project,
                target_path=target,
                object_spec=object_spec,
                descriptor=descriptor,
                registry=registry,
            )
        else:  # defensive: Phase 12B currently has exactly two source kinds.
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SOURCE_KIND_UNSUPPORTED",
                f"selected source_kind is unsupported for materialization: {descriptor.source_kind!r}",
            )

    generated_edge_ids = {edge.edge_id for edge in recipe.edges}
    if len(generated_edge_ids) != len(recipe.edges):
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_EDGE_ID_DUPLICATE", "draft edge ids must remain unique"
        )
    existing_edge_ids = {edge.id for edge in project.edges}
    edge_collisions = sorted(existing_edge_ids & generated_edge_ids)
    if edge_collisions:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SEED_EDGE_ID_COLLISION",
            f"generated edge ids collide with seed edges: {edge_collisions}",
        )

    for edge in recipe.edges:
        project.edges.append(
            BlueprintV2Edge(
                id=edge.edge_id,
                kind=edge.kind,
                src_node=object_id_by_requirement[edge.src_requirement_id],
                src_port=edge.src_port,
                dst_node=object_id_by_requirement[edge.dst_requirement_id],
                dst_port=edge.dst_port,
                note="Phase 12C machine-authored structural edge",
            )
        )

    seed_resource_binding_count = 0
    if seed is None or not bool(seed_entry_handoff):
        project.entry_node = object_id_by_requirement[recipe.entry_requirement_id]
    else:
        project.entry_node = seed.entry_node_id
        entry_object = object_id_by_requirement[recipe.entry_requirement_id]
        entry_descriptor = descriptors[selections[recipe.entry_requirement_id].descriptor_id]
        entry_port = next(
            (port for port in entry_descriptor.ports if port.direction == "input" and port.edge_kind == "exec" and port.port_type == "exec"),
            None,
        )
        if entry_port is None:
            raise BlueprintDraftAuthoringError(
                "BLUEPRINT_DRAFT_SEED_ENTRY_TARGET_INVALID",
                f"generated entry requirement {recipe.entry_requirement_id!r} has no exec input",
            )
        project.edges.append(
            BlueprintV2Edge(
                id=f"seed_entry_to_{entry_object}",
                kind="exec",
                src_node=seed.entry_node_id,
                src_port=seed.entry_output_port,
                dst_node=entry_object,
                dst_port=entry_port.port_id,
                note="Host-authored environment seed entry handoff to machine draft",
            )
        )

    if seed is not None:
        providers = seed.provider_map()
        if seed_resource_bindings is None:
            explicit_targets = {
                (edge.dst_requirement_id, edge.dst_port) for edge in recipe.edges if edge.kind == "resource"
            }
            for object_spec in recipe.objects:
                descriptor = descriptors[selections[object_spec.requirement_id].descriptor_id]
                for port in descriptor.ports:
                    if port.direction != "input" or port.edge_kind != "resource":
                        continue
                    if (object_spec.requirement_id, port.port_id) in explicit_targets:
                        continue
                    provider = providers.get(port.port_type)
                    if provider is None:
                        continue
                    provider_node, provider_port = provider
                    edge_id = f"seed_bind_{provider_node}_{object_spec.object_id}_{port.port_id}"
                    if edge_id in {edge.id for edge in project.edges}:
                        raise BlueprintDraftAuthoringError(
                            "BLUEPRINT_DRAFT_SEED_AUTOBIND_EDGE_COLLISION",
                            f"auto resource edge id collision: {edge_id}",
                        )
                    project.edges.append(
                        BlueprintV2Edge(
                            id=edge_id,
                            kind="resource",
                            src_node=provider_node,
                            src_port=provider_port,
                            dst_node=object_spec.object_id,
                            dst_port=port.port_id,
                            note="Host/user seed resource binding; planner receives no resource authority",
                        )
                    )
                    seed_resource_binding_count += 1
        else:
            bindings = tuple(seed_resource_bindings)
            seen_targets: set[tuple[str, str]] = set()
            for index, binding in enumerate(bindings):
                if not isinstance(binding, BlueprintDraftSeedResourceBinding):
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_BINDING_INVALID", type(binding).__name__
                    )
                target_key = (binding.dst_requirement_id, binding.dst_port)
                if target_key in seen_targets:
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_TARGET_DUPLICATE",
                        f"{binding.dst_requirement_id}.{binding.dst_port}",
                    )
                seen_targets.add(target_key)
                if binding.dst_requirement_id not in selections:
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_TARGET_UNKNOWN", binding.dst_requirement_id
                    )
                descriptor = descriptors[selections[binding.dst_requirement_id].descriptor_id]
                dst_port = next(
                    (
                        port
                        for port in descriptor.ports
                        if port.direction == "input"
                        and port.edge_kind == "resource"
                        and port.port_id == binding.dst_port
                    ),
                    None,
                )
                if dst_port is None:
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_TARGET_PORT_INVALID",
                        f"{binding.dst_requirement_id}.{binding.dst_port}",
                    )
                if not port_type_compatible(binding.resource_type, dst_port.port_type):
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_TYPE_MISMATCH",
                        f"{binding.resource_type!r}->{dst_port.port_type!r}",
                    )
                provider = providers.get(binding.resource_type)
                if provider is None:
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_PROVIDER_MISSING", binding.resource_type
                    )
                provider_node, provider_port = provider
                object_id = object_id_by_requirement[binding.dst_requirement_id]
                edge_id = f"seed_ref_{index + 1}_{object_id}_{binding.dst_port}"
                if edge_id in {edge.id for edge in project.edges}:
                    raise BlueprintDraftAuthoringError(
                        "BLUEPRINT_DRAFT_SEED_RESOURCE_EDGE_COLLISION", edge_id
                    )
                project.edges.append(
                    BlueprintV2Edge(
                        id=edge_id,
                        kind="resource",
                        src_node=provider_node,
                        src_port=provider_port,
                        dst_node=object_id,
                        dst_port=binding.dst_port,
                        note="Product-authorized opaque resource reference selected by Brain; provider identity remained hidden",
                    )
                )
                seed_resource_binding_count += 1

    project.meta = dict(project.meta or {})
    if seed is not None:
        # A seed describes environment/resource authority only.  Once machine
        # composition is materialized on top, the resulting Saved Blueprint is
        # no longer a seed and must not inherit a misleading no-behavior marker.
        project.meta["self_authoring_environment_seed_only"] = False
        project.meta["contains_goal_behavior"] = True
    project.meta["self_authoring_draft"] = {
        "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
        "contract": BLUEPRINT_DRAFT_AUTHORING_CONTRACT,
        "proposal_id": proposal.proposal_id,
        "recipe_id": recipe.recipe_id,
        "goal_id": proposal.goal_id,
        "catalog_revision": catalog.catalog_revision,
        "planner_execution_authority": False,
        "seed_source_path": seed.source_path.as_posix() if seed is not None else "",
        "seed_source_sha256": seed.source_sha256 if seed is not None else "",
        "seed_resource_binding_count": int(seed_resource_binding_count),
        "seed_resource_binding_mode": (
            "explicit_authorized_refs" if seed is not None and seed_resource_bindings is not None else "legacy_autobind"
        ),
        "seed_entry_handoff": bool(seed is not None and seed_entry_handoff),
        "seed_policy_authority_owned_by_planner": False,
    }

    validation = validate_blueprint_authoring_document(
        project,
        registry,
        source_path=target,
    )
    if not validation.ok:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
            structured_diagnostics=(item.to_dict() for item in validation.diagnostics[:30]),
        )
    try:
        preview = compile_blueprint_authoring_preview(
            project,
            registry,
            source_path=target,
        )
    except BlueprintAuthoringCompileError as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_STANDARD_COMPILE_FAILED",
            str(exc),
            structured_diagnostics=(item.to_dict() for item in exc.diagnostics),
        ) from exc
    except Exception as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_STANDARD_COMPILE_FAILED", str(exc)
        ) from exc

    draft_payload = {
        "proposal_id": proposal.proposal_id,
        "recipe": recipe.to_dict(),
        "catalog_revision": catalog.catalog_revision,
        "project": project.to_dict(),
    }
    return MaterializedBlueprintDraft(
        draft_id=_digest("blueprint_draft", draft_payload),
        proposal_id=proposal.proposal_id,
        recipe_id=recipe.recipe_id,
        goal_id=proposal.goal_id,
        catalog_revision=catalog.catalog_revision,
        target_path=target,
        project=project,
        standard_validation_ok=True,
        standard_compile_preview_ok=True,
        compile_preview_runtime_node_count=len(preview.nodes),
        compile_preview_runtime_edge_count=len(preview.edges),
        seed_source_path=seed.source_path.as_posix() if seed is not None else "",
        seed_source_sha256=seed.source_sha256 if seed is not None else "",
        seed_resource_binding_count=int(seed_resource_binding_count),
    )


def _atomic_preview_key(project, path):
    if "semantic_composition_product_closure" not in project.meta:
        return None
    return atomic_compile_inputs(project, path, _canonical_json(project.to_dict()).encode("utf-8"))


def save_materialized_blueprint_draft(
    draft: MaterializedBlueprintDraft,
    registry: NodeRegistry,
) -> Path:
    """Persist a verified draft through the normal Blueprint v2 serializer.

    The draft is revalidated and recompiled immediately before save so callers
    cannot mutate the normal ``BlueprintV2Project`` after materialization and
    smuggle an invalid graph to disk through this machine-authoring helper.
    """

    validation = validate_blueprint_authoring_document(
        draft.project,
        registry,
        source_path=draft.target_path,
    )
    if not validation.ok:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_PRE_SAVE_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        preview_key = _atomic_preview_key(draft.project, draft.target_path)
        compile_blueprint_authoring_preview(
            draft.project,
            registry,
            source_path=draft.target_path,
        )
        if preview_key and preview_key != _atomic_preview_key(draft.project, draft.target_path):
            raise ValueError("ATOMIC_PREVIEW_SOURCE_CHANGED")
    except Exception as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_PRE_SAVE_COMPILE_FAILED", str(exc)
        ) from exc
    if draft.saved or draft.target_path.exists():
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_SAVE_TARGET_ALREADY_EXISTS",
            "machine-authored initial save is one-shot and never overwrites an existing Blueprint",
        )
    save_blueprint_v2(draft.project, draft.target_path)
    draft.saved = True
    reopened = load_blueprint_v2(draft.target_path)
    reopened_validation = validate_blueprint_authoring_document(
        reopened,
        registry,
        source_path=draft.target_path,
    )
    if not reopened_validation.ok:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_REOPEN_VALIDATION_FAILED",
            "; ".join(reopened_validation.errors[:30]),
        )
    try:
        # Share only the successful compile verdict within this save transaction.
        # No preview plan or input authority crosses into execution.
        if not preview_key or preview_key != _atomic_preview_key(reopened, draft.target_path):
            compile_blueprint_authoring_preview(reopened, registry, source_path=draft.target_path)
    except Exception as exc:
        raise BlueprintDraftAuthoringError(
            "BLUEPRINT_DRAFT_REOPEN_COMPILE_FAILED", str(exc)
        ) from exc
    return draft.target_path


@dataclass(slots=True)
class MaterializedActionRealizationBlueprintDraft:
    """DR3 normal Blueprint v2 draft produced from one exact DR2 fragment.

    This is an authoring artifact only.  It carries no admission, RuntimePlan,
    Runner, Capture, or input authority.
    """

    draft_id: str
    source_candidate_id: str
    source_fragment_id: str
    environment_contract_id: str
    semantic_action_role: str
    target_path: Path
    project: BlueprintV2Project
    standard_validation_ok: bool
    standard_compile_preview_ok: bool
    compile_preview_runtime_node_count: int
    compile_preview_runtime_edge_count: int
    seed_source_path: str = ""
    seed_source_sha256: str = ""
    seed_resource_binding_count: int = 0
    saved: bool = False
    schema: str = ACTION_REALIZATION_BLUEPRINT_DRAFT_SCHEMA
    contract: str = ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "draft_id": self.draft_id,
            "source_candidate_id": self.source_candidate_id,
            "source_fragment_id": self.source_fragment_id,
            "environment_contract_id": self.environment_contract_id,
            "semantic_action_role": self.semantic_action_role,
            "target_path": self.target_path.as_posix(),
            "standard_validation_ok": bool(self.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.standard_compile_preview_ok),
            "compile_preview_runtime_node_count": int(self.compile_preview_runtime_node_count),
            "compile_preview_runtime_edge_count": int(self.compile_preview_runtime_edge_count),
            "seed_source_path": self.seed_source_path,
            "seed_source_sha256": self.seed_source_sha256,
            "seed_resource_binding_count": int(self.seed_resource_binding_count),
            "normal_blueprint_v2_project": True,
            "saved": bool(self.saved),
            "human_review_required": True,
            "automatic_execution": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


def _validated_fragment_node_params(fragment_node: Any, registry: NodeRegistry) -> tuple[Any, dict[str, Any]]:
    spec = registry.get(str(fragment_node.nodespec_id))
    if spec.runtime is None or str(spec.runtime.op or "") != str(fragment_node.runtime_op or ""):
        raise BlueprintDraftAuthoringError(
            "DR3_FRAGMENT_NODESPEC_RUNTIME_MISMATCH",
            f"{fragment_node.nodespec_id}:{fragment_node.runtime_op}",
        )
    declared = {item.name: item for item in spec.params}
    overrides = deepcopy(dict(fragment_node.params or {}))
    unknown = sorted(set(overrides) - set(declared))
    if unknown:
        raise BlueprintDraftAuthoringError(
            "DR3_FRAGMENT_PARAM_UNDECLARED",
            f"{spec.spec_id}:{unknown}",
        )
    params = {item.name: deepcopy(item.default) for item in spec.params}
    params.update(overrides)
    for param in spec.params:
        if param.required and params.get(param.name) is None:
            raise BlueprintDraftAuthoringError(
                "DR3_FRAGMENT_REQUIRED_PARAM_MISSING", f"{spec.spec_id}:{param.name}"
            )
        diagnostics = validate_param_value(param, params.get(param.name))
        if diagnostics:
            raise BlueprintDraftAuthoringError(
                "DR3_FRAGMENT_PARAM_INVALID",
                f"{spec.spec_id}:{' | '.join(diagnostics)}",
            )
    return spec, params


def materialize_action_realization_fragment_draft(
    fragment: PrimitiveFragmentDraft,
    registry: NodeRegistry,
    *,
    target_path: str | Path,
    project_name: str,
    source_candidate_id: str,
    environment_contract_id: str,
    semantic_action_role: str,
    capability_id: str = "",
    typed_input_ports: Iterable[dict[str, Any]] = (),
    typed_output_ports: Iterable[dict[str, Any]] = (),
    side_effect_policy: str = "",
    seed_blueprint_path: str | Path | None = None,
    realization_source_kind: str = "human_demonstration",
    source_authoring_provenance: Mapping[str, Any] | None = None,
) -> MaterializedActionRealizationBlueprintDraft:
    """Materialize one exact DR2 fragment as a normal Saved-Blueprint candidate.

    The function deliberately lives in the existing canonical authoring module so
    DR1/DR2 do not grow a parallel Blueprint writer.  It only creates/validates a
    normal ``BlueprintV2Project`` and compile preview; execution remains elsewhere.
    """

    if not isinstance(fragment, PrimitiveFragmentDraft):
        raise BlueprintDraftAuthoringError(
            "DR3_PRIMITIVE_FRAGMENT_REQUIRED", type(fragment).__name__
        )
    target = Path(target_path).expanduser().resolve(strict=False)
    if not target.name:
        raise BlueprintDraftAuthoringError("DR3_TARGET_PATH_REQUIRED", "target_path")
    if target.exists():
        raise BlueprintDraftAuthoringError(
            "DR3_TARGET_ALREADY_EXISTS", "machine draft never overwrites an existing Blueprint"
        )
    candidate_id = str(source_candidate_id or "").strip()
    environment_id = str(environment_contract_id or "").strip()
    role = str(semantic_action_role or "").strip()
    name = str(project_name or "").strip()
    if not candidate_id or not environment_id or not role or not name:
        raise BlueprintDraftAuthoringError(
            "DR3_AUTHORING_IDENTITY_REQUIRED",
            "source_candidate_id/environment_contract_id/semantic_action_role/project_name",
        )
    source_kind = str(realization_source_kind or "").strip()
    if not source_kind:
        raise BlueprintDraftAuthoringError("DR3_REALIZATION_SOURCE_KIND_REQUIRED", "realization_source_kind")
    authoring_provenance = deepcopy(dict(source_authoring_provenance or {}))
    try:
        _canonical_json(authoring_provenance)
    except Exception as exc:
        raise BlueprintDraftAuthoringError("DR3_SOURCE_AUTHORING_PROVENANCE_INVALID", type(exc).__name__) from exc

    seed = load_blueprint_draft_seed(seed_blueprint_path, registry) if seed_blueprint_path else None
    project = deepcopy(seed.project) if seed is not None else BlueprintV2Project(name=name, entry_node="")
    assign_new_project_editing_identity(project)
    project.name = name

    existing_nodes = {node.id for node in project.nodes}
    object_ids: dict[str, str] = {}
    specs: dict[str, Any] = {}
    for index, node in enumerate(fragment.nodes):
        local_id = _stable_id(str(node.local_id), label="fragment.local_id")
        object_id = _stable_id(f"realized_{local_id}", label="generated_object_id")
        if object_id in existing_nodes or object_id in set(object_ids.values()):
            raise BlueprintDraftAuthoringError(
                "DR3_FRAGMENT_NODE_ID_COLLISION", object_id
            )
        spec, params = _validated_fragment_node_params(node, registry)
        object_ids[local_id] = object_id
        specs[local_id] = spec
        project.nodes.append(
            BlueprintV2Node(
                id=object_id,
                spec=spec.spec_id,
                title=spec.label,
                position=Position(float(index * 240), 0.0),
                params=params,
                note=f"DR3 realization fragment {fragment.fragment_id}; local={local_id}",
            )
        )

    entry_local = _stable_id(str(fragment.entry_local_id), label="fragment.entry_local_id")
    success_local = _stable_id(str(fragment.success_local_id), label="fragment.success_local_id")
    if entry_local not in object_ids or success_local not in object_ids:
        raise BlueprintDraftAuthoringError("DR3_FRAGMENT_INTERFACE_NODE_UNKNOWN", fragment.fragment_id)

    generated_edges: set[str] = set()
    for index, connection in enumerate(fragment.connections):
        src_local = _stable_id(str(connection.source_local_id), label="connection.source_local_id")
        dst_local = _stable_id(str(connection.target_local_id), label="connection.target_local_id")
        if src_local not in object_ids or dst_local not in object_ids:
            raise BlueprintDraftAuthoringError("DR3_FRAGMENT_CONNECTION_NODE_UNKNOWN", str(index))
        src_spec = specs[src_local]
        dst_spec = specs[dst_local]
        src_port = next((p for p in src_spec.outputs if p.name == connection.source_port), None)
        dst_port = next((p for p in dst_spec.inputs if p.name == connection.target_port), None)
        if src_port is None or dst_port is None:
            raise BlueprintDraftAuthoringError(
                "DR3_FRAGMENT_CONNECTION_PORT_UNKNOWN",
                f"{src_spec.spec_id}.{connection.source_port}->{dst_spec.spec_id}.{connection.target_port}",
            )
        if src_port.layer != connection.port_layer or dst_port.layer != connection.port_layer:
            raise BlueprintDraftAuthoringError("DR3_FRAGMENT_CONNECTION_LAYER_MISMATCH", str(index))
        if not port_type_compatible(src_port.port_type, dst_port.port_type):
            raise BlueprintDraftAuthoringError("DR3_FRAGMENT_CONNECTION_TYPE_MISMATCH", str(index))
        if connection.port_layer == "exec":
            kind = "exec"
        elif connection.port_layer == "resource":
            kind = "resource"
        else:
            kind = "data"
        edge_id = _stable_id(f"realized_edge_{index}", label="generated_edge_id")
        if edge_id in generated_edges or edge_id in {edge.id for edge in project.edges}:
            raise BlueprintDraftAuthoringError("DR3_FRAGMENT_EDGE_ID_COLLISION", edge_id)
        generated_edges.add(edge_id)
        project.edges.append(
            BlueprintV2Edge(
                id=edge_id,
                kind=kind,
                src_node=object_ids[src_local],
                src_port=str(connection.source_port),
                dst_node=object_ids[dst_local],
                dst_port=str(connection.target_port),
                note="DR3 exact DR2 fragment connection",
            )
        )

    seed_resource_binding_count = 0
    entry_spec = specs[entry_local]
    entry_port = next(
        (p for p in entry_spec.inputs if p.name == fragment.entry_port and p.layer == "exec"),
        None,
    )
    if entry_port is None:
        raise BlueprintDraftAuthoringError(
            "DR3_FRAGMENT_ENTRY_PORT_INVALID", f"{entry_spec.spec_id}:{fragment.entry_port}"
        )
    success_spec = specs[success_local]
    success_port = next(
        (p for p in success_spec.outputs if p.name == fragment.success_port and p.layer == "exec"),
        None,
    )
    if success_port is None:
        raise BlueprintDraftAuthoringError(
            "DR3_FRAGMENT_SUCCESS_PORT_INVALID", f"{success_spec.spec_id}:{fragment.success_port}"
        )

    if seed is None:
        project.entry_node = object_ids[entry_local]
    else:
        project.entry_node = seed.entry_node_id
        seed_edge_id = "seed_entry_to_realized_entry"
        if seed_edge_id in {edge.id for edge in project.edges}:
            raise BlueprintDraftAuthoringError("DR3_SEED_ENTRY_EDGE_COLLISION", seed_edge_id)
        project.edges.append(
            BlueprintV2Edge(
                id=seed_edge_id,
                kind="exec",
                src_node=seed.entry_node_id,
                src_port=seed.entry_output_port,
                dst_node=object_ids[entry_local],
                dst_port=str(fragment.entry_port),
                note="Host-authored environment seed entry handoff to DR3 realization draft",
            )
        )
        providers = seed.provider_map()
        explicit_resource_targets = {
            (str(connection.target_local_id), str(connection.target_port))
            for connection in fragment.connections
            if str(connection.port_layer) == "resource"
        }
        for local_id, spec in specs.items():
            for port in spec.inputs:
                if port.layer != "resource" or (local_id, port.name) in explicit_resource_targets:
                    continue
                provider = providers.get(port.port_type)
                if provider is None:
                    continue
                provider_node, provider_port = provider
                edge_id = _stable_id(
                    f"seed_bind_{provider_node}_{object_ids[local_id]}_{port.name}",
                    label="seed_resource_edge_id",
                )
                if edge_id in {edge.id for edge in project.edges}:
                    raise BlueprintDraftAuthoringError("DR3_SEED_RESOURCE_EDGE_COLLISION", edge_id)
                project.edges.append(
                    BlueprintV2Edge(
                        id=edge_id,
                        kind="resource",
                        src_node=provider_node,
                        src_port=provider_port,
                        dst_node=object_ids[local_id],
                        dst_port=port.name,
                        note="Host/user seed resource binding; DR3 receives no resource authority",
                    )
                )
                seed_resource_binding_count += 1

    # Product-grounded realized actions may expose one typed exec input and one
    # typed exec output.  Human Demonstration historically supplied that contract
    # through HD10C; Guided Teaching now supplies the same generic authoring inputs
    # without borrowing HD provenance.  When present, author the exact canonical
    # interface/export before the artifact is executed/frozen.  Older fixtures may
    # intentionally carry no typed boundary, in which case no export is invented.
    resolved_capability_id = str(capability_id or "").strip()
    raw_inputs = [dict(item) for item in typed_input_ports]
    raw_outputs = [dict(item) for item in typed_output_ports]
    if raw_inputs or raw_outputs:
        if not resolved_capability_id:
            raise BlueprintDraftAuthoringError(
                "DR3_CAPABILITY_ID_REQUIRED",
                "stable capability identity is required for the normal Saved Blueprint export",
            )
        if len(raw_inputs) != 1 or len(raw_outputs) != 1:
            raise BlueprintDraftAuthoringError(
                "DR3_TYPED_INTERFACE_CARDINALITY_UNSUPPORTED",
                f"inputs={len(raw_inputs)} outputs={len(raw_outputs)}; the DR2 fragment exposes one exec entry and one exec completion boundary",
            )

        interface_ports: list[BlueprintInterfacePort] = []
        interface_bindings: list[BlueprintInterfaceBinding] = []

        def _append_boundary_port(
            raw: dict[str, Any],
            *,
            expected_direction: str,
            internal_node_id: str,
            internal_port_id: str,
            internal_port: Any,
        ) -> None:
            port_id = str(raw.get("port_id", "") or "").strip()
            direction = str(raw.get("direction", "") or "").strip()
            edge_kind = str(raw.get("edge_kind", "") or "").strip()
            port_type = str(raw.get("port_type", "") or "").strip()
            if not port_id or direction != expected_direction:
                raise BlueprintDraftAuthoringError(
                    "DR3_TYPED_INTERFACE_PORT_INVALID",
                    f"port_id={port_id!r} direction={direction!r} expected={expected_direction!r}",
                )
            if edge_kind != "exec" or str(getattr(internal_port, "layer", "")) != "exec":
                raise BlueprintDraftAuthoringError(
                    "DR3_TYPED_INTERFACE_NONEXEC_UNSUPPORTED",
                    f"{port_id}:{edge_kind}",
                )
            internal_type = str(getattr(internal_port, "port_type", "") or "")
            if not port_type or not port_type_compatible(port_type, internal_type):
                raise BlueprintDraftAuthoringError(
                    "DR3_TYPED_INTERFACE_PORT_TYPE_MISMATCH",
                    f"{port_id}:{port_type}->{internal_type}",
                )
            interface_ports.append(
                BlueprintInterfacePort(
                    interface_port_id=port_id,
                    display_name=port_id,
                    direction=direction,
                    edge_kind="exec",
                    port_type=port_type,
                    required=bool(raw.get("required", False)),
                    multiple=bool(raw.get("multiple", False)) if direction == "input" else False,
                    description=(
                        "DR3 boundary authored from explicit HD10C typed contract."
                        if source_kind == "human_demonstration"
                        else "DR3 boundary authored from an explicit source-neutral reviewed typed contract."
                    ),
                )
            )
            interface_bindings.append(
                BlueprintInterfaceBinding(
                    interface_port_id=port_id,
                    internal_node_id=internal_node_id,
                    internal_port_id=internal_port_id,
                )
            )

        _append_boundary_port(
            raw_inputs[0],
            expected_direction="input",
            internal_node_id=object_ids[entry_local],
            internal_port_id=str(fragment.entry_port),
            internal_port=entry_port,
        )
        _append_boundary_port(
            raw_outputs[0],
            expected_direction="output",
            internal_node_id=object_ids[success_local],
            internal_port_id=str(fragment.success_port),
            internal_port=success_port,
        )

        boundary_identity = {
            "capability_id": resolved_capability_id,
            "source_candidate_id": candidate_id,
            "source_fragment_id": fragment.fragment_id,
        }
        interface = BlueprintInterfaceDefinition(
            interface_id=_digest("interface.dr3", boundary_identity, 24),
            definition_document_id=_digest("definition.dr3", boundary_identity, 24),
            revision_or_hash="",
            ports=interface_ports,
            bindings=interface_bindings,
            description=(
                "Canonical reusable boundary for one human-demonstration realized capability."
                if source_kind == "human_demonstration"
                else "Canonical reusable boundary for one human-reviewed realized capability."
            ),
        )
        interface.revision_or_hash = canonical_interface_revision(interface)
        project.blueprint_interface = interface
        export = derive_current_capability_export(project, capability_id=resolved_capability_id)
        export.display_name = resolved_capability_id
        export.description = (
            "DR3 normal Saved Blueprint export bound to explicit HD10C grounding."
            if source_kind == "human_demonstration"
            else "Normal Saved Blueprint export bound to explicit source-neutral reviewed grounding."
        )
        export.metadata = {
            "schema": (
                "dr3_human_demonstration_capability_export_v0_1"
                if source_kind == "human_demonstration"
                else "dr3_source_neutral_capability_export_v0_1"
            ),
            "source_candidate_id": candidate_id,
            "source_fragment_id": fragment.fragment_id,
            "environment_contract_id": environment_id,
            "semantic_action_role": role,
            "side_effect_policy": str(side_effect_policy or "").strip(),
            "human_review_required": True,
            "automatic_execution": False,
            "admission_performed": False,
        }
        if source_kind != "human_demonstration":
            export.metadata["realization_source_kind"] = source_kind
            export.metadata["human_realization_correction_required"] = True
        if authoring_provenance:
            export.metadata["source_authoring_provenance"] = deepcopy(authoring_provenance)
        # A DR3 seed is resource/environment context only; it must not leak an
        # unrelated seed capability identity into the newly realized artifact.
        project.project_capability_exports = [export]

    project.meta = dict(project.meta or {})
    if seed is not None:
        project.meta["self_authoring_environment_seed_only"] = False
        project.meta["contains_goal_behavior"] = True
    project.meta["demonstration_realization_draft"] = {
        "schema": ACTION_REALIZATION_BLUEPRINT_DRAFT_SCHEMA,
        "contract": ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT,
        "source_candidate_id": candidate_id,
        "source_fragment_id": fragment.fragment_id,
        "environment_contract_id": environment_id,
        "semantic_action_role": role,
        "source_evidence_refs": sorted(
            {
                ref
                for node in fragment.nodes
                for ref in node.evidence_refs
                if str(ref).strip()
            }
        ),
        "human_review_required": True,
        "automatic_execution": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "input_authority": False,
        "registry_mutated": False,
        "admission_performed": False,
        "seed_source_path": seed.source_path.as_posix() if seed is not None else "",
        "seed_source_sha256": seed.source_sha256 if seed is not None else "",
    }
    if source_kind != "human_demonstration":
        project.meta["demonstration_realization_draft"]["realization_source_kind"] = source_kind
        project.meta["demonstration_realization_draft"]["ambient_observation_rewritten_as_human_demonstration"] = False
        project.meta["demonstration_realization_draft"]["human_realization_correction_required"] = True
    if authoring_provenance:
        project.meta["demonstration_realization_draft"]["source_authoring_provenance"] = deepcopy(authoring_provenance)

    validation = validate_blueprint_authoring_document(project, registry, source_path=target)
    if not validation.ok:
        raise BlueprintDraftAuthoringError(
            "DR3_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
            structured_diagnostics=(item.to_dict() for item in validation.diagnostics[:30]),
        )
    try:
        preview = compile_blueprint_authoring_preview(project, registry, source_path=target)
    except BlueprintAuthoringCompileError as exc:
        raise BlueprintDraftAuthoringError(
            "DR3_STANDARD_COMPILE_FAILED",
            str(exc),
            structured_diagnostics=(item.to_dict() for item in exc.diagnostics),
        ) from exc
    except Exception as exc:
        raise BlueprintDraftAuthoringError("DR3_STANDARD_COMPILE_FAILED", str(exc)) from exc

    identity = {
        "source_candidate_id": candidate_id,
        "source_fragment_id": fragment.fragment_id,
        "target_path": target.as_posix(),
        "project": project.to_dict(),
        "contract": ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT,
    }
    return MaterializedActionRealizationBlueprintDraft(
        draft_id=_digest("action_realization_blueprint_draft", identity),
        source_candidate_id=candidate_id,
        source_fragment_id=fragment.fragment_id,
        environment_contract_id=environment_id,
        semantic_action_role=role,
        target_path=target,
        project=project,
        standard_validation_ok=True,
        standard_compile_preview_ok=True,
        compile_preview_runtime_node_count=len(preview.nodes),
        compile_preview_runtime_edge_count=len(preview.edges),
        seed_source_path=seed.source_path.as_posix() if seed is not None else "",
        seed_source_sha256=seed.source_sha256 if seed is not None else "",
        seed_resource_binding_count=int(seed_resource_binding_count),
    )


def save_materialized_action_realization_fragment_draft(
    draft: MaterializedActionRealizationBlueprintDraft,
    registry: NodeRegistry,
) -> Path:
    """Persist a DR3 draft through the normal Blueprint v2 serializer only."""

    if not isinstance(draft, MaterializedActionRealizationBlueprintDraft):
        raise BlueprintDraftAuthoringError("DR3_MATERIALIZED_DRAFT_REQUIRED", type(draft).__name__)
    validation = validate_blueprint_authoring_document(
        draft.project, registry, source_path=draft.target_path
    )
    if not validation.ok:
        raise BlueprintDraftAuthoringError(
            "DR3_PRE_SAVE_VALIDATION_FAILED", "; ".join(validation.errors[:30])
        )
    try:
        compile_blueprint_authoring_preview(
            draft.project, registry, source_path=draft.target_path
        )
    except Exception as exc:
        raise BlueprintDraftAuthoringError("DR3_PRE_SAVE_COMPILE_FAILED", str(exc)) from exc
    if draft.saved or draft.target_path.exists():
        raise BlueprintDraftAuthoringError(
            "DR3_SAVE_TARGET_ALREADY_EXISTS", "initial machine-authored save is one-shot"
        )
    save_blueprint_v2(draft.project, draft.target_path)
    draft.saved = True
    reopened = load_blueprint_v2(draft.target_path)
    reopened_validation = validate_blueprint_authoring_document(
        reopened, registry, source_path=draft.target_path
    )
    if not reopened_validation.ok:
        raise BlueprintDraftAuthoringError(
            "DR3_REOPEN_VALIDATION_FAILED", "; ".join(reopened_validation.errors[:30])
        )
    try:
        compile_blueprint_authoring_preview(reopened, registry, source_path=draft.target_path)
    except Exception as exc:
        raise BlueprintDraftAuthoringError("DR3_REOPEN_COMPILE_FAILED", str(exc)) from exc
    return draft.target_path


__all__ = [
    "BLUEPRINT_DRAFT_RECIPE_SCHEMA",
    "BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA",
    "BLUEPRINT_DRAFT_SEED_SCHEMA",
    "BLUEPRINT_DRAFT_AUTHORING_CONTRACT",
    "ACTION_REALIZATION_BLUEPRINT_DRAFT_SCHEMA",
    "ACTION_REALIZATION_BLUEPRINT_AUTHORING_CONTRACT",
    "BlueprintDraftAuthoringError",
    "BlueprintDraftParamValue",
    "BlueprintDraftObjectSpec",
    "BlueprintDraftEdgeSpec",
    "BlueprintDraftRecipe",
    "BlueprintDraftSeedSnapshot",
    "BlueprintDraftSeedResourceBinding",
    "MaterializedBlueprintDraft",
    "MaterializedActionRealizationBlueprintDraft",
    "load_blueprint_draft_seed",
    "materialize_blueprint_draft",
    "save_materialized_blueprint_draft",
    "materialize_action_realization_fragment_draft",
    "save_materialized_action_realization_fragment_draft",
]
