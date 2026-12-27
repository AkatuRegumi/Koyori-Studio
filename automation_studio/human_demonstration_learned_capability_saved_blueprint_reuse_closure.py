from __future__ import annotations

"""HD11D continuity evidence for normal SA2/SC4 Saved Blueprint reuse closure.

The module intentionally does not materialize a Blueprint itself. It consumes committed
HD11C projections, revalidates the current existing semantic-index snapshot, and records
which learned-capability entries remain eligible to enter the *existing* normal Resident
SA1 -> explicit SA2 -> SC4 product path.

The focused product gate exercises that pre-existing Resident control path directly on a
fresh learned capability and proves normal Saved Blueprint v2 materialization. Product
runtime code never imports this HD11D evidence module.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.human_demonstration_learned_capability_retrieval_applicability_integration import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA,
    validate_human_demonstration_learned_capability_retrieval_applicability_integration,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository


HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA = (
    "human_demonstration_learned_capability_saved_blueprint_reuse_closure_projection_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_CONTRACT = (
    "hd11c_committed_retrieval_lineage_exact_current_semantic_snapshot_existing_resident_sa1_"
    "explicit_sa2_existing_sc4_normal_saved_blueprint_reuse_surface_no_hd_runtime_no_execution_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RECORD_SCHEMA = (
    "human_demonstration_learned_capability_saved_blueprint_reuse_record_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RESIDUAL_SCHEMA = (
    "human_demonstration_learned_capability_saved_blueprint_reuse_residual_v0_1"
)


class HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, code: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError(code)
    return result


def project_human_demonstration_learned_capability_saved_blueprint_reuse_closure(
    sources: Iterable[Mapping[str, Any]], *, library_root: str | Path
) -> dict[str, Any]:
    validated = [
        validate_human_demonstration_learned_capability_retrieval_applicability_integration(item)
        for item in sources
    ]
    if not validated:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_AT_LEAST_ONE_HD11C_SOURCE_REQUIRED")

    root = Path(library_root).expanduser().resolve(strict=False)
    library = LearnedBehaviorLibraryRepository(root)
    registry = LearnedCapabilityRegistryRepository(root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(root, registry_repository=registry)
    semantic_state = dict(semantic.synchronize() or {})
    current_registry_revision = _text(semantic_state.get("source_registry_revision"), "HD11D_REGISTRY_REVISION_INVALID")
    current_semantic_revision = _text(semantic_state.get("semantic_index_revision"), "HD11D_SEMANTIC_REVISION_INVALID")

    source_registry_revisions = {_text(item.get("source_registry_revision"), "HD11D_SOURCE_REGISTRY_REVISION_INVALID") for item in validated}
    source_semantic_revisions = {_text(item.get("semantic_index_revision"), "HD11D_SOURCE_SEMANTIC_REVISION_INVALID") for item in validated}
    if source_registry_revisions != {current_registry_revision}:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_REGISTRY_REVISION_DRIFT_REQUIRES_FRESH_HD11C")
    if source_semantic_revisions != {current_semantic_revision}:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_SEMANTIC_REVISION_DRIFT_REQUIRES_FRESH_HD11C")

    semantic_entries = {str(item.get("entry_key") or ""): item for item in list(semantic_state.get("entries", []) or [])}
    records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    for source in validated:
        source_hash = _text(source.get("projection_hash"), "HD11D_SOURCE_HASH_INVALID")
        for row in list(source.get("retrieval_applicability_records", []) or []):
            entry_key = _text(row.get("source_registry_entry_key"), "HD11D_ENTRY_KEY_INVALID")
            current = semantic_entries.get(entry_key)
            if current is None:
                raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_SEMANTIC_ENTRY_MISSING")
            if (
                str(current.get("capability_id") or "") != str(row.get("capability_id") or "")
                or str(current.get("revision") or "") != str(row.get("learned_capability_revision") or "")
                or str(current.get("content_hash") or "") != str(row.get("learned_capability_content_hash") or "")
            ):
                raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_SEMANTIC_ENTRY_IDENTITY_DRIFT")
            records.append({
                "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RECORD_SCHEMA,
                "source_hd11c_projection_hash": source_hash,
                "source_registry_entry_key": entry_key,
                "capability_id": row["capability_id"],
                "learned_capability_revision": row["learned_capability_revision"],
                "learned_capability_content_hash": row["learned_capability_content_hash"],
                "semantic_projection_hash": row["semantic_projection_hash"],
                "normal_product_retrieval_candidate_eligible": bool(row.get("normal_product_retrieval_candidate_eligible")),
                "normal_product_sa2_revalidation_candidate": bool(row.get("normal_product_retrieval_candidate_eligible")),
                "saved_blueprint_materialized_by_hd11d_projection": False,
                "execution_authority_granted": False,
            })
        for row in list(source.get("retrieval_applicability_residuals", []) or []):
            rid = _text(row.get("human_demonstration_learned_capability_retrieval_applicability_residual_id"), "HD11D_RESIDUAL_ID_INVALID")
            residuals.append({
                "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RESIDUAL_SCHEMA,
                "human_demonstration_learned_capability_saved_blueprint_reuse_residual_id": "hd11d.residual." + sha256(f"{source_hash}\0{rid}".encode()).hexdigest()[:24],
                "source_hd11c_projection_hash": source_hash,
                "source_hd11c_residual_id": rid,
                "saved_blueprint_fabricated": False,
                "execution_authority_granted": False,
            })

    records.sort(key=lambda x: (x["capability_id"], x["learned_capability_revision"], x["source_hd11c_projection_hash"]))
    residuals.sort(key=lambda x: x["human_demonstration_learned_capability_saved_blueprint_reuse_residual_id"])
    base = {
        "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_CONTRACT,
        "source_hd11c_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA,
        "source_hd11c_projections": [deepcopy(item) for item in validated],
        "source_hd11c_projection_count": len(validated),
        "source_registry_revision": current_registry_revision,
        "semantic_index_revision": current_semantic_revision,
        "saved_blueprint_reuse_records": records,
        "saved_blueprint_reuse_record_count": len(records),
        "normal_product_sa2_revalidation_candidate_count": sum(1 for x in records if x["normal_product_sa2_revalidation_candidate"]),
        "saved_blueprint_reuse_residuals": residuals,
        "saved_blueprint_reuse_residual_count": len(residuals),
        "existing_resident_sa1_surface_reused": True,
        "existing_sa2_final_admission_surface_reused": True,
        "existing_sc4_materialization_surface_reused": True,
        "hd_specific_materializer_created": False,
        "library_truth_mutated": False,
        "registry_mutated": False,
        "semantic_index_mutated": False,
        "blueprint_materialized_by_projection": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "stop_before_normal_saved_blueprint_submission_and_execution": True,
    }
    return {**base, "projection_hash": _hash(base)}


def validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_CONTRACT:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_PROJECTION_CONTRACT_UNSUPPORTED")
    sources = list(data.get("source_hd11c_projections", []) or [])
    if len(sources) != int(data.get("source_hd11c_projection_count", -1)):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_SOURCE_COUNT_MISMATCH")
    for source in sources:
        validate_human_demonstration_learned_capability_retrieval_applicability_integration(source)
    records = list(data.get("saved_blueprint_reuse_records", []) or [])
    residuals = list(data.get("saved_blueprint_reuse_residuals", []) or [])
    if len(records) != int(data.get("saved_blueprint_reuse_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RECORD_COUNT_MISMATCH")
    if len(residuals) != int(data.get("saved_blueprint_reuse_residual_count", -1)):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RESIDUAL_COUNT_MISMATCH")
    candidate_count = 0
    for row in records:
        if row.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RECORD_SCHEMA:
            raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RECORD_SCHEMA_INVALID")
        if bool(row.get("normal_product_sa2_revalidation_candidate")):
            candidate_count += 1
        if bool(row.get("saved_blueprint_materialized_by_hd11d_projection")) or bool(row.get("execution_authority_granted")):
            raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RECORD_AUTHORITY_FORBIDDEN")
    if candidate_count != int(data.get("normal_product_sa2_revalidation_candidate_count", -1)):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_CANDIDATE_COUNT_MISMATCH")
    for row in residuals:
        if row.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_RESIDUAL_SCHEMA:
            raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RESIDUAL_SCHEMA_INVALID")
        if bool(row.get("saved_blueprint_fabricated")) or bool(row.get("execution_authority_granted")):
            raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_RESIDUAL_FABRICATION_FORBIDDEN")
    for key in ("existing_resident_sa1_surface_reused", "existing_sa2_final_admission_surface_reused", "existing_sc4_materialization_surface_reused"):
        if data.get(key) is not True:
            raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_EXISTING_PRODUCT_SURFACE_REQUIRED")
    if data.get("hd_specific_materializer_created") is not False:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_HD_SPECIFIC_MATERIALIZER_FORBIDDEN")
    forbidden = ("library_truth_mutated", "registry_mutated", "semantic_index_mutated", "blueprint_materialized_by_projection", "runtime_plan_constructed", "runner_invoked", "capture_owned", "input_observed", "input_dispatched", "model_inference_performed")
    if any(bool(data.get(key)) for key in forbidden):
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_FORBIDDEN_AUTHORITY_ASSERTED")
    if data.get("stop_before_normal_saved_blueprint_submission_and_execution") is not True:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_STOP_BOUNDARY_REQUIRED")
    expected = _hash({k: deepcopy(v) for k, v in data.items() if k != "projection_hash"})
    if data.get("projection_hash") != expected:
        raise HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError("HD11D_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_CONTRACT",
    "HumanDemonstrationLearnedCapabilitySavedBlueprintReuseClosureError",
    "project_human_demonstration_learned_capability_saved_blueprint_reuse_closure",
    "validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure",
]
