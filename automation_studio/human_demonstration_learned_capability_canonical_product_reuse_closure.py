from __future__ import annotations

"""HD11E continuity evidence for normal canonical Saved Blueprint product reuse.

This module is deliberately validation/projection-only.  It consumes committed HD11D
lineage, revalidates the current Library/Registry/Semantic snapshot, and records which
learned-capability reuse records remain eligible for the *existing* normal product path:

    Resident submit_saved_blueprint -> ResidentRequestInbox -> ResidentApplicationHost
    -> CanonicalApplicationRunService -> standard compiler -> unique Runner

The focused product gate exercises that pre-existing path directly after a fresh
SA1 -> explicit SA2 -> SC4 materialization.  Product runtime never imports this module.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.human_demonstration_learned_capability_saved_blueprint_reuse_closure import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA,
    validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository


HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA = (
    "human_demonstration_learned_capability_canonical_product_reuse_closure_projection_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT = (
    "hd11d_committed_normal_saved_blueprint_reuse_lineage_exact_current_semantic_snapshot_"
    "existing_resident_submit_saved_blueprint_existing_request_inbox_existing_resident_host_"
    "canonical_application_standard_compiler_unique_runner_result_receipt_no_hd_runtime_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RECORD_SCHEMA = (
    "human_demonstration_learned_capability_canonical_product_reuse_record_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RESIDUAL_SCHEMA = (
    "human_demonstration_learned_capability_canonical_product_reuse_residual_v0_1"
)


class HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, code: str) -> str:
    result = str(value or "").strip()
    if not result:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(code)
    return result


def project_human_demonstration_learned_capability_canonical_product_reuse_closure(
    sources: Iterable[Mapping[str, Any]], *, library_root: str | Path
) -> dict[str, Any]:
    validated = [
        validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(item)
        for item in sources
    ]
    if not validated:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_AT_LEAST_ONE_HD11D_SOURCE_REQUIRED"
        )

    root = Path(library_root).expanduser().resolve(strict=False)
    library = LearnedBehaviorLibraryRepository(root)
    registry = LearnedCapabilityRegistryRepository(root, library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(root, registry_repository=registry)
    semantic_state = dict(semantic.synchronize() or {})
    current_registry_revision = _text(
        semantic_state.get("source_registry_revision"), "HD11E_REGISTRY_REVISION_INVALID"
    )
    current_semantic_revision = _text(
        semantic_state.get("semantic_index_revision"), "HD11E_SEMANTIC_REVISION_INVALID"
    )

    source_registry_revisions = {
        _text(item.get("source_registry_revision"), "HD11E_SOURCE_REGISTRY_REVISION_INVALID")
        for item in validated
    }
    source_semantic_revisions = {
        _text(item.get("semantic_index_revision"), "HD11E_SOURCE_SEMANTIC_REVISION_INVALID")
        for item in validated
    }
    if source_registry_revisions != {current_registry_revision}:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_REGISTRY_REVISION_DRIFT_REQUIRES_FRESH_HD11D"
        )
    if source_semantic_revisions != {current_semantic_revision}:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_SEMANTIC_REVISION_DRIFT_REQUIRES_FRESH_HD11D"
        )

    records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    for source in validated:
        source_hash = _text(source.get("projection_hash"), "HD11E_SOURCE_HASH_INVALID")
        for row in list(source.get("saved_blueprint_reuse_records", []) or []):
            records.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RECORD_SCHEMA,
                    "source_hd11d_projection_hash": source_hash,
                    "source_registry_entry_key": _text(row.get("source_registry_entry_key"), "HD11E_ENTRY_KEY_INVALID"),
                    "capability_id": _text(row.get("capability_id"), "HD11E_CAPABILITY_ID_INVALID"),
                    "learned_capability_revision": _text(
                        row.get("learned_capability_revision"), "HD11E_CAPABILITY_REVISION_INVALID"
                    ),
                    "learned_capability_content_hash": _text(
                        row.get("learned_capability_content_hash"), "HD11E_CAPABILITY_CONTENT_HASH_INVALID"
                    ),
                    "semantic_projection_hash": _text(
                        row.get("semantic_projection_hash"), "HD11E_SEMANTIC_PROJECTION_HASH_INVALID"
                    ),
                    "normal_saved_blueprint_materialization_candidate": bool(
                        row.get("normal_product_sa2_revalidation_candidate")
                    ),
                    "normal_saved_blueprint_submission_candidate": bool(
                        row.get("normal_product_sa2_revalidation_candidate")
                    ),
                    "product_submission_performed_by_hd11e_projection": False,
                    "runtime_plan_constructed_by_hd11e_projection": False,
                    "runner_invoked_by_hd11e_projection": False,
                    "execution_authority_granted": False,
                }
            )
        for row in list(source.get("saved_blueprint_reuse_residuals", []) or []):
            rid = _text(
                row.get("human_demonstration_learned_capability_saved_blueprint_reuse_residual_id"),
                "HD11E_RESIDUAL_ID_INVALID",
            )
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RESIDUAL_SCHEMA,
                    "human_demonstration_learned_capability_canonical_product_reuse_residual_id": (
                        "hd11e.residual."
                        + sha256(f"{source_hash}\0{rid}".encode("utf-8")).hexdigest()[:24]
                    ),
                    "source_hd11d_projection_hash": source_hash,
                    "source_hd11d_residual_id": rid,
                    "saved_blueprint_fabricated": False,
                    "product_run_fabricated": False,
                    "execution_authority_granted": False,
                }
            )

    records.sort(
        key=lambda x: (
            x["capability_id"],
            x["learned_capability_revision"],
            x["source_hd11d_projection_hash"],
        )
    )
    residuals.sort(
        key=lambda x: x[
            "human_demonstration_learned_capability_canonical_product_reuse_residual_id"
        ]
    )
    base = {
        "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT,
        "source_hd11d_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_SAVED_BLUEPRINT_REUSE_CLOSURE_SCHEMA,
        "source_hd11d_projections": [deepcopy(item) for item in validated],
        "source_hd11d_projection_count": len(validated),
        "source_registry_revision": current_registry_revision,
        "semantic_index_revision": current_semantic_revision,
        "canonical_product_reuse_records": records,
        "canonical_product_reuse_record_count": len(records),
        "normal_saved_blueprint_submission_candidate_count": sum(
            1 for item in records if item["normal_saved_blueprint_submission_candidate"]
        ),
        "canonical_product_reuse_residuals": residuals,
        "canonical_product_reuse_residual_count": len(residuals),
        "existing_resident_submit_saved_blueprint_surface_reused": True,
        "existing_resident_request_inbox_reused": True,
        "existing_resident_application_host_reused": True,
        "existing_canonical_application_run_service_reused": True,
        "existing_standard_compiler_required": True,
        "existing_unique_runner_required": True,
        "hd_specific_execution_path_created": False,
        "library_truth_mutated": False,
        "registry_mutated": False,
        "semantic_index_mutated": False,
        "blueprint_materialized_by_projection": False,
        "product_submission_performed_by_projection": False,
        "runtime_plan_constructed_by_projection": False,
        "runner_invoked_by_projection": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "stop_before_independent_learning_chapter_acceptance": True,
    }
    return {**base, "projection_hash": _hash(base)}


def validate_human_demonstration_learned_capability_canonical_product_reuse_closure(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    sources = list(data.get("source_hd11d_projections", []) or [])
    if len(sources) != int(data.get("source_hd11d_projection_count", -1)):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_SOURCE_COUNT_MISMATCH"
        )
    for source in sources:
        validate_human_demonstration_learned_capability_saved_blueprint_reuse_closure(source)

    records = list(data.get("canonical_product_reuse_records", []) or [])
    residuals = list(data.get("canonical_product_reuse_residuals", []) or [])
    if len(records) != int(data.get("canonical_product_reuse_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_RECORD_COUNT_MISMATCH"
        )
    if len(residuals) != int(data.get("canonical_product_reuse_residual_count", -1)):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_RESIDUAL_COUNT_MISMATCH"
        )
    candidate_count = 0
    for row in records:
        if row.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RECORD_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
                "HD11E_RECORD_SCHEMA_INVALID"
            )
        if bool(row.get("normal_saved_blueprint_submission_candidate")):
            candidate_count += 1
        if any(
            bool(row.get(key))
            for key in (
                "product_submission_performed_by_hd11e_projection",
                "runtime_plan_constructed_by_hd11e_projection",
                "runner_invoked_by_hd11e_projection",
                "execution_authority_granted",
            )
        ):
            raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
                "HD11E_RECORD_AUTHORITY_FORBIDDEN"
            )
    if candidate_count != int(data.get("normal_saved_blueprint_submission_candidate_count", -1)):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_CANDIDATE_COUNT_MISMATCH"
        )
    for row in residuals:
        if row.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_RESIDUAL_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
                "HD11E_RESIDUAL_SCHEMA_INVALID"
            )
        if bool(row.get("saved_blueprint_fabricated")) or bool(row.get("product_run_fabricated")) or bool(
            row.get("execution_authority_granted")
        ):
            raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
                "HD11E_RESIDUAL_FABRICATION_FORBIDDEN"
            )

    for key in (
        "existing_resident_submit_saved_blueprint_surface_reused",
        "existing_resident_request_inbox_reused",
        "existing_resident_application_host_reused",
        "existing_canonical_application_run_service_reused",
        "existing_standard_compiler_required",
        "existing_unique_runner_required",
    ):
        if data.get(key) is not True:
            raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
                "HD11E_EXISTING_PRODUCT_EXECUTION_SURFACE_REQUIRED"
            )
    if data.get("hd_specific_execution_path_created") is not False:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_HD_SPECIFIC_EXECUTION_PATH_FORBIDDEN"
        )
    forbidden = (
        "library_truth_mutated",
        "registry_mutated",
        "semantic_index_mutated",
        "blueprint_materialized_by_projection",
        "product_submission_performed_by_projection",
        "runtime_plan_constructed_by_projection",
        "runner_invoked_by_projection",
        "capture_owned",
        "input_observed",
        "input_dispatched",
        "model_inference_performed",
    )
    if any(bool(data.get(key)) for key in forbidden):
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_FORBIDDEN_AUTHORITY_ASSERTED"
        )
    if data.get("stop_before_independent_learning_chapter_acceptance") is not True:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_STOP_BOUNDARY_REQUIRED"
        )
    expected = _hash({k: deepcopy(v) for k, v in data.items() if k != "projection_hash"})
    if data.get("projection_hash") != expected:
        raise HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError(
            "HD11E_PROJECTION_HASH_MISMATCH"
        )
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_CANONICAL_PRODUCT_REUSE_CLOSURE_CONTRACT",
    "HumanDemonstrationLearnedCapabilityCanonicalProductReuseClosureError",
    "project_human_demonstration_learned_capability_canonical_product_reuse_closure",
    "validate_human_demonstration_learned_capability_canonical_product_reuse_closure",
]
