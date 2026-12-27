from __future__ import annotations

"""Phase 16A typed multi-stage composition foundation.

This module generalizes the already-sealed Phase 12B/12C authoring boundaries
without creating a second runtime path.  A caller supplies an already-typed
``goal_id`` plus explicit typed stage requirements and structural connections.
The service:

* builds one immutable capability catalog from the normal NodeSpec registry and
  explicitly supplied Saved Blueprint v2 capability assets;
* resolves every stage through the existing typed capability-discovery contract;
* preserves missing/invalid structural facts as typed ``CapabilityGap`` values;
* materializes only a complete proposal through the existing BlueprintDraft
  authoring service, standard validator/compiler preview and normal serializer.

NodeSpec selections represent atomic capabilities.  Saved Blueprint capability
selections are classified for diagnostics as learned behavior when their normal
Blueprint metadata contains Behavior Promotion/Reuse provenance, otherwise as a
normal reusable SubBlueprint capability.  That classification grants no extra
runtime authority.

Phase 16A intentionally stops before natural-language decomposition and before
bounded verified replanning.  It owns no Runner, RuntimePlan execution, input,
Provider, shell, Strategy Memory, or Behavior Learning write authority.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable

from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    MaterializedBlueprintDraft,
    materialize_blueprint_draft,
    save_materialized_blueprint_draft,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityCatalogSnapshot,
    CapabilityDescriptor,
    CapabilityDiscoveryResult,
    CapabilityGap,
    CapabilityQuery,
    CapabilityRequirement,
    CompositionProposal,
    CompositionSelection,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.port_compatibility import port_type_compatible


GENERALIZED_MULTI_STAGE_PLAN_SCHEMA = "generalized_multi_stage_composition_plan_v0_1"
GENERALIZED_MULTI_STAGE_RESULT_SCHEMA = "generalized_multi_stage_authoring_result_v0_1"
GENERALIZED_MULTI_STAGE_CONTRACT = (
    "typed_stage_requirements_explicit_saved_capability_catalog_existing_capability_discovery_"
    "typed_capability_gap_exact_structural_connection_validation_atomic_learned_behavior_"
    "subblueprint_reuse_normal_blueprintv2_materialization_standard_validation_compile_save_"
    "no_runtimeplan_execution_no_runner_no_direct_input_no_provider_no_shell_no_memory_write_v0_1"
)

SELECTION_ROLE_ATOMIC = "atomic_nodespec"
SELECTION_ROLE_LEARNED_BEHAVIOR = "learned_behavior"
SELECTION_ROLE_SUBBLUEPRINT = "subblueprint_capability"


class GeneralizedMultiStageAuthoringError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "GENERALIZED_MULTI_STAGE_AUTHORING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _stable_id(prefix: str, value: Any, *, length: int = 24) -> str:
    digest = sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}.{digest}"


@dataclass(frozen=True, slots=True)
class MultiStageCapabilityStage:
    stage_id: str
    requirement: CapabilityRequirement
    object_id: str
    title: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    x: float = 0.0
    y: float = 0.0

    def __post_init__(self) -> None:
        stage_id = _stable_text(self.stage_id)
        object_id = _stable_text(self.object_id)
        if not stage_id:
            raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_STAGE_ID_EMPTY")
        if not object_id:
            raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_OBJECT_ID_EMPTY", stage_id)
        if self.requirement.requirement_id != stage_id:
            raise GeneralizedMultiStageAuthoringError(
                "MULTI_STAGE_REQUIREMENT_ID_MISMATCH",
                f"stage={stage_id} requirement={self.requirement.requirement_id}",
            )
        names = [str(name) for name, _value in self.params]
        if len(names) != len(set(names)):
            raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_PARAM_DUPLICATE", stage_id)

    @classmethod
    def create(
        cls,
        stage_id: str,
        *,
        object_id: str,
        capability_id: str = "",
        required_tags: Iterable[str] = (),
        accepted_source_kinds: Iterable[str] = (),
        required_input_signatures: Iterable[str] = (),
        required_output_signatures: Iterable[str] = (),
        allowed_side_effect_policies: Iterable[str] = (),
        require_declared_side_effect: bool = False,
        require_runtime_mapping: bool = False,
        params: dict[str, Any] | Iterable[tuple[str, Any]] = (),
        title: str = "",
        x: float = 0.0,
        y: float = 0.0,
    ) -> "MultiStageCapabilityStage":
        stage_id = _stable_text(stage_id)
        return cls(
            stage_id=stage_id,
            requirement=CapabilityRequirement.create(
                stage_id,
                capability_id=capability_id,
                required_tags=required_tags,
                accepted_source_kinds=accepted_source_kinds,
                required_input_signatures=required_input_signatures,
                required_output_signatures=required_output_signatures,
                allowed_side_effect_policies=allowed_side_effect_policies,
                require_declared_side_effect=require_declared_side_effect,
                require_runtime_mapping=require_runtime_mapping,
            ),
            object_id=_stable_text(object_id),
            title=str(title or ""),
            params=tuple(sorted((str(k), deepcopy(v)) for k, v in dict(params or {}).items())),
            x=float(x),
            y=float(y),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "requirement": self.requirement.to_dict(),
            "object_id": self.object_id,
            "title": self.title,
            "params": {name: deepcopy(value) for name, value in self.params},
            "position": {"x": float(self.x), "y": float(self.y)},
        }


@dataclass(frozen=True, slots=True)
class MultiStageConnection:
    connection_id: str
    kind: str
    src_stage_id: str
    src_port: str
    dst_stage_id: str
    dst_port: str

    def __post_init__(self) -> None:
        if not _stable_text(self.connection_id):
            raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_CONNECTION_ID_EMPTY")
        if self.kind not in {"exec", "data", "resource"}:
            raise GeneralizedMultiStageAuthoringError(
                "MULTI_STAGE_CONNECTION_KIND_UNSUPPORTED", self.kind
            )
        for label, value in (
            ("src_stage_id", self.src_stage_id),
            ("src_port", self.src_port),
            ("dst_stage_id", self.dst_stage_id),
            ("dst_port", self.dst_port),
        ):
            if not _stable_text(value):
                raise GeneralizedMultiStageAuthoringError(
                    "MULTI_STAGE_CONNECTION_ENDPOINT_EMPTY", f"{self.connection_id}:{label}"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "kind": self.kind,
            "src_stage_id": self.src_stage_id,
            "src_port": self.src_port,
            "dst_stage_id": self.dst_stage_id,
            "dst_port": self.dst_port,
        }


@dataclass(frozen=True, slots=True)
class MultiStageSelectionFact:
    stage_id: str
    descriptor_id: str
    capability_id: str
    source_kind: str
    selection_role: str
    source_path: str = ""
    revision_or_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "descriptor_id": self.descriptor_id,
            "capability_id": self.capability_id,
            "source_kind": self.source_kind,
            "selection_role": self.selection_role,
            "source_path": self.source_path,
            "revision_or_hash": self.revision_or_hash,
        }


@dataclass(frozen=True, slots=True)
class GeneralizedMultiStageCompositionPlan:
    plan_id: str
    goal_id: str
    project_name: str
    entry_stage_id: str
    stages: tuple[MultiStageCapabilityStage, ...]
    connections: tuple[MultiStageConnection, ...]
    catalog: CapabilityCatalogSnapshot
    query: CapabilityQuery
    discovery: CapabilityDiscoveryResult
    proposal: CompositionProposal
    selections: tuple[MultiStageSelectionFact, ...]
    schema: str = GENERALIZED_MULTI_STAGE_PLAN_SCHEMA
    contract: str = GENERALIZED_MULTI_STAGE_CONTRACT

    @property
    def ready_for_materialization(self) -> bool:
        return bool(self.proposal.ready_for_blueprint_draft)

    @property
    def gaps(self) -> tuple[CapabilityGap, ...]:
        return tuple(self.proposal.gaps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "plan_id": self.plan_id,
            "goal_id": self.goal_id,
            "project_name": self.project_name,
            "entry_stage_id": self.entry_stage_id,
            "stages": [item.to_dict() for item in self.stages],
            "connections": [item.to_dict() for item in self.connections],
            "catalog_revision": self.catalog.catalog_revision,
            "query": self.query.to_dict(),
            "discovery": self.discovery.to_dict(),
            "proposal": self.proposal.to_dict(),
            "selections": [item.to_dict() for item in self.selections],
            "gaps": [item.to_dict() for item in self.gaps],
            "ready_for_materialization": self.ready_for_materialization,
            "natural_language_decomposition_performed": False,
            "bounded_replanning_performed": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "direct_input": False,
            "provider_authority": False,
            "shell_authority": False,
            "strategy_memory_write": False,
            "behavior_learning_write": False,
        }


@dataclass(slots=True)
class GeneralizedMultiStageAuthoringResult:
    plan: GeneralizedMultiStageCompositionPlan
    recipe: BlueprintDraftRecipe
    draft: MaterializedBlueprintDraft
    saved_path: Path
    schema: str = GENERALIZED_MULTI_STAGE_RESULT_SCHEMA
    contract: str = GENERALIZED_MULTI_STAGE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "plan": self.plan.to_dict(),
            "recipe": self.recipe.to_dict(),
            "draft": self.draft.to_dict(),
            "saved_path": self.saved_path.as_posix(),
            "normal_saved_blueprint_v2": True,
            "standard_validation_ok": bool(self.draft.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.draft.standard_compile_preview_ok),
            "runtime_plan_execution": False,
            "runner_created": False,
            "direct_input": False,
            "provider_authority": False,
            "shell_authority": False,
            "strategy_memory_write": False,
            "behavior_learning_write": False,
        }


def _descriptor_map(catalog: CapabilityCatalogSnapshot) -> dict[str, CapabilityDescriptor]:
    return {item.descriptor_id: item for item in catalog.descriptors}


def _selection_role(descriptor: CapabilityDescriptor) -> str:
    if descriptor.source_kind == SOURCE_NODE_SPEC:
        return SELECTION_ROLE_ATOMIC
    if descriptor.source_kind != SOURCE_PROJECT_CAPABILITY:
        raise GeneralizedMultiStageAuthoringError(
            "MULTI_STAGE_SELECTION_SOURCE_KIND_UNSUPPORTED", descriptor.source_kind
        )
    path = Path(descriptor.source_path).expanduser().resolve(strict=False)
    try:
        project = load_blueprint_v2(path)
    except Exception:
        return SELECTION_ROLE_SUBBLUEPRINT
    meta = dict(project.meta or {})
    if isinstance(meta.get("behavior_promotion"), dict) or isinstance(meta.get("behavior_reuse"), dict):
        return SELECTION_ROLE_LEARNED_BEHAVIOR
    return SELECTION_ROLE_SUBBLUEPRINT


def _connection_gaps(
    *,
    connections: tuple[MultiStageConnection, ...],
    stages: tuple[MultiStageCapabilityStage, ...],
    proposal: CompositionProposal,
    catalog: CapabilityCatalogSnapshot,
) -> tuple[CapabilityGap, ...]:
    stage_ids = {item.stage_id for item in stages}
    selections = {item.requirement_id: item for item in proposal.selections}
    descriptors = _descriptor_map(catalog)
    gaps: list[CapabilityGap] = []
    seen_ids: set[str] = set()
    incoming: dict[tuple[str, str], int] = {}

    for connection in connections:
        rid = f"connection:{connection.connection_id}"
        if connection.connection_id in seen_ids:
            gaps.append(CapabilityGap(rid, "CAPABILITY_GAP_CONNECTION_ID_DUPLICATE", connection.connection_id))
            continue
        seen_ids.add(connection.connection_id)
        if connection.src_stage_id not in stage_ids or connection.dst_stage_id not in stage_ids:
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_STAGE_UNKNOWN",
                    f"{connection.src_stage_id}->{connection.dst_stage_id}",
                )
            )
            continue
        src_sel = selections.get(connection.src_stage_id)
        dst_sel = selections.get(connection.dst_stage_id)
        # Discovery gaps already carry the authoritative missing-stage fact.
        if src_sel is None or dst_sel is None:
            continue
        src_desc = descriptors[src_sel.descriptor_id]
        dst_desc = descriptors[dst_sel.descriptor_id]
        src_port = next(
            (
                p for p in src_desc.ports
                if p.direction == "output" and p.port_id == connection.src_port
            ),
            None,
        )
        dst_port = next(
            (
                p for p in dst_desc.ports
                if p.direction == "input" and p.port_id == connection.dst_port
            ),
            None,
        )
        if src_port is None:
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_SOURCE_PORT_MISSING",
                    f"{connection.src_stage_id}.{connection.src_port}",
                )
            )
            continue
        if dst_port is None:
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_DESTINATION_PORT_MISSING",
                    f"{connection.dst_stage_id}.{connection.dst_port}",
                )
            )
            continue
        if src_port.edge_kind != connection.kind or dst_port.edge_kind != connection.kind:
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_KIND_MISMATCH",
                    f"requested={connection.kind} actual={src_port.edge_kind}->{dst_port.edge_kind}",
                )
            )
            continue
        if not port_type_compatible(src_port.port_type, dst_port.port_type):
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_TYPE_MISMATCH",
                    f"{src_port.port_type}->{dst_port.port_type}",
                )
            )
            continue
        key = (connection.dst_stage_id, connection.dst_port)
        incoming[key] = incoming.get(key, 0) + 1
        if incoming[key] > 1 and not dst_port.multiple and connection.kind != "exec":
            gaps.append(
                CapabilityGap(
                    rid,
                    "CAPABILITY_GAP_CONNECTION_CARDINALITY_EXCEEDED",
                    f"{connection.dst_stage_id}.{connection.dst_port}",
                )
            )

    return tuple(gaps)


def _required_input_binding_gaps(
    *,
    entry_stage_id: str,
    connections: tuple[MultiStageConnection, ...],
    stages: tuple[MultiStageCapabilityStage, ...],
    proposal: CompositionProposal,
    catalog: CapabilityCatalogSnapshot,
) -> tuple[CapabilityGap, ...]:
    """Reject selected capabilities whose required inputs have no authored source.

    Phase16 candidates may only author explicit stage-to-stage connections.  A
    required input that is not supplied by one of those connections cannot be
    assumed to appear at runtime.  The sole exception is an exec input on the
    declared entry stage: graph entry itself is the control-flow source.

    This is intentionally an authoring/composition guard, not a Runner special
    case.  It prevents a structurally compilable but context-incomplete node from
    reaching the canonical execution boundary and failing only after dispatch.
    """

    selections = {item.requirement_id: item for item in proposal.selections}
    descriptors = _descriptor_map(catalog)
    incoming = {(item.dst_stage_id, item.dst_port) for item in connections}
    gaps: list[CapabilityGap] = []

    for stage in stages:
        selection = selections.get(stage.stage_id)
        if selection is None:
            continue
        descriptor = descriptors[selection.descriptor_id]
        for port in descriptor.ports:
            if port.direction != "input" or not port.required:
                continue
            if (stage.stage_id, port.port_id) in incoming:
                continue
            if stage.stage_id == entry_stage_id and port.edge_kind == "exec":
                continue
            gaps.append(
                CapabilityGap(
                    f"stage:{stage.stage_id}:input:{port.port_id}",
                    "CAPABILITY_GAP_REQUIRED_INPUT_UNBOUND",
                    (
                        f"{stage.stage_id}.{port.port_id} requires "
                        f"{port.edge_kind}:{port.port_type} but the composition has no incoming binding"
                    ),
                )
            )

    return tuple(gaps)


def plan_generalized_multi_stage_composition(
    goal_id: str,
    registry: NodeRegistry,
    *,
    project_name: str,
    entry_stage_id: str,
    stages: Iterable[MultiStageCapabilityStage],
    connections: Iterable[MultiStageConnection] = (),
    capability_blueprint_paths: Iterable[str | Path] = (),
    _catalog: CapabilityCatalogSnapshot | None = None,
) -> GeneralizedMultiStageCompositionPlan:
    """Create one immutable, authoring-only typed multi-stage composition plan."""

    goal_id = _stable_text(goal_id)
    project_name = _stable_text(project_name)
    entry_stage_id = _stable_text(entry_stage_id)
    stage_tuple = tuple(stages)
    connection_tuple = tuple(connections)
    if not goal_id:
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_GOAL_ID_EMPTY")
    if not project_name:
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_PROJECT_NAME_EMPTY")
    if not stage_tuple:
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_STAGES_EMPTY")
    stage_ids = [item.stage_id for item in stage_tuple]
    object_ids = [item.object_id for item in stage_tuple]
    if len(stage_ids) != len(set(stage_ids)):
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_STAGE_ID_DUPLICATE")
    if len(object_ids) != len(set(object_ids)):
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_OBJECT_ID_DUPLICATE")
    if entry_stage_id not in set(stage_ids):
        raise GeneralizedMultiStageAuthoringError("MULTI_STAGE_ENTRY_UNKNOWN", entry_stage_id)

    catalog = _catalog or build_capability_catalog_snapshot(
        registry,
        blueprint_paths=tuple(capability_blueprint_paths),
    )
    query_payload = {
        "goal_id": goal_id,
        "catalog_revision": catalog.catalog_revision,
        "requirements": [item.requirement.to_dict() for item in stage_tuple],
    }
    query = CapabilityQuery(
        query_id=_stable_id("multi_stage_query", query_payload, length=32),
        goal_id=goal_id,
        requirements=tuple(item.requirement for item in stage_tuple),
    )
    discovery = discover_capabilities(query, catalog)
    base_proposal = propose_composition(query, catalog, discovery)
    structural_gaps = _connection_gaps(
        connections=connection_tuple,
        stages=stage_tuple,
        proposal=base_proposal,
        catalog=catalog,
    ) + _required_input_binding_gaps(
        entry_stage_id=entry_stage_id,
        connections=connection_tuple,
        stages=stage_tuple,
        proposal=base_proposal,
        catalog=catalog,
    )
    proposal = base_proposal
    if structural_gaps:
        proposal_payload = {
            "query_id": query.query_id,
            "goal_id": goal_id,
            "catalog_revision": catalog.catalog_revision,
            "selections": [item.to_dict() for item in base_proposal.selections],
            "gaps": [item.to_dict() for item in tuple(base_proposal.gaps) + structural_gaps],
        }
        proposal = CompositionProposal(
            proposal_id=_stable_id("multi_stage_composition", proposal_payload, length=32),
            query_id=query.query_id,
            goal_id=goal_id,
            catalog_revision=catalog.catalog_revision,
            selections=tuple(base_proposal.selections),
            gaps=tuple(base_proposal.gaps) + structural_gaps,
        )

    descriptors = _descriptor_map(catalog)
    selection_facts = tuple(
        MultiStageSelectionFact(
            stage_id=selection.requirement_id,
            descriptor_id=selection.descriptor_id,
            capability_id=selection.capability_id,
            source_kind=selection.source_kind,
            selection_role=_selection_role(descriptors[selection.descriptor_id]),
            source_path=descriptors[selection.descriptor_id].source_path,
            revision_or_hash=descriptors[selection.descriptor_id].revision_or_hash,
        )
        for selection in proposal.selections
    )
    plan_payload = {
        "goal_id": goal_id,
        "project_name": project_name,
        "entry_stage_id": entry_stage_id,
        "stages": [item.to_dict() for item in stage_tuple],
        "connections": [item.to_dict() for item in connection_tuple],
        "catalog_revision": catalog.catalog_revision,
        "proposal_id": proposal.proposal_id,
    }
    return GeneralizedMultiStageCompositionPlan(
        plan_id=_stable_id("multi_stage_plan", plan_payload, length=32),
        goal_id=goal_id,
        project_name=project_name,
        entry_stage_id=entry_stage_id,
        stages=stage_tuple,
        connections=connection_tuple,
        catalog=catalog,
        query=query,
        discovery=discovery,
        proposal=proposal,
        selections=selection_facts,
    )


def materialize_generalized_multi_stage_blueprint(
    plan: GeneralizedMultiStageCompositionPlan,
    registry: NodeRegistry,
    *,
    target_path: str | Path,
    seed_blueprint_path: str | Path | None = None,
    semantic_closure: dict[str, Any] | None = None,
) -> GeneralizedMultiStageAuthoringResult:
    """Materialize a complete Phase16A plan as one normal Saved Blueprint v2."""

    if not plan.ready_for_materialization:
        first = plan.gaps[0] if plan.gaps else None
        raise GeneralizedMultiStageAuthoringError(
            "MULTI_STAGE_PLAN_HAS_CAPABILITY_GAPS",
            first.code if first is not None else "incomplete composition proposal",
        )
    recipe = BlueprintDraftRecipe(
        recipe_id=_stable_id(
            "multi_stage_recipe",
            {
                "plan_id": plan.plan_id,
                "objects": [item.to_dict() for item in plan.stages],
                "connections": [item.to_dict() for item in plan.connections],
            },
            length=32,
        ),
        project_name=plan.project_name,
        entry_requirement_id=plan.entry_stage_id,
        objects=tuple(
            BlueprintDraftObjectSpec.create(
                item.stage_id,
                item.object_id,
                title=item.title,
                params={name: deepcopy(value) for name, value in item.params},
                x=item.x,
                y=item.y,
            )
            for item in plan.stages
        ),
        edges=tuple(
            BlueprintDraftEdgeSpec(
                edge_id=item.connection_id,
                kind=item.kind,
                src_requirement_id=item.src_stage_id,
                src_port=item.src_port,
                dst_requirement_id=item.dst_stage_id,
                dst_port=item.dst_port,
            )
            for item in plan.connections
        ),
    )
    draft = materialize_blueprint_draft(
        plan.proposal,
        plan.catalog,
        recipe,
        registry,
        target_path=target_path,
        seed_blueprint_path=seed_blueprint_path,
    )
    draft.project.meta["generalized_multi_stage_authoring"] = {
        "schema": GENERALIZED_MULTI_STAGE_PLAN_SCHEMA,
        "contract": GENERALIZED_MULTI_STAGE_CONTRACT,
        "plan_id": plan.plan_id,
        "goal_id": plan.goal_id,
        "selection_roles": {item.stage_id: item.selection_role for item in plan.selections},
        "natural_language_decomposition_performed": False,
        "bounded_replanning_performed": False,
        "runtime_authority": False,
        "input_authority": False,
    }
    if semantic_closure is not None:
        draft.project.meta["semantic_composition_product_closure"] = semantic_closure
    saved = save_materialized_blueprint_draft(draft, registry)
    return GeneralizedMultiStageAuthoringResult(
        plan=plan,
        recipe=recipe,
        draft=draft,
        saved_path=saved,
    )


__all__ = [
    "GENERALIZED_MULTI_STAGE_PLAN_SCHEMA",
    "GENERALIZED_MULTI_STAGE_RESULT_SCHEMA",
    "GENERALIZED_MULTI_STAGE_CONTRACT",
    "SELECTION_ROLE_ATOMIC",
    "SELECTION_ROLE_LEARNED_BEHAVIOR",
    "SELECTION_ROLE_SUBBLUEPRINT",
    "GeneralizedMultiStageAuthoringError",
    "MultiStageCapabilityStage",
    "MultiStageConnection",
    "MultiStageSelectionFact",
    "GeneralizedMultiStageCompositionPlan",
    "GeneralizedMultiStageAuthoringResult",
    "plan_generalized_multi_stage_composition",
    "materialize_generalized_multi_stage_blueprint",
]
