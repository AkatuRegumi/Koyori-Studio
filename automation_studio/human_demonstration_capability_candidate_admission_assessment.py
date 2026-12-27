from __future__ import annotations

"""HD10B fail-closed pre-manifest admission assessment over HD10A candidates.

HD10B does not admit a learned capability.  It applies one explicit, versioned,
strict pre-manifest policy to each validated HD10A CapabilityCandidate proposal and
turns the previously informal "what is still missing?" question into a deterministic
evidence/readiness matrix.

The only requirement HD10B itself can satisfy is that an explicit candidate-admission
policy has actually been evaluated.  Semantic grounding, stable identity, typed ports,
applicability, verification, executable Blueprint provenance, side-effect policy and
all verification claims remain blocked until later authoritative evidence exists.
Counterevidence and source-identity ambiguity are never erased; when present they
require an explicit review/handling record in a later stage.

This module is deliberately pre-manifest and read-only.  It never materializes a
LearnedCapabilityManifest, never mutates LearnedCapabilityRegistry, and owns no
Blueprint, RuntimePlan, Runner, Capture, input, or model authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.human_demonstration_capability_candidate_proposal import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_proposals,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
)
from automation_studio.learned_capability_semantic_contract import (
    LEARNED_CAPABILITY_SEMANTIC_CONTRACT,
)


HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA = (
    "human_demonstration_capability_candidate_admission_assessment_projection_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_SCHEMA = (
    "human_demonstration_capability_candidate_admission_assessment_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA = (
    "human_demonstration_capability_candidate_admission_assessment_residual_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_SCHEMA = (
    "human_demonstration_capability_candidate_admission_policy_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_ID = (
    "hd10b.strict_pre_manifest_candidate_admission_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT = (
    "deterministic_fail_closed_hd10b_pre_manifest_candidate_admission_policy_evaluation_over_"
    "validated_hd10a_proposals_materialize_explicit_evidence_requirement_matrix_resolve_only_"
    "policy_evaluation_requirement_preserve_opaque_human_literals_behavior_variants_"
    "counterevidence_and_source_ambiguity_no_semantic_guessing_no_stable_identity_assignment_"
    "no_manifest_materialization_no_registry_mutation_no_blueprint_runtime_runner_capture_input_"
    "or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_ASSESSMENTS = 8192
MAX_RESIDUALS = 32768


class HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(RuntimeError):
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


def _policy() -> dict[str, Any]:
    """Return the sole HD10B policy.

    HD10B intentionally does not accept a caller-provided relaxed policy.  Later
    admission stages may add separately versioned policy families, but this slice is
    the fail-closed bridge from evidence-shaped candidate to explicit readiness facts.
    """

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_SCHEMA,
        "policy_id": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_ID,
        "target_manifest_schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "target_manifest_contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "target_semantic_projection_contract": LEARNED_CAPABILITY_SEMANTIC_CONTRACT,
        "mode": "strict_fail_closed_pre_manifest_readiness",
        "explicit_policy_evaluation_satisfies_requirement": "explicit_admission_policy_evaluation",
        "opaque_human_state_literals_can_satisfy_canonical_semantics": False,
        "human_labels_can_assign_stable_capability_identity": False,
        "behavior_variant_selection_required_for_semantic_candidate_identity": False,
        "zero_observed_counterevidence_proves_exclusivity": False,
        "counterevidence_present_requires_explicit_review": True,
        "source_identity_ambiguity_requires_explicit_review": True,
        "automatic_trust_or_admission_allowed": False,
        "manifest_materialization_allowed": False,
        "registry_mutation_allowed": False,
        "runtime_authority": False,
        "input_authority": False,
        "model_authority": False,
    }
    return {**payload_without_hash, "policy_hash": _sha256(payload_without_hash)}


# Evidence kinds intentionally describe *what proof must eventually exist* without
# pretending HD10B knows how each later producer will establish it.
_REQUIREMENT_EVIDENCE_KIND: dict[str, str] = {
    "stable_capability_identity_assignment": "stable_capability_identity_assignment_record",
    "intent_family_and_signature_grounding": "typed_intent_grounding_evidence",
    "typed_input_contract_grounding": "typed_input_contract_evidence",
    "typed_output_contract_grounding": "typed_output_contract_evidence",
    "canonical_precondition_semantic_mapping": "canonical_semantic_precondition_mapping_evidence",
    "canonical_effect_semantic_mapping": "canonical_semantic_effect_mapping_evidence",
    "applicability_contract_grounding": "typed_applicability_contract_evidence",
    "verification_contract_grounding": "typed_verification_contract_evidence",
    "executable_blueprint_reference_grounding": "canonical_saved_blueprint_reference_evidence",
    "side_effect_policy_grounding": "side_effect_policy_classification_evidence",
    "semantic_precondition_verification": "verified_precondition_evidence",
    "semantic_effect_verification": "verified_effect_evidence",
    "causal_binding_verification": "bounded_causal_binding_evidence",
    "capability_boundary_verification": "capability_boundary_validation_evidence",
    "capability_granularity_verification": "capability_granularity_validation_evidence",
    "explicit_admission_policy_evaluation": "hd10b_explicit_policy_evaluation",
    "source_identity_ambiguity_resolution_or_admission_policy_handling": (
        "source_identity_ambiguity_review_or_policy_handling_evidence"
    ),
    "counterevidence_review_or_admission_policy_handling": (
        "counterevidence_review_or_policy_handling_evidence"
    ),
}


def _assessment_id(source_hash: str, candidate_id: str, policy_hash: str) -> str:
    return "hd10b.assessment." + _sha256({
        "source_hd10a_projection_hash": source_hash,
        "source_capability_candidate_proposal_id": candidate_id,
        "policy_hash": policy_hash,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, upstream_id: str, policy_hash: str) -> str:
    return "hd10b.residual." + _sha256({
        "source_hd10a_projection_hash": source_hash,
        "source_hd10a_residual_id": upstream_id,
        "policy_hash": policy_hash,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_SOURCE_SEQUENCE_REQUIRED"
        )
    if len(sources) > MAX_SOURCES:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_SOURCE_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        projection = validate_human_demonstration_capability_candidate_proposals(raw)
        projection_hash = str(projection["projection_hash"])
        if projection_hash in seen:
            raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
                "HD10B_DUPLICATE_HD10A_SOURCE_HASH"
            )
        seen.add(projection_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _requirement_entry(requirement_id: str, *, policy_requirement: str) -> dict[str, Any]:
    evidence_kind = _REQUIREMENT_EVIDENCE_KIND.get(requirement_id)
    if evidence_kind is None:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            f"HD10B_UNKNOWN_ADMISSION_REQUIREMENT:{requirement_id}"
        )
    if requirement_id == policy_requirement:
        return {
            "requirement_id": requirement_id,
            "required_for_admission_readiness": True,
            "required_evidence_kind": evidence_kind,
            "status": "satisfied_by_hd10b_explicit_policy_evaluation",
            "blocking": False,
            "evidence_refs": [],
            "satisfied_by_policy_hash": "__POLICY_HASH__",
        }
    return {
        "requirement_id": requirement_id,
        "required_for_admission_readiness": True,
        "required_evidence_kind": evidence_kind,
        "status": "unresolved_requires_authoritative_evidence",
        "blocking": True,
        "evidence_refs": [],
        "satisfied_by_policy_hash": None,
    }


def assess_human_demonstration_capability_candidate_admission_readiness(
    hd10a_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd10a_projections)
    policy = _policy()
    policy_hash = str(policy["policy_hash"])
    policy_requirement = str(policy["explicit_policy_evaluation_satisfies_requirement"])
    assessments: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])

        for upstream in source["capability_candidate_proposal_residuals"]:
            upstream_id = str(upstream["capability_candidate_proposal_residual_id"])
            residuals.append({
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT,
                "capability_candidate_admission_assessment_residual_id": _residual_id(
                    source_hash, upstream_id, policy_hash
                ),
                "residual_kind": "propagated_hd10a_non_candidate_residual",
                "source_hd10a_projection_hash": source_hash,
                "source_hd10a_residual_id": upstream_id,
                "policy_id": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_ID,
                "policy_hash": policy_hash,
                "policy_evaluation_performed": True,
                "capability_candidate_admitted": False,
                "learned_capability_manifest_materialized": False,
                "registry_mutated": False,
            })

        for candidate in source["capability_candidate_proposals"]:
            candidate_id = str(candidate["capability_candidate_proposal_id"])
            raw_requirements = candidate["unresolved_admission_requirements"]
            if not isinstance(raw_requirements, list):
                raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
                    "HD10B_CANDIDATE_REQUIREMENT_LIST_REQUIRED"
                )
            requirements = sorted(str(item) for item in raw_requirements)
            if len(requirements) != len(set(requirements)):
                raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
                    "HD10B_DUPLICATE_CANDIDATE_REQUIREMENT"
                )
            if policy_requirement not in requirements:
                raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
                    "HD10B_EXPLICIT_POLICY_REQUIREMENT_MISSING"
                )

            evidence_matrix = [
                _requirement_entry(item, policy_requirement=policy_requirement)
                for item in requirements
            ]
            for item in evidence_matrix:
                if item["satisfied_by_policy_hash"] == "__POLICY_HASH__":
                    item["satisfied_by_policy_hash"] = policy_hash

            blocking = sorted(
                str(item["requirement_id"]) for item in evidence_matrix if bool(item["blocking"])
            )
            satisfied = sorted(
                str(item["requirement_id"]) for item in evidence_matrix if not bool(item["blocking"])
            )
            readiness = not blocking

            assessments.append({
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT,
                "capability_candidate_admission_assessment_id": _assessment_id(
                    source_hash, candidate_id, policy_hash
                ),
                "source_hd10a_projection_hash": source_hash,
                "source_capability_candidate_proposal_id": candidate_id,
                "source_semantic_capability_boundary_hypothesis_id": str(
                    candidate["source_semantic_capability_boundary_hypothesis_id"]
                ),
                "semantic_precondition_effect_signature_hash": str(
                    candidate["semantic_precondition_effect_signature_hash"]
                ),
                "policy_id": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_ID,
                "policy_hash": policy_hash,
                "policy_evaluation_performed": True,
                "policy_evaluation_is_admission": False,
                "evidence_requirement_matrix": evidence_matrix,
                "evidence_requirement_count": len(evidence_matrix),
                "requirements_satisfied_by_current_stage": satisfied,
                "requirements_satisfied_by_current_stage_count": len(satisfied),
                "blocking_requirement_ids": blocking,
                "blocking_requirement_count": len(blocking),
                "counterevidence_present": bool(candidate["observed_counterevidence_present"]),
                "counterevidence_preserved": True,
                "counterevidence_review_required": bool(
                    candidate["observed_counterevidence_present"]
                ),
                "source_identity_ambiguity_present": bool(
                    candidate["source_identity_ambiguity_present"]
                ),
                "source_identity_ambiguity_preserved": True,
                "source_identity_review_required": bool(
                    candidate["source_identity_ambiguity_present"]
                ),
                "behavior_correspondence_variant_count": int(
                    candidate["behavior_correspondence_variant_count"]
                ),
                "behavior_variant_selection_performed": False,
                "behavior_variant_selection_required_for_semantic_candidate_identity": False,
                "opaque_human_state_literals_preserved": True,
                "automatic_semantic_parsing_performed": False,
                "sc1_projection_performed": False,
                "stable_capability_identity_assigned": False,
                "admission_readiness": (
                    "ready_for_later_explicit_admission" if readiness else "blocked_pending_grounding_evidence"
                ),
                "admission_ready": readiness,
                "manual_or_policy_admission_decision_performed": False,
                "capability_candidate_admitted": False,
                "learned_capability_manifest_materialized": False,
                "manifest_materialization_allowed": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
                "model_inference_performed": False,
            })

    if len(assessments) > MAX_ASSESSMENTS:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_ASSESSMENT_LIMIT_EXCEEDED"
        )
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_RESIDUAL_LIMIT_EXCEEDED"
        )

    assessments.sort(key=lambda item: str(item["capability_candidate_admission_assessment_id"]))
    residuals.sort(
        key=lambda item: str(item["capability_candidate_admission_assessment_residual_id"])
    )
    ready_count = sum(1 for item in assessments if bool(item["admission_ready"]))

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT,
        "source_hd10a_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA,
        "source_hd10a_projections": [deepcopy(item) for item in sources],
        "source_hd10a_projection_count": len(sources),
        "admission_policy": policy,
        "capability_candidate_admission_assessments": assessments,
        "capability_candidate_admission_assessment_count": len(assessments),
        "admission_ready_count": ready_count,
        "admission_blocked_count": len(assessments) - ready_count,
        "capability_candidate_admission_residuals": residuals,
        "capability_candidate_admission_residual_count": len(residuals),
        "policy_evaluation_performed": True,
        "explicit_policy_requirement_resolved": True,
        "authoritative_grounding_evidence_consumed": False,
        "automatic_semantic_parsing_performed": False,
        "sc1_projection_performed": False,
        "stable_capability_identity_assigned": False,
        "manual_or_policy_admission_decision_performed": False,
        "admission_performed": False,
        "promotion_performed": False,
        "learned_capability_manifest_materialized": False,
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


def validate_human_demonstration_capability_candidate_admission_assessment(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    source_raw = data.get("source_hd10a_projections")
    if not isinstance(source_raw, list):
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_SOURCE_HD10A_LIST_REQUIRED"
        )
    expected = assess_human_demonstration_capability_candidate_admission_readiness(source_raw)
    if data != expected:
        raise HumanDemonstrationCapabilityCandidateAdmissionAssessmentError(
            "HD10B_PROJECTION_RECOMPUTE_MISMATCH"
        )
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_PROJECTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_ASSESSMENT_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_POLICY_ID",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_CONTRACT",
    "HumanDemonstrationCapabilityCandidateAdmissionAssessmentError",
    "assess_human_demonstration_capability_candidate_admission_readiness",
    "validate_human_demonstration_capability_candidate_admission_assessment",
]
