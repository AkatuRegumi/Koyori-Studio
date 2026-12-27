from __future__ import annotations

"""HD11C normal learned-capability retrieval/applicability integration evidence.

HD11C deliberately does *not* add a Human-Demonstration-specific retrieval path.
It consumes committed HD11B projections only to preserve evidence continuity, then
materializes/revalidates the already-existing SC1/SC2 semantic projection over the
same LearnedBehaviorLibrary + LearnedCapabilityRegistry truth used by normal
Resident cognition.

The actual product retrieval/applicability surface remains the pre-existing
``CognitionSemanticCompositionActivation`` wired by ``ResidentProductProcess`` and
reached through the normal Resident control operation.  This module never calls
that product surface on behalf of the caller and never creates a parallel wrapper
that could become execution authority.

Authority boundary:
- LearnedCapabilityManifest remains semantic/identity truth.
- LearnedBehaviorLibrary remains explicit local membership truth.
- LearnedCapabilityRegistry remains rebuildable derived metadata.
- LearnedCapabilitySemanticIndex remains rebuildable derived semantic knowledge.
- SA1/SC3 remains proposal-only retrieval/planning over fresh product SceneState.
- HD11C never authors a Blueprint, materializes a composition, constructs a
  RuntimePlan, invokes Runner, owns Capture, observes/dispatches input, or invokes
  a model.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.human_demonstration_learned_capability_registry_synchronization import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
    validate_human_demonstration_learned_capability_registry_synchronization,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_dependency_graph import (
    LearnedCapabilityDependencyGraphRepository,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import (
    LEARNED_CAPABILITY_SEMANTIC_INDEX_ENTRY_SCHEMA,
    LearnedCapabilitySemanticIndexEntry,
    LearnedCapabilitySemanticIndexError,
    LearnedCapabilitySemanticIndexRepository,
    validate_learned_capability_semantic_index_state,
)


HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA = (
    "human_demonstration_learned_capability_retrieval_applicability_integration_projection_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT = (
    "hd11b_existing_registry_to_existing_sc1_sc2_semantic_projection_normal_sa1_product_retrieval_"
    "compatibility_no_hd_specific_retriever_no_materialization_no_execution_authority_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RECORD_SCHEMA = (
    "human_demonstration_learned_capability_retrieval_applicability_record_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RESIDUAL_SCHEMA = (
    "human_demonstration_learned_capability_retrieval_applicability_residual_v0_1"
)
MAX_SOURCES = 64
MAX_RECORDS = 4096
MAX_RESIDUALS = 4096


class HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_text(value: Any, *, code: str = "HD11C_TEXT_REQUIRED") -> str:
    result = str(value or "").strip()
    if not result:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(code)
    return result


def _entry_by_key(state: Mapping[str, Any]) -> dict[str, LearnedCapabilitySemanticIndexEntry]:
    result: dict[str, LearnedCapabilitySemanticIndexEntry] = {}
    for raw in list(state.get("entries", []) or []):
        entry = LearnedCapabilitySemanticIndexEntry.from_dict(raw)
        if entry.entry_key in result:
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                "HD11C_SEMANTIC_INDEX_DUPLICATE_ENTRY_KEY"
            )
        result[entry.entry_key] = entry
    return result


def integrate_human_demonstration_learned_capability_retrieval_applicability(
    sources: Iterable[Mapping[str, Any]], *, library_root: str | Path
) -> dict[str, Any]:
    """Project committed HD11B lineage into the existing semantic knowledge stack.

    ``sources`` are continuity evidence only.  Current Library/Registry truth under
    ``library_root`` remains authoritative.  If that truth has advanced beyond the
    committed HD11B source revision, HD11C fails closed and requires a fresh HD11B
    projection instead of silently attaching stale learning evidence to new state.
    """

    validated_sources = [
        validate_human_demonstration_learned_capability_registry_synchronization(item)
        for item in sources
    ]
    if not validated_sources:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
            "HD11C_AT_LEAST_ONE_HD11B_SOURCE_REQUIRED"
        )
    if len(validated_sources) > MAX_SOURCES:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
            "HD11C_SOURCE_LIMIT_EXCEEDED"
        )

    root = Path(library_root).expanduser().resolve(strict=False)
    library = LearnedBehaviorLibraryRepository(root)
    registry = LearnedCapabilityRegistryRepository(root, library_repository=library)
    dependency = LearnedCapabilityDependencyGraphRepository(root, registry_repository=registry)
    semantic = LearnedCapabilitySemanticIndexRepository(
        root,
        registry_repository=registry,
        dependency_graph_repository=dependency,
    )

    try:
        semantic_state = validate_learned_capability_semantic_index_state(semantic.synchronize())
    except LearnedCapabilitySemanticIndexError as exc:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(str(exc)) from exc

    source_registry_revisions = {
        _stable_text(item.get("registry_revision"), code="HD11C_SOURCE_REGISTRY_REVISION_INVALID")
        for item in validated_sources
    }
    if len(source_registry_revisions) != 1:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
            "HD11C_SOURCE_REGISTRY_REVISION_SET_AMBIGUOUS"
        )
    source_registry_revision = next(iter(source_registry_revisions))
    semantic_source_registry_revision = _stable_text(
        semantic_state.get("source_registry_revision"), code="HD11C_SEMANTIC_SOURCE_REGISTRY_REVISION_INVALID"
    )
    if semantic_source_registry_revision != source_registry_revision:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
            "HD11C_SOURCE_REGISTRY_REVISION_DRIFT_REQUIRES_FRESH_HD11B"
        )

    semantic_entries = _entry_by_key(semantic_state)
    records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in validated_sources:
        source_hash = _stable_text(source.get("projection_hash"), code="HD11C_SOURCE_PROJECTION_HASH_INVALID")
        for raw in list(source.get("registry_synchronization_records", []) or []):
            entry_key = _stable_text(raw.get("registry_entry_key"), code="HD11C_SOURCE_REGISTRY_ENTRY_KEY_INVALID")
            semantic_entry = semantic_entries.get(entry_key)
            if semantic_entry is None:
                raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                    "HD11C_SOURCE_REGISTRY_ENTRY_MISSING_FROM_SEMANTIC_INDEX"
                )
            capability_id = _stable_text(raw.get("capability_id"), code="HD11C_SOURCE_CAPABILITY_ID_INVALID")
            revision = _stable_text(raw.get("learned_capability_revision"), code="HD11C_SOURCE_REVISION_INVALID")
            content_hash = _stable_text(raw.get("learned_capability_content_hash"), code="HD11C_SOURCE_CONTENT_HASH_INVALID")
            if (
                semantic_entry.capability_id != capability_id
                or semantic_entry.revision != revision
                or semantic_entry.content_hash != content_hash
            ):
                raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                    "HD11C_SOURCE_SEMANTIC_INDEX_IDENTITY_MISMATCH"
                )
            records.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RECORD_SCHEMA,
                    "source_hd11b_projection_hash": source_hash,
                    "source_registry_entry_key": entry_key,
                    "capability_id": capability_id,
                    "learned_capability_revision": revision,
                    "learned_capability_content_hash": content_hash,
                    "semantic_projection_hash": semantic_entry.semantic_projection_hash,
                    "planning_eligible": bool(semantic_entry.planning_eligible),
                    "semantic_relationship_eligible": bool(semantic_entry.semantic_relationship_eligible),
                    "ineligibility_reasons": list(semantic_entry.ineligibility_reasons),
                    "dependency_blockers": list(semantic_entry.dependency_blockers),
                    "required_state_predicates": [deepcopy(item) for item in semantic_entry.required_state_predicates],
                    "provided_effects": [deepcopy(item) for item in semantic_entry.provided_effects],
                    "context_constraints": [deepcopy(item) for item in semantic_entry.context_constraints],
                    "normal_product_retrieval_candidate_eligible": bool(
                        semantic_entry.planning_eligible and semantic_entry.semantic_relationship_eligible
                    ),
                    "execution_authority_granted": False,
                }
            )

        for raw in list(source.get("registry_synchronization_residuals", []) or []):
            residual_id = _stable_text(
                raw.get("human_demonstration_learned_capability_registry_synchronization_residual_id"),
                code="HD11C_SOURCE_RESIDUAL_ID_INVALID",
            )
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RESIDUAL_SCHEMA,
                    "human_demonstration_learned_capability_retrieval_applicability_residual_id": (
                        "hd11c.residual." + sha256(f"{source_hash}\0{residual_id}".encode("utf-8")).hexdigest()[:24]
                    ),
                    "source_hd11b_projection_hash": source_hash,
                    "source_hd11b_residual_id": residual_id,
                    "semantic_index_entry_fabricated": False,
                    "retrieval_candidate_fabricated": False,
                    "execution_authority_granted": False,
                }
            )

    if len(records) > MAX_RECORDS:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RECORD_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RESIDUAL_LIMIT_EXCEEDED")

    records.sort(key=lambda item: (item["capability_id"], item["learned_capability_revision"], item["source_hd11b_projection_hash"]))
    residuals.sort(key=lambda item: item["human_demonstration_learned_capability_retrieval_applicability_residual_id"])

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT,
        "source_hd11b_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
        "source_hd11b_projections": [deepcopy(item) for item in validated_sources],
        "source_hd11b_projection_count": len(validated_sources),
        "source_registry_revision": source_registry_revision,
        "source_dependency_graph_revision": _stable_text(
            semantic_state.get("source_dependency_graph_revision"), code="HD11C_DEPENDENCY_GRAPH_REVISION_INVALID"
        ),
        "semantic_index_revision": _stable_text(
            semantic_state.get("semantic_index_revision"), code="HD11C_SEMANTIC_INDEX_REVISION_INVALID"
        ),
        "semantic_index_state_hash": _stable_text(
            semantic_state.get("state_hash"), code="HD11C_SEMANTIC_INDEX_STATE_HASH_INVALID"
        ),
        "semantic_index_entry_count": len(semantic_entries),
        "planning_eligible_entry_count": sum(1 for item in semantic_entries.values() if item.planning_eligible),
        "semantic_relationship_eligible_entry_count": sum(
            1 for item in semantic_entries.values() if item.semantic_relationship_eligible
        ),
        "retrieval_applicability_records": records,
        "retrieval_applicability_record_count": len(records),
        "source_registry_entry_projected_count": len(records),
        "normal_product_retrieval_candidate_eligible_count": sum(
            1 for item in records if item["normal_product_retrieval_candidate_eligible"]
        ),
        "retrieval_applicability_residuals": residuals,
        "retrieval_applicability_residual_count": len(residuals),
        "existing_semantic_contract_reused": True,
        "existing_semantic_index_reused": True,
        "normal_product_sa1_surface_reused": True,
        "hd_specific_retriever_created": False,
        "library_truth_mutated": False,
        "registry_mutated": False,
        "semantic_truth_rewritten": False,
        "blueprint_authored": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "stop_before_materialization_and_execution": True,
    }
    return {**payload_without_hash, "projection_hash": _sha_payload(payload_without_hash)}


def validate_human_demonstration_learned_capability_retrieval_applicability_integration(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_PROJECTION_CONTRACT_UNSUPPORTED")

    sources = list(data.get("source_hd11b_projections", []) or [])
    if len(sources) != int(data.get("source_hd11b_projection_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_SOURCE_COUNT_MISMATCH")
    for source in sources:
        validate_human_demonstration_learned_capability_registry_synchronization(source)

    records = list(data.get("retrieval_applicability_records", []) or [])
    residuals = list(data.get("retrieval_applicability_residuals", []) or [])
    if len(records) != int(data.get("retrieval_applicability_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RECORD_COUNT_MISMATCH")
    if len(records) != int(data.get("source_registry_entry_projected_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_PROJECTED_COUNT_MISMATCH")
    if len(residuals) != int(data.get("retrieval_applicability_residual_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RESIDUAL_COUNT_MISMATCH")

    for key in ("source_registry_revision", "source_dependency_graph_revision", "semantic_index_revision", "semantic_index_state_hash"):
        if not str(data.get(key) or "").startswith("sha256:"):
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                f"HD11C_{key.upper()}_INVALID"
            )

    eligible_count = 0
    for item in records:
        if str(item.get("schema") or "") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RECORD_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RECORD_SCHEMA_INVALID")
        if not str(item.get("semantic_projection_hash") or "").startswith("sha256:"):
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RECORD_SEMANTIC_HASH_INVALID")
        if bool(item.get("normal_product_retrieval_candidate_eligible")):
            eligible_count += 1
            if not bool(item.get("planning_eligible")) or not bool(item.get("semantic_relationship_eligible")):
                raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                    "HD11C_RECORD_ELIGIBILITY_INCONSISTENT"
                )
        if bool(item.get("execution_authority_granted")):
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError(
                "HD11C_RECORD_EXECUTION_AUTHORITY_FORBIDDEN"
            )
    if eligible_count != int(data.get("normal_product_retrieval_candidate_eligible_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_ELIGIBLE_COUNT_MISMATCH")

    for item in residuals:
        if str(item.get("schema") or "") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RESIDUAL_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RESIDUAL_SCHEMA_INVALID")
        if (
            bool(item.get("semantic_index_entry_fabricated"))
            or bool(item.get("retrieval_candidate_fabricated"))
            or bool(item.get("execution_authority_granted"))
        ):
            raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_RESIDUAL_FABRICATION_FORBIDDEN")

    if not bool(data.get("existing_semantic_contract_reused")) or not bool(data.get("existing_semantic_index_reused")):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_EXISTING_SEMANTIC_STACK_REQUIRED")
    if not bool(data.get("normal_product_sa1_surface_reused")) or bool(data.get("hd_specific_retriever_created")):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_NORMAL_PRODUCT_RETRIEVAL_SURFACE_REQUIRED")

    required_false = (
        "library_truth_mutated",
        "registry_mutated",
        "semantic_truth_rewritten",
        "blueprint_authored",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "input_observed",
        "input_dispatched",
        "model_inference_performed",
    )
    if any(bool(data.get(key)) for key in required_false):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_FORBIDDEN_AUTHORITY_ASSERTED")
    if not bool(data.get("stop_before_materialization_and_execution")):
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_STOP_BOUNDARY_REQUIRED")

    expected_hash = _sha_payload({key: deepcopy(value) for key, value in data.items() if key != "projection_hash"})
    if str(data.get("projection_hash") or "") != expected_hash:
        raise HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError("HD11C_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RECORD_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_RESIDUAL_SCHEMA",
    "HumanDemonstrationLearnedCapabilityRetrievalApplicabilityIntegrationError",
    "integrate_human_demonstration_learned_capability_retrieval_applicability",
    "validate_human_demonstration_learned_capability_retrieval_applicability_integration",
]
