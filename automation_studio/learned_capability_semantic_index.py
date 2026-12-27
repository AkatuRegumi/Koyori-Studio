from __future__ import annotations

"""Derived semantic relationship index for admitted learned capabilities.

SC2 materializes the planning-safe semantic projection created by SC1 into a
rebuildable, non-executable knowledge index pinned to one exact
``LearnedCapabilityRegistry`` revision.  Queries operate only on the persisted
semantic projection/index and never parse Blueprint bodies or reparse Manifests.

Authority boundary:
- LearnedCapabilityManifest remains semantic/identity truth.
- LearnedCapabilityRegistry remains admitted local learned-capability membership.
- LearnedCapabilityDependencyGraph remains exact manifest-reference resolution truth.
- This module is a derived semantic index only.  It may answer "what provides this
  predicate?", "what requires this predicate?", and "which effects provably
  conflict?".  It never searches for a plan, schedules capabilities, creates a
  RuntimePlan, invokes a Runner, or owns input/capture/controller authority.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterable, Iterator, Mapping

from automation_studio.background_work_diagnostics import observe_background_work
from automation_studio.learned_capability_dependency_graph import (
    CAPABILITY_RELATION,
    LearnedCapabilityDependencyGraphRepository,
)
from automation_studio.learned_capability_manifest import decode_learned_capability_manifest
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.learned_capability_semantic_contract import (
    CANONICAL_SCENE_TRANSITION_OPERATORS,
    CanonicalSceneStatePredicate,
    LearnedCapabilitySemanticProjection,
    euclidean_within_radius_2d,
    normalize_scene_state_predicate,
    project_learned_capability_semantics,
)


LEARNED_CAPABILITY_SEMANTIC_INDEX_SCHEMA = "learned_capability_semantic_index_repository_v0_1"
LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA = "learned_capability_semantic_index_state_v0_1"
LEARNED_CAPABILITY_SEMANTIC_INDEX_ENTRY_SCHEMA = "learned_capability_semantic_index_entry_v0_1"
LEARNED_CAPABILITY_SEMANTIC_RELATION_MATCH_SCHEMA = "learned_capability_semantic_relation_match_v0_1"
LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT = (
    "derived_sc1_semantic_relationship_index_exact_registry_revision_dependency_diagnostics_"
    "predicate_provider_requirement_verification_conflict_candidate_knowledge_only_"
    "no_blueprint_parse_on_query_no_planner_no_scheduling_no_runtime_no_input_v0_1"
)
LEARNED_CAPABILITY_SEMANTIC_INDEX_FILENAME = "learned_capability_semantic_index_v1.json"

PROVIDES_FACT_RELATION = "provides_fact"
REQUIRES_FACT_RELATION = "requires_fact"
VERIFIED_BY_RELATION = "verified_by"
CONFLICTS_WITH_RELATION = "conflicts_with"


class LearnedCapabilitySemanticIndexError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {str(key): value for key, value in payload.items() if key != "state_hash"}
    return _sha256_payload(canonical)


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise LearnedCapabilitySemanticIndexError(f"{code}: {','.join(extra)}")


def _predicate_payload(predicate: CanonicalSceneStatePredicate) -> dict[str, Any]:
    return {
        "scene_path": predicate.scene_path,
        "operator": predicate.operator,
        "expected": deepcopy(predicate.expected),
        "require_fresh": bool(predicate.require_fresh),
        "fact_key": predicate.fact_key,
        **({"scope": predicate.scope} if predicate.scope != "scene" else {}),
    }


def _predicate_from_payload(payload: Any) -> CanonicalSceneStatePredicate:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_PREDICATE_OBJECT_REQUIRED")
    data = dict(payload)
    _strict_keys(
        data,
        {"scene_path", "operator", "expected", "require_fresh", "fact_key", "scope"},
        "SEMANTIC_INDEX_PREDICATE_ADDITIONAL_FIELD",
    )
    try:
        predicate = normalize_scene_state_predicate(
            {
                "scene_path": data.get("scene_path"),
                "operator": data.get("operator"),
                "expected": deepcopy(data.get("expected")),
                "require_fresh": data.get("require_fresh", True),
                "scope": data.get("scope", "scene"),
            }
        )
    except Exception as exc:
        raise LearnedCapabilitySemanticIndexError(f"SEMANTIC_INDEX_PREDICATE_INVALID: {exc}") from exc
    if _stable_text(data.get("fact_key")) != predicate.fact_key:
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_PREDICATE_FACT_KEY_MISMATCH")
    return predicate


def _context_payloads(projection: LearnedCapabilitySemanticProjection) -> tuple[dict[str, Any], ...]:
    result: list[dict[str, Any]] = []
    for item in projection.context_constraints:
        payload = item.to_dict()
        result.append(
            {
                "context_kind": _stable_text(payload.get("context_kind")),
                "key": _stable_text(payload.get("key")),
                "operator": _stable_text(payload.get("operator")),
                "expected": deepcopy(payload.get("expected")),
                "constraint_key": _stable_text(payload.get("constraint_key")),
            }
        )
    return tuple(result)


def _verification_payloads(projection: LearnedCapabilitySemanticProjection) -> tuple[dict[str, Any], ...]:
    result: list[dict[str, Any]] = []
    for item in projection.verification_facts:
        result.append(
            {
                "predicate": _predicate_payload(item.predicate),
                "settle_seconds": float(item.settle_seconds),
            }
        )
    return tuple(result)


def _evaluate_value_against_predicate(value: Any, predicate: CanonicalSceneStatePredicate) -> bool:
    operator = predicate.operator
    if operator in CANONICAL_SCENE_TRANSITION_OPERATORS:
        # A before→after transition cannot be established from one current value.
        return False
    expected = predicate.expected
    if operator == "eq":
        return value == expected
    if operator == "ne":
        return value != expected
    if operator == "truthy":
        return bool(value)
    if operator == "falsy":
        return not bool(value)
    if operator == "within_radius_2d":
        return euclidean_within_radius_2d(value, expected)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    left = float(value)
    right = float(expected)
    if not math.isfinite(left) or not math.isfinite(right):
        return False
    if operator == "gt":
        return left > right
    if operator == "gte":
        return left >= right
    if operator == "lt":
        return left < right
    if operator == "lte":
        return left <= right
    return False


def _numeric_lower(predicate: CanonicalSceneStatePredicate) -> tuple[float, bool] | None:
    if predicate.operator not in {"gt", "gte", "delta_gt", "delta_gte"}:
        return None
    return float(predicate.expected), predicate.operator in {"gte", "delta_gte"}


def _numeric_upper(predicate: CanonicalSceneStatePredicate) -> tuple[float, bool] | None:
    if predicate.operator not in {"lt", "lte", "delta_lt", "delta_lte"}:
        return None
    return float(predicate.expected), predicate.operator in {"lte", "delta_lte"}


def _transition_domain(predicate: CanonicalSceneStatePredicate) -> bool:
    return predicate.operator in CANONICAL_SCENE_TRANSITION_OPERATORS


def effect_satisfies_predicate(
    effect: CanonicalSceneStatePredicate,
    requirement: CanonicalSceneStatePredicate,
) -> bool:
    """Return True only when the effect *guarantees* the required predicate.

    The relation is intentionally conservative.  Unsupported/uncertain logical
    implications return False rather than inventing planning semantics.
    """

    if effect.scope != requirement.scope or effect.scene_path != requirement.scene_path:
        return False
    if _transition_domain(effect) != _transition_domain(requirement):
        # Absolute state and before→after transition facts are distinct domains.
        return False
    if effect.fact_key == requirement.fact_key:
        return True
    if effect.operator == "eq":
        return _evaluate_value_against_predicate(effect.expected, requirement)
    if requirement.operator == "ne" and effect.operator == "ne":
        return effect.expected == requirement.expected
    if effect.operator == "truthy":
        return requirement.operator == "truthy"
    if effect.operator == "falsy":
        return requirement.operator == "falsy"
    if effect.operator == "within_radius_2d" and requirement.operator == "within_radius_2d":
        e, r = effect.expected, requirement.expected
        return math.hypot(e["x"] - r["x"], e["y"] - r["y"]) + e["radius"] <= r["radius"]

    e_lower = _numeric_lower(effect)
    e_upper = _numeric_upper(effect)
    r_lower = _numeric_lower(requirement)
    r_upper = _numeric_upper(requirement)
    if e_lower is not None and r_lower is not None:
        e_value, e_inclusive = e_lower
        r_value, r_inclusive = r_lower
        if e_value > r_value:
            return True
        if e_value < r_value:
            return False
        # x >= a guarantees x >= a, but not x > a. x > a guarantees both.
        return (not e_inclusive) or r_inclusive
    if e_upper is not None and r_upper is not None:
        e_value, e_inclusive = e_upper
        r_value, r_inclusive = r_upper
        if e_value < r_value:
            return True
        if e_value > r_value:
            return False
        return (not e_inclusive) or r_inclusive
    return False


def predicates_provably_conflict(
    first: CanonicalSceneStatePredicate,
    second: CanonicalSceneStatePredicate,
) -> bool:
    """Conservatively report only contradictions that can be proven locally."""

    if first.scope != second.scope or first.scene_path != second.scene_path or first.fact_key == second.fact_key:
        return False
    if _transition_domain(first) != _transition_domain(second):
        return False
    if first.operator == "eq":
        return not _evaluate_value_against_predicate(first.expected, second)
    if second.operator == "eq":
        return not _evaluate_value_against_predicate(second.expected, first)
    if {first.operator, second.operator} == {"truthy", "falsy"}:
        return True
    if first.operator == "ne" and second.operator == "ne":
        return False

    # Numeric interval contradiction, e.g. x > 10 vs x <= 10.
    lower = _numeric_lower(first) or _numeric_lower(second)
    upper = _numeric_upper(first) or _numeric_upper(second)
    if lower is not None and upper is not None:
        low_value, low_inclusive = lower
        high_value, high_inclusive = upper
        if low_value > high_value:
            return True
        if low_value < high_value:
            return False
        return not (low_inclusive and high_inclusive)
    return False


@dataclass(frozen=True, slots=True)
class LearnedCapabilitySemanticIndexEntry:
    entry_key: str
    capability_id: str
    revision: str
    content_hash: str
    semantic_projection_hash: str
    planning_eligible: bool
    semantic_relationship_eligible: bool
    ineligibility_reasons: tuple[str, ...] = ()
    dependency_blockers: tuple[str, ...] = ()
    required_state_predicates: tuple[dict[str, Any], ...] = ()
    provided_effects: tuple[dict[str, Any], ...] = ()
    verification_facts: tuple[dict[str, Any], ...] = ()
    context_constraints: tuple[dict[str, Any], ...] = ()
    schema: str = LEARNED_CAPABILITY_SEMANTIC_INDEX_ENTRY_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != LEARNED_CAPABILITY_SEMANTIC_INDEX_ENTRY_SCHEMA:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_ENTRY_SCHEMA_UNSUPPORTED")
        if any(not _stable_text(value) for value in (self.entry_key, self.capability_id, self.revision, self.content_hash, self.semantic_projection_hash)):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_ENTRY_IDENTITY_INCOMPLETE")
        if not self.content_hash.startswith("sha256:") or not self.semantic_projection_hash.startswith("sha256:"):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_ENTRY_HASH_INVALID")
        if self.semantic_relationship_eligible and not self.planning_eligible:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_RELATIONSHIP_ELIGIBILITY_INVALID")
        for payload in self.required_state_predicates:
            _predicate_from_payload(payload)
        for payload in self.provided_effects:
            _predicate_from_payload(payload)
        for raw in self.verification_facts:
            if not isinstance(raw, Mapping):
                raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_VERIFICATION_INVALID")
            _predicate_from_payload(raw.get("predicate"))
            settle = raw.get("settle_seconds")
            if isinstance(settle, bool) or not isinstance(settle, (int, float)) or not math.isfinite(float(settle)) or float(settle) < 0:
                raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_VERIFICATION_SETTLE_INVALID")

    @classmethod
    def from_dict(cls, payload: Any) -> "LearnedCapabilitySemanticIndexEntry":
        if not isinstance(payload, Mapping):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_ENTRY_OBJECT_REQUIRED")
        data = dict(payload)
        allowed = {
            "schema", "entry_key", "capability_id", "revision", "content_hash", "semantic_projection_hash",
            "planning_eligible", "semantic_relationship_eligible", "ineligibility_reasons", "dependency_blockers",
            "required_state_predicates", "provided_effects", "verification_facts", "context_constraints",
        }
        _strict_keys(data, allowed, "SEMANTIC_INDEX_ENTRY_ADDITIONAL_FIELD")
        for key in ("required_state_predicates", "provided_effects", "verification_facts", "context_constraints"):
            if not isinstance(data.get(key, []), list):
                raise LearnedCapabilitySemanticIndexError(f"SEMANTIC_INDEX_ENTRY_{key.upper()}_INVALID")
        return cls(
            schema=_stable_text(data.get("schema")),
            entry_key=_stable_text(data.get("entry_key")),
            capability_id=_stable_text(data.get("capability_id")),
            revision=_stable_text(data.get("revision")),
            content_hash=_stable_text(data.get("content_hash")),
            semantic_projection_hash=_stable_text(data.get("semantic_projection_hash")),
            planning_eligible=bool(data.get("planning_eligible", False)),
            semantic_relationship_eligible=bool(data.get("semantic_relationship_eligible", False)),
            ineligibility_reasons=tuple(sorted(_stable_text(item) for item in data.get("ineligibility_reasons", []) if _stable_text(item))),
            dependency_blockers=tuple(sorted(_stable_text(item) for item in data.get("dependency_blockers", []) if _stable_text(item))),
            required_state_predicates=tuple(deepcopy(item) for item in data.get("required_state_predicates", [])),
            provided_effects=tuple(deepcopy(item) for item in data.get("provided_effects", [])),
            verification_facts=tuple(deepcopy(item) for item in data.get("verification_facts", [])),
            context_constraints=tuple(deepcopy(item) for item in data.get("context_constraints", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "entry_key": self.entry_key,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "semantic_projection_hash": self.semantic_projection_hash,
            "planning_eligible": bool(self.planning_eligible),
            "semantic_relationship_eligible": bool(self.semantic_relationship_eligible),
            "ineligibility_reasons": list(self.ineligibility_reasons),
            "dependency_blockers": list(self.dependency_blockers),
            "required_state_predicates": [deepcopy(item) for item in self.required_state_predicates],
            "provided_effects": [deepcopy(item) for item in self.provided_effects],
            "verification_facts": [deepcopy(item) for item in self.verification_facts],
            "context_constraints": [deepcopy(item) for item in self.context_constraints],
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilitySemanticRelationMatch:
    relation: str
    entry: LearnedCapabilitySemanticIndexEntry
    matched_predicate: dict[str, Any]
    registry_revision: str
    semantic_index_revision: str
    schema: str = LEARNED_CAPABILITY_SEMANTIC_RELATION_MATCH_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "relation": self.relation,
            "entry": self.entry.to_dict(),
            "matched_predicate": deepcopy(self.matched_predicate),
            "registry_revision": self.registry_revision,
            "semantic_index_revision": self.semantic_index_revision,
            "candidate_only": True,
            "planning_authority": False,
            "runtime_authority": False,
            "input_authority": False,
        }


def _dependency_blockers(
    entry_key: str,
    dependency_state: Mapping[str, Any],
) -> tuple[str, ...]:
    blockers: list[str] = []
    for edge in list(dependency_state.get("edges", []) or []):
        if _stable_text(edge.get("source_entry_key")) != entry_key:
            continue
        if _stable_text(edge.get("relation")) != CAPABILITY_RELATION:
            continue
        state = _stable_text(edge.get("resolution_state"))
        if state == "missing_required":
            blockers.append(
                f"dependency_missing_required:{_stable_text(edge.get('ref_id'))}:{_stable_text(edge.get('revision_or_hash')) or '<unpinned>'}"
            )
        elif state == "ambiguous":
            candidates = ",".join(sorted(_stable_text(item) for item in edge.get("candidate_target_keys", []) if _stable_text(item)))
            blockers.append(
                f"dependency_ambiguous:{_stable_text(edge.get('ref_id'))}:{_stable_text(edge.get('revision_or_hash')) or '<unpinned>'}:{candidates}"
            )
    for cycle in list(dependency_state.get("cycles", []) or []):
        if isinstance(cycle, list) and entry_key in cycle:
            blockers.append("dependency_cycle:" + "->".join(_stable_text(item) for item in cycle))
    return tuple(sorted(dict.fromkeys(blockers)))


def _entry_from_projection(
    registry_entry: LearnedCapabilityRegistryEntry,
    projection: LearnedCapabilitySemanticProjection,
    dependency_state: Mapping[str, Any],
) -> LearnedCapabilitySemanticIndexEntry:
    if (
        registry_entry.capability_id != projection.capability_id
        or registry_entry.revision != projection.revision
        or registry_entry.content_hash != projection.content_hash
    ):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_PROJECTION_IDENTITY_MISMATCH")
    blockers = _dependency_blockers(registry_entry.entry_key, dependency_state)
    return LearnedCapabilitySemanticIndexEntry(
        entry_key=registry_entry.entry_key,
        capability_id=registry_entry.capability_id,
        revision=registry_entry.revision,
        content_hash=registry_entry.content_hash,
        semantic_projection_hash=projection.semantic_projection_hash,
        planning_eligible=bool(projection.planning_eligible),
        semantic_relationship_eligible=bool(projection.planning_eligible and not blockers),
        ineligibility_reasons=tuple(projection.ineligibility_reasons),
        dependency_blockers=blockers,
        required_state_predicates=tuple(_predicate_payload(item) for item in projection.required_state_predicates),
        provided_effects=tuple(_predicate_payload(item) for item in projection.provided_effects),
        verification_facts=_verification_payloads(projection),
        context_constraints=_context_payloads(projection),
    )


def _build_indexes(entries: Iterable[LearnedCapabilitySemanticIndexEntry]) -> dict[str, dict[str, list[str]]]:
    names = (
        "provides_fact_key",
        "requires_fact_key",
        "verifies_fact_key",
        "provides_scene_path",
        "requires_scene_path",
    )
    indexes: dict[str, dict[str, set[str]]] = {name: {} for name in names}

    def add(name: str, token: str, entry_key: str) -> None:
        value = _stable_text(token)
        if value:
            indexes[name].setdefault(value, set()).add(entry_key)

    for entry in entries:
        if not entry.semantic_relationship_eligible:
            continue
        for raw in entry.provided_effects:
            predicate = _predicate_from_payload(raw)
            add("provides_fact_key", predicate.fact_key, entry.entry_key)
            add("provides_scene_path", predicate.scene_path, entry.entry_key)
        for raw in entry.required_state_predicates:
            predicate = _predicate_from_payload(raw)
            add("requires_fact_key", predicate.fact_key, entry.entry_key)
            add("requires_scene_path", predicate.scene_path, entry.entry_key)
        for raw in entry.verification_facts:
            predicate = _predicate_from_payload(raw.get("predicate"))
            add("verifies_fact_key", predicate.fact_key, entry.entry_key)
    return {
        name: {token: sorted(values) for token, values in sorted(mapping.items())}
        for name, mapping in indexes.items()
    }


def _build_conflicts(entries: Iterable[LearnedCapabilitySemanticIndexEntry]) -> list[dict[str, Any]]:
    by_path: dict[str, list[tuple[LearnedCapabilitySemanticIndexEntry, CanonicalSceneStatePredicate]]] = {}
    for entry in entries:
        if not entry.semantic_relationship_eligible:
            continue
        for raw in entry.provided_effects:
            predicate = _predicate_from_payload(raw)
            by_path.setdefault(predicate.scene_path, []).append((entry, predicate))
    conflicts: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for scene_path, values in sorted(by_path.items()):
        values.sort(key=lambda item: (item[0].entry_key, item[1].fact_key))
        for index, (left_entry, left_predicate) in enumerate(values):
            for right_entry, right_predicate in values[index + 1 :]:
                if left_entry.entry_key == right_entry.entry_key:
                    continue
                if not predicates_provably_conflict(left_predicate, right_predicate):
                    continue
                first_key, second_key = sorted((left_entry.entry_key, right_entry.entry_key))
                fact_pair = tuple(sorted((left_predicate.fact_key, right_predicate.fact_key)))
                identity = (first_key, second_key, fact_pair[0], fact_pair[1])
                if identity in seen:
                    continue
                seen.add(identity)
                conflicts.append(
                    {
                        "relation": CONFLICTS_WITH_RELATION,
                        "left_entry_key": first_key,
                        "right_entry_key": second_key,
                        "scene_path": scene_path,
                        "left_fact_key": left_predicate.fact_key if left_entry.entry_key == first_key else right_predicate.fact_key,
                        "right_fact_key": right_predicate.fact_key if right_entry.entry_key == second_key else left_predicate.fact_key,
                        "reason": "provided_effects_provably_incompatible",
                    }
                )
    conflicts.sort(key=lambda item: (item["left_entry_key"], item["right_entry_key"], item["scene_path"], item["left_fact_key"], item["right_fact_key"]))
    return conflicts


def _validate_indexes(entries: tuple[LearnedCapabilitySemanticIndexEntry, ...], indexes: Any) -> dict[str, dict[str, list[str]]]:
    if not isinstance(indexes, Mapping):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_INDEXES_INVALID")
    expected = _build_indexes(entries)
    if dict(indexes) != expected:
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_INDEX_MISMATCH")
    return expected


def validate_learned_capability_semantic_index_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    allowed = {
        "schema", "contract", "source_registry_revision", "source_dependency_graph_revision",
        "entries", "indexes", "conflicts", "semantic_index_revision", "state_hash",
    }
    _strict_keys(data, allowed, "SEMANTIC_INDEX_STATE_ADDITIONAL_FIELD")
    if _stable_text(data.get("schema")) != LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA:
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_STATE_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT:
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_STATE_CONTRACT_UNSUPPORTED")
    if not _stable_text(data.get("source_registry_revision")):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_SOURCE_REGISTRY_REVISION_EMPTY")
    if not _stable_text(data.get("source_dependency_graph_revision")):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_SOURCE_DEPENDENCY_GRAPH_REVISION_EMPTY")
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_ENTRIES_INVALID")
    entries = tuple(LearnedCapabilitySemanticIndexEntry.from_dict(item) for item in raw_entries)
    keys = [item.entry_key for item in entries]
    if len(keys) != len(set(keys)):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_DUPLICATE_ENTRY")
    _validate_indexes(entries, data.get("indexes"))
    conflicts = data.get("conflicts")
    if not isinstance(conflicts, list):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_CONFLICTS_INVALID")
    expected_conflicts = _build_conflicts(entries)
    if conflicts != expected_conflicts:
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_CONFLICT_MISMATCH")
    revision_payload = {
        "source_registry_revision": _stable_text(data.get("source_registry_revision")),
        "source_dependency_graph_revision": _stable_text(data.get("source_dependency_graph_revision")),
        "entries": [item.to_dict() for item in entries],
        "indexes": _build_indexes(entries),
        "conflicts": expected_conflicts,
    }
    if _stable_text(data.get("semantic_index_revision")) != _sha256_payload(revision_payload):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_REVISION_MISMATCH")
    if _stable_text(data.get("state_hash")) != _state_hash(data):
        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_STATE_HASH_MISMATCH")
    return deepcopy(data)


class LearnedCapabilitySemanticIndexRepository:
    def __init__(
        self,
        root: str | Path,
        *,
        registry_repository: LearnedCapabilityRegistryRepository | None = None,
        dependency_graph_repository: LearnedCapabilityDependencyGraphRepository | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / LEARNED_CAPABILITY_SEMANTIC_INDEX_FILENAME
        self.registry_repository = registry_repository or LearnedCapabilityRegistryRepository(self.root)
        self.dependency_graph_repository = dependency_graph_repository or LearnedCapabilityDependencyGraphRepository(
            self.root,
            registry_repository=self.registry_repository,
        )
        self._lock = threading.RLock()
        self._lock_path = self.root / f".{LEARNED_CAPABILITY_SEMANTIC_INDEX_FILENAME}.lock"
        self._cached_sig: tuple[int, int] | None = None
        self._cached_state: dict[str, Any] | None = None
        self._cached_entries_by_key: dict[str, LearnedCapabilitySemanticIndexEntry] | None = None

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with self._lock_path.open("a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _load_cached_unlocked(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            self._cached_sig = None
            self._cached_state = None
            self._cached_entries_by_key = None
            return None
        try:
            st = self.path.stat()
            sig = (int(st.st_mtime_ns), int(st.st_size))
            if self._cached_sig == sig and self._cached_state is not None:
                return self._cached_state
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            validated = validate_learned_capability_semantic_index_state(payload)
            self._cached_sig = sig
            self._cached_state = validated
            self._cached_entries_by_key = None
            return validated
        except LearnedCapabilitySemanticIndexError:
            self._cached_sig = None
            self._cached_state = None
            self._cached_entries_by_key = None
            raise
        except Exception as exc:
            self._cached_sig = None
            self._cached_state = None
            self._cached_entries_by_key = None
            raise LearnedCapabilitySemanticIndexError(f"SEMANTIC_INDEX_READ_FAILED: {exc}") from exc

    def _load_unlocked(self) -> dict[str, Any] | None:
        cached = self._load_cached_unlocked()
        return deepcopy(cached) if cached is not None else None

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def peek_metadata(self, *, max_bytes: int = 1_048_576) -> dict[str, Any]:
        """Bounded metadata read without synchronization, lock files or asset I/O."""
        from automation_studio.learned_behavior_library import read_bounded_metadata_file
        if not self._lock.acquire(blocking=False):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_METADATA_BUSY")
        try:
            return validate_learned_capability_semantic_index_state(read_bounded_metadata_file(self.path, max_bytes=max_bytes))
        finally:
            self._lock.release()

    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.root,
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            self._cached_sig = None
            self._cached_state = None
            self._cached_entries_by_key = None
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @observe_background_work("execution_prepare.index._synchronize_readonly")
    def _synchronize_readonly(self) -> Mapping[str, Any]:
        # Prewarm and AP1 share one rebuild. Parsed manifests never outlive this pass.
        with self._lock:
            manifests = {}
            sync_fn = getattr(self.registry_repository, "_synchronize_state_readonly", None)
            registry_state = sync_fn(manifests=manifests) if sync_fn else self.registry_repository.synchronize()
            return self._from_registry(registry_state, manifests)

    def _from_registry(self, registry_state, manifests):
        registry_revision = _stable_text(registry_state.get("registry_revision"))
        dep_loader = getattr(self.dependency_graph_repository, "_load_readonly", self.dependency_graph_repository.load)
        dependency_state = dep_loader()
        if dependency_state is None or _stable_text(dependency_state.get("source_registry_revision")) != registry_revision:
            dependency_state = self.dependency_graph_repository._synchronize_from_registry(registry_state, manifests)
        if _stable_text(dependency_state.get("source_registry_revision")) != registry_revision:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_DEPENDENCY_GRAPH_REGISTRY_REVISION_MISMATCH")
        dependency_revision = _stable_text(dependency_state.get("graph_revision"))
        if not dependency_revision:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_DEPENDENCY_GRAPH_REVISION_EMPTY")

        with self._lock:
            with self._exclusive_file_lock():
                try:
                    current = self._load_cached_unlocked()
                except LearnedCapabilitySemanticIndexError:
                    current = None
                if (
                    current is not None
                    and _stable_text(current.get("source_registry_revision")) == registry_revision
                    and _stable_text(current.get("source_dependency_graph_revision")) == dependency_revision
                ):
                    return current

                entries: list[LearnedCapabilitySemanticIndexEntry] = []
                for raw in list(registry_state.get("entries", []) or []):
                    registry_entry = LearnedCapabilityRegistryEntry.from_dict(raw)
                    manifest_path = (self.root / registry_entry.manifest_relative_path).resolve(strict=False)
                    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else None
                    if manifest_bytes is None or "sha256:" + sha256(manifest_bytes).hexdigest() != registry_entry.manifest_sha256:
                        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_MANIFEST_INTEGRITY_FAILED")
                    manifest = manifests.get(registry_entry.manifest_sha256)
                    if manifest is None:
                        manifest = decode_learned_capability_manifest(manifest_bytes)
                    if (
                        manifest.capability_id != registry_entry.capability_id
                        or manifest.revision != registry_entry.revision
                        or manifest.content_hash != registry_entry.content_hash
                    ):
                        raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_MANIFEST_IDENTITY_MISMATCH")
                    projection = project_learned_capability_semantics(manifest)
                    entries.append(_entry_from_projection(registry_entry, projection, dependency_state))

                entries.sort(key=lambda item: item.entry_key)
                entry_payloads = [item.to_dict() for item in entries]
                indexes = _build_indexes(entries)
                conflicts = _build_conflicts(entries)
                revision_payload = {
                    "source_registry_revision": registry_revision,
                    "source_dependency_graph_revision": dependency_revision,
                    "entries": entry_payloads,
                    "indexes": indexes,
                    "conflicts": conflicts,
                }
                state = {
                    "schema": LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA,
                    "contract": LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT,
                    **revision_payload,
                    "semantic_index_revision": _sha256_payload(revision_payload),
                }
                state["state_hash"] = _state_hash(state)
                validate_learned_capability_semantic_index_state(state)
                self._atomic_write(state)
                try:
                    st = self.path.stat()
                    self._cached_sig = (int(st.st_mtime_ns), int(st.st_size))
                    self._cached_state = state
                    self._cached_entries_by_key = {item.entry_key: item for item in entries}
                except OSError:
                    pass
                return state

    def synchronize(self) -> dict[str, Any]:
        return deepcopy(dict(self._synchronize_readonly()))

    def _state_for_query(
        self,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> Mapping[str, Any]:
        if ensure_current:
            state: Mapping[str, Any] | None = self._synchronize_readonly()
        else:
            with self._lock:
                with self._exclusive_file_lock():
                    state = self._load_cached_unlocked()
        if state is None:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_NOT_MATERIALIZED")
        expected = _stable_text(expected_registry_revision)
        if expected and _stable_text(state.get("source_registry_revision")) != expected:
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_REGISTRY_REVISION_DRIFT")
        return state

    def snapshot(self, *, ensure_current: bool = True) -> dict[str, Any]:
        state = self._state_for_query(ensure_current=ensure_current)
        raw_entries = state.get("entries", ())
        return {
            "schema": LEARNED_CAPABILITY_SEMANTIC_INDEX_SCHEMA,
            "contract": LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT,
            "source_registry_revision": _stable_text(state.get("source_registry_revision")),
            "source_dependency_graph_revision": _stable_text(state.get("source_dependency_graph_revision")),
            "semantic_index_revision": _stable_text(state.get("semantic_index_revision")),
            "entry_count": len(raw_entries),
            "planning_eligible_count": sum(1 for item in raw_entries if isinstance(item, Mapping) and bool(item.get("planning_eligible"))),
            "semantic_relationship_eligible_count": sum(1 for item in raw_entries if isinstance(item, Mapping) and bool(item.get("semantic_relationship_eligible"))),
            "conflict_count": len(state.get("conflicts", ()) or ()),
            "manifest_parse_on_query": False,
            "blueprint_parse_on_query": False,
            "vector_authority": False,
            "planner_authority": False,
            "scheduling_authority": False,
            "runtime_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "controller_authority": False,
            "registry_mutation_authority": False,
        }

    @staticmethod
    def _entries_by_key(state: Mapping[str, Any]) -> dict[str, LearnedCapabilitySemanticIndexEntry]:
        return {
            entry.entry_key: entry
            for entry in (LearnedCapabilitySemanticIndexEntry.from_dict(item) for item in list(state.get("entries", []) or []))
        }

    def _entries_by_key_for_state(self, state: Mapping[str, Any]) -> dict[str, LearnedCapabilitySemanticIndexEntry]:
        with self._lock:
            if state is self._cached_state:
                if self._cached_entries_by_key is None:
                    self._cached_entries_by_key = self._entries_by_key(state)
                return self._cached_entries_by_key
        return self._entries_by_key(state)

    def capabilities_providing(
        self,
        predicate: CanonicalSceneStatePredicate,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]:
        if not isinstance(predicate, CanonicalSceneStatePredicate):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_QUERY_PREDICATE_REQUIRED")
        state = self._state_for_query(expected_registry_revision=expected_registry_revision, ensure_current=ensure_current)
        entries = self._entries_by_key_for_state(state)
        indexes = dict(state.get("indexes", {}) or {})
        candidate_keys = list(dict(indexes.get("provides_scene_path", {}) or {}).get(predicate.scene_path, []) or [])
        matches: list[LearnedCapabilitySemanticRelationMatch] = []
        for entry_key in candidate_keys:
            entry = entries.get(entry_key)
            if entry is None or not entry.semantic_relationship_eligible:
                continue
            for raw in entry.provided_effects:
                effect = _predicate_from_payload(raw)
                if effect_satisfies_predicate(effect, predicate):
                    matches.append(
                        LearnedCapabilitySemanticRelationMatch(
                            relation=PROVIDES_FACT_RELATION,
                            entry=entry,
                            matched_predicate=_predicate_payload(effect),
                            registry_revision=_stable_text(state.get("source_registry_revision")),
                            semantic_index_revision=_stable_text(state.get("semantic_index_revision")),
                        )
                    )
                    break
        matches.sort(key=lambda item: (item.entry.capability_id, item.entry.revision, item.entry.content_hash))
        return tuple(matches)

    def capabilities_requiring(
        self,
        predicate: CanonicalSceneStatePredicate,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]:
        if not isinstance(predicate, CanonicalSceneStatePredicate):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_QUERY_PREDICATE_REQUIRED")
        state = self._state_for_query(expected_registry_revision=expected_registry_revision, ensure_current=ensure_current)
        entries = self._entries_by_key(state)
        indexes = dict(state.get("indexes", {}) or {})
        keys = list(dict(indexes.get("requires_fact_key", {}) or {}).get(predicate.fact_key, []) or [])
        matches = [
            LearnedCapabilitySemanticRelationMatch(
                relation=REQUIRES_FACT_RELATION,
                entry=entries[key],
                matched_predicate=_predicate_payload(predicate),
                registry_revision=_stable_text(state.get("source_registry_revision")),
                semantic_index_revision=_stable_text(state.get("semantic_index_revision")),
            )
            for key in keys
            if key in entries and entries[key].semantic_relationship_eligible
        ]
        matches.sort(key=lambda item: (item.entry.capability_id, item.entry.revision, item.entry.content_hash))
        return tuple(matches)

    def capabilities_verifying(
        self,
        predicate: CanonicalSceneStatePredicate,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[LearnedCapabilitySemanticRelationMatch, ...]:
        if not isinstance(predicate, CanonicalSceneStatePredicate):
            raise LearnedCapabilitySemanticIndexError("SEMANTIC_INDEX_QUERY_PREDICATE_REQUIRED")
        state = self._state_for_query(expected_registry_revision=expected_registry_revision, ensure_current=ensure_current)
        entries = self._entries_by_key(state)
        indexes = dict(state.get("indexes", {}) or {})
        keys = list(dict(indexes.get("verifies_fact_key", {}) or {}).get(predicate.fact_key, []) or [])
        matches = [
            LearnedCapabilitySemanticRelationMatch(
                relation=VERIFIED_BY_RELATION,
                entry=entries[key],
                matched_predicate=_predicate_payload(predicate),
                registry_revision=_stable_text(state.get("source_registry_revision")),
                semantic_index_revision=_stable_text(state.get("semantic_index_revision")),
            )
            for key in keys
            if key in entries and entries[key].semantic_relationship_eligible
        ]
        matches.sort(key=lambda item: (item.entry.capability_id, item.entry.revision, item.entry.content_hash))
        return tuple(matches)

    def conflicts_for(
        self,
        entry_key: str,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[dict[str, Any], ...]:
        state = self._state_for_query(expected_registry_revision=expected_registry_revision, ensure_current=ensure_current)
        key = _stable_text(entry_key)
        return tuple(
            deepcopy(item)
            for item in list(state.get("conflicts", []) or [])
            if key in {_stable_text(item.get("left_entry_key")), _stable_text(item.get("right_entry_key"))}
        )

    def dependency_diagnostics_for(
        self,
        entry_key: str,
        *,
        expected_registry_revision: str = "",
        ensure_current: bool = True,
    ) -> tuple[str, ...]:
        state = self._state_for_query(expected_registry_revision=expected_registry_revision, ensure_current=ensure_current)
        entries = self._entries_by_key(state)
        key = _stable_text(entry_key)
        if key not in entries:
            return ()
        return tuple(entries[key].dependency_blockers)


__all__ = [
    "LEARNED_CAPABILITY_SEMANTIC_INDEX_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_INDEX_STATE_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_INDEX_ENTRY_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_RELATION_MATCH_SCHEMA",
    "LEARNED_CAPABILITY_SEMANTIC_INDEX_CONTRACT",
    "LEARNED_CAPABILITY_SEMANTIC_INDEX_FILENAME",
    "PROVIDES_FACT_RELATION",
    "REQUIRES_FACT_RELATION",
    "VERIFIED_BY_RELATION",
    "CONFLICTS_WITH_RELATION",
    "LearnedCapabilitySemanticIndexError",
    "LearnedCapabilitySemanticIndexEntry",
    "LearnedCapabilitySemanticRelationMatch",
    "LearnedCapabilitySemanticIndexRepository",
    "effect_satisfies_predicate",
    "predicates_provably_conflict",
    "validate_learned_capability_semantic_index_state",
]
