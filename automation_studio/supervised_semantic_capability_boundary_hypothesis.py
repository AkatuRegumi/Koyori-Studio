from __future__ import annotations

"""HD9I proposal-only semantic Capability-boundary hypothesis evidence.

HD9I is the HD9 semantic-learning closure boundary. It groups validated HD9H contrast
profiles by the exact human-grounded semantic precondition/effect role signature and
forms a *semantic boundary hypothesis* carrying every recurrent behavior-correspondence
variant and every observed counterevidence fact.

The boundary is semantic/effect-shaped rather than action-count shaped. It is not a
CapabilityCandidate, executable action, verified precondition/effect, causal model,
Registry entry, Blueprint, RuntimePlan, or Runner instruction.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.supervised_correspondence_contrast_counterevidence import (
    SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA,
    validate_supervised_correspondence_contrast_counterevidence,
)


SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA = (
    "supervised_semantic_capability_boundary_hypothesis_projection_v0_1"
)
SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_HYPOTHESIS_SCHEMA = (
    "supervised_semantic_capability_boundary_hypothesis_v0_1"
)
SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_RESIDUAL_SCHEMA = (
    "supervised_semantic_capability_boundary_residual_v0_1"
)
SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT = (
    "deterministic_readonly_hd9i_semantic_effect_shaped_capability_boundary_hypothesis_over_"
    "validated_hd9h_recurrent_behavior_semantic_correspondence_and_bounded_counterevidence_"
    "group_by_exact_semantic_precondition_effect_signature_not_action_count_preserve_behavior_"
    "variants_and_ambiguity_no_verified_boundary_granularity_capability_candidate_registry_"
    "blueprint_runtime_runner_capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_HYPOTHESES = 8192
MAX_RESIDUALS = 32768


class SupervisedSemanticCapabilityBoundaryHypothesisError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _hypothesis_id(role_signature: str, behavior_signatures: Sequence[str], subject_keys: Sequence[str]) -> str:
    return "hd9i.boundary." + _sha256({
        "semantic_precondition_effect_signature_hash": role_signature,
        "behavior_signature_hashes": list(behavior_signatures),
        "grounded_source_subject_keys": list(subject_keys),
        "contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, upstream_id: str) -> str:
    return "hd9i.residual." + _sha256({
        "source_hd9h_projection_hash": source_hash,
        "upstream_id": upstream_id,
        "contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        projection = validate_supervised_correspondence_contrast_counterevidence(raw)
        projection_hash = str(projection["projection_hash"])
        if projection_hash in seen:
            raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_DUPLICATE_HD9H_SOURCE_HASH")
        seen.add(projection_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def project_supervised_semantic_capability_boundary_hypotheses(
    hd9h_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9h_projections)
    residuals: list[dict[str, Any]] = []
    by_role: dict[str, list[tuple[str, dict[str, Any]]]] = {}

    for source in sources:
        source_hash = str(source["projection_hash"])
        for profile in source["correspondence_contrast_profiles"]:
            role_signature = str(profile["semantic_precondition_effect_signature_hash"])
            by_role.setdefault(role_signature, []).append((source_hash, deepcopy(dict(profile))))
        for upstream in source["correspondence_contrast_residuals"]:
            upstream_id = str(upstream["correspondence_contrast_residual_id"])
            residuals.append({
                "schema": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
                "semantic_capability_boundary_residual_id": _residual_id(source_hash, upstream_id),
                "residual_kind": "propagated_hd9h_non_profile_residual",
                "source_hd9h_projection_hash": source_hash,
                "source_hd9h_residual_id": upstream_id,
                "semantic_capability_boundary_hypothesis_formed": False,
                "capability_boundary_verified": False,
                "capability_candidate_formed": False,
            })

    hypotheses: list[dict[str, Any]] = []
    for role_signature in sorted(by_role):
        entries = by_role[role_signature]
        before_ids = sorted({str(profile["candidate_precondition_state_predicate_proposal_id"]) for _, profile in entries})
        after_ids = sorted({str(profile["candidate_post_effect_state_predicate_proposal_id"]) for _, profile in entries})
        if len(before_ids) != 1 or len(after_ids) != 1:
            raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_ROLE_SIGNATURE_STATE_ID_INCONSISTENCY")

        behavior_signatures = sorted({str(profile["transition_support_signature_hash"]) for _, profile in entries})
        subject_map: dict[str, dict[str, Any]] = {}
        profile_ids: list[str] = []
        counterevidence_kinds: set[str] = set()
        source_identity_ambiguity = False
        variants: list[dict[str, Any]] = []
        for source_hash, profile in sorted(entries, key=lambda pair: str(pair[1]["correspondence_contrast_profile_id"])):
            profile_ids.append(str(profile["correspondence_contrast_profile_id"]))
            counterevidence_kinds.update(str(value) for value in profile["observed_counterevidence_kinds"])
            source_identity_ambiguity = source_identity_ambiguity or bool(profile["source_identity_ambiguity_present"])
            for subject in profile["supporting_grounded_source_subjects"]:
                key = str(subject["grounded_source_subject_key"])
                existing = subject_map.get(key)
                if existing is not None and existing != subject:
                    raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_GROUNDED_SUBJECT_KEY_COLLISION")
                subject_map[key] = deepcopy(subject)
            variants.append({
                "transition_support_signature_hash": str(profile["transition_support_signature_hash"]),
                "source_hd9h_projection_hash": source_hash,
                "source_contrast_profile_id": str(profile["correspondence_contrast_profile_id"]),
                "supporting_grounded_source_subject_count": int(profile["supporting_grounded_source_subject_count"]),
                "supporting_grounded_source_subject_keys": list(profile["supporting_grounded_source_subject_keys"]),
                "complete_semantic_role_subject_coverage": bool(profile["complete_semantic_role_subject_coverage"]),
                "observed_counterevidence_kinds": list(profile["observed_counterevidence_kinds"]),
                "behavior_variant_selected": False,
                "behavior_signature_is_action_identity_truth": False,
            })

        subject_keys = sorted(subject_map)
        variants.sort(key=lambda item: (str(item["transition_support_signature_hash"]), str(item["source_contrast_profile_id"])))
        hypotheses.append({
            "schema": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_HYPOTHESIS_SCHEMA,
            "contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
            "semantic_capability_boundary_hypothesis_id": _hypothesis_id(role_signature, behavior_signatures, subject_keys),
            "semantic_precondition_effect_signature_hash": role_signature,
            "candidate_precondition_state_predicate_proposal_id": before_ids[0],
            "candidate_post_effect_state_predicate_proposal_id": after_ids[0],
            "boundary_basis": "human_grounded_recurrent_ordered_state_pair_plus_recurrent_behavior_semantic_correspondence_plus_bounded_contrast_profile",
            "boundary_is_semantic_effect_shaped": True,
            "action_count_used_for_boundary": False,
            "behavior_transition_count_used_as_capability_granularity": False,
            "behavior_correspondence_variants": variants,
            "behavior_correspondence_variant_count": len(variants),
            "distinct_transition_support_signature_hashes": behavior_signatures,
            "distinct_transition_support_signature_count": len(behavior_signatures),
            "behavior_variant_selection_performed": False,
            "supporting_grounded_source_subject_keys": subject_keys,
            "supporting_grounded_source_subject_count": len(subject_keys),
            "supporting_grounded_source_subjects": [subject_map[key] for key in subject_keys],
            "source_contrast_profile_ids": sorted(profile_ids),
            "observed_counterevidence_kinds": sorted(counterevidence_kinds),
            "observed_counterevidence_present": bool(counterevidence_kinds),
            "source_identity_ambiguity_present": source_identity_ambiguity,
            "source_identity_choice_performed": False,
            "semantic_capability_boundary_hypothesis_formed": True,
            "capability_boundary_verified": False,
            "capability_granularity_verified": False,
            "semantic_precondition_verified": False,
            "semantic_effect_verified": False,
            "causal_binding_verified": False,
            "action_identity_inferred": False,
            "executable_action_inferred": False,
            "absence_of_counterevidence_is_boundary_truth": False,
            "capability_candidate_formed": False,
            "capability_candidate_ready_for_automatic_promotion": False,
            "promotion_eligible": False,
        })

    if len(hypotheses) > MAX_HYPOTHESES:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_HYPOTHESIS_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_RESIDUAL_LIMIT_EXCEEDED")
    hypotheses.sort(key=lambda item: str(item["semantic_capability_boundary_hypothesis_id"]))
    residuals.sort(key=lambda item: str(item["semantic_capability_boundary_residual_id"]))

    payload_without_hash = {
        "schema": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
        "contract": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT,
        "source_hd9h_schema": SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA,
        "source_hd9h_projections": [deepcopy(item) for item in sources],
        "source_hd9h_projection_count": len(sources),
        "semantic_capability_boundary_hypotheses": hypotheses,
        "semantic_capability_boundary_hypothesis_count": len(hypotheses),
        "semantic_capability_boundary_residuals": residuals,
        "semantic_capability_boundary_residual_count": len(residuals),
        "semantic_effect_shaped_boundary_hypothesis_formed": bool(hypotheses),
        "action_count_used_for_boundary": False,
        "behavior_variant_selection_performed": False,
        "counterevidence_preserved": True,
        "closed_world_assumption_used": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
        "causal_binding_verified": False,
        "action_identity_inferred": False,
        "executable_action_inferred": False,
        "capability_boundary_verified": False,
        "capability_granularity_verified": False,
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
        "hd9_semantic_boundary_evidence_section_closure_candidate": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def validate_supervised_semantic_capability_boundary_hypotheses(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9h_projections")
    if not isinstance(source_raw, list):
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_SOURCE_HD9H_LIST_REQUIRED")
    expected = project_supervised_semantic_capability_boundary_hypotheses(source_raw)
    if data != expected:
        raise SupervisedSemanticCapabilityBoundaryHypothesisError("HD9I_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_CONTRACT",
    "SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA",
    "SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_HYPOTHESIS_SCHEMA",
    "SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_RESIDUAL_SCHEMA",
    "SupervisedSemanticCapabilityBoundaryHypothesisError",
    "project_supervised_semantic_capability_boundary_hypotheses",
    "validate_supervised_semantic_capability_boundary_hypotheses",
]
