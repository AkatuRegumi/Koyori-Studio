from __future__ import annotations

"""HD10A proposal-only CapabilityCandidate proposal over sealed HD9I evidence.

HD10A is the first bridge from human-demonstration semantic-boundary evidence into the
already-existing Learned Capability foundation.  It forms a deterministic *candidate
proposal* for each validated HD9I semantic/effect-shaped boundary hypothesis while
keeping every epistemic limit explicit.

The candidate is not a LearnedCapabilityManifest and is never admitted automatically.
Opaque human-state literals are retained as proposal evidence; HD10A does not invent a
SceneState path/operator/value, typed ports, applicability, verification, executable
Blueprint, side-effect policy, or stable capability identity.  Those remain explicit
unresolved admission requirements for the existing manifest/admission path.

No Registry mutation, Blueprint materialization, RuntimePlan construction, Runner,
Capture, input, or model authority exists in this module.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
)
from automation_studio.learned_capability_semantic_contract import (
    LEARNED_CAPABILITY_SEMANTIC_CONTRACT,
)
from automation_studio.supervised_semantic_capability_boundary_hypothesis import (
    SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
    validate_supervised_semantic_capability_boundary_hypotheses,
)


HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA = (
    "human_demonstration_capability_candidate_proposal_projection_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_SCHEMA = (
    "human_demonstration_capability_candidate_proposal_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_RESIDUAL_SCHEMA = (
    "human_demonstration_capability_candidate_proposal_residual_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT = (
    "deterministic_readonly_hd10a_capability_candidate_proposal_over_validated_hd9i_semantic_"
    "effect_shaped_boundary_hypotheses_preserve_exact_provenance_behavior_variants_counterevidence_"
    "and_source_ambiguity_keep_opaque_human_state_literals_unparsed_align_with_existing_learned_"
    "capability_manifest_and_sc1_semantic_contract_as_unresolved_admission_expectations_no_stable_"
    "capability_identity_no_manifest_promotion_no_registry_mutation_no_blueprint_runtime_runner_"
    "capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_CANDIDATES = 8192
MAX_RESIDUALS = 32768


class HumanDemonstrationCapabilityCandidateProposalError(RuntimeError):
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


def _candidate_id(source_hash: str, boundary_id: str, role_signature: str) -> str:
    return "hd10a.candidate." + _sha256({
        "source_hd9i_projection_hash": source_hash,
        "source_semantic_capability_boundary_hypothesis_id": boundary_id,
        "semantic_precondition_effect_signature_hash": role_signature,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, upstream_id: str) -> str:
    return "hd10a.residual." + _sha256({
        "source_hd9i_projection_hash": source_hash,
        "source_hd9i_residual_id": upstream_id,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_SOURCE_SEQUENCE_REQUIRED")
    if len(sources) > MAX_SOURCES:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_SOURCE_LIMIT_EXCEEDED")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        projection = validate_supervised_semantic_capability_boundary_hypotheses(raw)
        projection_hash = str(projection["projection_hash"])
        if projection_hash in seen:
            raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_DUPLICATE_HD9I_SOURCE_HASH")
        seen.add(projection_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _role_details_by_signature(source_hd9i: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Resolve exact HD9F role details already embedded in the validated HD9I source.

    HD9I carries IDs/hashes at the boundary surface.  The validated source chain also
    embeds HD9H -> HD9G -> HD9F projections, where the exact normalized human literals
    and human labels live.  HD10A may copy those source facts; it must not parse them
    into canonical SceneState semantics.
    """

    details: dict[str, dict[str, Any]] = {}
    for hd9h_projection in source_hd9i["source_hd9h_projections"]:
        for hd9g_projection in hd9h_projection["source_hd9g_projections"]:
            for hd9f_projection in hd9g_projection["source_hd9f_projections"]:
                for proposal in hd9f_projection["semantic_precondition_effect_signature_proposals"]:
                    signature = str(proposal["semantic_precondition_effect_signature_hash"])
                    item = {
                        "candidate_precondition_state_predicate_proposal_id": str(
                            proposal["candidate_precondition_state_predicate_proposal_id"]
                        ),
                        "candidate_post_effect_state_predicate_proposal_id": str(
                            proposal["candidate_post_effect_state_predicate_proposal_id"]
                        ),
                        "candidate_precondition_normalized_human_literal": str(
                            proposal["candidate_precondition_normalized_human_literal"]
                        ),
                        "candidate_post_effect_normalized_human_literal": str(
                            proposal["candidate_post_effect_normalized_human_literal"]
                        ),
                        "human_semantic_labels": tuple(
                            sorted(str(value) for value in proposal["human_semantic_labels"])
                        ),
                    }
                    existing = details.get(signature)
                    if existing is None:
                        details[signature] = item
                        continue
                    if existing["candidate_precondition_state_predicate_proposal_id"] != item[
                        "candidate_precondition_state_predicate_proposal_id"
                    ]:
                        raise HumanDemonstrationCapabilityCandidateProposalError(
                            "HD10A_ROLE_DETAIL_PRECONDITION_ID_INCONSISTENCY"
                        )
                    if existing["candidate_post_effect_state_predicate_proposal_id"] != item[
                        "candidate_post_effect_state_predicate_proposal_id"
                    ]:
                        raise HumanDemonstrationCapabilityCandidateProposalError(
                            "HD10A_ROLE_DETAIL_EFFECT_ID_INCONSISTENCY"
                        )
                    if existing["candidate_precondition_normalized_human_literal"] != item[
                        "candidate_precondition_normalized_human_literal"
                    ]:
                        raise HumanDemonstrationCapabilityCandidateProposalError(
                            "HD10A_ROLE_DETAIL_PRECONDITION_LITERAL_INCONSISTENCY"
                        )
                    if existing["candidate_post_effect_normalized_human_literal"] != item[
                        "candidate_post_effect_normalized_human_literal"
                    ]:
                        raise HumanDemonstrationCapabilityCandidateProposalError(
                            "HD10A_ROLE_DETAIL_EFFECT_LITERAL_INCONSISTENCY"
                        )
                    existing["human_semantic_labels"] = tuple(
                        sorted(set(existing["human_semantic_labels"]) | set(item["human_semantic_labels"]))
                    )
    return details


def _unresolved_manifest_expectations(
    *,
    before_id: str,
    after_id: str,
    before_literal: str,
    after_literal: str,
) -> dict[str, Any]:
    return {
        "target_manifest_schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "target_manifest_contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "target_semantic_projection_contract": LEARNED_CAPABILITY_SEMANTIC_CONTRACT,
        "stable_capability_id": {"status": "unresolved", "value": None},
        "revision": {"status": "unresolved", "value": None},
        "intent_family": {"status": "unresolved", "value": None},
        "intent_signature": {"status": "unresolved", "value": None},
        "typed_inputs": {"status": "unresolved", "items": []},
        "typed_outputs": {"status": "unresolved", "items": []},
        "preconditions": {
            "status": "proposal_evidence_only",
            "source_state_predicate_proposal_id": before_id,
            "opaque_human_state_literal": before_literal,
            "canonical_scene_state_predicate": None,
        },
        "effect_signature": {
            "status": "proposal_evidence_only",
            "source_state_predicate_proposal_id": after_id,
            "opaque_human_state_literal": after_literal,
            "canonical_verified_scene_state_transition": None,
        },
        "verification": {"status": "unresolved", "value": None},
        "applicability": {"status": "unresolved", "value": None},
        "executable_blueprint_ref": {"status": "unresolved", "value": None},
        "side_effect_policy": {"status": "unresolved", "value": None},
        "dependency_refs": {"status": "unresolved", "items": []},
        "model_resource_refs": {"status": "unresolved", "items": []},
        "observer_profile_refs": {"status": "unresolved", "items": []},
        "admission_state": {"status": "not_evaluated", "value": None},
    }


def _unresolved_requirements(hypothesis: Mapping[str, Any]) -> list[str]:
    requirements = {
        "stable_capability_identity_assignment",
        "intent_family_and_signature_grounding",
        "typed_input_contract_grounding",
        "typed_output_contract_grounding",
        "canonical_precondition_semantic_mapping",
        "canonical_effect_semantic_mapping",
        "applicability_contract_grounding",
        "verification_contract_grounding",
        "executable_blueprint_reference_grounding",
        "side_effect_policy_grounding",
        "semantic_precondition_verification",
        "semantic_effect_verification",
        "causal_binding_verification",
        "capability_boundary_verification",
        "capability_granularity_verification",
        "explicit_admission_policy_evaluation",
    }
    if bool(hypothesis["source_identity_ambiguity_present"]):
        requirements.add("source_identity_ambiguity_resolution_or_admission_policy_handling")
    if bool(hypothesis["observed_counterevidence_present"]):
        requirements.add("counterevidence_review_or_admission_policy_handling")
    return sorted(requirements)


def project_human_demonstration_capability_candidate_proposals(
    hd9i_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9i_projections)
    candidates: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])
        role_details = _role_details_by_signature(source)

        for upstream in source["semantic_capability_boundary_residuals"]:
            upstream_id = str(upstream["semantic_capability_boundary_residual_id"])
            residuals.append({
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_RESIDUAL_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
                "capability_candidate_proposal_residual_id": _residual_id(source_hash, upstream_id),
                "residual_kind": "propagated_hd9i_non_boundary_residual",
                "source_hd9i_projection_hash": source_hash,
                "source_hd9i_residual_id": upstream_id,
                "capability_candidate_proposal_formed": False,
                "capability_candidate_admitted": False,
                "registry_mutated": False,
            })

        for hypothesis in source["semantic_capability_boundary_hypotheses"]:
            boundary_id = str(hypothesis["semantic_capability_boundary_hypothesis_id"])
            role_signature = str(hypothesis["semantic_precondition_effect_signature_hash"])
            details = role_details.get(role_signature)
            if details is None:
                raise HumanDemonstrationCapabilityCandidateProposalError(
                    "HD10A_ROLE_DETAIL_NOT_FOUND_FOR_BOUNDARY"
                )
            before_id = str(hypothesis["candidate_precondition_state_predicate_proposal_id"])
            after_id = str(hypothesis["candidate_post_effect_state_predicate_proposal_id"])
            if before_id != details["candidate_precondition_state_predicate_proposal_id"]:
                raise HumanDemonstrationCapabilityCandidateProposalError(
                    "HD10A_BOUNDARY_PRECONDITION_ID_DETAIL_MISMATCH"
                )
            if after_id != details["candidate_post_effect_state_predicate_proposal_id"]:
                raise HumanDemonstrationCapabilityCandidateProposalError(
                    "HD10A_BOUNDARY_EFFECT_ID_DETAIL_MISMATCH"
                )

            unresolved = _unresolved_requirements(hypothesis)
            candidates.append({
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
                "capability_candidate_proposal_id": _candidate_id(source_hash, boundary_id, role_signature),
                "source_hd9i_projection_hash": source_hash,
                "source_semantic_capability_boundary_hypothesis_id": boundary_id,
                "semantic_precondition_effect_signature_hash": role_signature,
                "candidate_precondition_state_predicate_proposal_id": before_id,
                "candidate_post_effect_state_predicate_proposal_id": after_id,
                "candidate_precondition_normalized_human_literal": details[
                    "candidate_precondition_normalized_human_literal"
                ],
                "candidate_post_effect_normalized_human_literal": details[
                    "candidate_post_effect_normalized_human_literal"
                ],
                "human_semantic_labels": list(details["human_semantic_labels"]),
                "human_labels_used_for_candidate_identity": False,
                "candidate_basis": "validated_hd9i_semantic_effect_shaped_boundary_hypothesis",
                "boundary_is_semantic_effect_shaped": bool(hypothesis["boundary_is_semantic_effect_shaped"]),
                "action_count_used_for_boundary": False,
                "behavior_correspondence_variants": deepcopy(hypothesis["behavior_correspondence_variants"]),
                "behavior_correspondence_variant_count": int(hypothesis["behavior_correspondence_variant_count"]),
                "distinct_transition_support_signature_hashes": list(
                    hypothesis["distinct_transition_support_signature_hashes"]
                ),
                "distinct_transition_support_signature_count": int(
                    hypothesis["distinct_transition_support_signature_count"]
                ),
                "behavior_variant_selection_performed": False,
                "supporting_grounded_source_subject_keys": list(
                    hypothesis["supporting_grounded_source_subject_keys"]
                ),
                "supporting_grounded_source_subject_count": int(
                    hypothesis["supporting_grounded_source_subject_count"]
                ),
                "supporting_grounded_source_subjects": deepcopy(
                    hypothesis["supporting_grounded_source_subjects"]
                ),
                "source_contrast_profile_ids": list(hypothesis["source_contrast_profile_ids"]),
                "observed_counterevidence_kinds": list(hypothesis["observed_counterevidence_kinds"]),
                "observed_counterevidence_present": bool(hypothesis["observed_counterevidence_present"]),
                "source_identity_ambiguity_present": bool(hypothesis["source_identity_ambiguity_present"]),
                "source_identity_choice_performed": False,
                "semantic_contract_mapping": {
                    "status": "unresolved_opaque_human_state_literals",
                    "automatic_scene_path_inference_performed": False,
                    "automatic_operator_inference_performed": False,
                    "automatic_expected_value_inference_performed": False,
                    "sc1_projection_performed": False,
                },
                "learned_capability_manifest_alignment": _unresolved_manifest_expectations(
                    before_id=before_id,
                    after_id=after_id,
                    before_literal=details["candidate_precondition_normalized_human_literal"],
                    after_literal=details["candidate_post_effect_normalized_human_literal"],
                ),
                "unresolved_admission_requirements": unresolved,
                "unresolved_admission_requirement_count": len(unresolved),
                "capability_candidate_proposal_formed": True,
                "capability_candidate_admitted": False,
                "admission_policy_applied": False,
                "admission_ready": False,
                "stable_capability_identity_assigned": False,
                "learned_capability_manifest_materialized": False,
                "semantic_precondition_verified": False,
                "semantic_effect_verified": False,
                "causal_binding_verified": False,
                "capability_boundary_verified": False,
                "capability_granularity_verified": False,
                "action_identity_inferred": False,
                "executable_action_inferred": False,
                "promotion_eligible": False,
            })

    if len(candidates) > MAX_CANDIDATES:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_CANDIDATE_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_RESIDUAL_LIMIT_EXCEEDED")
    candidates.sort(key=lambda item: str(item["capability_candidate_proposal_id"]))
    residuals.sort(key=lambda item: str(item["capability_candidate_proposal_residual_id"]))

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT,
        "source_hd9i_schema": SUPERVISED_SEMANTIC_CAPABILITY_BOUNDARY_PROJECTION_SCHEMA,
        "source_hd9i_projections": [deepcopy(item) for item in sources],
        "source_hd9i_projection_count": len(sources),
        "capability_candidate_proposals": candidates,
        "capability_candidate_proposal_count": len(candidates),
        "capability_candidate_proposal_residuals": residuals,
        "capability_candidate_proposal_residual_count": len(residuals),
        "candidate_proposals_formed": bool(candidates),
        "semantic_effect_shaped_source_required": True,
        "opaque_human_state_literals_preserved": True,
        "automatic_semantic_parsing_performed": False,
        "sc1_projection_performed": False,
        "behavior_variant_selection_performed": False,
        "counterevidence_preserved": True,
        "source_ambiguity_preserved": True,
        "stable_capability_identity_assigned": False,
        "admission_policy_applied": False,
        "admission_performed": False,
        "promotion_performed": False,
        "registry_mutated": False,
        "learned_capability_manifest_materialized": False,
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


def validate_human_demonstration_capability_candidate_proposals(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_PROJECTION_CONTRACT_UNSUPPORTED")
    source_raw = data.get("source_hd9i_projections")
    if not isinstance(source_raw, list):
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_SOURCE_HD9I_LIST_REQUIRED")
    expected = project_human_demonstration_capability_candidate_proposals(source_raw)
    if data != expected:
        raise HumanDemonstrationCapabilityCandidateProposalError("HD10A_PROJECTION_RECOMPUTE_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_CONTRACT",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_PROJECTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_RESIDUAL_SCHEMA",
    "HumanDemonstrationCapabilityCandidateProposalError",
    "project_human_demonstration_capability_candidate_proposals",
    "validate_human_demonstration_capability_candidate_proposals",
]
