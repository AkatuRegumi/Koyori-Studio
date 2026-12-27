from __future__ import annotations

"""HD9E proposal-only exact ordered state-pair recurrence evidence.

HD9D gives explicit human before/after state descriptions deterministic opaque
predicate identities and an ordered before->after pair signature.  HD9E asks a
narrower follow-up question: does the *same exact ordered pair signature* recur
across multiple independently grounded semantic subjects?

This is still structural evidence only.  Equality of opaque predicate ids or
ordered pair signatures does not become semantic truth, verified precondition,
verified effect, Capability identity, or CapabilityCandidate truth here.

Independence is counted by grounded source subject identity (source_kind +
source_subject_id), not by HD9D container count, HD9C projection count, label,
window identity, or duplicate occurrences.  A recurrence candidate requires at
least three distinct grounded source subjects carrying the same exact ordered
pair signature.  Repeated occurrences of one subject never fake independence.

No natural-language semantic parsing, causal attribution, Capability boundary
or granularity inference, Registry promotion, Blueprint/RuntimePlan
materialization, Runner invocation, Capture ownership, input authority, or
model inference is introduced here.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.supervised_semantic_state_predicate_proposal import (
    SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
    validate_supervised_semantic_state_predicate_proposals,
)


SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA = (
    "supervised_semantic_state_pair_recurrence_evidence_projection_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CANDIDATE_SCHEMA = (
    "supervised_semantic_state_pair_recurrence_candidate_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_RESIDUAL_SCHEMA = (
    "supervised_semantic_state_pair_recurrence_residual_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT = (
    "deterministic_readonly_hd9e_exact_ordered_state_pair_recurrence_evidence_over_validated_"
    "hd9d_opaque_human_state_pair_proposals_min_three_distinct_grounded_source_subjects_same_"
    "exact_ordered_pair_signature_duplicate_subject_occurrences_never_fake_independence_source_"
    "kind_and_identity_ambiguity_preserved_exact_text_and_pair_equality_remain_structural_not_"
    "semantic_truth_no_natural_language_parsing_no_verified_precondition_effect_no_causal_"
    "capability_boundary_granularity_candidate_registry_blueprint_runtime_runner_capture_input_"
    "or_model_authority_v0_1"
)

MIN_INDEPENDENT_GROUNDED_SUBJECTS = 3
MAX_SOURCES = 128
MAX_PAIR_OCCURRENCES = 8192
MAX_RECURRENCE_CANDIDATES = 2048
MAX_RESIDUALS = 8192


class SupervisedSemanticStatePairRecurrenceEvidenceError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _subject_key(pair: Mapping[str, Any]) -> str:
    return _sha256({
        "source_kind": str(pair["source_kind"]),
        "source_subject_id": str(pair["source_subject_id"]),
        "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
    })


def _candidate_id(signature: str, subject_keys: Sequence[str]) -> str:
    return "hd9e.recurrence." + _sha256({
        "ordered_state_pair_signature_hash": signature,
        "grounded_source_subject_keys": list(subject_keys),
        "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
    })[7:31]


def _residual_id(signature: str, subject_keys: Sequence[str]) -> str:
    return "hd9e.residual." + _sha256({
        "ordered_state_pair_signature_hash": signature,
        "grounded_source_subject_keys": list(subject_keys),
        "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for raw in sources:
        projection = validate_supervised_semantic_state_predicate_proposals(raw)
        source_hash = str(projection["projection_hash"])
        if source_hash in seen_hashes:
            raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_DUPLICATE_HD9D_SOURCE_HASH")
        seen_hashes.add(source_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def project_supervised_semantic_state_pair_recurrence_evidence(
    hd9d_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9d_projections)

    predicate_literals: dict[str, str] = {}
    for source in sources:
        for predicate in source["semantic_state_predicate_proposals"]:
            predicate_id = str(predicate["semantic_state_predicate_proposal_id"])
            literal = str(predicate["normalized_human_state_literal"])
            prior = predicate_literals.get(predicate_id)
            if prior is not None and prior != literal:
                raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PREDICATE_ID_LITERAL_CONFLICT")
            predicate_literals[predicate_id] = literal

    occurrences: list[dict[str, Any]] = []
    propagated_residuals: list[dict[str, Any]] = []
    for source in sources:
        source_hd9d_hash = str(source["projection_hash"])
        for residual in source["propagated_hd9c_residuals"]:
            propagated_residuals.append({
                "schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
                "residual_kind": "propagated_hd9d_non_pair_residual",
                "source_hd9d_projection_hash": source_hd9d_hash,
                "source_hd9c_projection_hash": str(residual["source_hd9c_projection_hash"]),
                "source_subject_id": str(residual["source_subject_id"]),
                "source_kind": str(residual["source_kind"]),
                "source_residual_reason": str(residual["residual_reason"]),
                "recurrence_candidate_formed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

        for pair in source["semantic_state_pair_signature_proposals"]:
            before_id = str(pair["before_state_predicate_proposal_id"])
            after_id = str(pair["after_state_predicate_proposal_id"])
            if before_id not in predicate_literals or after_id not in predicate_literals:
                raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PAIR_PREDICATE_REFERENCE_MISSING")
            occurrence = {
                "source_hd9d_projection_hash": source_hd9d_hash,
                "source_hd9c_projection_hash": str(pair["source_hd9c_projection_hash"]),
                "source_typed_semantic_transition_proposal_id": str(pair["source_typed_semantic_transition_proposal_id"]),
                "source_kind": str(pair["source_kind"]),
                "source_subject_id": str(pair["source_subject_id"]),
                "grounded_source_subject_key": _subject_key(pair),
                "transition_support_signature_hash": str(pair["transition_support_signature_hash"]),
                "human_semantic_label": str(pair["human_semantic_label"]),
                "human_transition_description": str(pair["human_transition_description"]),
                "before_state_predicate_proposal_id": before_id,
                "after_state_predicate_proposal_id": after_id,
                "before_state_normalized_human_literal": predicate_literals[before_id],
                "after_state_normalized_human_literal": predicate_literals[after_id],
                "ordered_state_pair_signature_hash": str(pair["ordered_state_pair_signature_hash"]),
                "source_identity_ambiguity_present": bool(pair["source_identity_ambiguity_present"]),
                "source_identity_choice_performed": False,
            }
            occurrences.append(occurrence)

    if len(occurrences) > MAX_PAIR_OCCURRENCES:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PAIR_OCCURRENCE_LIMIT_EXCEEDED")

    occurrences.sort(key=lambda item: (
        str(item["ordered_state_pair_signature_hash"]),
        str(item["grounded_source_subject_key"]),
        str(item["source_hd9d_projection_hash"]),
        str(item["source_typed_semantic_transition_proposal_id"]),
    ))
    propagated_residuals.sort(key=lambda item: (
        str(item["source_hd9d_projection_hash"]),
        str(item["source_subject_id"]),
        str(item["source_residual_reason"]),
    ))

    grouped: dict[str, list[dict[str, Any]]] = {}
    for occurrence in occurrences:
        grouped.setdefault(str(occurrence["ordered_state_pair_signature_hash"]), []).append(occurrence)

    candidates: list[dict[str, Any]] = []
    insufficient_residuals: list[dict[str, Any]] = []
    for signature in sorted(grouped):
        group = grouped[signature]
        before_ids = {str(item["before_state_predicate_proposal_id"]) for item in group}
        after_ids = {str(item["after_state_predicate_proposal_id"]) for item in group}
        if len(before_ids) != 1 or len(after_ids) != 1:
            raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_ORDERED_PAIR_SIGNATURE_COLLISION")
        before_id = next(iter(before_ids))
        after_id = next(iter(after_ids))

        by_subject: dict[str, list[dict[str, Any]]] = {}
        for occurrence in group:
            by_subject.setdefault(str(occurrence["grounded_source_subject_key"]), []).append(occurrence)
        subject_keys = sorted(by_subject)
        subject_count = len(subject_keys)
        duplicate_subject_occurrence_count = sum(max(0, len(items) - 1) for items in by_subject.values())
        source_kinds = sorted({str(item["source_kind"]) for item in group})
        source_identity_ambiguity_present = any(bool(item["source_identity_ambiguity_present"]) for item in group)

        subject_summaries: list[dict[str, Any]] = []
        for subject_key in subject_keys:
            items = by_subject[subject_key]
            first = items[0]
            if any(
                str(item["source_kind"]) != str(first["source_kind"])
                or str(item["source_subject_id"]) != str(first["source_subject_id"])
                for item in items
            ):
                raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_SUBJECT_KEY_COLLISION")
            subject_summaries.append({
                "grounded_source_subject_key": subject_key,
                "source_kind": str(first["source_kind"]),
                "source_subject_id": str(first["source_subject_id"]),
                "source_occurrence_count": len(items),
                "source_hd9d_projection_hashes": sorted({str(item["source_hd9d_projection_hash"]) for item in items}),
                "source_hd9c_projection_hashes": sorted({str(item["source_hd9c_projection_hash"]) for item in items}),
                "source_typed_semantic_transition_proposal_ids": sorted({str(item["source_typed_semantic_transition_proposal_id"]) for item in items}),
                "transition_support_signature_hashes": sorted({str(item["transition_support_signature_hash"]) for item in items}),
                "human_semantic_labels": sorted({str(item["human_semantic_label"]) for item in items}),
                "source_identity_ambiguity_present": any(bool(item["source_identity_ambiguity_present"]) for item in items),
                "source_identity_choice_performed": False,
            })

        if subject_count >= MIN_INDEPENDENT_GROUNDED_SUBJECTS:
            candidates.append({
                "schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CANDIDATE_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
                "semantic_state_pair_recurrence_candidate_id": _candidate_id(signature, subject_keys),
                "ordered_state_pair_signature_hash": signature,
                "before_state_predicate_proposal_id": before_id,
                "after_state_predicate_proposal_id": after_id,
                "before_state_normalized_human_literal": predicate_literals[before_id],
                "after_state_normalized_human_literal": predicate_literals[after_id],
                "distinct_grounded_source_subject_count": subject_count,
                "grounded_source_subjects": subject_summaries,
                "source_pair_occurrence_count": len(group),
                "duplicate_grounded_subject_occurrence_count": duplicate_subject_occurrence_count,
                "distinct_source_kind_count": len(source_kinds),
                "source_kinds": source_kinds,
                "cross_source_kind_support_present": len(source_kinds) > 1,
                "exact_ordered_pair_recurrence_observed": True,
                "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
                "independence_counted_by_grounded_source_subject": True,
                "hd9d_container_count_is_independence_truth": False,
                "hd9c_projection_count_is_independence_truth": False,
                "human_label_equality_used_for_grouping": False,
                "source_identity_ambiguity_present": source_identity_ambiguity_present,
                "source_identity_choice_performed": False,
                "exact_textual_identity_is_semantic_identity_truth": False,
                "ordered_pair_signature_is_semantic_identity_truth": False,
                "semantic_state_truth_verified": False,
                "semantic_transition_verified": False,
                "semantic_precondition_verified": False,
                "semantic_effect_verified": False,
                "causal_attribution_claimed": False,
                "capability_boundary_inferred": False,
                "capability_granularity_inferred": False,
                "capability_candidate_formed": False,
                "promotion_eligible": False,
            })
        else:
            insufficient_residuals.append({
                "schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
                "semantic_state_pair_recurrence_residual_id": _residual_id(signature, subject_keys),
                "residual_kind": "insufficient_independent_grounded_source_subjects",
                "ordered_state_pair_signature_hash": signature,
                "before_state_predicate_proposal_id": before_id,
                "after_state_predicate_proposal_id": after_id,
                "distinct_grounded_source_subject_count": subject_count,
                "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
                "source_pair_occurrence_count": len(group),
                "duplicate_grounded_subject_occurrence_count": duplicate_subject_occurrence_count,
                "grounded_source_subjects": subject_summaries,
                "recurrence_candidate_formed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

    if len(candidates) > MAX_RECURRENCE_CANDIDATES:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_RECURRENCE_CANDIDATE_LIMIT_EXCEEDED")
    if len(insufficient_residuals) + len(propagated_residuals) > MAX_RESIDUALS:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_RESIDUAL_LIMIT_EXCEEDED")

    candidates.sort(key=lambda item: str(item["semantic_state_pair_recurrence_candidate_id"]))
    insufficient_residuals.sort(key=lambda item: str(item["semantic_state_pair_recurrence_residual_id"]))

    payload_without_hash = {
        "schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
        "contract": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT,
        "source_hd9d_schema": SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
        "source_hd9d_projections": [deepcopy(item) for item in sources],
        "source_hd9d_projection_count": len(sources),
        "source_state_pair_occurrences": occurrences,
        "source_state_pair_occurrence_count": len(occurrences),
        "semantic_state_pair_recurrence_candidates": candidates,
        "semantic_state_pair_recurrence_candidate_count": len(candidates),
        "insufficient_recurrence_residuals": insufficient_residuals,
        "insufficient_recurrence_residual_count": len(insufficient_residuals),
        "propagated_hd9d_residuals": propagated_residuals,
        "propagated_hd9d_residual_count": len(propagated_residuals),
        "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
        "exact_ordered_pair_recurrence_evidence_formed": bool(candidates),
        "independence_counted_by_grounded_source_subject": True,
        "duplicate_occurrence_can_increase_independence": False,
        "human_label_equality_used_for_grouping": False,
        "natural_language_semantic_parsing_performed": False,
        "exact_textual_identity_is_semantic_identity_truth": False,
        "ordered_pair_signature_is_semantic_identity_truth": False,
        "cross_source_semantic_identity_merge_performed": False,
        "source_identity_choice_performed": False,
        "semantic_state_truth_verified": False,
        "semantic_transition_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
        "cleanup_semantics_inferred": False,
        "causal_attribution_claimed": False,
        "capability_boundary_inferred": False,
        "capability_granularity_inferred": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "proposal_only": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def validate_supervised_semantic_state_pair_recurrence_evidence(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9d_projections")
    if not isinstance(source_raw, list):
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_SOURCE_HD9D_LIST_REQUIRED")
    expected = project_supervised_semantic_state_pair_recurrence_evidence(source_raw)
    if data != expected:
        raise SupervisedSemanticStatePairRecurrenceEvidenceError("HD9E_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "MIN_INDEPENDENT_GROUNDED_SUBJECTS",
    "SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CANDIDATE_SCHEMA",
    "SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_CONTRACT",
    "SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA",
    "SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_RESIDUAL_SCHEMA",
    "SupervisedSemanticStatePairRecurrenceEvidenceError",
    "project_supervised_semantic_state_pair_recurrence_evidence",
    "validate_supervised_semantic_state_pair_recurrence_evidence",
]
