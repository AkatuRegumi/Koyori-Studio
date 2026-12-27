from __future__ import annotations

"""HD9D proposal-only machine-comparable semantic-state predicate shaping.

HD9C is deliberately limited to explicit human natural-language before/after
state descriptions.  HD9D still does **not** parse those descriptions into
entities, slots, booleans, negation, causal meaning, or Capability semantics.
Instead it gives the exact human-authored state text a deterministic opaque
predicate identity so repeated *textual* state descriptions can be compared by
machines without pretending textual equality is semantic truth.

Each HD9C transition proposal therefore yields an ordered before/after predicate
pair.  Exact normalized human text may share one opaque predicate id across
sources; that is syntactic identity only.  Ordered pair equality is likewise
only exact structural evidence.  Source ambiguity and all HD9C residuals are
preserved.

No natural-language semantic parsing, model inference, verified state truth,
causal attribution, Capability precondition/effect inference, Capability
boundary/granularity/candidate formation, Registry promotion, Blueprint or
RuntimePlan materialization, Runner invocation, Capture ownership, or input
authority is introduced here.
"""

from copy import deepcopy
from hashlib import sha256
import json
import unicodedata
from typing import Any, Mapping, Sequence

from automation_studio.supervised_typed_semantic_transition_proposal import (
    SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
    validate_supervised_typed_semantic_transition_proposals,
)


SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA = (
    "supervised_semantic_state_predicate_proposal_projection_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PREDICATE_SCHEMA = (
    "supervised_semantic_state_predicate_proposal_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PAIR_SCHEMA = (
    "supervised_semantic_state_pair_signature_proposal_v0_1"
)
SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT = (
    "deterministic_readonly_hd9d_opaque_machine_comparable_state_predicate_shaping_over_exact_"
    "validated_hd9c_typed_transition_proposals_unicode_nfc_line_ending_and_edge_whitespace_"
    "normalization_only_exact_text_identity_is_syntactic_not_semantic_ordered_before_after_pair_"
    "signature_is_structural_evidence_only_source_ambiguity_and_hd9c_residuals_preserved_no_entity_"
    "slot_boolean_negation_or_natural_language_semantic_parsing_no_model_inference_no_verified_state_"
    "truth_causal_or_capability_precondition_effect_boundary_granularity_candidate_registry_blueprint_"
    "runtime_runner_capture_or_input_authority_v0_1"
)

PREDICATE_KIND_OPAQUE_HUMAN_STATE_LITERAL = "opaque_human_state_literal"
TEXT_NORMALIZATION_KIND = "unicode_nfc_lf_line_endings_and_edge_whitespace_only_v0_1"

MAX_SOURCES = 128
MAX_PREDICATES = 8192
MAX_STATE_PAIRS = 4096
MAX_TEXT_LENGTH = 4096


class SupervisedSemanticStatePredicateProposalError(RuntimeError):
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


def _normalize_human_state_text(value: Any) -> str:
    if not isinstance(value, str):
        raise SupervisedSemanticStatePredicateProposalError("HD9D_STATE_TEXT_REQUIRED")
    if len(value) > MAX_TEXT_LENGTH:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_STATE_TEXT_TOO_LONG")
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in value):
        raise SupervisedSemanticStatePredicateProposalError("HD9D_STATE_TEXT_CONTROL_CHARACTER")
    # This is deliberately textual normalization only.  Internal whitespace,
    # punctuation, wording, and token order are preserved verbatim.
    normalized = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not normalized:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_STATE_TEXT_NONEMPTY_REQUIRED")
    return normalized


def _predicate_id(normalized_text: str) -> str:
    return "hd9d.predicate." + _sha256({
        "predicate_kind": PREDICATE_KIND_OPAQUE_HUMAN_STATE_LITERAL,
        "normalized_human_state_literal": normalized_text,
        "normalization_kind": TEXT_NORMALIZATION_KIND,
        "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
    })[7:31]


def _pair_id(source_projection_hash: str, source_transition_id: str, before_id: str, after_id: str) -> str:
    return "hd9d.statepair." + _sha256({
        "source_projection_hash": source_projection_hash,
        "source_transition_id": source_transition_id,
        "before_predicate_id": before_id,
        "after_predicate_id": after_id,
        "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
    })[7:31]


def _ordered_pair_signature(before_id: str, after_id: str) -> str:
    return _sha256({
        "before_predicate_id": before_id,
        "after_predicate_id": after_id,
        "ordered": True,
        "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
    })


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedSemanticStatePredicateProposalError("HD9D_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for raw in sources:
        projection = validate_supervised_typed_semantic_transition_proposals(raw)
        source_hash = str(projection["projection_hash"])
        if source_hash in seen_hashes:
            raise SupervisedSemanticStatePredicateProposalError("HD9D_DUPLICATE_HD9C_SOURCE_HASH")
        seen_hashes.add(source_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def project_supervised_semantic_state_predicate_proposals(
    hd9c_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9c_projections)

    predicate_accumulator: dict[str, dict[str, Any]] = {}
    state_pairs: list[dict[str, Any]] = []
    propagated_residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])
        for residual in source["typed_semantic_transition_residuals"]:
            propagated_residuals.append({
                "source_hd9c_projection_hash": source_hash,
                "source_typed_semantic_transition_residual_id": str(residual["typed_semantic_transition_residual_id"]),
                "source_kind": str(residual["source_kind"]),
                "source_subject_id": str(residual["source_subject_id"]),
                "residual_reason": str(residual["residual_reason"]),
                "predicate_proposal_formed": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

        for transition in source["typed_semantic_transition_proposals"]:
            source_transition_id = str(transition["typed_semantic_transition_proposal_id"])
            before_surface = str(transition["before_state"]["human_state_description"])
            after_surface = str(transition["after_state"]["human_state_description"])
            before_normalized = _normalize_human_state_text(before_surface)
            after_normalized = _normalize_human_state_text(after_surface)
            before_id = _predicate_id(before_normalized)
            after_id = _predicate_id(after_normalized)

            for role, predicate_id, normalized_text, surface in (
                ("before", before_id, before_normalized, before_surface),
                ("after", after_id, after_normalized, after_surface),
            ):
                entry = predicate_accumulator.setdefault(predicate_id, {
                    "schema": SUPERVISED_SEMANTIC_STATE_PREDICATE_SCHEMA,
                    "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
                    "semantic_state_predicate_proposal_id": predicate_id,
                    "predicate_kind": PREDICATE_KIND_OPAQUE_HUMAN_STATE_LITERAL,
                    "normalization_kind": TEXT_NORMALIZATION_KIND,
                    "normalized_human_state_literal": normalized_text,
                    "source_surface_forms": set(),
                    "source_occurrences": [],
                    "machine_comparable_by_exact_predicate_id": True,
                    "exact_textual_identity_only": True,
                    "predicate_parsing_performed": False,
                    "entity_extraction_performed": False,
                    "slot_extraction_performed": False,
                    "boolean_inference_performed": False,
                    "negation_inference_performed": False,
                    "semantic_equivalence_inferred": False,
                    "state_truth_verified": False,
                    "human_claim_is_semantic_truth": False,
                })
                if entry["normalized_human_state_literal"] != normalized_text:
                    raise SupervisedSemanticStatePredicateProposalError("HD9D_PREDICATE_HASH_COLLISION")
                entry["source_surface_forms"].add(surface)
                entry["source_occurrences"].append({
                    "source_hd9c_projection_hash": source_hash,
                    "source_typed_semantic_transition_proposal_id": source_transition_id,
                    "state_role": role,
                    "source_kind": str(transition["source_kind"]),
                    "source_subject_id": str(transition["source_subject_id"]),
                })

            state_pairs.append({
                "schema": SUPERVISED_SEMANTIC_STATE_PAIR_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
                "semantic_state_pair_signature_proposal_id": _pair_id(source_hash, source_transition_id, before_id, after_id),
                "source_hd9c_projection_hash": source_hash,
                "source_typed_semantic_transition_proposal_id": source_transition_id,
                "source_kind": str(transition["source_kind"]),
                "source_subject_id": str(transition["source_subject_id"]),
                "transition_support_signature_hash": str(transition["transition_support_signature_hash"]),
                "human_semantic_label": str(transition["human_semantic_label"]),
                "human_transition_description": str(transition["human_transition_description"]),
                "before_state_predicate_proposal_id": before_id,
                "after_state_predicate_proposal_id": after_id,
                "ordered_state_pair_signature_hash": _ordered_pair_signature(before_id, after_id),
                "ordered_before_after": True,
                "machine_comparable_state_pair_formed": True,
                "exact_ordered_pair_equality_is_structural_evidence_only": True,
                "ordered_pair_signature_is_semantic_identity_truth": False,
                "source_identity_ambiguity_present": bool(transition["source_identity_ambiguity_present"]),
                "source_identity_choice_performed": False,
                "semantic_transition_verified": False,
                "semantic_state_truth_verified": False,
                "semantic_precondition_inferred": False,
                "semantic_effect_inferred": False,
                "causal_attribution_claimed": False,
                "capability_boundary_inferred": False,
                "capability_granularity_inferred": False,
                "capability_candidate_formed": False,
                "promotion_eligible": False,
            })

    if len(predicate_accumulator) > MAX_PREDICATES:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_PREDICATE_LIMIT_EXCEEDED")
    if len(state_pairs) > MAX_STATE_PAIRS:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_STATE_PAIR_LIMIT_EXCEEDED")

    predicates: list[dict[str, Any]] = []
    for predicate_id in sorted(predicate_accumulator):
        entry = predicate_accumulator[predicate_id]
        entry["source_surface_forms"] = sorted(entry["source_surface_forms"])
        entry["source_occurrences"].sort(
            key=lambda item: (
                str(item["source_hd9c_projection_hash"]),
                str(item["source_typed_semantic_transition_proposal_id"]),
                str(item["state_role"]),
            )
        )
        entry["source_occurrence_count"] = len(entry["source_occurrences"])
        entry["distinct_source_projection_count"] = len({x["source_hd9c_projection_hash"] for x in entry["source_occurrences"]})
        predicates.append(entry)

    state_pairs.sort(key=lambda item: str(item["semantic_state_pair_signature_proposal_id"]))
    propagated_residuals.sort(
        key=lambda item: (
            str(item["source_hd9c_projection_hash"]),
            str(item["source_typed_semantic_transition_residual_id"]),
        )
    )

    pair_signature_counts: dict[str, int] = {}
    for pair in state_pairs:
        signature = str(pair["ordered_state_pair_signature_hash"])
        pair_signature_counts[signature] = pair_signature_counts.get(signature, 0) + 1

    payload_without_hash = {
        "schema": SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA,
        "contract": SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT,
        "source_hd9c_schema": SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
        "source_hd9c_projections": [deepcopy(item) for item in sources],
        "source_hd9c_projection_count": len(sources),
        "semantic_state_predicate_proposals": predicates,
        "semantic_state_predicate_proposal_count": len(predicates),
        "semantic_state_pair_signature_proposals": state_pairs,
        "semantic_state_pair_signature_proposal_count": len(state_pairs),
        "propagated_hd9c_residuals": propagated_residuals,
        "propagated_hd9c_residual_count": len(propagated_residuals),
        "exact_ordered_pair_signature_repeat_count": sum(count > 1 for count in pair_signature_counts.values()),
        "machine_comparable_state_predicates_formed": bool(predicates),
        "machine_comparable_state_pairs_formed": bool(state_pairs),
        "textual_normalization_only": True,
        "natural_language_semantic_parsing_performed": False,
        "entity_extraction_performed": False,
        "slot_extraction_performed": False,
        "boolean_inference_performed": False,
        "negation_inference_performed": False,
        "exact_textual_identity_is_semantic_identity_truth": False,
        "ordered_pair_signature_is_semantic_identity_truth": False,
        "cross_source_semantic_identity_merge_performed": False,
        "source_identity_choice_performed": False,
        "semantic_state_truth_verified": False,
        "semantic_transition_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_precondition_inferred": False,
        "semantic_effect_inferred": False,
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


def validate_supervised_semantic_state_predicate_proposals(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedSemanticStatePredicateProposalError("HD9D_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9c_projections")
    if not isinstance(source_raw, list):
        raise SupervisedSemanticStatePredicateProposalError("HD9D_SOURCE_HD9C_LIST_REQUIRED")
    expected = project_supervised_semantic_state_predicate_proposals(source_raw)
    if data != expected:
        raise SupervisedSemanticStatePredicateProposalError("HD9D_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "PREDICATE_KIND_OPAQUE_HUMAN_STATE_LITERAL",
    "SUPERVISED_SEMANTIC_STATE_PAIR_SCHEMA",
    "SUPERVISED_SEMANTIC_STATE_PREDICATE_CONTRACT",
    "SUPERVISED_SEMANTIC_STATE_PREDICATE_PROJECTION_SCHEMA",
    "SUPERVISED_SEMANTIC_STATE_PREDICATE_SCHEMA",
    "SupervisedSemanticStatePredicateProposalError",
    "TEXT_NORMALIZATION_KIND",
    "project_supervised_semantic_state_predicate_proposals",
    "validate_supervised_semantic_state_predicate_proposals",
]
