from __future__ import annotations

"""Read-only capability discovery and composition-proposal contracts.

Phase 12B deliberately stops before Blueprint mutation.  The catalog is built
only from the canonical NodeSpec registry and explicitly supplied saved
Blueprint v2 assets.  A proposal contains stable references to already-declared
capabilities; it is not a Blueprint, RuntimePlan, action request, permission, or
execution route.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2
from automation_studio.canonical_authoring_contract import (
    validate_blueprint_definition_document,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, PortSpec
from automation_studio.project_capability_composition import DataContractRegistry
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest,
    load_manifest_for_blueprint,
)


CAPABILITY_DISCOVERY_SCHEMA = "capability_discovery_catalog_v0_1"
CAPABILITY_DISCOVERY_QUERY_SCHEMA = "capability_query_v0_1"
CAPABILITY_MATCH_SCHEMA = "capability_match_v0_1"
CAPABILITY_GAP_SCHEMA = "capability_gap_v0_1"
COMPOSITION_PROPOSAL_SCHEMA = "composition_proposal_v0_1"
CAPABILITY_DISCOVERY_CONTRACT = (
    "read_only_nodespec_and_explicit_saved_blueprint_capability_catalog_typed_query_"
    "match_gap_deterministic_composition_proposal_no_blueprint_mutation_no_runtimeplan_"
    "no_dispatch_no_policy_authority_v0_1"
)

SOURCE_NODE_SPEC = "node_spec"
SOURCE_PROJECT_CAPABILITY = "project_capability_export"
SUPPORTED_SOURCE_KINDS = frozenset({SOURCE_NODE_SPEC, SOURCE_PROJECT_CAPABILITY})
SUPPORTED_PORT_KINDS = frozenset({"exec", "data", "resource", "event"})


class CapabilityDiscoveryError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _stable_tuple(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(sorted({_stable_text(item) for item in values if _stable_text(item)}))


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(prefix: str, payload: Any, length: int = 24) -> str:
    digest = sha256(_canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}.{digest}"


@dataclass(frozen=True, slots=True)
class CapabilityPort:
    port_id: str
    direction: str
    edge_kind: str
    port_type: str
    required: bool = False
    multiple: bool = False
    contract_id: str = ""

    def __post_init__(self) -> None:
        if self.direction not in {"input", "output"}:
            raise CapabilityDiscoveryError(f"invalid capability port direction: {self.direction!r}")
        if self.edge_kind not in SUPPORTED_PORT_KINDS:
            raise CapabilityDiscoveryError(f"invalid capability port edge_kind: {self.edge_kind!r}")
        if not _stable_text(self.port_id):
            raise CapabilityDiscoveryError("capability port_id is empty")
        if not _stable_text(self.port_type):
            raise CapabilityDiscoveryError("capability port_type is empty")

    @property
    def signature(self) -> str:
        return f"{self.direction}:{self.edge_kind}:{self.port_type}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "port_id": self.port_id,
            "direction": self.direction,
            "edge_kind": self.edge_kind,
            "port_type": self.port_type,
            "required": bool(self.required),
            "multiple": bool(self.multiple),
            **({"contract_id": self.contract_id} if self.contract_id else {}),
        }


@dataclass(frozen=True, slots=True)
class CapabilityDescriptor:
    descriptor_id: str
    capability_id: str
    source_kind: str
    source_identity: str
    display_name: str = ""
    description: str = ""
    semantic_tags: tuple[str, ...] = ()
    role_tags: tuple[str, ...] = ()
    ports: tuple[CapabilityPort, ...] = ()
    revision_or_hash: str = ""
    source_path: str = ""
    side_effect_policy: str = ""
    side_effect_declared: bool = False
    runtime_mapping_declared: bool = False

    def __post_init__(self) -> None:
        if self.source_kind not in SUPPORTED_SOURCE_KINDS:
            raise CapabilityDiscoveryError(f"unsupported capability source_kind: {self.source_kind!r}")
        if not _stable_text(self.descriptor_id):
            raise CapabilityDiscoveryError("descriptor_id is empty")
        if not _stable_text(self.capability_id):
            raise CapabilityDiscoveryError("capability_id is empty")
        if not _stable_text(self.source_identity):
            raise CapabilityDiscoveryError("source_identity is empty")

    @property
    def input_signatures(self) -> tuple[str, ...]:
        return tuple(sorted(port.signature for port in self.ports if port.direction == "input"))

    @property
    def output_signatures(self) -> tuple[str, ...]:
        return tuple(sorted(port.signature for port in self.ports if port.direction == "output"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "descriptor_id": self.descriptor_id,
            "capability_id": self.capability_id,
            "source_kind": self.source_kind,
            "source_identity": self.source_identity,
            "display_name": self.display_name,
            "description": self.description,
            "semantic_tags": list(self.semantic_tags),
            "role_tags": list(self.role_tags),
            "ports": [port.to_dict() for port in self.ports],
            "revision_or_hash": self.revision_or_hash,
            "source_path": self.source_path,
            "side_effect_policy": self.side_effect_policy,
            "side_effect_declared": bool(self.side_effect_declared),
            "runtime_mapping_declared": bool(self.runtime_mapping_declared),
        }


@dataclass(frozen=True, slots=True)
class CapabilityCatalogSnapshot:
    catalog_revision: str
    descriptors: tuple[CapabilityDescriptor, ...]
    source_blueprint_paths: tuple[str, ...] = ()
    schema: str = CAPABILITY_DISCOVERY_SCHEMA
    contract: str = CAPABILITY_DISCOVERY_CONTRACT

    def __post_init__(self) -> None:
        ids = [item.descriptor_id for item in self.descriptors]
        if len(ids) != len(set(ids)):
            raise CapabilityDiscoveryError("duplicate capability descriptor_id in catalog")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "catalog_revision": self.catalog_revision,
            "descriptors": [item.to_dict() for item in self.descriptors],
            "source_blueprint_paths": list(self.source_blueprint_paths),
            "read_only": True,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "dispatch_authority": False,
            "policy_authority": False,
        }


@dataclass(frozen=True, slots=True)
class CapabilityRequirement:
    requirement_id: str
    capability_id: str = ""
    required_tags: tuple[str, ...] = ()
    accepted_source_kinds: tuple[str, ...] = ()
    required_input_signatures: tuple[str, ...] = ()
    required_output_signatures: tuple[str, ...] = ()
    allowed_side_effect_policies: tuple[str, ...] = ()
    require_declared_side_effect: bool = False
    require_runtime_mapping: bool = False

    def __post_init__(self) -> None:
        if not _stable_text(self.requirement_id):
            raise CapabilityDiscoveryError("requirement_id is empty")
        if not self.capability_id and not self.required_tags and not self.required_input_signatures and not self.required_output_signatures:
            raise CapabilityDiscoveryError(
                f"requirement {self.requirement_id!r} has no typed discovery constraint"
            )
        unknown = set(self.accepted_source_kinds) - SUPPORTED_SOURCE_KINDS
        if unknown:
            raise CapabilityDiscoveryError(
                f"requirement {self.requirement_id!r} has unsupported source kinds: {sorted(unknown)}"
            )

    @classmethod
    def create(
        cls,
        requirement_id: str,
        *,
        capability_id: str = "",
        required_tags: Iterable[str] = (),
        accepted_source_kinds: Iterable[str] = (),
        required_input_signatures: Iterable[str] = (),
        required_output_signatures: Iterable[str] = (),
        allowed_side_effect_policies: Iterable[str] = (),
        require_declared_side_effect: bool = False,
        require_runtime_mapping: bool = False,
    ) -> "CapabilityRequirement":
        return cls(
            requirement_id=_stable_text(requirement_id),
            capability_id=_stable_text(capability_id),
            required_tags=_stable_tuple(required_tags),
            accepted_source_kinds=_stable_tuple(accepted_source_kinds),
            required_input_signatures=_stable_tuple(required_input_signatures),
            required_output_signatures=_stable_tuple(required_output_signatures),
            allowed_side_effect_policies=_stable_tuple(allowed_side_effect_policies),
            require_declared_side_effect=bool(require_declared_side_effect),
            require_runtime_mapping=bool(require_runtime_mapping),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "capability_id": self.capability_id,
            "required_tags": list(self.required_tags),
            "accepted_source_kinds": list(self.accepted_source_kinds),
            "required_input_signatures": list(self.required_input_signatures),
            "required_output_signatures": list(self.required_output_signatures),
            "allowed_side_effect_policies": list(self.allowed_side_effect_policies),
            "require_declared_side_effect": bool(self.require_declared_side_effect),
            "require_runtime_mapping": bool(self.require_runtime_mapping),
        }


@dataclass(frozen=True, slots=True)
class CapabilityQuery:
    query_id: str
    goal_id: str
    requirements: tuple[CapabilityRequirement, ...]
    max_matches_per_requirement: int = 8
    schema: str = CAPABILITY_DISCOVERY_QUERY_SCHEMA

    def __post_init__(self) -> None:
        if not _stable_text(self.query_id):
            raise CapabilityDiscoveryError("query_id is empty")
        if not self.requirements:
            raise CapabilityDiscoveryError("CapabilityQuery requires at least one requirement")
        ids = [item.requirement_id for item in self.requirements]
        if len(ids) != len(set(ids)):
            raise CapabilityDiscoveryError("duplicate CapabilityRequirement requirement_id")
        if int(self.max_matches_per_requirement) < 1 or int(self.max_matches_per_requirement) > 64:
            raise CapabilityDiscoveryError("max_matches_per_requirement must be in [1, 64]")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "query_id": self.query_id,
            "goal_id": self.goal_id,
            "requirements": [item.to_dict() for item in self.requirements],
            "max_matches_per_requirement": int(self.max_matches_per_requirement),
        }


@dataclass(frozen=True, slots=True)
class CapabilityMatch:
    requirement_id: str
    descriptor_id: str
    capability_id: str
    source_kind: str
    score: int
    reasons: tuple[str, ...]
    schema: str = CAPABILITY_MATCH_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "requirement_id": self.requirement_id,
            "descriptor_id": self.descriptor_id,
            "capability_id": self.capability_id,
            "source_kind": self.source_kind,
            "score": int(self.score),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class CapabilityGap:
    requirement_id: str
    code: str
    detail: str
    schema: str = CAPABILITY_GAP_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "requirement_id": self.requirement_id,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class CapabilityDiscoveryResult:
    query_id: str
    catalog_revision: str
    matches: tuple[CapabilityMatch, ...] = ()
    gaps: tuple[CapabilityGap, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.gaps

    def matches_for(self, requirement_id: str) -> tuple[CapabilityMatch, ...]:
        return tuple(item for item in self.matches if item.requirement_id == requirement_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "capability_discovery_result_v0_1",
            "contract": CAPABILITY_DISCOVERY_CONTRACT,
            "query_id": self.query_id,
            "catalog_revision": self.catalog_revision,
            "ok": self.ok,
            "matches": [item.to_dict() for item in self.matches],
            "gaps": [item.to_dict() for item in self.gaps],
            "read_only": True,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "dispatch_authority": False,
            "policy_authority": False,
        }


@dataclass(frozen=True, slots=True)
class CompositionSelection:
    requirement_id: str
    descriptor_id: str
    capability_id: str
    source_kind: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "descriptor_id": self.descriptor_id,
            "capability_id": self.capability_id,
            "source_kind": self.source_kind,
        }


@dataclass(frozen=True, slots=True)
class CompositionProposal:
    proposal_id: str
    query_id: str
    goal_id: str
    catalog_revision: str
    selections: tuple[CompositionSelection, ...]
    gaps: tuple[CapabilityGap, ...]
    schema: str = COMPOSITION_PROPOSAL_SCHEMA
    contract: str = CAPABILITY_DISCOVERY_CONTRACT

    @property
    def ready_for_blueprint_draft(self) -> bool:
        return bool(self.selections) and not self.gaps

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "proposal_id": self.proposal_id,
            "query_id": self.query_id,
            "goal_id": self.goal_id,
            "catalog_revision": self.catalog_revision,
            "selections": [item.to_dict() for item in self.selections],
            "gaps": [item.to_dict() for item in self.gaps],
            "ready_for_blueprint_draft": self.ready_for_blueprint_draft,
            # Phase 12B authority fences.  These are facts about this contract,
            # not permissions that a caller can toggle.
            "blueprint_mutated": False,
            "blueprint_document_generated": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "dispatch_authority": False,
            "input_authority": False,
            "side_effect_policy_granted": False,
            "strategy_memory_write": False,
        }


def _port_from_nodespec(port: PortSpec, direction: str) -> CapabilityPort:
    return CapabilityPort(
        port_id=_stable_text(port.name),
        direction=direction,
        edge_kind=_stable_text(port.layer),
        port_type=_stable_text(port.port_type),
        required=bool(port.required),
        multiple=bool(port.multiple),
    )


def _descriptor_from_nodespec(spec: NodeSpec) -> CapabilityDescriptor:
    ports = tuple(
        [_port_from_nodespec(item, "input") for item in spec.inputs]
        + [_port_from_nodespec(item, "output") for item in spec.outputs]
    )
    semantic_tags = _stable_tuple(tuple(spec.capabilities) + tuple(spec.role_tags))
    return CapabilityDescriptor(
        descriptor_id=f"node_spec:{spec.spec_id}",
        capability_id=_stable_text(spec.spec_id),
        source_kind=SOURCE_NODE_SPEC,
        source_identity=_stable_text(spec.spec_id),
        display_name=_stable_text(spec.label),
        description=_stable_text(spec.description),
        semantic_tags=semantic_tags,
        role_tags=_stable_tuple(spec.role_tags),
        ports=ports,
        revision_or_hash=f"nodespec:v{int(spec.version)}",
        side_effect_policy="",
        side_effect_declared=False,
        runtime_mapping_declared=spec.runtime is not None,
    )


def _metadata_string_list(metadata: dict[str, Any], key: str, *, capability_id: str) -> tuple[str, ...]:
    raw = metadata.get(key, ())
    if raw in (None, ""):
        return ()
    if not isinstance(raw, (list, tuple)) or any(not isinstance(item, str) for item in raw):
        raise CapabilityDiscoveryError(
            f"capability {capability_id!r} metadata.{key} must be a string array"
        )
    return _stable_tuple(raw)


def _descriptor_from_project_export(
    project: BlueprintV2Project,
    export,
    *,
    source_path: Path,
) -> CapabilityDescriptor:
    interface = project.blueprint_interface
    if interface is None:
        raise CapabilityDiscoveryError(
            f"saved capability {export.capability_id!r} has no canonical blueprint_interface"
        )
    contract_registry = DataContractRegistry.default()
    ports = tuple(
        CapabilityPort(
            port_id=_stable_text(port.interface_port_id),
            direction=_stable_text(port.direction),
            edge_kind=_stable_text(port.edge_kind),
            port_type=_stable_text(port.port_type),
            required=bool(port.required),
            multiple=bool(port.multiple),
            contract_id=(
                contract_registry.for_port(port).contract_id
                if _stable_text(port.edge_kind) in {"exec", "data", "resource"}
                else ""
            ),
        )
        for port in interface.ports
    )
    metadata = dict(export.metadata or {})
    semantic_tags = _metadata_string_list(
        metadata, "capability_tags", capability_id=export.capability_id
    )
    role_tags = _metadata_string_list(
        metadata, "role_tags", capability_id=export.capability_id
    )
    side_effect_policy = _stable_text(metadata.get("side_effect_policy", "OBSERVE")) or "OBSERVE"
    source_identity = f"{source_path.as_posix()}#{export.capability_id}"
    return CapabilityDescriptor(
        descriptor_id=_digest(
            "project_capability",
            {
                "source": source_path.as_posix(),
                "capability_id": export.capability_id,
                "revision": export.capability_revision_or_hash,
            },
        ),
        capability_id=_stable_text(export.capability_id),
        source_kind=SOURCE_PROJECT_CAPABILITY,
        source_identity=source_identity,
        display_name=_stable_text(export.display_name) or _stable_text(export.capability_id),
        description=_stable_text(export.description),
        semantic_tags=semantic_tags,
        role_tags=role_tags,
        ports=ports,
        revision_or_hash=_stable_text(export.capability_revision_or_hash),
        source_path=source_path.as_posix(),
        side_effect_policy=side_effect_policy,
        side_effect_declared=True,
        runtime_mapping_declared=True,
    )


def _descriptor_from_learned_manifest(
    manifest: LearnedCapabilityManifest,
    *,
    source_path: Path,
) -> CapabilityDescriptor:
    ports = tuple(
        CapabilityPort(
            port_id=item.port_id,
            direction=item.direction,
            edge_kind=item.edge_kind,
            port_type=item.port_type,
            required=bool(item.required),
            multiple=bool(item.multiple),
        )
        for item in tuple(manifest.typed_inputs) + tuple(manifest.typed_outputs)
    )
    ref = manifest.executable_blueprint_ref
    # LC1 descriptor identity is logical/revision/content based.  The locator is
    # carried separately in ``source_path`` and moving the file cannot create a
    # new capability identity.  Runtime materialization still validates the exact
    # selected Blueprint/export after selection.
    return CapabilityDescriptor(
        descriptor_id=_digest(
            "learned_capability_manifest",
            {
                "capability_id": manifest.capability_id,
                "revision": manifest.revision,
                "content_hash": manifest.content_hash,
                "export_revision": ref.capability_export_revision,
            },
        ),
        capability_id=manifest.capability_id,
        source_kind=SOURCE_PROJECT_CAPABILITY,
        source_identity=f"learned_manifest:{manifest.capability_id}@{manifest.revision}",
        display_name=manifest.display_name or manifest.capability_id,
        description=manifest.description,
        semantic_tags=tuple(manifest.semantic_tags),
        role_tags=tuple(manifest.role_tags),
        ports=ports,
        revision_or_hash=ref.capability_export_revision,
        source_path=source_path.as_posix(),
        side_effect_policy=manifest.side_effect_policy,
        side_effect_declared=True,
        runtime_mapping_declared=True,
    )


def build_capability_catalog_snapshot(
    registry: NodeRegistry,
    *,
    blueprint_paths: Iterable[str | Path] = (),
    include_internal_nodes: bool = False,
) -> CapabilityCatalogSnapshot:
    """Build one deterministic, immutable, read-only capability snapshot.

    Blueprint paths are explicit inputs.  This function deliberately performs no
    directory crawling and no project mutation.  Every supplied Blueprint is
    loaded and validated as a normal canonical definition before any exported
    capability enters the catalog.
    """

    descriptors: list[CapabilityDescriptor] = []
    node_specs = registry.all() if include_internal_nodes else registry.authoring_all()
    for spec in node_specs:
        descriptors.append(_descriptor_from_nodespec(spec))

    normalized_paths: list[str] = []
    seen_paths: set[str] = set()
    for raw_path in blueprint_paths:
        path = Path(raw_path).expanduser().resolve()
        path_key = path.as_posix().casefold()
        if path_key in seen_paths:
            continue
        seen_paths.add(path_key)
        normalized_paths.append(path.as_posix())
        manifest = load_manifest_for_blueprint(path)
        if manifest is not None:
            descriptors.append(_descriptor_from_learned_manifest(manifest, source_path=path))
            continue
        project = load_blueprint_v2(path)
        validation = validate_blueprint_definition_document(
            project,
            registry,
            source_path=path,
        )
        if not validation.ok:
            raise CapabilityDiscoveryError(
                "CAPABILITY_BLUEPRINT_INVALID: " + "; ".join(validation.errors[:20])
            )
        for export in project.project_capability_exports:
            if not bool(export.enabled):
                continue
            descriptors.append(
                _descriptor_from_project_export(project, export, source_path=path)
            )

    descriptors.sort(key=lambda item: (item.source_kind, item.capability_id, item.descriptor_id))
    payload = [item.to_dict() for item in descriptors]
    revision = _digest("cap_catalog", payload, length=32)
    return CapabilityCatalogSnapshot(
        catalog_revision=revision,
        descriptors=tuple(descriptors),
        source_blueprint_paths=tuple(sorted(normalized_paths)),
    )


def _match_descriptor(
    descriptor: CapabilityDescriptor,
    requirement: CapabilityRequirement,
) -> tuple[bool, int, tuple[str, ...]]:
    reasons: list[str] = []
    score = 0

    if requirement.accepted_source_kinds and descriptor.source_kind not in requirement.accepted_source_kinds:
        return False, 0, ()

    if requirement.capability_id:
        if descriptor.capability_id != requirement.capability_id:
            return False, 0, ()
        score += 1000
        reasons.append("exact_capability_id")

    descriptor_tags = set(descriptor.semantic_tags) | set(descriptor.role_tags)
    missing_tags = sorted(set(requirement.required_tags) - descriptor_tags)
    if missing_tags:
        return False, 0, ()
    if requirement.required_tags:
        score += 100 * len(requirement.required_tags)
        reasons.append("required_tags")

    input_signatures = set(descriptor.input_signatures)
    output_signatures = set(descriptor.output_signatures)
    if not set(requirement.required_input_signatures).issubset(input_signatures):
        return False, 0, ()
    if requirement.required_input_signatures:
        score += 25 * len(requirement.required_input_signatures)
        reasons.append("input_contracts")
    if not set(requirement.required_output_signatures).issubset(output_signatures):
        return False, 0, ()
    if requirement.required_output_signatures:
        score += 25 * len(requirement.required_output_signatures)
        reasons.append("output_contracts")

    if requirement.require_declared_side_effect and not descriptor.side_effect_declared:
        return False, 0, ()
    if requirement.allowed_side_effect_policies:
        if not descriptor.side_effect_declared:
            return False, 0, ()
        if descriptor.side_effect_policy not in requirement.allowed_side_effect_policies:
            return False, 0, ()
        score += 50
        reasons.append("side_effect_policy")

    if requirement.require_runtime_mapping and not descriptor.runtime_mapping_declared:
        return False, 0, ()
    if requirement.require_runtime_mapping:
        score += 20
        reasons.append("runtime_mapping_declared")

    # Deterministic weak preference for reusable Saved Blueprint capabilities
    # when all hard typed constraints are equal.  This is a discovery ranking
    # only; it grants no authority and does not alter Runtime semantics.
    if descriptor.source_kind == SOURCE_PROJECT_CAPABILITY:
        score += 5
        reasons.append("reusable_saved_blueprint")

    return True, score, tuple(reasons)


def discover_capabilities(
    query: CapabilityQuery,
    catalog: CapabilityCatalogSnapshot,
) -> CapabilityDiscoveryResult:
    matches: list[CapabilityMatch] = []
    gaps: list[CapabilityGap] = []

    for requirement in query.requirements:
        candidates: list[CapabilityMatch] = []
        for descriptor in catalog.descriptors:
            ok, score, reasons = _match_descriptor(descriptor, requirement)
            if not ok:
                continue
            candidates.append(
                CapabilityMatch(
                    requirement_id=requirement.requirement_id,
                    descriptor_id=descriptor.descriptor_id,
                    capability_id=descriptor.capability_id,
                    source_kind=descriptor.source_kind,
                    score=score,
                    reasons=reasons,
                )
            )
        candidates.sort(key=lambda item: (-item.score, item.descriptor_id))
        candidates = candidates[: int(query.max_matches_per_requirement)]
        if not candidates:
            detail_parts = []
            if requirement.capability_id:
                detail_parts.append(f"capability_id={requirement.capability_id}")
            if requirement.required_tags:
                detail_parts.append("tags=" + ",".join(requirement.required_tags))
            if requirement.required_input_signatures:
                detail_parts.append("inputs=" + ",".join(requirement.required_input_signatures))
            if requirement.required_output_signatures:
                detail_parts.append("outputs=" + ",".join(requirement.required_output_signatures))
            if requirement.allowed_side_effect_policies:
                detail_parts.append(
                    "side_effect=" + ",".join(requirement.allowed_side_effect_policies)
                )
            gaps.append(
                CapabilityGap(
                    requirement_id=requirement.requirement_id,
                    code="CAPABILITY_GAP_NO_TYPED_MATCH",
                    detail="; ".join(detail_parts) or "no typed capability match",
                )
            )
        matches.extend(candidates)

    return CapabilityDiscoveryResult(
        query_id=query.query_id,
        catalog_revision=catalog.catalog_revision,
        matches=tuple(matches),
        gaps=tuple(gaps),
    )


def propose_composition(
    query: CapabilityQuery,
    catalog: CapabilityCatalogSnapshot,
    discovery: CapabilityDiscoveryResult | None = None,
) -> CompositionProposal:
    """Choose one deterministic declared capability per requirement.

    This function does not determine graph wiring.  Phase 12C must materialize
    any accepted proposal through the normal BlueprintDocument / Blueprint v2
    authoring model and standard validator/compiler.
    """

    result = discovery or discover_capabilities(query, catalog)
    if result.query_id != query.query_id:
        raise CapabilityDiscoveryError("discovery/query identity mismatch")
    if result.catalog_revision != catalog.catalog_revision:
        raise CapabilityDiscoveryError("discovery/catalog revision mismatch")

    selections: list[CompositionSelection] = []
    for requirement in query.requirements:
        candidates = result.matches_for(requirement.requirement_id)
        if not candidates:
            continue
        selected = candidates[0]
        selections.append(
            CompositionSelection(
                requirement_id=requirement.requirement_id,
                descriptor_id=selected.descriptor_id,
                capability_id=selected.capability_id,
                source_kind=selected.source_kind,
            )
        )

    proposal_payload = {
        "query_id": query.query_id,
        "goal_id": query.goal_id,
        "catalog_revision": catalog.catalog_revision,
        "selections": [item.to_dict() for item in selections],
        "gaps": [item.to_dict() for item in result.gaps],
    }
    return CompositionProposal(
        proposal_id=_digest("composition", proposal_payload, length=32),
        query_id=query.query_id,
        goal_id=query.goal_id,
        catalog_revision=catalog.catalog_revision,
        selections=tuple(selections),
        gaps=tuple(result.gaps),
    )


__all__ = [
    "CAPABILITY_DISCOVERY_SCHEMA",
    "CAPABILITY_DISCOVERY_QUERY_SCHEMA",
    "CAPABILITY_MATCH_SCHEMA",
    "CAPABILITY_GAP_SCHEMA",
    "COMPOSITION_PROPOSAL_SCHEMA",
    "CAPABILITY_DISCOVERY_CONTRACT",
    "SOURCE_NODE_SPEC",
    "SOURCE_PROJECT_CAPABILITY",
    "CapabilityDiscoveryError",
    "CapabilityPort",
    "CapabilityDescriptor",
    "CapabilityCatalogSnapshot",
    "CapabilityRequirement",
    "CapabilityQuery",
    "CapabilityMatch",
    "CapabilityGap",
    "CapabilityDiscoveryResult",
    "CompositionSelection",
    "CompositionProposal",
    "build_capability_catalog_snapshot",
    "discover_capabilities",
    "propose_composition",
]
