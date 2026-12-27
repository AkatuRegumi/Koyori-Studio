from __future__ import annotations

"""DR2 source-neutral mapping from realization requirements to generic NodeSpec fragments.

The mapping layer consumes a DR1 :class:`ActionRealizationCandidate` and asks one
source-specific mapper to resolve observed primitive evidence against the existing,
authoring-visible NodeSpec/PortSpec/ParamSpec registry.

The output is deliberately only a *fragment draft*.  It is not a BlueprintDocument,
does not compile a RuntimePlan, does not invoke Runner/Capture/Input, and has no
Registry/admission authority.  DR3 is the first domain allowed to materialize a normal
Saved Blueprint draft from one fully-resolved mapping result.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Iterable, Mapping, Protocol

from automation_studio.action_realization import (
    ActionRealizationCandidate,
    ActionRealizationError,
)
from automation_studio.nodes.param_validation import validate_param_value
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import NodeSpec


ACTION_REALIZATION_PRIMITIVE_NODE_DRAFT_SCHEMA = "action_realization_primitive_node_draft_v0_1"
ACTION_REALIZATION_PRIMITIVE_CONNECTION_DRAFT_SCHEMA = (
    "action_realization_primitive_connection_draft_v0_1"
)
ACTION_REALIZATION_PRIMITIVE_FRAGMENT_SCHEMA = "action_realization_primitive_fragment_v0_1"
ACTION_REALIZATION_PRIMITIVE_MAPPING_SCHEMA = "action_realization_primitive_mapping_v0_1"
ACTION_REALIZATION_PRIMITIVE_MAPPING_RESULT_SCHEMA = (
    "action_realization_primitive_mapping_result_v0_1"
)
ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT = (
    "source_neutral_exact_evidence_consensus_authoring_visible_nodespec_portspec_paramspec_"
    "primitive_fragment_mapping_fail_closed_on_ambiguity_no_blueprint_materialization_no_"
    "runtimeplan_no_runner_no_capture_no_input_no_registry_or_admission_authority_v0_1"
)

MAPPING_STATUS_MAPPED = "mapped"
MAPPING_STATUS_UNMAPPED = "unmapped"
MAPPING_STATUS_AMBIGUOUS = "ambiguous"
_ALLOWED_MAPPING_STATUSES = frozenset(
    {MAPPING_STATUS_MAPPED, MAPPING_STATUS_UNMAPPED, MAPPING_STATUS_AMBIGUOUS}
)


class ActionRealizationPrimitiveMappingError(ActionRealizationError):
    pass


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value)).hexdigest()


def _text(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise ActionRealizationPrimitiveMappingError(code)
    text = value.strip()
    if not text or len(text) > 1024 or any(ord(ch) < 32 for ch in text):
        raise ActionRealizationPrimitiveMappingError(code)
    return text


def _json_object(value: Any, *, code: str, allow_empty: bool = False) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ActionRealizationPrimitiveMappingError(code)
    result = deepcopy(dict(value))
    if not allow_empty and not result:
        raise ActionRealizationPrimitiveMappingError(code)
    try:
        _canonical_json(result)
    except Exception as exc:  # pragma: no cover
        raise ActionRealizationPrimitiveMappingError(code, type(exc).__name__) from exc
    return result


def resolve_unique_nodespec(
    registry: NodeRegistry,
    *,
    runtime_op: str,
    required_capabilities: Iterable[str] = (),
) -> NodeSpec:
    """Resolve one active NodeSpec by generic runtime/capability semantics.

    DR2 intentionally does not resolve by graduation fixture, semantic action name,
    fixed key, window title, or screen coordinate.  If the current authoring registry
    exposes zero or multiple matching specs, mapping fails closed instead of silently
    picking one.
    """

    op = _text(runtime_op, code="DR2_NODESPEC_RUNTIME_OP_INVALID")
    required = frozenset(
        _text(item, code="DR2_NODESPEC_CAPABILITY_INVALID")
        for item in required_capabilities
    )
    matches = [
        spec
        for spec in registry.authoring_all()
        if spec.runtime is not None
        and str(spec.runtime.op or "") == op
        and required.issubset(set(spec.capabilities))
    ]
    if not matches:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_NODESPEC_MAPPING_UNAVAILABLE", f"op={op}"
        )
    if len(matches) != 1:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_NODESPEC_MAPPING_AMBIGUOUS",
            f"op={op}:matches={','.join(sorted(item.spec_id for item in matches))}",
        )
    return matches[0]


def validate_nodespec_params(spec: NodeSpec, params: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(params, Mapping):
        raise ActionRealizationPrimitiveMappingError("DR2_NODE_PARAMS_OBJECT_REQUIRED")
    payload = deepcopy(dict(params))
    declared = {param.name: param for param in spec.params}
    unknown = sorted(set(payload) - set(declared))
    if unknown:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_NODE_PARAM_UNDECLARED", f"{spec.spec_id}:{','.join(unknown)}"
        )
    diagnostics: list[str] = []
    for name, value in payload.items():
        diagnostics.extend(validate_param_value(declared[name], value))
    if diagnostics:
        raise ActionRealizationPrimitiveMappingError(
            "DR2_NODE_PARAM_VALUE_INVALID",
            f"{spec.spec_id}:{' | '.join(diagnostics)}",
        )
    return payload


@dataclass(frozen=True, slots=True)
class PrimitiveNodeDraft:
    local_id: str
    nodespec_id: str
    runtime_op: str
    params: dict[str, Any]
    evidence_refs: tuple[str, ...]
    schema: str = ACTION_REALIZATION_PRIMITIVE_NODE_DRAFT_SCHEMA
    contract: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "local_id": self.local_id,
            "nodespec_id": self.nodespec_id,
            "runtime_op": self.runtime_op,
            "params": deepcopy(self.params),
            "evidence_refs": list(self.evidence_refs),
            "blueprint_node_created": False,
            "runtime_plan_node_created": False,
            "input_dispatched": False,
        }


@dataclass(frozen=True, slots=True)
class PrimitiveConnectionDraft:
    source_local_id: str
    source_port: str
    target_local_id: str
    target_port: str
    port_layer: str
    port_type: str
    schema: str = ACTION_REALIZATION_PRIMITIVE_CONNECTION_DRAFT_SCHEMA
    contract: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "source_local_id": self.source_local_id,
            "source_port": self.source_port,
            "target_local_id": self.target_local_id,
            "target_port": self.target_port,
            "port_layer": self.port_layer,
            "port_type": self.port_type,
            "blueprint_connection_created": False,
        }


@dataclass(frozen=True, slots=True)
class PrimitiveFragmentDraft:
    fragment_id: str
    primitive_family: str
    nodes: tuple[PrimitiveNodeDraft, ...]
    connections: tuple[PrimitiveConnectionDraft, ...]
    entry_local_id: str
    entry_port: str
    success_local_id: str
    success_port: str
    evidence_summary: dict[str, Any]
    schema: str = ACTION_REALIZATION_PRIMITIVE_FRAGMENT_SCHEMA
    contract: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "fragment_id": self.fragment_id,
            "primitive_family": self.primitive_family,
            "nodes": [item.to_dict() for item in self.nodes],
            "connections": [item.to_dict() for item in self.connections],
            "entry": {"local_id": self.entry_local_id, "port": self.entry_port},
            "success": {"local_id": self.success_local_id, "port": self.success_port},
            "evidence_summary": deepcopy(self.evidence_summary),
            "normal_blueprint_fragment_draft_only": True,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "input_dispatched": False,
        }


@dataclass(frozen=True, slots=True)
class PrimitiveRequirementMapping:
    requirement_id: str
    mapping_status: str
    primitive_family: str
    evidence_refs: tuple[str, ...]
    fragment: PrimitiveFragmentDraft | None
    diagnostics: tuple[str, ...]
    provenance: dict[str, Any]
    schema: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_SCHEMA
    contract: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT

    def __post_init__(self) -> None:
        if self.mapping_status not in _ALLOWED_MAPPING_STATUSES:
            raise ActionRealizationPrimitiveMappingError("DR2_MAPPING_STATUS_INVALID")
        if self.mapping_status == MAPPING_STATUS_MAPPED and self.fragment is None:
            raise ActionRealizationPrimitiveMappingError("DR2_MAPPED_FRAGMENT_REQUIRED")
        if self.mapping_status != MAPPING_STATUS_MAPPED and self.fragment is not None:
            raise ActionRealizationPrimitiveMappingError("DR2_UNRESOLVED_FRAGMENT_MUST_BE_EMPTY")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "requirement_id": self.requirement_id,
            "mapping_status": self.mapping_status,
            "primitive_family": self.primitive_family,
            "evidence_refs": list(self.evidence_refs),
            "fragment": self.fragment.to_dict() if self.fragment is not None else None,
            "diagnostics": list(self.diagnostics),
            "provenance": deepcopy(self.provenance),
            "nodespec_selection_performed": self.mapping_status == MAPPING_STATUS_MAPPED,
            "param_mapping_performed": self.mapping_status == MAPPING_STATUS_MAPPED,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


class ActionRealizationPrimitiveMapper(Protocol):
    mapper_id: str
    source_kind: str

    def map_candidate(
        self,
        candidate: ActionRealizationCandidate,
        source_payload: Mapping[str, Any],
        *,
        registry: NodeRegistry,
    ) -> tuple[PrimitiveRequirementMapping, ...]:
        ...


@dataclass(frozen=True, slots=True)
class ActionRealizationPrimitiveMappingResult:
    mapper_id: str
    source_kind: str
    source_candidate_id: str
    mappings: tuple[PrimitiveRequirementMapping, ...]
    schema: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_RESULT_SCHEMA
    contract: str = ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        mapped_count = sum(item.mapping_status == MAPPING_STATUS_MAPPED for item in self.mappings)
        ambiguous_count = sum(item.mapping_status == MAPPING_STATUS_AMBIGUOUS for item in self.mappings)
        unmapped_count = sum(item.mapping_status == MAPPING_STATUS_UNMAPPED for item in self.mappings)
        # Multiple DR1 behavior signatures are alternatives, not sequential steps.
        # DR2 may describe each alternative, but it must not silently choose one.
        ready = (
            len(self.mappings) == 1
            and mapped_count == 1
            and ambiguous_count == 0
            and unmapped_count == 0
        )
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": True,
            "mapper_id": self.mapper_id,
            "source_kind": self.source_kind,
            "source_candidate_id": self.source_candidate_id,
            "mapping_count": len(self.mappings),
            "mapped_count": mapped_count,
            "ambiguous_count": ambiguous_count,
            "unmapped_count": unmapped_count,
            "mappings": [item.to_dict() for item in self.mappings],
            "ready_for_blueprint_draft": ready,
            "alternative_behavior_variant_selection_performed": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "execution_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }


class ActionRealizationPrimitiveMappingService:
    def __init__(
        self,
        registry: NodeRegistry,
        mappers: Iterable[ActionRealizationPrimitiveMapper] = (),
    ) -> None:
        if not isinstance(registry, NodeRegistry):
            raise ActionRealizationPrimitiveMappingError("DR2_NODESPEC_REGISTRY_REQUIRED")
        self._registry = registry
        self._mappers: dict[str, ActionRealizationPrimitiveMapper] = {}
        for mapper in mappers:
            self.register_mapper(mapper)

    def register_mapper(self, mapper: ActionRealizationPrimitiveMapper) -> None:
        source_kind = _text(
            getattr(mapper, "source_kind", ""), code="DR2_MAPPER_SOURCE_KIND_INVALID"
        )
        mapper_id = _text(getattr(mapper, "mapper_id", ""), code="DR2_MAPPER_ID_INVALID")
        if source_kind in self._mappers:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_SOURCE_KIND_MAPPER_AMBIGUOUS",
                f"{source_kind}:{getattr(self._mappers[source_kind], 'mapper_id', '')}:{mapper_id}",
            )
        self._mappers[source_kind] = mapper

    def map_candidate(
        self,
        *,
        candidate: ActionRealizationCandidate,
        source_payload: Mapping[str, Any],
    ) -> ActionRealizationPrimitiveMappingResult:
        if not isinstance(candidate, ActionRealizationCandidate):
            raise ActionRealizationPrimitiveMappingError("DR2_ACTION_REALIZATION_CANDIDATE_REQUIRED")
        if not isinstance(source_payload, Mapping):
            raise ActionRealizationPrimitiveMappingError("DR2_SOURCE_PAYLOAD_OBJECT_REQUIRED")
        mapper = self._mappers.get(candidate.source_kind)
        if mapper is None:
            raise ActionRealizationPrimitiveMappingError(
                "DR2_PRIMITIVE_MAPPER_UNAVAILABLE", candidate.source_kind
            )
        raw = mapper.map_candidate(candidate, source_payload, registry=self._registry)
        if not isinstance(raw, tuple):
            raise ActionRealizationPrimitiveMappingError("DR2_MAPPER_RESULT_TUPLE_REQUIRED")
        by_requirement = {item.requirement_id: item for item in raw}
        expected_ids = {item.requirement_id for item in candidate.primitive_requirements}
        if set(by_requirement) != expected_ids or len(by_requirement) != len(raw):
            raise ActionRealizationPrimitiveMappingError("DR2_REQUIREMENT_MAPPING_COVERAGE_INVALID")
        ordered = tuple(by_requirement[item.requirement_id] for item in candidate.primitive_requirements)
        return ActionRealizationPrimitiveMappingResult(
            _text(getattr(mapper, "mapper_id", ""), code="DR2_MAPPER_ID_INVALID"),
            candidate.source_kind,
            candidate.candidate_id,
            ordered,
        )


def build_fragment(
    *,
    primitive_family: str,
    nodes: Iterable[PrimitiveNodeDraft],
    connections: Iterable[PrimitiveConnectionDraft],
    entry_local_id: str,
    entry_port: str,
    success_local_id: str,
    success_port: str,
    evidence_summary: Mapping[str, Any],
) -> PrimitiveFragmentDraft:
    family = _text(primitive_family, code="DR2_PRIMITIVE_FAMILY_INVALID")
    node_items = tuple(nodes)
    if not node_items:
        raise ActionRealizationPrimitiveMappingError("DR2_FRAGMENT_NODE_REQUIRED")
    local_ids = [item.local_id for item in node_items]
    if len(local_ids) != len(set(local_ids)):
        raise ActionRealizationPrimitiveMappingError("DR2_FRAGMENT_LOCAL_NODE_DUPLICATE")
    connection_items = tuple(connections)
    entry_id = _text(entry_local_id, code="DR2_FRAGMENT_ENTRY_NODE_INVALID")
    exit_id = _text(success_local_id, code="DR2_FRAGMENT_SUCCESS_NODE_INVALID")
    if entry_id not in set(local_ids) or exit_id not in set(local_ids):
        raise ActionRealizationPrimitiveMappingError("DR2_FRAGMENT_INTERFACE_NODE_UNKNOWN")
    summary = _json_object(evidence_summary, code="DR2_FRAGMENT_EVIDENCE_SUMMARY_INVALID")
    identity = {
        "primitive_family": family,
        "nodes": [item.to_dict() for item in node_items],
        "connections": [item.to_dict() for item in connection_items],
        "entry": [entry_id, entry_port],
        "success": [exit_id, success_port],
        "evidence_summary": summary,
        "contract": ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT,
    }
    return PrimitiveFragmentDraft(
        fragment_id="realization.fragment." + _hash(identity)[7:31],
        primitive_family=family,
        nodes=node_items,
        connections=connection_items,
        entry_local_id=entry_id,
        entry_port=_text(entry_port, code="DR2_FRAGMENT_ENTRY_PORT_INVALID"),
        success_local_id=exit_id,
        success_port=_text(success_port, code="DR2_FRAGMENT_SUCCESS_PORT_INVALID"),
        evidence_summary=summary,
    )


__all__ = [
    "ACTION_REALIZATION_PRIMITIVE_MAPPING_CONTRACT",
    "ACTION_REALIZATION_PRIMITIVE_MAPPING_RESULT_SCHEMA",
    "MAPPING_STATUS_AMBIGUOUS",
    "MAPPING_STATUS_MAPPED",
    "MAPPING_STATUS_UNMAPPED",
    "ActionRealizationPrimitiveMapper",
    "ActionRealizationPrimitiveMappingError",
    "ActionRealizationPrimitiveMappingResult",
    "ActionRealizationPrimitiveMappingService",
    "PrimitiveConnectionDraft",
    "PrimitiveFragmentDraft",
    "PrimitiveNodeDraft",
    "PrimitiveRequirementMapping",
    "build_fragment",
    "resolve_unique_nodespec",
    "validate_nodespec_params",
]
