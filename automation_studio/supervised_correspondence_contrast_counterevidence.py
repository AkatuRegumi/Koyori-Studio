from __future__ import annotations

"""HD9H bounded contrast/counterevidence over HD9G correspondences.

HD9G establishes recurrent correspondence between one exact bounded transition-support
signature and one proposal-only semantic precondition/effect role signature. HD9H does
not promote that correspondence. It records the strongest directly observable contrast
facts available inside the committed HD9G evidence set: semantic-role subjects lacking
the candidate behavior, alternative recurrent behaviors for the same semantic role,
the same behavior recurrently paired with other semantic roles, and inherited source
identity ambiguity.

Absence of observed counterevidence is explicitly *not* exclusivity, necessity,
sufficiency, causal, action-identity, semantic-identity, or Capability truth.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.supervised_transition_support_semantic_effect_correspondence_evidence import (
    SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA,
    validate_supervised_transition_support_semantic_effect_correspondence_evidence,
)


SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA = (
    "supervised_correspondence_contrast_counterevidence_projection_v0_1"
)
SUPERVISED_CORRESPONDENCE_CONTRAST_PROFILE_SCHEMA = (
    "supervised_correspondence_contrast_profile_v0_1"
)
SUPERVISED_CORRESPONDENCE_CONTRAST_RESIDUAL_SCHEMA = (
    "supervised_correspondence_contrast_residual_v0_1"
)
SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT = (
    "deterministic_readonly_hd9h_bounded_observed_contrast_and_counterevidence_over_validated_"
    "hd9g_correspondence_candidates_preserve_coverage_gaps_alternative_behavior_multi_role_and_"
    "source_identity_ambiguity_absence_of_counterevidence_not_exclusivity_necessity_sufficiency_"
    "causality_action_or_semantic_identity_no_capability_boundary_candidate_registry_blueprint_"
    "runtime_runner_capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_PROFILES = 8192
MAX_RESIDUALS = 32768


class SupervisedCorrespondenceContrastCounterevidenceError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _profile_id(source_hash: str, candidate_id: str) -> str:
    return "hd9h.profile." + _sha256({
        "source_hd9g_projection_hash": source_hash,
        "source_candidate_id": candidate_id,
        "contract": SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, kind: str, source_id: str) -> str:
    return "hd9h.residual." + _sha256({
        "source_hd9g_projection_hash": source_hash,
        "kind": kind,
        "source_id": source_id,
        "contract": SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        projection = validate_supervised_transition_support_semantic_effect_correspondence_evidence(raw)
        projection_hash = str(projection["projection_hash"])
        if projection_hash in seen:
            raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_DUPLICATE_HD9G_SOURCE_HASH")
        seen.add(projection_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def project_supervised_correspondence_contrast_counterevidence(
    hd9g_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9g_projections)

    all_candidates: list[tuple[str, dict[str, Any]]] = []
    residuals: list[dict[str, Any]] = []
    for source in sources:
        source_hash = str(source["projection_hash"])
        for candidate in source["transition_support_semantic_effect_correspondence_candidates"]:
            all_candidates.append((source_hash, deepcopy(dict(candidate))))
        for upstream in source["transition_support_semantic_effect_correspondence_residuals"]:
            upstream_id = str(upstream["transition_support_semantic_effect_correspondence_residual_id"])
            residuals.append({
                "schema": SUPERVISED_CORRESPONDENCE_CONTRAST_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT,
                "correspondence_contrast_residual_id": _residual_id(source_hash, "propagated_hd9g_residual", upstream_id),
                "residual_kind": "propagated_hd9g_non_correspondence_residual",
                "source_hd9g_projection_hash": source_hash,
                "source_hd9g_residual_id": upstream_id,
                "contrast_profile_formed": False,
                "semantic_truth_claimed": False,
                "causal_attribution_claimed": False,
                "capability_candidate_formed": False,
            })

    by_role: dict[str, list[dict[str, Any]]] = {}
    by_behavior: dict[str, list[dict[str, Any]]] = {}
    for _, candidate in all_candidates:
        by_role.setdefault(str(candidate["semantic_precondition_effect_signature_hash"]), []).append(candidate)
        by_behavior.setdefault(str(candidate["transition_support_signature_hash"]), []).append(candidate)

    profiles: list[dict[str, Any]] = []
    for source_hash, candidate in all_candidates:
        candidate_id = str(candidate["transition_support_semantic_effect_correspondence_candidate_id"])
        behavior_signature = str(candidate["transition_support_signature_hash"])
        role_signature = str(candidate["semantic_precondition_effect_signature_hash"])
        support_count = int(candidate["supporting_grounded_source_subject_count"])
        total_role_count = int(candidate["total_grounded_source_subject_count_for_semantic_role"])
        if support_count < 0 or total_role_count < support_count:
            raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_INVALID_SUPPORT_COVERAGE_COUNTS")

        alternative_behaviors = sorted({
            str(item["transition_support_signature_hash"])
            for item in by_role.get(role_signature, [])
            if str(item["transition_support_signature_hash"]) != behavior_signature
        })
        alternative_roles = sorted({
            str(item["semantic_precondition_effect_signature_hash"])
            for item in by_behavior.get(behavior_signature, [])
            if str(item["semantic_precondition_effect_signature_hash"]) != role_signature
        })
        coverage_gap_count = total_role_count - support_count
        counterevidence_kinds: list[str] = []
        if coverage_gap_count > 0:
            counterevidence_kinds.append("semantic_role_subject_without_candidate_behavior_observed")
        if alternative_behaviors:
            counterevidence_kinds.append("alternative_recurrent_behavior_for_same_semantic_role_observed")
        if alternative_roles:
            counterevidence_kinds.append("candidate_behavior_with_other_semantic_role_observed")
        if bool(candidate["source_identity_ambiguity_present"]):
            counterevidence_kinds.append("source_identity_ambiguity_present")

        profiles.append({
            "schema": SUPERVISED_CORRESPONDENCE_CONTRAST_PROFILE_SCHEMA,
            "contract": SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT,
            "correspondence_contrast_profile_id": _profile_id(source_hash, candidate_id),
            "source_hd9g_projection_hash": source_hash,
            "source_hd9g_correspondence_candidate_id": candidate_id,
            "transition_support_signature_hash": behavior_signature,
            "semantic_precondition_effect_signature_hash": role_signature,
            "candidate_precondition_state_predicate_proposal_id": str(candidate["candidate_precondition_state_predicate_proposal_id"]),
            "candidate_post_effect_state_predicate_proposal_id": str(candidate["candidate_post_effect_state_predicate_proposal_id"]),
            "supporting_grounded_source_subject_count": support_count,
            "total_grounded_source_subject_count_for_semantic_role": total_role_count,
            "supporting_grounded_source_subject_keys": list(candidate["supporting_grounded_source_subject_keys"]),
            "supporting_grounded_source_subjects": deepcopy(candidate["supporting_grounded_source_subjects"]),
            "complete_semantic_role_subject_coverage": bool(candidate["complete_semantic_role_subject_coverage"]),
            "semantic_role_subject_without_candidate_behavior_count": coverage_gap_count,
            "alternative_recurrent_behavior_signature_hashes_for_same_semantic_role": alternative_behaviors,
            "other_semantic_role_signature_hashes_for_same_behavior": alternative_roles,
            "observed_counterevidence_kinds": counterevidence_kinds,
            "observed_counterevidence_present": bool(counterevidence_kinds),
            "contrast_profile_status": (
                "observed_counterevidence_preserved" if counterevidence_kinds else "no_observed_counterevidence_in_bounded_evidence"
            ),
            "source_identity_ambiguity_present": bool(candidate["source_identity_ambiguity_present"]),
            "source_identity_choice_performed": False,
            "absence_of_observed_counterevidence_is_exclusivity_proof": False,
            "absence_of_observed_counterevidence_is_necessity_proof": False,
            "absence_of_observed_counterevidence_is_sufficiency_proof": False,
            "absence_of_observed_counterevidence_is_causality_proof": False,
            "behavior_signature_is_action_identity_truth": False,
            "semantic_role_signature_is_semantic_identity_truth": False,
            "correspondence_is_causal_binding": False,
            "semantic_precondition_verified": False,
            "semantic_effect_verified": False,
            "capability_boundary_inferred": False,
            "capability_candidate_formed": False,
            "promotion_eligible": False,
        })

    if len(profiles) > MAX_PROFILES:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_PROFILE_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_RESIDUAL_LIMIT_EXCEEDED")
    profiles.sort(key=lambda item: str(item["correspondence_contrast_profile_id"]))
    residuals.sort(key=lambda item: str(item["correspondence_contrast_residual_id"]))

    payload_without_hash = {
        "schema": SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA,
        "contract": SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT,
        "source_hd9g_schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA,
        "source_hd9g_projections": [deepcopy(item) for item in sources],
        "source_hd9g_projection_count": len(sources),
        "correspondence_contrast_profiles": profiles,
        "correspondence_contrast_profile_count": len(profiles),
        "correspondence_contrast_residuals": residuals,
        "correspondence_contrast_residual_count": len(residuals),
        "profile_with_observed_counterevidence_count": sum(bool(item["observed_counterevidence_present"]) for item in profiles),
        "bounded_contrast_evidence_formed": bool(profiles),
        "absence_of_observed_counterevidence_is_exclusivity_proof": False,
        "absence_of_observed_counterevidence_is_necessity_proof": False,
        "absence_of_observed_counterevidence_is_sufficiency_proof": False,
        "absence_of_observed_counterevidence_is_causality_proof": False,
        "closed_world_assumption_used": False,
        "action_identity_inferred": False,
        "semantic_identity_inferred": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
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


def validate_supervised_correspondence_contrast_counterevidence(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9g_projections")
    if not isinstance(source_raw, list):
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_SOURCE_HD9G_LIST_REQUIRED")
    expected = project_supervised_correspondence_contrast_counterevidence(source_raw)
    if data != expected:
        raise SupervisedCorrespondenceContrastCounterevidenceError("HD9H_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "SUPERVISED_CORRESPONDENCE_CONTRAST_CONTRACT",
    "SUPERVISED_CORRESPONDENCE_CONTRAST_PROJECTION_SCHEMA",
    "SUPERVISED_CORRESPONDENCE_CONTRAST_PROFILE_SCHEMA",
    "SUPERVISED_CORRESPONDENCE_CONTRAST_RESIDUAL_SCHEMA",
    "SupervisedCorrespondenceContrastCounterevidenceError",
    "project_supervised_correspondence_contrast_counterevidence",
    "validate_supervised_correspondence_contrast_counterevidence",
]
