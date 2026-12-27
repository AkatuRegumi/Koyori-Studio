from __future__ import annotations

"""Shared typed-resource identity and hierarchical composition rules.

The outer ``BlueprintV2Resource.id`` is an authoring-record identity.  Runtime
registries resolve a second, typed domain identity such as ``binding_id`` or
``transport_id``.  Canonical hierarchical composition must reason about that
second identity across the entire recursively flattened Blueprint closure.

This module is deliberately runtime-neutral.  It does not execute resources,
rename them during compilation, or weaken registry validation.  It only:

* describes the persisted domain-identity field for known resource types;
* compares the persisted runtime facts of two resources;
* canonicalizes byte-equivalent typed facts in a flattened composition; and
* reports conflicting facts with their source provenance.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.formal_resource_authoring import formal_resource_identity


TYPED_RESOURCE_COMPOSITION_SCHEMA = "typed_resource_composition_v0_1"
TYPED_RESOURCE_HIERARCHICAL_CONTRACT = (
    "hierarchical_typed_resource_domain_identity_canonicalization_v0_1"
)

# These resource types predate the formal-resource descriptor registry but
# still expose a stable typed identity used by product registries.
_NON_FORMAL_IDENTITY_KEY_BY_TYPE: dict[str, str] = {
    "capture_source": "source_id",
    "model_resource": "model_resource_id",
}


@dataclass(frozen=True)
class TypedResourceCompositionIssue:
    code: str
    resource_type: str
    domain_identity: str
    message: str
    first_outer_id: str = ""
    second_outer_id: str = ""
    first_provenance: Mapping[str, Any] = field(default_factory=dict)
    second_provenance: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TypedResourceCompositionResult:
    resources: tuple[BlueprintV2Resource, ...]
    outer_alias_map: Mapping[str, str]
    equivalent_sources: Mapping[str, tuple[Mapping[str, Any], ...]]
    issues: tuple[TypedResourceCompositionIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.issues


def typed_resource_domain_identity(
    resource_type: str,
    value: Mapping[str, Any] | None,
) -> tuple[str, str]:
    """Return ``(identity_key, normalized_identity)`` for one persisted fact."""

    key, identity = formal_resource_identity(resource_type, value)
    if key:
        return key, identity
    key = _NON_FORMAL_IDENTITY_KEY_BY_TYPE.get(str(resource_type or "").strip(), "")
    if not key or not isinstance(value, Mapping):
        return key, ""
    return key, str(value.get(key, "") or "").strip()


def typed_resource_domain_key(
    resource: BlueprintV2Resource,
) -> tuple[str, str] | None:
    _identity_key, identity = typed_resource_domain_identity(
        str(resource.resource_type), resource.value
    )
    if not identity:
        return None
    return str(resource.resource_type), identity


def typed_resource_runtime_facts(resource: BlueprintV2Resource) -> dict[str, Any]:
    """Return persisted runtime facts, excluding presentation/record metadata.

    ``name`` and ``note`` are authoring presentation.  The outer record ID is
    namespaced per instance.  The full ``value`` remains authoritative,
    including ``resource_revision`` and every runtime-relevant setting.
    """

    return {
        "resource_type": str(resource.resource_type),
        "value": deepcopy(dict(resource.value or {})),
    }


def typed_resources_equivalent(
    left: BlueprintV2Resource,
    right: BlueprintV2Resource,
) -> bool:
    return typed_resource_runtime_facts(left) == typed_resource_runtime_facts(right)


def _provenance_summary(value: Mapping[str, Any] | None) -> str:
    data = dict(value or {})
    definition = str(data.get("definition_document_id", "") or "")
    instance = str(data.get("instance_path", "") or "")
    source = str(data.get("source_node_id", "") or "")
    parts = []
    if definition:
        parts.append(f"definition={definition}")
    if instance:
        parts.append(f"instance={instance}")
    if source:
        parts.append(f"resource={source}")
    return ", ".join(parts) or "provenance unavailable"


def canonicalize_typed_resource_composition(
    resources: Sequence[BlueprintV2Resource],
    *,
    provenance_by_outer_id: Mapping[str, Mapping[str, Any]] | None = None,
    runtime_facts_by_outer_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> TypedResourceCompositionResult:
    """Canonicalize equivalent typed facts across one flattened closure.

    The first occurrence becomes the deterministic canonical outer record.
    Later records with the same ``(resource_type, domain_identity)`` are merged
    only when their full persisted runtime facts are equal.  Conflicting facts
    remain fail-closed and carry both definition/instance provenances.
    """

    provenance = provenance_by_outer_id or {}
    comparison_facts = runtime_facts_by_outer_id or {}
    canonical_by_key: dict[tuple[str, str], BlueprintV2Resource] = {}
    canonical_fact_by_key: dict[tuple[str, str], Mapping[str, Any]] = {}
    canonical_resources: list[BlueprintV2Resource] = []
    alias_map: dict[str, str] = {}
    equivalent_sources: dict[str, list[Mapping[str, Any]]] = {}
    issues: list[TypedResourceCompositionIssue] = []

    for resource in resources:
        outer_id = str(resource.id)
        key = typed_resource_domain_key(resource)
        if key is None:
            canonical_resources.append(deepcopy(resource))
            alias_map[outer_id] = outer_id
            equivalent_sources.setdefault(outer_id, []).append(
                deepcopy(dict(provenance.get(outer_id, {}) or {}))
            )
            continue

        existing = canonical_by_key.get(key)
        if existing is None:
            cloned = deepcopy(resource)
            canonical_by_key[key] = cloned
            canonical_fact_by_key[key] = deepcopy(
                dict(
                    comparison_facts.get(
                        outer_id, typed_resource_runtime_facts(resource)
                    )
                )
            )
            canonical_resources.append(cloned)
            alias_map[outer_id] = outer_id
            equivalent_sources.setdefault(outer_id, []).append(
                deepcopy(dict(provenance.get(outer_id, {}) or {}))
            )
            continue

        canonical_id = str(existing.id)
        current_fact = deepcopy(
            dict(
                comparison_facts.get(
                    outer_id, typed_resource_runtime_facts(resource)
                )
            )
        )
        if canonical_fact_by_key[key] == current_fact:
            alias_map[outer_id] = canonical_id
            equivalent_sources.setdefault(canonical_id, []).append(
                deepcopy(dict(provenance.get(outer_id, {}) or {}))
            )
            continue

        first_provenance = deepcopy(dict(provenance.get(canonical_id, {}) or {}))
        second_provenance = deepcopy(dict(provenance.get(outer_id, {}) or {}))
        issues.append(
            TypedResourceCompositionIssue(
                code="CANONICAL_HIERARCHICAL_TYPED_RESOURCE_IDENTITY_CONFLICT",
                resource_type=key[0],
                domain_identity=key[1],
                message=(
                    f"typed resource identity {key[1]!r} for {key[0]!r} has "
                    "different persisted runtime facts across the canonical "
                    f"hierarchical closure ({_provenance_summary(first_provenance)}; "
                    f"{_provenance_summary(second_provenance)})"
                ),
                first_outer_id=canonical_id,
                second_outer_id=outer_id,
                first_provenance=first_provenance,
                second_provenance=second_provenance,
            )
        )
        # Keep the record in the returned list so diagnostics never silently
        # discard a conflicting fact.  Callers must fail when issues are present.
        canonical_resources.append(deepcopy(resource))
        alias_map[outer_id] = outer_id
        equivalent_sources.setdefault(outer_id, []).append(second_provenance)

    return TypedResourceCompositionResult(
        resources=tuple(canonical_resources),
        outer_alias_map=dict(alias_map),
        equivalent_sources={
            key: tuple(deepcopy(item) for item in values)
            for key, values in equivalent_sources.items()
        },
        issues=tuple(issues),
    )



def collect_hierarchical_typed_resource_composition(
    project: Any,
    registry: Any,
    *,
    source_path: str | Path,
    max_depth: int = 32,
) -> TypedResourceCompositionResult:
    """Collect typed facts from a saved parent and all resolved child instances.

    This read-only authoring helper intentionally tolerates unrelated interface
    binding diagnostics.  It uses every definition that the canonical instance
    resolver can actually resolve, so clipboard planning can see identities that
    live in child documents without turning Qt into a compiler or runtime.
    """

    from automation_studio.canonical_subblueprint_instance import (
        validate_canonical_subblueprint_instances,
    )

    root_path = Path(source_path).resolve(strict=False)
    collected: list[BlueprintV2Resource] = []
    provenance: dict[str, Mapping[str, Any]] = {}
    active_paths: set[str] = set()

    def qualify(prefix: str, local_id: str) -> str:
        prefix = str(prefix or "").strip("/")
        return f"{prefix}/{local_id}" if prefix else str(local_id)

    def visit(current: Any, current_path: Path, prefix: str, depth: int) -> None:
        if depth > max(1, int(max_depth)):
            return
        normalized = str(current_path.resolve(strict=False))
        cycle_key = f"{normalized}|{prefix}"
        if cycle_key in active_paths:
            return
        active_paths.add(cycle_key)
        definition_id = ""
        interface = getattr(current, "blueprint_interface", None)
        if interface is not None:
            definition_id = str(getattr(interface, "definition_document_id", "") or "")
        for resource in getattr(current, "resources", ()):
            cloned = deepcopy(resource)
            cloned.id = qualify(prefix, str(resource.id))
            collected.append(cloned)
            provenance[str(cloned.id)] = {
                "instance_path": str(prefix),
                "definition_document_id": definition_id,
                "source_node_id": str(resource.id),
                "source_path": normalized,
            }
        report = validate_canonical_subblueprint_instances(
            current,
            registry,
            source_path=current_path,
            max_depth=max(1, int(max_depth)),
        )
        for instance_id, resolved in report.resolved.items():
            visit(
                resolved.definition,
                resolved.definition_path,
                qualify(prefix, str(instance_id)),
                depth + 1,
            )
        active_paths.discard(cycle_key)

    visit(project, root_path, "", 0)
    return canonicalize_typed_resource_composition(
        collected, provenance_by_outer_id=provenance
    )

def validate_typed_resource_identity_uniqueness(
    resources: Sequence[BlueprintV2Resource],
    *,
    context: str = "Blueprint",
) -> list[str]:
    """Return complete duplicate typed-identity diagnostics for one flat list."""

    rows: dict[tuple[str, str], BlueprintV2Resource] = {}
    errors: list[str] = []
    for resource in resources:
        key = typed_resource_domain_key(resource)
        if key is None:
            continue
        existing = rows.get(key)
        if existing is not None and str(existing.id) != str(resource.id):
            relation = "equivalent" if typed_resources_equivalent(existing, resource) else "conflicting"
            errors.append(
                "TYPED_RESOURCE_DOMAIN_IDENTITY_DUPLICATE: "
                f"{context} contains {relation} {key[0]} identity {key[1]!r} "
                f"in resources {existing.id!r} and {resource.id!r}"
            )
            continue
        rows[key] = resource
    return errors


__all__ = [
    "TYPED_RESOURCE_COMPOSITION_SCHEMA",
    "TYPED_RESOURCE_HIERARCHICAL_CONTRACT",
    "TypedResourceCompositionIssue",
    "TypedResourceCompositionResult",
    "canonicalize_typed_resource_composition",
    "collect_hierarchical_typed_resource_composition",
    "typed_resource_domain_identity",
    "typed_resource_domain_key",
    "typed_resource_runtime_facts",
    "typed_resources_equivalent",
    "validate_typed_resource_identity_uniqueness",
]
