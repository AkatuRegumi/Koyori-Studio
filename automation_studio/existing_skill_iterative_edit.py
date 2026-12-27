from __future__ import annotations

"""EBA2/EBA3 Existing Saved Skill iterative typed edit and canonical reuse.

This module owns one bounded product seam:

existing normal Saved Blueprint v2
→ exact identity pin + standard validation/compiler preview
→ safe direct-node authoring projection
→ Brain-selected typed edit patch through the existing EBA0 ABI
→ mechanical merge back into a deep copy of the same normal Blueprint document
→ standard validation/compiler preview
→ optimistic-concurrency identity check
→ normal Blueprint v2 serializer
→ reopen/revalidate/recompile
→ exact new Saved Blueprint identity

Execution is deliberately outside the edit transaction and enters only through
CanonicalApplicationRunService.  There is no Runner, RuntimePlan builder, input,
shell, provider fallback, backend graph planner or model-family special case here.

EBA2 v0_1 remains the default direct node/edge Saved Blueprint slice and still
fails closed on resource-bound documents. EBA3 v0_2 is an explicit opt-in that
admits canonical resource-only provider nodes as hidden product-owned facts,
projects only request-local opaque resource refs and compatible targets, and
mechanically reifies BIND/UNBIND edits back into the same Saved Blueprint.
Hierarchical execution structures, watchers, project modules, disabled graph
elements and unsupported hidden-provider edge shapes still fail closed.

Failure-driven edits consume owner-revalidated Canonical evidence and write a
new sibling candidate. The stable source is retained. Candidate review before
dry-run reuse is separate from the existing post-run Review/Library admission.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Mapping

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.brain_authoring_contract import (
    BrainAuthoringAuthorizedResourceGrant,
    BrainAuthoringCycleRequest,
    BrainAuthoringExistingSkillTypedEditResult,
    BrainAuthoringDiagnostic,
    _typed_edit_reference_context,
    build_safe_brain_authoring_projection,
    project_authoring_semantic_diagnostic_for_brain,
    run_bounded_brain_existing_skill_typed_edit,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
    CanonicalApplicationRunOutcome,
)
from automation_studio.action_effect_verification import causal_verdict_matches, terminal_receipt_truth
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProvider
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.port_compatibility import (
    input_port_accepts_multiple_edges,
    validate_new_authoring_connection,
)
from automation_studio.project_editing_identity import require_project_uid
from automation_studio.saved_blueprint_executable_identity import (
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)


EXISTING_SKILL_EDIT_SCHEMA = "existing_saved_skill_iterative_edit_v0_2"
EXISTING_SKILL_CANONICAL_REUSE_SCHEMA = "existing_saved_skill_canonical_reuse_v0_2"
EXISTING_SKILL_EDIT_CONTRACT = (
    "existing_saved_blueprint_exact_identity_pin_safe_direct_graph_projection_"
    "optional_product_owned_hidden_resource_provider_opaque_binding_projection_"
    "existing_typed_edit_abi_mechanical_merge_same_project_identity_"
    "standard_validator_standard_compiler_normal_serializer_reopen_"
    "canonical_application_unique_runner_reuse_no_second_runtime_v0_2"
)


class ExistingSkillEditError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "EBA2_EXISTING_SKILL_EDIT_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _document_revision(identity: Mapping[str, Any]) -> str:
    digest = str(identity.get("blueprint_sha256") or "").strip().lower()
    if not digest.startswith("sha256:"):
        raise ExistingSkillEditError("EBA2_SOURCE_IDENTITY_INVALID")
    return "saved_blueprint_" + digest[7:]


@dataclass(frozen=True, slots=True)
class _ExistingSkillResourceContext:
    grants: tuple[BrainAuthoringAuthorizedResourceGrant, ...] = ()
    ref_to_provider: Mapping[str, tuple[str, str, str]] = field(default_factory=dict)
    provider_node_ids: tuple[str, ...] = ()
    binding_edge_ids: Mapping[tuple[str, str, str], str] = field(default_factory=dict)


def _existing_resource_context(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    allowed_authoring_ids: tuple[str, ...],
    document_revision: str,
    enabled: bool,
) -> _ExistingSkillResourceContext:
    if not enabled:
        return _ExistingSkillResourceContext()

    allowed = set(allowed_authoring_ids)
    visible_nodes = {node.id: node for node in project.nodes if node.spec in allowed}
    provider_ports: dict[str, Any] = {}
    provider_specs: dict[str, Any] = {}
    for node in project.nodes:
        if node.spec in allowed:
            continue
        if not registry.has(node.spec):
            raise ExistingSkillEditError("EBA3_RESOURCE_PROVIDER_SPEC_UNKNOWN", node.spec)
        spec = registry.get(node.spec)
        resource_outputs = [
            port for port in spec.outputs
            if port.layer == "resource" and port.authoring_visible
        ]
        if spec.runtime is not None or "resource_node" not in set(spec.capabilities) or len(resource_outputs) != 1:
            raise ExistingSkillEditError("EBA2_NODE_OUTSIDE_EDIT_SCOPE", node.spec)
        provider_ports[node.id] = resource_outputs[0]
        provider_specs[node.id] = spec

    if len(provider_ports) > 16:
        raise ExistingSkillEditError("EBA3_RESOURCE_PROVIDER_COUNT_EXCEEDED", str(len(provider_ports)))

    grants: list[BrainAuthoringAuthorizedResourceGrant] = []
    ref_to_provider: dict[str, tuple[str, str, str]] = {}
    ref_by_provider: dict[str, str] = {}
    allowed_specs = [registry.get(spec_id) for spec_id in allowed_authoring_ids]
    for node in project.nodes:
        src = provider_ports.get(node.id)
        if src is None:
            continue
        compatible: list[dict[str, Any]] = []
        for dst_spec in allowed_specs:
            for dst in dst_spec.inputs:
                if not (dst.layer == "resource" and dst.authoring_connectable and dst.authoring_visible):
                    continue
                verdict = validate_new_authoring_connection(src, dst)
                if verdict.ok:
                    compatible.append(
                        {
                            "dst_authoring_id": dst_spec.spec_id,
                            "dst_port": dst.name,
                            "required": bool(dst.required),
                            "accepts_multiple": input_port_accepts_multiple_edges(dst),
                        }
                    )
        if not compatible:
            raise ExistingSkillEditError(
                "EBA3_RESOURCE_PROVIDER_NO_SAFE_TARGET",
                provider_specs[node.id].spec_id,
            )
        ref_id = "resource_ref_" + sha256(
            f"{document_revision}|{node.id}|{src.name}|{src.port_type}".encode("utf-8")
        ).hexdigest()[:24]
        ref_by_provider[node.id] = ref_id
        ref_to_provider[ref_id] = (node.id, src.name, src.port_type)
        grants.append(
            BrainAuthoringAuthorizedResourceGrant(
                ref_id=ref_id,
                resource_type=str(src.port_type),
                label=f"Authorized {src.port_type} resource",
                compatible_targets=tuple(
                    sorted(compatible, key=lambda row: (row["dst_authoring_id"], row["dst_port"]))
                ),
            )
        )

    binding_edge_ids: dict[tuple[str, str, str], str] = {}
    for edge in project.edges:
        src_hidden = edge.src_node in provider_ports
        dst_hidden = edge.dst_node in provider_ports
        if not src_hidden and not dst_hidden:
            continue
        if (
            str(edge.kind or "") != "resource"
            or not src_hidden
            or dst_hidden
            or edge.dst_node not in visible_nodes
        ):
            raise ExistingSkillEditError(
                "EBA3_RESOURCE_PROVIDER_EDGE_SHAPE_UNSUPPORTED",
                edge.id,
            )
        src = provider_ports[edge.src_node]
        if edge.src_port != src.name:
            raise ExistingSkillEditError("EBA3_RESOURCE_PROVIDER_PORT_MISMATCH", edge.id)
        dst_spec = registry.get(visible_nodes[edge.dst_node].spec)
        dst = next(
            (
                port for port in dst_spec.inputs
                if port.name == edge.dst_port
                and port.layer == "resource"
                and port.authoring_connectable
                and port.authoring_visible
            ),
            None,
        )
        if dst is None or not validate_new_authoring_connection(src, dst).ok:
            raise ExistingSkillEditError("EBA3_RESOURCE_BINDING_TARGET_INCOMPATIBLE", edge.id)
        ref_id = ref_by_provider[edge.src_node]
        key = (ref_id, edge.dst_node, edge.dst_port)
        if key in binding_edge_ids:
            raise ExistingSkillEditError("EBA3_RESOURCE_BINDING_DUPLICATE", edge.id)
        binding_edge_ids[key] = edge.id

    return _ExistingSkillResourceContext(
        grants=tuple(sorted(grants, key=lambda item: (item.resource_type, item.ref_id))),
        ref_to_provider=ref_to_provider,
        provider_node_ids=tuple(node.id for node in project.nodes if node.id in provider_ports),
        binding_edge_ids=binding_edge_ids,
    )


def _validate_existing_skill_shape(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    allowed_authoring_ids: tuple[str, ...],
    document_revision: str,
    allow_resource_bindings: bool,
) -> _ExistingSkillResourceContext:
    if project.subblueprints or project.subblueprint_instances or project.project_capability_imports:
        raise ExistingSkillEditError(
            "EBA2_HIERARCHICAL_SKILL_EDIT_UNSUPPORTED",
            "v0_1 exposes only one complete direct node/edge graph and never hides hierarchical execution objects",
        )
    if project.watchers:
        raise ExistingSkillEditError(
            "EBA2_WATCHER_DEPENDENCY_EDIT_UNSUPPORTED",
            "watcher dependencies are not part of the v0_1 safe edit projection",
        )
    if project.project_modules:
        raise ExistingSkillEditError(
            "EBA2_PROJECT_MODULE_EDIT_UNSUPPORTED",
            "project module dependencies are outside the v0_1 direct skill edit projection",
        )
    resource_context = _existing_resource_context(
        project,
        registry,
        allowed_authoring_ids=allowed_authoring_ids,
        document_revision=document_revision,
        enabled=bool(allow_resource_bindings),
    )
    allowed = set(allowed_authoring_ids)
    permitted_hidden = set(resource_context.provider_node_ids)
    outside = sorted(
        {
            node.spec
            for node in project.nodes
            if node.spec not in allowed and node.id not in permitted_hidden
        }
    )
    if outside:
        raise ExistingSkillEditError(
            "EBA2_NODE_OUTSIDE_EDIT_SCOPE",
            ",".join(outside),
        )
    disabled_nodes = [node.id for node in project.nodes if not bool(node.enabled)]
    if disabled_nodes:
        raise ExistingSkillEditError(
            "EBA2_DISABLED_NODE_EDIT_UNSUPPORTED",
            ",".join(disabled_nodes),
        )
    disabled_edges = [edge.id for edge in project.edges if not bool(edge.enabled)]
    if disabled_edges:
        raise ExistingSkillEditError(
            "EBA2_DISABLED_EDGE_EDIT_UNSUPPORTED",
            ",".join(disabled_edges),
        )
    resource_edges = [edge.id for edge in project.edges if str(edge.kind or "") == "resource"]
    if resource_edges and not allow_resource_bindings:
        raise ExistingSkillEditError(
            "EBA2_RESOURCE_EDGE_EDIT_UNSUPPORTED",
            ",".join(resource_edges),
        )
    return resource_context


def _candidate_from_project(
    project: BlueprintV2Project,
    *,
    projection: Mapping[str, Any],
    resource_context: _ExistingSkillResourceContext,
) -> dict[str, Any]:
    projected = {
        str(item.get("authoring_id") or ""): item
        for item in projection.get("nodes", [])
        if isinstance(item, Mapping)
    }
    hidden_resource_nodes = set(resource_context.provider_node_ids)
    nodes: list[dict[str, Any]] = []
    for node in project.nodes:
        if node.id in hidden_resource_nodes:
            continue
        row = projected.get(node.spec)
        if row is None:
            raise ExistingSkillEditError("EBA2_NODE_OUTSIDE_SAFE_PROJECTION", node.spec)
        allowed_params = {
            str(param.get("name") or "")
            for param in row.get("params", [])
            if isinstance(param, Mapping)
        }
        nodes.append(
            {
                "object_id": node.id,
                "authoring_id": node.spec,
                "params": {
                    key: deepcopy(value)
                    for key, value in node.params.items()
                    if key in allowed_params
                },
            }
        )
    visible_ids = {row["object_id"] for row in nodes}
    connections: list[dict[str, Any]] = []
    resource_refs: list[dict[str, str]] = []
    provider_ref_by_node = {
        provider[0]: ref_id
        for ref_id, provider in resource_context.ref_to_provider.items()
    }
    for edge in project.edges:
        if edge.src_node in hidden_resource_nodes or edge.dst_node in hidden_resource_nodes:
            if edge.src_node not in hidden_resource_nodes or edge.dst_node not in visible_ids:
                raise ExistingSkillEditError("EBA3_RESOURCE_PROVIDER_EDGE_SHAPE_UNSUPPORTED", edge.id)
            ref_id = provider_ref_by_node.get(edge.src_node, "")
            if not ref_id:
                raise ExistingSkillEditError("EBA3_RESOURCE_PROVIDER_REF_MISSING", edge.id)
            resource_refs.append(
                {
                    "ref_id": ref_id,
                    "dst_object_id": edge.dst_node,
                    "dst_port": edge.dst_port,
                }
            )
            continue
        connections.append(
            {
                "edge_id": edge.id,
                "kind": edge.kind,
                "src_object_id": edge.src_node,
                "src_port": edge.src_port,
                "dst_object_id": edge.dst_node,
                "dst_port": edge.dst_port,
            }
        )

    return {
        "schema": "brain_authoring_candidate_v0_1",
        "projection_revision": str(projection.get("projection_revision") or ""),
        "document_revision": str(projection.get("document_revision") or ""),
        "entry_object_id": project.entry_node,
        "nodes": nodes,
        "connections": connections,
        "resource_refs": resource_refs,
    }


def _non_graph_payload(project: BlueprintV2Project) -> dict[str, Any]:
    payload = deepcopy(project.to_dict())
    payload.pop("entry_node", None)
    payload.pop("nodes", None)
    payload.pop("edges", None)
    return payload


@dataclass(frozen=True, slots=True)
class ExistingSkillEditSnapshot:
    blueprint_path: str
    executable_identity: Mapping[str, Any]
    project_uid: str
    document_revision: str
    candidate: Mapping[str, Any]
    allowed_authoring_ids: tuple[str, ...]
    max_nodes: int
    max_connections: int
    max_repairs: int
    max_resource_refs: int
    authorized_resources: tuple[BrainAuthoringAuthorizedResourceGrant, ...]
    resource_ref_to_provider: Mapping[str, tuple[str, str, str]] = field(repr=False, compare=False)
    hidden_resource_node_ids: tuple[str, ...] = field(repr=False, compare=False)
    resource_binding_edge_ids: Mapping[tuple[str, str, str], str] = field(repr=False, compare=False)
    project: BlueprintV2Project = field(repr=False, compare=False)
    schema: str = EXISTING_SKILL_EDIT_SCHEMA
    contract: str = EXISTING_SKILL_EDIT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "blueprint_path": self.blueprint_path,
            "executable_identity": deepcopy(dict(self.executable_identity)),
            "project_uid": self.project_uid,
            "document_revision": self.document_revision,
            "candidate": deepcopy(dict(self.candidate)),
            "allowed_authoring_ids": list(self.allowed_authoring_ids),
            "authoring_projection_limits": {
                "max_nodes": int(self.max_nodes),
                "max_connections": int(self.max_connections),
                "repair_rounds": int(self.max_repairs),
                "max_resource_refs": int(self.max_resource_refs),
            },
            "authorized_resources": [item.safe_dict() for item in self.authorized_resources],
            "resource_provider_identity_exposed_to_brain": False,
            "resource_binding_internal_edge_identity_exposed_to_brain": False,
            "normal_saved_blueprint": True,
            "source_path_exposed_to_brain": False,
            "internal_object_ids_exposed_to_brain": False,
            "runtime_plan_generated": False,
            "runner_invoked": False,
        }


@dataclass(frozen=True, slots=True)
class ExistingSkillEditArtifact:
    blueprint_path: str
    identity_before_edit: Mapping[str, Any]
    identity_after_edit: Mapping[str, Any]
    project_uid: str
    typed_edit: BrainAuthoringExistingSkillTypedEditResult
    preserved_non_graph_payload: bool
    standard_validation_ok: bool
    standard_compile_preview_ok: bool
    source_run_id: str = ""
    review_required: bool = False
    schema: str = EXISTING_SKILL_EDIT_SCHEMA
    contract: str = EXISTING_SKILL_EDIT_CONTRACT

    @property
    def ok(self) -> bool:
        return bool(
            self.typed_edit.ok
            and self.preserved_non_graph_payload
            and self.standard_validation_ok
            and self.standard_compile_preview_ok
            and dict(self.identity_before_edit) != dict(self.identity_after_edit)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "blueprint_path": self.blueprint_path,
            "identity_before_edit": deepcopy(dict(self.identity_before_edit)),
            "identity_after_edit": deepcopy(dict(self.identity_after_edit)),
            "project_uid": self.project_uid,
            "typed_edit": self.typed_edit.to_dict(),
            "preserved_non_graph_payload": bool(self.preserved_non_graph_payload),
            "standard_validation_ok": bool(self.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.standard_compile_preview_ok),
            "source_run_id": self.source_run_id,
            "review_required": self.review_required,
            "normal_blueprint_serializer": True,
            "same_logical_project_identity": True,
            "brain_blueprint_mutation_authority": False,
            "brain_runtime_plan_authority": False,
            "brain_runner_authority": False,
            "brain_input_authority": False,
            "brain_shell_authority": False,
            "backend_graph_planner": False,
        }


@dataclass(frozen=True, slots=True)
class ExistingSkillCanonicalReuse:
    artifact: ExistingSkillEditArtifact
    run_id: str
    receipt: Mapping[str, Any]
    result_summary: Mapping[str, Any]
    identity_before_run: Mapping[str, Any]
    identity_after_run: Mapping[str, Any]
    canonical_product_service: bool
    standard_compiler: bool
    unique_runner: bool
    second_runner: bool
    direct_runner_fallback: bool
    runner_started: bool
    candidate_review_ref: str = ""
    schema: str = EXISTING_SKILL_CANONICAL_REUSE_SCHEMA
    contract: str = EXISTING_SKILL_EDIT_CONTRACT

    @property
    def ok(self) -> bool:
        return bool(
            self.artifact.ok
            and self.canonical_product_service
            and self.standard_compiler
            and self.unique_runner
            and not self.second_runner
            and not self.direct_runner_fallback
            and self.runner_started
            and bool(self.receipt.get("ok", False))
            and bool(self.result_summary.get("ok", False))
            and dict(self.identity_before_run) == dict(self.identity_after_run)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "run_id": self.run_id,
            "receipt": deepcopy(dict(self.receipt)),
            "result_summary": deepcopy(dict(self.result_summary)),
            "identity_before_run": deepcopy(dict(self.identity_before_run)),
            "identity_after_run": deepcopy(dict(self.identity_after_run)),
            "canonical_product_service": bool(self.canonical_product_service),
            "standard_compiler": bool(self.standard_compiler),
            "unique_runner": bool(self.unique_runner),
            "second_runner": bool(self.second_runner),
            "direct_runner_fallback": bool(self.direct_runner_fallback),
            "runner_started": bool(self.runner_started),
            "candidate_review_ref": self.candidate_review_ref,
            "brain_provider_invoked_for_reuse": False,
            "saved_blueprint_is_execution_source": True,
        }


def load_existing_saved_skill_for_brain_edit(
    path_value: str | Path,
    registry: NodeRegistry,
    *,
    allowed_authoring_ids: tuple[str, ...],
    max_nodes: int = 16,
    max_connections: int = 32,
    max_repairs: int = 1,
    allow_resource_bindings: bool = False,
    max_resource_refs: int = 0,
) -> ExistingSkillEditSnapshot:
    path = Path(path_value).expanduser().resolve(strict=True)
    if not allowed_authoring_ids:
        raise ExistingSkillEditError("EBA2_ALLOWED_AUTHORING_IDS_REQUIRED")
    identity = capture_saved_blueprint_executable_identity(path)
    revision = _document_revision(identity)
    project = load_blueprint_v2(path)
    resource_context = _validate_existing_skill_shape(
        project,
        registry,
        allowed_authoring_ids=tuple(allowed_authoring_ids),
        document_revision=revision,
        allow_resource_bindings=bool(allow_resource_bindings),
    )
    try:
        uid = require_project_uid(project)
    except Exception as exc:
        raise ExistingSkillEditError(
            "EBA2_PROJECT_EDITING_IDENTITY_REQUIRED",
            type(exc).__name__,
        ) from exc

    validation = validate_blueprint_authoring_document(project, registry, source_path=path)
    if not validation.ok:
        raise ExistingSkillEditError(
            "EBA2_SOURCE_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(project, registry, source_path=path)
    except BlueprintAuthoringCompileError as exc:
        raise ExistingSkillEditError("EBA2_SOURCE_STANDARD_COMPILE_FAILED", str(exc)) from exc

    stable_max_nodes = int(max_nodes)
    stable_max_connections = int(max_connections)
    stable_max_repairs = int(max_repairs)
    stable_max_resource_refs = int(max_resource_refs)
    if not (1 <= stable_max_nodes <= 16):
        raise ExistingSkillEditError("EBA2_MAX_NODES_INVALID", str(stable_max_nodes))
    if not (0 <= stable_max_connections <= 32):
        raise ExistingSkillEditError("EBA2_MAX_CONNECTIONS_INVALID", str(stable_max_connections))
    if not (1 <= stable_max_repairs <= 3):
        raise ExistingSkillEditError("EBA2_MAX_REPAIRS_INVALID", str(stable_max_repairs))
    if not (0 <= stable_max_resource_refs <= 16):
        raise ExistingSkillEditError("EBA3_MAX_RESOURCE_REFS_INVALID", str(stable_max_resource_refs))
    if not allow_resource_bindings and stable_max_resource_refs != 0:
        raise ExistingSkillEditError("EBA3_RESOURCE_BUDGET_WITHOUT_RESOURCE_MODE")
    projection = build_safe_brain_authoring_projection(
        registry,
        allowed_authoring_ids=tuple(allowed_authoring_ids),
        document_revision=revision,
        max_nodes=stable_max_nodes,
        max_connections=stable_max_connections,
        authorized_resources=resource_context.grants,
        max_resource_refs=stable_max_resource_refs,
        max_repairs=stable_max_repairs,
    )
    candidate = _candidate_from_project(
        project,
        projection=projection,
        resource_context=resource_context,
    )
    if len(candidate["nodes"]) > stable_max_nodes or len(candidate["connections"]) > stable_max_connections:
        raise ExistingSkillEditError("EBA2_EXISTING_SKILL_EXCEEDS_EDIT_BUDGET")
    if len(candidate["resource_refs"]) > stable_max_resource_refs:
        raise ExistingSkillEditError(
            "EBA3_EXISTING_RESOURCE_BINDINGS_EXCEED_EDIT_BUDGET",
            f"{len(candidate['resource_refs'])}>{stable_max_resource_refs}",
        )

    return ExistingSkillEditSnapshot(
        blueprint_path=str(path),
        executable_identity=identity,
        project_uid=uid,
        document_revision=revision,
        candidate=candidate,
        allowed_authoring_ids=tuple(allowed_authoring_ids),
        max_nodes=stable_max_nodes,
        max_connections=stable_max_connections,
        max_repairs=stable_max_repairs,
        max_resource_refs=stable_max_resource_refs,
        authorized_resources=tuple(resource_context.grants),
        resource_ref_to_provider=deepcopy(dict(resource_context.ref_to_provider)),
        hidden_resource_node_ids=tuple(resource_context.provider_node_ids),
        resource_binding_edge_ids=deepcopy(dict(resource_context.binding_edge_ids)),
        project=deepcopy(project),
    )


def _project_from_revised_candidate(
    snapshot: ExistingSkillEditSnapshot,
    revised_candidate: Mapping[str, Any],
    registry: NodeRegistry,
) -> BlueprintV2Project:
    candidate = deepcopy(dict(revised_candidate))
    project = deepcopy(snapshot.project)
    old_nodes = {node.id: node for node in project.nodes}
    old_edges = {edge.id: edge for edge in project.edges}
    hidden_resource_nodes = set(snapshot.hidden_resource_node_ids)
    max_x = max((float(node.position.x) for node in project.nodes), default=0.0)

    visible_nodes: list[BlueprintV2Node] = []
    visible_by_id: dict[str, BlueprintV2Node] = {}
    added_index = 0
    for row in candidate.get("nodes", []):
        object_id = str(row.get("object_id") or "")
        authoring_id = str(row.get("authoring_id") or "")
        if object_id in hidden_resource_nodes:
            raise ExistingSkillEditError("EBA3_HIDDEN_RESOURCE_NODE_ID_COLLISION", object_id)
        params = deepcopy(row.get("params") or {})
        existing = old_nodes.get(object_id)
        if existing is not None:
            if existing.spec != authoring_id:
                raise ExistingSkillEditError(
                    "EBA2_EXISTING_NODE_TYPE_DRIFT",
                    f"{object_id}:{existing.spec}->{authoring_id}",
                )
            node = deepcopy(existing)
            node.params.update(params)
        else:
            added_index += 1
            spec = registry.get(authoring_id)
            node = BlueprintV2Node(
                id=object_id,
                spec=authoring_id,
                title=spec.label,
                params=params,
            )
            node.position.x = max_x + float(320 * added_index)
            node.position.y = 0.0
            node.note = "EBA2 Brain-authored typed edit added node"
        visible_nodes.append(node)
        visible_by_id[object_id] = node

    # Preserve hidden resource-provider nodes exactly and preserve the relative
    # order of every surviving existing node. Newly added visible nodes append.
    ordered_nodes: list[BlueprintV2Node] = []
    emitted_nodes: set[str] = set()
    for existing in project.nodes:
        if existing.id in hidden_resource_nodes:
            ordered_nodes.append(deepcopy(existing))
            emitted_nodes.add(existing.id)
        elif existing.id in visible_by_id:
            ordered_nodes.append(deepcopy(visible_by_id[existing.id]))
            emitted_nodes.add(existing.id)
    for node in visible_nodes:
        if node.id not in emitted_nodes:
            ordered_nodes.append(deepcopy(node))
            emitted_nodes.add(node.id)

    candidate_edges: list[BlueprintV2Edge] = []
    for row in candidate.get("connections", []):
        edge_id = str(row.get("edge_id") or "")
        existing = old_edges.get(edge_id)
        if existing is not None:
            if existing.src_node in hidden_resource_nodes or existing.dst_node in hidden_resource_nodes:
                raise ExistingSkillEditError("EBA3_HIDDEN_RESOURCE_EDGE_ID_COLLISION", edge_id)
            edge = deepcopy(existing)
            expected = (
                str(row.get("kind") or ""),
                str(row.get("src_object_id") or ""),
                str(row.get("src_port") or ""),
                str(row.get("dst_object_id") or ""),
                str(row.get("dst_port") or ""),
            )
            actual = (
                str(edge.kind or ""),
                edge.src_node,
                edge.src_port,
                edge.dst_node,
                edge.dst_port,
            )
            if actual != expected:
                raise ExistingSkillEditError(
                    "EBA2_EXISTING_EDGE_MUTATION_REQUIRES_REMOVE_ADD",
                    edge_id,
                )
        else:
            edge = BlueprintV2Edge(
                id=edge_id,
                kind=str(row.get("kind") or "exec"),
                src_node=str(row.get("src_object_id") or ""),
                src_port=str(row.get("src_port") or ""),
                dst_node=str(row.get("dst_object_id") or ""),
                dst_port=str(row.get("dst_port") or ""),
                note="EBA2 Brain-authored typed edit added edge",
            )
        candidate_edges.append(edge)

    used_edge_ids = set(old_edges)
    used_edge_ids.update(edge.id for edge in candidate_edges)

    def allocate_resource_edge_id() -> str:
        index = 1
        while True:
            edge_id = f"koyori_resource_edge_{index}"
            if edge_id not in used_edge_ids:
                used_edge_ids.add(edge_id)
                return edge_id
            index += 1

    resource_edges: list[BlueprintV2Edge] = []
    seen_resource_bindings: set[tuple[str, str, str]] = set()
    for row in candidate.get("resource_refs", []):
        ref_id = str(row.get("ref_id") or "")
        dst_node = str(row.get("dst_object_id") or "")
        dst_port = str(row.get("dst_port") or "")
        provider = snapshot.resource_ref_to_provider.get(ref_id)
        if provider is None:
            raise ExistingSkillEditError("EBA3_RESOURCE_REF_NOT_PRODUCT_OWNED", ref_id)
        if dst_node not in visible_by_id:
            raise ExistingSkillEditError("EBA3_RESOURCE_BINDING_DST_NODE_UNKNOWN", dst_node)
        key = (ref_id, dst_node, dst_port)
        if key in seen_resource_bindings:
            raise ExistingSkillEditError("EBA3_RESOURCE_BINDING_DUPLICATE", repr(key))
        seen_resource_bindings.add(key)
        existing_edge_id = snapshot.resource_binding_edge_ids.get(key, "")
        if existing_edge_id:
            edge = deepcopy(old_edges[existing_edge_id])
        else:
            provider_node_id, provider_port, _resource_type = provider
            edge = BlueprintV2Edge(
                id=allocate_resource_edge_id(),
                kind="resource",
                src_node=provider_node_id,
                src_port=provider_port,
                dst_node=dst_node,
                dst_port=dst_port,
                note="EBA3 product-owned opaque resource binding",
            )
        resource_edges.append(edge)

    all_edges_by_id: dict[str, BlueprintV2Edge] = {}
    for edge in [*candidate_edges, *resource_edges]:
        if edge.id in all_edges_by_id:
            raise ExistingSkillEditError("EBA3_EDGE_ID_COLLISION_AFTER_RESOURCE_MERGE", edge.id)
        all_edges_by_id[edge.id] = edge

    ordered_edges: list[BlueprintV2Edge] = []
    emitted_edges: set[str] = set()
    for existing in project.edges:
        edge = all_edges_by_id.get(existing.id)
        if edge is not None:
            ordered_edges.append(deepcopy(edge))
            emitted_edges.add(edge.id)
    for edge in [*candidate_edges, *resource_edges]:
        if edge.id not in emitted_edges:
            ordered_edges.append(deepcopy(edge))
            emitted_edges.add(edge.id)

    project.nodes = ordered_nodes
    project.edges = ordered_edges
    project.entry_node = str(candidate.get("entry_object_id") or "")
    return project


def project_existing_skill_failure_for_brain(
    snapshot: ExistingSkillEditSnapshot,
    outcome: CanonicalApplicationRunOutcome,
    *,
    evidence_owner: Any,
) -> BrainAuthoringDiagnostic:
    """Project owner-validated failure facts, never runtime objects or raw paths.

    The original error remains in the Canonical Receipt; the Brain receives its
    code/hash and opaque node handles from the existing Typed Edit ABI.
    """
    receipt = evidence_owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    verify_current_saved_blueprint_executable_identity(snapshot.blueprint_path, snapshot.executable_identity)
    if (Path(receipt["source_blueprint_path"]).resolve() != Path(snapshot.blueprint_path)
            or receipt["source_blueprint_sha256"] != snapshot.executable_identity["blueprint_sha256"]):
        raise ExistingSkillEditError("EXISTING_SKILL_FAILURE_SOURCE_MISMATCH")
    truth = terminal_receipt_truth(receipt)
    if not truth["canonical_terminal"]:
        raise ExistingSkillEditError("EXISTING_SKILL_FAILURE_TERMINAL_REQUIRED")
    if truth["run_state"] in {"cancelled", "stopped"}:
        raise ExistingSkillEditError("EXISTING_SKILL_INTERRUPTION_NOT_QUALITY_FAILURE")
    if truth["execution_succeeded"] and truth["effect_state"] != "REJECTED":
        raise ExistingSkillEditError("EXISTING_SKILL_FAILURE_REQUIRED")
    refs = _typed_edit_reference_context(dict(snapshot.candidate))["object_id_to_existing_ref"]
    failed_nodes = [refs[row.node_id] for row in outcome.result.trace
        if row.node_id in refs and row.outcome in {"failure", "failed", "timeout"}]
    node_failures = [{"node": refs[row.node_id], "outcome": row.outcome,
        "original_detail_ref": "sha256:" + sha256(row.detail.encode()).hexdigest(),
        "provenance_ref": "sha256:" + sha256(_canonical_json(row.provenance).encode()).hexdigest()}
        for row in outcome.result.trace
        if row.node_id in refs and row.outcome in {"failure", "failed", "timeout"}]
    effects = []
    for node_id, dispatch in outcome.result.goal_dispatch_results.items():
        item = dispatch.get("dispatch_receipt") or {}
        semantic = (item.get("payload") or {}).get("semantic_action_result") or {}
        proof = semantic.get("causal_verification") or {}
        qualified = (semantic.get("input_ok") is True and semantic.get("input_clean") is True
            and causal_verdict_matches(proof, run_id=outcome.run_id, action_id=item.get("dispatch_id", "")))
        effects.append({"node": refs.get(node_id, ""),
            "receipt_ref": "sha256:" + sha256(_canonical_json(item).encode()).hexdigest(),
            "executor_invoked": dispatch.get("executor_invoked"),
            "input_ok": semantic.get("input_ok"), "input_clean": semantic.get("input_clean"),
            "effect_state": proof["outcome"] if qualified else "UNKNOWN",
            "before_satisfied": proof.get("before_satisfied") if qualified else None,
            "after_satisfied": proof.get("after_satisfied") if qualified else None})
    error = str(receipt.get("error") or "")
    code = error.split(";", 1)[0].split(":", 1)[0]
    terminal_proof = (receipt.get("semantic_verification") or {}).get("causal_verification") or {}
    return project_authoring_semantic_diagnostic_for_brain(
        code="EXISTING_SKILL_CANONICAL_RUN_FAILURE", document_revision=snapshot.document_revision,
        message="Diagnose the recorded failure; propose a bounded edit, never reinterpret unknown effects as failure or retry authority.",
        node=failed_nodes[-1] if failed_nodes else "",
        evidence={"run_id": outcome.run_id, "project_uid": snapshot.project_uid,
            "source_revision": snapshot.document_revision,
            "source_blueprint_sha256": receipt["source_blueprint_sha256"],
            "goal_revision_ref": "sha256:" + sha256(_canonical_json(snapshot.project.meta.get("goal_revision")).encode()).hexdigest(),
            "terminal_truth": truth, "failed_nodes": failed_nodes, "node_failures": node_failures, "effects": effects,
            "terminal_effect": {"effect_state": truth["effect_state"],
                "before_satisfied": terminal_proof.get("before_satisfied"),
                "after_satisfied": terminal_proof.get("after_satisfied"),
                "values_observed": terminal_proof.get("values_observed")},
            "terminal_effect_ref": "sha256:" + sha256(_canonical_json(receipt.get("semantic_verification", {})).encode()).hexdigest(),
            "error_code": code if re.fullmatch(r"[A-Z][A-Z_0-9]+", code) else "UNCLASSIFIED_RUNTIME_ERROR",
            "original_error_ref": "sha256:" + sha256(error.encode()).hexdigest(),
            "resources_and_permissions_preserved": True, "automatic_retry_authorized": False,
            "candidate_requires_review": True})


def edit_existing_saved_skill(
    snapshot: ExistingSkillEditSnapshot,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    goal_text: str,
    locale: str,
    provider_id: str,
    model_id: str,
    provider_timeout_ms: int = 30_000,
    max_repairs: int = 1,
    failure_run: CanonicalApplicationRunOutcome | None = None,
    evidence_owner: Any = None,
    candidate_path: str | Path | None = None,
) -> ExistingSkillEditArtifact:
    path = Path(snapshot.blueprint_path).expanduser().resolve(strict=True)
    verify_current_saved_blueprint_executable_identity(path, snapshot.executable_identity)
    target = Path(candidate_path).expanduser().resolve() if candidate_path is not None else path
    if failure_run is not None and target == path:
        raise ExistingSkillEditError("EXISTING_SKILL_FAILURE_REQUIRES_SEPARATE_CANDIDATE")
    if target != path and (target.exists() or target.parent != path.parent):
        raise ExistingSkillEditError("EXISTING_SKILL_CANDIDATE_REQUIRES_NEW_SIBLING_PATH")

    stable_max_repairs = int(max_repairs)
    if not (1 <= stable_max_repairs <= 3):
        raise ExistingSkillEditError("EBA2_MAX_REPAIRS_INVALID", str(stable_max_repairs))
    if stable_max_repairs != int(snapshot.max_repairs):
        raise ExistingSkillEditError(
            "EBA2_AUTHORING_PROJECTION_BUDGET_MISMATCH",
            f"snapshot_repair_rounds={snapshot.max_repairs},requested_repair_rounds={stable_max_repairs}",
        )

    request = BrainAuthoringCycleRequest(
        goal_text=str(goal_text or ""),
        locale=str(locale or ""),
        project_name=snapshot.project.name,
        target_blueprint_path=path,
        provider_id=str(provider_id or ""),
        model_id=str(model_id or ""),
        allowed_authoring_ids=tuple(snapshot.allowed_authoring_ids),
        document_revision=snapshot.document_revision,
        provider_timeout_ms=int(provider_timeout_ms),
        max_nodes=int(snapshot.max_nodes),
        max_connections=int(snapshot.max_connections),
        max_repairs=stable_max_repairs,
        max_resource_refs=int(snapshot.max_resource_refs),
    )
    diagnostic = project_authoring_semantic_diagnostic_for_brain(
        code="EBA2_EXISTING_SKILL_EDIT_REQUEST",
        message=(
            "Apply the user-requested improvement to this existing Saved Blueprint skill "
            "using the smallest typed edit delta while preserving already-valid structure."
        ),
        document_revision=snapshot.document_revision,
        evidence={
            "existing_saved_skill": True,
            "minimal_typed_delta_required": True,
            "preserve_valid_structure": True,
            "backend_graph_repair": False,
        },
    )
    if failure_run is not None:
        diagnostic = project_existing_skill_failure_for_brain(snapshot, failure_run, evidence_owner=evidence_owner)
    typed = run_bounded_brain_existing_skill_typed_edit(
        request,
        registry,
        provider=provider,
        current_candidate=deepcopy(dict(snapshot.candidate)),
        diagnostic=diagnostic,
        repair_index=1,
        revision_budget_remaining=stable_max_repairs,
        authorized_resources=tuple(snapshot.authorized_resources),
        reserved_object_ids=tuple(snapshot.hidden_resource_node_ids),
        reserved_edge_ids=tuple(snapshot.resource_binding_edge_ids.values()),
    )
    if not typed.ok:
        raise ExistingSkillEditError(
            typed.error_code or "EBA2_TYPED_EDIT_FAILED",
            typed.detail or typed.terminal_reason,
        )

    revised_project = _project_from_revised_candidate(
        snapshot,
        typed.revised_candidate,
        registry,
    )
    if require_project_uid(revised_project) != snapshot.project_uid:
        raise ExistingSkillEditError("EBA2_PROJECT_IDENTITY_CHANGED")
    preserved_non_graph = (
        _canonical_json(_non_graph_payload(revised_project))
        == _canonical_json(_non_graph_payload(snapshot.project))
    )
    if not preserved_non_graph:
        raise ExistingSkillEditError("EBA2_NON_GRAPH_PAYLOAD_CHANGED")

    validation = validate_blueprint_authoring_document(
        revised_project,
        registry,
        source_path=target,
    )
    if not validation.ok:
        raise ExistingSkillEditError(
            "EBA2_EDITED_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(revised_project, registry, source_path=target)
    except BlueprintAuthoringCompileError as exc:
        raise ExistingSkillEditError("EBA2_EDITED_STANDARD_COMPILE_FAILED", str(exc)) from exc

    # Serialize to a sibling staging file first.  The Brain never receives this
    # path; product-owned optimistic concurrency rechecks the source immediately
    # before the atomic replacement.
    staging = target.with_name(target.name + ".koyori-eba2.tmp")
    if staging.exists():
        raise ExistingSkillEditError("EBA2_STAGING_FILE_ALREADY_EXISTS", staging.name)
    try:
        verify_current_saved_blueprint_executable_identity(path, snapshot.executable_identity)
        save_blueprint_v2(revised_project, staging)
        reopened = load_blueprint_v2(staging)
        staged_validation = validate_blueprint_authoring_document(
            reopened,
            registry,
            source_path=target,
        )
        if not staged_validation.ok:
            raise ExistingSkillEditError(
                "EBA2_REOPEN_STANDARD_VALIDATION_FAILED",
                "; ".join(staged_validation.errors[:30]),
            )
        try:
            compile_blueprint_authoring_preview(reopened, registry, source_path=target)
        except BlueprintAuthoringCompileError as exc:
            raise ExistingSkillEditError("EBA2_REOPEN_STANDARD_COMPILE_FAILED", str(exc)) from exc
        if require_project_uid(reopened) != snapshot.project_uid:
            raise ExistingSkillEditError("EBA2_REOPEN_PROJECT_IDENTITY_CHANGED")
        verify_current_saved_blueprint_executable_identity(path, snapshot.executable_identity)
        if target != path and target.exists():
            raise ExistingSkillEditError("EXISTING_SKILL_CANDIDATE_ALREADY_EXISTS")
        staging.replace(target)
    finally:
        if staging.exists():
            staging.unlink()

    identity_after = capture_saved_blueprint_executable_identity(target)
    if dict(identity_after) == dict(snapshot.executable_identity):
        raise ExistingSkillEditError("EBA2_EDIT_PRODUCED_NO_SAVED_IDENTITY_CHANGE")

    final_project = load_blueprint_v2(target)
    final_validation = validate_blueprint_authoring_document(
        final_project,
        registry,
        source_path=target,
    )
    if not final_validation.ok:
        raise ExistingSkillEditError(
            "EBA2_FINAL_STANDARD_VALIDATION_FAILED",
            "; ".join(final_validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(final_project, registry, source_path=target)
    except BlueprintAuthoringCompileError as exc:
        raise ExistingSkillEditError("EBA2_FINAL_STANDARD_COMPILE_FAILED", str(exc)) from exc
    if require_project_uid(final_project) != snapshot.project_uid:
        raise ExistingSkillEditError("EBA2_FINAL_PROJECT_IDENTITY_CHANGED")

    return ExistingSkillEditArtifact(
        blueprint_path=str(target),
        identity_before_edit=deepcopy(dict(snapshot.executable_identity)),
        identity_after_edit=identity_after,
        project_uid=snapshot.project_uid,
        typed_edit=typed,
        preserved_non_graph_payload=preserved_non_graph,
        standard_validation_ok=True,
        standard_compile_preview_ok=True,
        source_run_id=failure_run.run_id if failure_run is not None else "",
        review_required=target != path,
    )


def _result_summary(result: Any | None) -> dict[str, Any]:
    if result is None:
        return {
            "ok": False,
            "run_state": "",
            "error": "EBA2_CANONICAL_RESULT_MISSING",
            "visited": [],
            "trace_count": 0,
            "log_lines": [],
        }
    return {
        "ok": bool(getattr(result, "ok", False)),
        "run_state": str(getattr(result, "run_state", "") or ""),
        "error": str(getattr(result, "error", "") or ""),
        "visited": list(getattr(result, "visited", []) or []),
        "trace_count": len(list(getattr(result, "trace", []) or [])),
        "log_lines": list(getattr(result, "log_lines", []) or []),
    }


def reserve_existing_saved_skill_reuse(
    artifact: ExistingSkillEditArtifact,
    *,
    application_service: CanonicalApplicationRunService | None = None,
    requested_run_id: str = "",
    source_surface: str = "existing_skill_iterative_reuse",
    self_check: bool = False,
    skip_wait: bool = True,
    candidate_review_ref: str = "",
    review_owner: Any = None,
):
    if not isinstance(artifact, ExistingSkillEditArtifact):
        raise TypeError("EBA2_EXISTING_SKILL_ARTIFACT_REQUIRED")
    if not artifact.ok:
        raise ExistingSkillEditError("EBA2_EXISTING_SKILL_ARTIFACT_NOT_ACCEPTED")
    admission = None
    if (artifact.review_required or Path(artifact.identity_before_edit["blueprint_path"]).resolve()
            != Path(artifact.blueprint_path).resolve()):
        from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
        if not isinstance(review_owner, ReviewedLearnedCapabilityAdmissionService):
            raise ExistingSkillEditError("EXISTING_SKILL_CANDIDATE_REVIEW_REQUIRED")
        admission = lambda: review_owner.revalidate_edit_test_review(candidate_review_ref, artifact)
        admission()

    path = Path(artifact.blueprint_path).expanduser().resolve(strict=True)
    verify_current_saved_blueprint_executable_identity(
        path,
        artifact.identity_after_edit,
    )
    service = application_service or CanonicalApplicationRunService()
    return service.reserve(
        CanonicalApplicationRunRequest(
            project_path=path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            requested_run_id=str(requested_run_id or ""),
            source_surface=str(source_surface or "existing_skill_iterative_reuse"),
            self_check=bool(self_check),
            skip_wait=bool(skip_wait),
            task_source={"candidate_review_ref": str(candidate_review_ref), "source_run_id": artifact.source_run_id},
            execution_admission_check=admission,
        )
    )


def execute_existing_saved_skill_canonically(
    artifact: ExistingSkillEditArtifact,
    *,
    application_service: CanonicalApplicationRunService | None = None,
    requested_run_id: str = "",
    source_surface: str = "existing_skill_iterative_reuse",
    self_check: bool = False,
    skip_wait: bool = True,
    candidate_review_ref: str = "",
    review_owner: Any = None,
    services: RuntimeServiceBundle | None = None,
) -> ExistingSkillCanonicalReuse:
    service = application_service or CanonicalApplicationRunService()
    ticket = reserve_existing_saved_skill_reuse(artifact, application_service=service,
        requested_run_id=requested_run_id, source_surface=source_surface, self_check=self_check,
        skip_wait=skip_wait, candidate_review_ref=candidate_review_ref, review_owner=review_owner)
    path = Path(artifact.blueprint_path).resolve()
    before = deepcopy(dict(artifact.identity_after_edit))
    outcome = service.execute(ticket, services=services)
    after = verify_current_saved_blueprint_executable_identity(
        path,
        artifact.identity_after_edit,
    )
    receipt = outcome.receipt.to_dict()
    if Path(receipt.get("source_blueprint_path", "")).resolve(strict=False) != path:
        raise ExistingSkillEditError("EBA2_CANONICAL_RECEIPT_SOURCE_PATH_MISMATCH")

    return ExistingSkillCanonicalReuse(
        artifact=artifact,
        run_id=str(outcome.run_id or ""),
        receipt=receipt,
        result_summary=_result_summary(outcome.result),
        identity_before_run=before,
        identity_after_run=after,
        canonical_product_service=bool(outcome.canonical_product_service),
        standard_compiler=bool(receipt.get("standard_compiler", False)),
        unique_runner=bool(outcome.unique_runner and receipt.get("unique_runner", False)),
        second_runner=bool(outcome.second_runner or receipt.get("second_runner", False)),
        direct_runner_fallback=bool(outcome.direct_runner_fallback),
        runner_started=bool(receipt.get("runner_started", False)),
        candidate_review_ref=str(candidate_review_ref),
    )


__all__ = [
    "EXISTING_SKILL_EDIT_SCHEMA",
    "EXISTING_SKILL_CANONICAL_REUSE_SCHEMA",
    "EXISTING_SKILL_EDIT_CONTRACT",
    "ExistingSkillEditError",
    "ExistingSkillEditSnapshot",
    "ExistingSkillEditArtifact",
    "ExistingSkillCanonicalReuse",
    "load_existing_saved_skill_for_brain_edit",
    "project_existing_skill_failure_for_brain",
    "edit_existing_saved_skill",
    "execute_existing_saved_skill_canonically",
    "reserve_existing_saved_skill_reuse",
]
