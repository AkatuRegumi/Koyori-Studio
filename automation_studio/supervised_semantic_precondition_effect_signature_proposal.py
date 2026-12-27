from __future__ import annotations

"""HD9F proposal-only semantic precondition/effect role signatures.

HD9E proves only that one exact opaque human-state pair (before -> after)
recurred across at least three independently grounded source subjects.  HD9F
adds the next *structural* layer: it may propose that the recurrent before-state
occupies a candidate precondition role and that the recurrent after-state
occupies a candidate post-effect role.

Those role assignments are proposals, not verified semantics.  An observed
before-state is not proven necessary or sufficient, an observed after-state is
not proven to have been caused by the transition, and no add/delete/negation
or cleanup delta is inferred from natural language.  Human labels remain
context only and are never used to form the role signature.

A recurrent identity pair (A -> A) is retained as a no-observed-state-delta
residual rather than being mislabeled as an effect.  Source identity ambiguity
and all HD9E provenance remain explicit.  No Capability boundary/candidate,
Registry, Blueprint/RuntimePlan, Runner, Capture, input, or model authority is
introduced here.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.supervised_semantic_state_pair_recurrence_evidence import (
    SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
    validate_supervised_semantic_state_pair_recurrence_evidence,
)


SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA = (
    "supervised_semantic_precondition_effect_signature_proposal_projection_v0_1"
)
SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROPOSAL_SCHEMA = (
    "supervised_semantic_precondition_effect_signature_proposal_v0_1"
)
SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_RESIDUAL_SCHEMA = (
    "supervised_semantic_precondition_effect_signature_residual_v0_1"
)
SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT = (
    "deterministic_readonly_hd9f_candidate_precondition_and_post_effect_role_signature_proposals_"
    "over_validated_hd9e_exact_recurrent_ordered_opaque_human_state_pairs_before_role_is_candidate_"
    "precondition_only_after_role_is_candidate_post_effect_only_identity_pairs_remain_no_delta_"
    "residuals_human_labels_are_context_not_grouping_or_truth_source_identity_ambiguity_preserved_"
    "no_natural_language_delta_add_delete_negation_cleanup_or_causal_inference_no_verified_"
    "precondition_effect_no_capability_boundary_granularity_candidate_registry_blueprint_runtime_"
    "runner_capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_PROPOSALS = 2048
MAX_RESIDUALS = 16384


class SupervisedSemanticPreconditionEffectSignatureProposalError(RuntimeError):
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


def _role_signature(before_id: str, after_id: str) -> str:
    return _sha256({
        "candidate_precondition_state_predicate_proposal_id": before_id,
        "candidate_post_effect_state_predicate_proposal_id": after_id,
        "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
    })


def _proposal_id(source_hash: str, recurrence_id: str, role_signature: str) -> str:
    return "hd9f.effect." + _sha256({
        "source_hd9e_projection_hash": source_hash,
        "source_semantic_state_pair_recurrence_candidate_id": recurrence_id,
        "semantic_precondition_effect_signature_hash": role_signature,
        "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, source_kind: str, source_id: str) -> str:
    return "hd9f.residual." + _sha256({
        "source_hd9e_projection_hash": source_hash,
        "source_kind": source_kind,
        "source_id": source_id,
        "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for raw in sources:
        projection = validate_supervised_semantic_state_pair_recurrence_evidence(raw)
        source_hash = str(projection["projection_hash"])
        if source_hash in seen_hashes:
            raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_DUPLICATE_HD9E_SOURCE_HASH")
        seen_hashes.add(source_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _labels_from_candidate(candidate: Mapping[str, Any]) -> list[str]:
    labels: set[str] = set()
    for subject in candidate["grounded_source_subjects"]:
        labels.update(str(value) for value in subject["human_semantic_labels"] if str(value))
    return sorted(labels)


def project_supervised_semantic_precondition_effect_signature_proposals(
    hd9e_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9e_projections)

    proposals: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])

        for source_residual in source["insufficient_recurrence_residuals"]:
            source_id = str(source_residual["semantic_state_pair_recurrence_residual_id"])
            residuals.append({
                "schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
                "semantic_precondition_effect_signature_residual_id": _residual_id(
                    source_hash, "insufficient_hd9e_recurrence", source_id
                ),
                "residual_kind": "insufficient_exact_state_pair_recurrence",
                "source_hd9e_projection_hash": source_hash,
                "source_hd9e_residual_id": source_id,
                "ordered_state_pair_signature_hash": str(source_residual["ordered_state_pair_signature_hash"]),
                "distinct_grounded_source_subject_count": int(source_residual["distinct_grounded_source_subject_count"]),
                "precondition_effect_role_proposal_formed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

        for source_residual in source["propagated_hd9d_residuals"]:
            source_id = _sha256(source_residual)
            residuals.append({
                "schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
                "semantic_precondition_effect_signature_residual_id": _residual_id(
                    source_hash, "propagated_hd9e_upstream", source_id
                ),
                "residual_kind": "propagated_hd9e_upstream_non_pair_residual",
                "source_hd9e_projection_hash": source_hash,
                "source_hd9d_projection_hash": str(source_residual["source_hd9d_projection_hash"]),
                "source_hd9c_projection_hash": str(source_residual["source_hd9c_projection_hash"]),
                "source_subject_id": str(source_residual["source_subject_id"]),
                "source_kind": str(source_residual["source_kind"]),
                "source_residual_reason": str(source_residual["source_residual_reason"]),
                "precondition_effect_role_proposal_formed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

        for candidate in source["semantic_state_pair_recurrence_candidates"]:
            recurrence_id = str(candidate["semantic_state_pair_recurrence_candidate_id"])
            before_id = str(candidate["before_state_predicate_proposal_id"])
            after_id = str(candidate["after_state_predicate_proposal_id"])

            if before_id == after_id:
                residuals.append({
                    "schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_RESIDUAL_SCHEMA,
                    "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
                    "semantic_precondition_effect_signature_residual_id": _residual_id(
                        source_hash, "identity_recurrent_pair", recurrence_id
                    ),
                    "residual_kind": "recurrent_identity_state_pair_has_no_observed_state_delta",
                    "source_hd9e_projection_hash": source_hash,
                    "source_semantic_state_pair_recurrence_candidate_id": recurrence_id,
                    "ordered_state_pair_signature_hash": str(candidate["ordered_state_pair_signature_hash"]),
                    "state_predicate_proposal_id": before_id,
                    "normalized_human_state_literal": str(candidate["before_state_normalized_human_literal"]),
                    "distinct_grounded_source_subject_count": int(candidate["distinct_grounded_source_subject_count"]),
                    "precondition_effect_role_proposal_formed": False,
                    "semantic_truth_claimed": False,
                    "capability_candidate_formed": False,
                })
                continue

            role_signature = _role_signature(before_id, after_id)
            human_labels = _labels_from_candidate(candidate)
            proposals.append({
                "schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROPOSAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
                "semantic_precondition_effect_signature_proposal_id": _proposal_id(
                    source_hash, recurrence_id, role_signature
                ),
                "source_hd9e_projection_hash": source_hash,
                "source_semantic_state_pair_recurrence_candidate_id": recurrence_id,
                "source_ordered_state_pair_signature_hash": str(candidate["ordered_state_pair_signature_hash"]),
                "semantic_precondition_effect_signature_hash": role_signature,
                "candidate_precondition_state_predicate_proposal_id": before_id,
                "candidate_post_effect_state_predicate_proposal_id": after_id,
                "candidate_precondition_normalized_human_literal": str(candidate["before_state_normalized_human_literal"]),
                "candidate_post_effect_normalized_human_literal": str(candidate["after_state_normalized_human_literal"]),
                "candidate_precondition_role_proposed": True,
                "candidate_post_effect_role_proposed": True,
                "role_assignment_basis": "exact_recurrent_ordered_human_before_after_state_pair",
                "distinct_grounded_source_subject_count": int(candidate["distinct_grounded_source_subject_count"]),
                "grounded_source_subjects": deepcopy(candidate["grounded_source_subjects"]),
                "source_pair_occurrence_count": int(candidate["source_pair_occurrence_count"]),
                "source_kinds": list(candidate["source_kinds"]),
                "cross_source_kind_support_present": bool(candidate["cross_source_kind_support_present"]),
                "human_semantic_labels": human_labels,
                "human_label_consensus_present": len(human_labels) == 1,
                "human_label_used_for_role_signature": False,
                "source_identity_ambiguity_present": bool(candidate["source_identity_ambiguity_present"]),
                "source_identity_choice_performed": False,
                "observed_before_state_is_verified_precondition": False,
                "observed_before_state_necessity_verified": False,
                "observed_before_state_sufficiency_verified": False,
                "observed_after_state_is_verified_effect": False,
                "observed_after_state_causality_verified": False,
                "transition_delta_inferred": False,
                "predicate_add_delete_inferred": False,
                "negation_relationship_inferred": False,
                "cleanup_semantics_inferred": False,
                "natural_language_semantic_parsing_performed": False,
                "exact_textual_identity_is_semantic_identity_truth": False,
                "ordered_pair_signature_is_semantic_identity_truth": False,
                "semantic_precondition_verified": False,
                "semantic_effect_verified": False,
                "semantic_transition_verified": False,
                "causal_attribution_claimed": False,
                "capability_boundary_inferred": False,
                "capability_granularity_inferred": False,
                "capability_candidate_formed": False,
                "promotion_eligible": False,
            })

    if len(proposals) > MAX_PROPOSALS:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_PROPOSAL_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_RESIDUAL_LIMIT_EXCEEDED")

    proposals.sort(key=lambda item: str(item["semantic_precondition_effect_signature_proposal_id"]))
    residuals.sort(key=lambda item: str(item["semantic_precondition_effect_signature_residual_id"]))

    signature_counts: dict[str, int] = {}
    for proposal in proposals:
        signature = str(proposal["semantic_precondition_effect_signature_hash"])
        signature_counts[signature] = signature_counts.get(signature, 0) + 1

    payload_without_hash = {
        "schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
        "contract": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT,
        "source_hd9e_schema": SUPERVISED_SEMANTIC_STATE_PAIR_RECURRENCE_PROJECTION_SCHEMA,
        "source_hd9e_projections": [deepcopy(item) for item in sources],
        "source_hd9e_projection_count": len(sources),
        "semantic_precondition_effect_signature_proposals": proposals,
        "semantic_precondition_effect_signature_proposal_count": len(proposals),
        "semantic_precondition_effect_signature_residuals": residuals,
        "semantic_precondition_effect_signature_residual_count": len(residuals),
        "repeated_exact_precondition_effect_signature_count": sum(count > 1 for count in signature_counts.values()),
        "candidate_precondition_effect_roles_formed": bool(proposals),
        "recurrent_identity_pairs_promoted_as_effects": False,
        "human_label_used_for_role_signature": False,
        "natural_language_semantic_parsing_performed": False,
        "transition_delta_inferred": False,
        "predicate_add_delete_inferred": False,
        "negation_relationship_inferred": False,
        "exact_textual_identity_is_semantic_identity_truth": False,
        "ordered_pair_signature_is_semantic_identity_truth": False,
        "semantic_state_truth_verified": False,
        "semantic_transition_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
        "precondition_necessity_verified": False,
        "precondition_sufficiency_verified": False,
        "effect_causality_verified": False,
        "cleanup_semantics_inferred": False,
        "causal_attribution_claimed": False,
        "source_identity_choice_performed": False,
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


def validate_supervised_semantic_precondition_effect_signature_proposals(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9e_projections")
    if not isinstance(source_raw, list):
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_SOURCE_HD9E_LIST_REQUIRED")
    expected = project_supervised_semantic_precondition_effect_signature_proposals(source_raw)
    if data != expected:
        raise SupervisedSemanticPreconditionEffectSignatureProposalError("HD9F_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_CONTRACT",
    "SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA",
    "SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROPOSAL_SCHEMA",
    "SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_RESIDUAL_SCHEMA",
    "SupervisedSemanticPreconditionEffectSignatureProposalError",
    "project_supervised_semantic_precondition_effect_signature_proposals",
    "validate_supervised_semantic_precondition_effect_signature_proposals",
]
