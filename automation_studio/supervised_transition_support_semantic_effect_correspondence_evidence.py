from __future__ import annotations

"""HD9G proposal-only transition-support <-> semantic-effect correspondence evidence.

HD9F can propose candidate semantic precondition/post-effect roles for a recurrent
opaque human before->after state pair, while every independently grounded source
subject still carries the bounded transition-support signature observed on the
behavior/evidence side. HD9G is the first bridge between those two sides.

A correspondence candidate exists only when the *same exact bounded transition-
support signature* co-occurs with the same HD9F semantic role signature in at
least three distinct grounded source subjects. This is correspondence evidence,
not semantic identity, action identity, causal attribution, an executable action,
or a Capability boundary/candidate. Many-to-many ambiguity is preserved: one
semantic role may have multiple recurrent behavior signatures, and one behavior
signature may correspond to multiple semantic role signatures.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.supervised_semantic_precondition_effect_signature_proposal import (
    SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
    validate_supervised_semantic_precondition_effect_signature_proposals,
)


SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA = (
    "supervised_transition_support_semantic_effect_correspondence_evidence_projection_v0_1"
)
SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CANDIDATE_SCHEMA = (
    "supervised_transition_support_semantic_effect_correspondence_candidate_v0_1"
)
SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_RESIDUAL_SCHEMA = (
    "supervised_transition_support_semantic_effect_correspondence_residual_v0_1"
)
SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_AMBIGUITY_SCHEMA = (
    "supervised_transition_support_semantic_effect_correspondence_ambiguity_v0_1"
)
SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT = (
    "deterministic_readonly_hd9g_exact_bounded_transition_support_signature_to_recurrent_semantic_"
    "precondition_effect_role_correspondence_over_validated_hd9f_min_three_distinct_grounded_source_"
    "subjects_many_to_many_ambiguity_preserved_human_labels_not_grouping_truth_no_action_identity_"
    "causal_binding_executable_action_semantic_identity_verified_precondition_effect_or_capability_"
    "boundary_granularity_candidate_registry_blueprint_runtime_runner_capture_input_or_model_"
    "authority_v0_1"
)

MIN_INDEPENDENT_GROUNDED_SUBJECTS = 3
MAX_SOURCES = 128
MAX_CORRESPONDENCE_CANDIDATES = 8192
MAX_RESIDUALS = 32768
MAX_AMBIGUITIES = 16384


class SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(RuntimeError):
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


def _correspondence_id(
    behavior_signature: str,
    semantic_role_signature: str,
    subject_keys: Sequence[str],
) -> str:
    return "hd9g.correspondence." + _sha256({
        "transition_support_signature_hash": behavior_signature,
        "semantic_precondition_effect_signature_hash": semantic_role_signature,
        "grounded_source_subject_keys": list(subject_keys),
        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
    })[7:31]


def _residual_id(source_hash: str, source_kind: str, source_id: str) -> str:
    return "hd9g.residual." + _sha256({
        "source_hd9f_projection_hash": source_hash,
        "source_kind": source_kind,
        "source_id": source_id,
        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
    })[7:31]


def _ambiguity_id(kind: str, key: str, candidate_ids: Sequence[str]) -> str:
    return "hd9g.ambiguity." + _sha256({
        "ambiguity_kind": kind,
        "key": key,
        "candidate_ids": list(candidate_ids),
        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
    })[7:31]


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence):
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_SOURCE_SEQUENCE_REQUIRED"
        )
    if len(sources) > MAX_SOURCES:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_SOURCE_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()
    for raw in sources:
        projection = validate_supervised_semantic_precondition_effect_signature_proposals(raw)
        source_hash = str(projection["projection_hash"])
        if source_hash in seen_hashes:
            raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
                "HD9G_DUPLICATE_HD9F_SOURCE_HASH"
            )
        seen_hashes.add(source_hash)
        normalized.append(projection)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _subject_key(subject: Mapping[str, Any]) -> str:
    key = str(subject.get("grounded_source_subject_key", ""))
    if not key:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_GROUNDED_SOURCE_SUBJECT_KEY_REQUIRED"
        )
    return key


def project_supervised_transition_support_semantic_effect_correspondence_evidence(
    hd9f_projections: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    sources = _normalize_sources(hd9f_projections)

    candidates: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])

        for upstream in source["semantic_precondition_effect_signature_residuals"]:
            upstream_id = str(upstream["semantic_precondition_effect_signature_residual_id"])
            residuals.append({
                "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_RESIDUAL_SCHEMA,
                "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                "transition_support_semantic_effect_correspondence_residual_id": _residual_id(
                    source_hash, "propagated_hd9f_residual", upstream_id
                ),
                "residual_kind": "propagated_hd9f_non_role_residual",
                "source_hd9f_projection_hash": source_hash,
                "source_hd9f_residual_id": upstream_id,
                "correspondence_candidate_formed": False,
                "semantic_truth_claimed": False,
                "causal_attribution_claimed": False,
                "capability_candidate_formed": False,
            })

        for proposal in source["semantic_precondition_effect_signature_proposals"]:
            proposal_id = str(proposal["semantic_precondition_effect_signature_proposal_id"])
            role_signature = str(proposal["semantic_precondition_effect_signature_hash"])
            subjects = [deepcopy(dict(item)) for item in proposal["grounded_source_subjects"]]
            subjects.sort(key=_subject_key)

            support_to_subjects: dict[str, dict[str, dict[str, Any]]] = {}
            all_subject_keys: set[str] = set()
            for subject in subjects:
                subject_key = _subject_key(subject)
                if subject_key in all_subject_keys:
                    raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
                        "HD9G_DUPLICATE_GROUNDED_SOURCE_SUBJECT_KEY_WITHIN_ROLE"
                    )
                all_subject_keys.add(subject_key)
                raw_signatures = subject.get("transition_support_signature_hashes")
                if not isinstance(raw_signatures, list) or not raw_signatures:
                    raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
                        "HD9G_TRANSITION_SUPPORT_SIGNATURES_REQUIRED"
                    )
                signatures = sorted({str(value) for value in raw_signatures if str(value)})
                if not signatures:
                    raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
                        "HD9G_TRANSITION_SUPPORT_SIGNATURES_EMPTY"
                    )
                for signature in signatures:
                    support_to_subjects.setdefault(signature, {})[subject_key] = subject

            eligible_support_signatures: list[str] = []
            insufficient_support_signatures: list[str] = []
            for behavior_signature in sorted(support_to_subjects):
                by_subject = support_to_subjects[behavior_signature]
                subject_keys = sorted(by_subject)
                if len(subject_keys) >= MIN_INDEPENDENT_GROUNDED_SUBJECTS:
                    eligible_support_signatures.append(behavior_signature)
                    source_kinds = sorted({str(by_subject[key]["source_kind"]) for key in subject_keys})
                    candidate_id = _correspondence_id(behavior_signature, role_signature, subject_keys)
                    candidates.append({
                        "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CANDIDATE_SCHEMA,
                        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                        "transition_support_semantic_effect_correspondence_candidate_id": candidate_id,
                        "source_hd9f_projection_hash": source_hash,
                        "source_semantic_precondition_effect_signature_proposal_id": proposal_id,
                        "transition_support_signature_hash": behavior_signature,
                        "semantic_precondition_effect_signature_hash": role_signature,
                        "candidate_precondition_state_predicate_proposal_id": str(
                            proposal["candidate_precondition_state_predicate_proposal_id"]
                        ),
                        "candidate_post_effect_state_predicate_proposal_id": str(
                            proposal["candidate_post_effect_state_predicate_proposal_id"]
                        ),
                        "supporting_grounded_source_subject_count": len(subject_keys),
                        "total_grounded_source_subject_count_for_semantic_role": len(all_subject_keys),
                        "supporting_grounded_source_subject_keys": subject_keys,
                        "supporting_grounded_source_subjects": [by_subject[key] for key in subject_keys],
                        "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
                        "complete_semantic_role_subject_coverage": len(subject_keys) == len(all_subject_keys),
                        "source_kinds": source_kinds,
                        "cross_source_kind_support_present": len(source_kinds) > 1,
                        "human_semantic_labels": list(proposal["human_semantic_labels"]),
                        "human_label_used_for_correspondence": False,
                        "source_identity_ambiguity_present": any(
                            bool(by_subject[key]["source_identity_ambiguity_present"])
                            for key in subject_keys
                        ),
                        "source_identity_choice_performed": False,
                        "exact_transition_support_to_semantic_role_recurrence_observed": True,
                        "transition_support_signature_is_action_identity_truth": False,
                        "transition_support_signature_is_semantic_identity_truth": False,
                        "semantic_role_signature_is_verified_effect_truth": False,
                        "correspondence_is_causal_binding": False,
                        "action_identity_inferred": False,
                        "executable_action_inferred": False,
                        "semantic_precondition_verified": False,
                        "semantic_effect_verified": False,
                        "causal_attribution_claimed": False,
                        "capability_boundary_inferred": False,
                        "capability_granularity_inferred": False,
                        "capability_candidate_formed": False,
                        "promotion_eligible": False,
                    })
                else:
                    insufficient_support_signatures.append(behavior_signature)
                    residuals.append({
                        "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_RESIDUAL_SCHEMA,
                        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                        "transition_support_semantic_effect_correspondence_residual_id": _residual_id(
                            source_hash,
                            "insufficient_behavior_support_recurrence",
                            f"{proposal_id}:{behavior_signature}",
                        ),
                        "residual_kind": "insufficient_independent_subjects_for_behavior_semantic_correspondence",
                        "source_hd9f_projection_hash": source_hash,
                        "source_semantic_precondition_effect_signature_proposal_id": proposal_id,
                        "transition_support_signature_hash": behavior_signature,
                        "semantic_precondition_effect_signature_hash": role_signature,
                        "supporting_grounded_source_subject_count": len(subject_keys),
                        "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
                        "supporting_grounded_source_subject_keys": subject_keys,
                        "correspondence_candidate_formed": False,
                        "semantic_truth_claimed": False,
                        "causal_attribution_claimed": False,
                        "capability_candidate_formed": False,
                    })

            if len(eligible_support_signatures) == 0 and len(support_to_subjects) > 0:
                # The per-signature residuals above are the bounded evidence. This marker captures
                # the semantic-role-level fact that behavior-side recurrence did not stabilize.
                residuals.append({
                    "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_RESIDUAL_SCHEMA,
                    "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                    "transition_support_semantic_effect_correspondence_residual_id": _residual_id(
                        source_hash, "semantic_role_without_stable_behavior_correspondence", proposal_id
                    ),
                    "residual_kind": "semantic_role_has_no_recurrent_exact_transition_support_signature",
                    "source_hd9f_projection_hash": source_hash,
                    "source_semantic_precondition_effect_signature_proposal_id": proposal_id,
                    "semantic_precondition_effect_signature_hash": role_signature,
                    "observed_transition_support_signature_hashes": sorted(support_to_subjects),
                    "correspondence_candidate_formed": False,
                    "semantic_truth_claimed": False,
                    "causal_attribution_claimed": False,
                    "capability_candidate_formed": False,
                })

    if len(candidates) > MAX_CORRESPONDENCE_CANDIDATES:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_CORRESPONDENCE_CANDIDATE_LIMIT_EXCEEDED"
        )
    if len(residuals) > MAX_RESIDUALS:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_RESIDUAL_LIMIT_EXCEEDED"
        )

    candidates.sort(
        key=lambda item: str(item["transition_support_semantic_effect_correspondence_candidate_id"])
    )
    residuals.sort(
        key=lambda item: str(item["transition_support_semantic_effect_correspondence_residual_id"])
    )

    by_role: dict[str, list[dict[str, Any]]] = {}
    by_behavior: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        by_role.setdefault(str(candidate["semantic_precondition_effect_signature_hash"]), []).append(candidate)
        by_behavior.setdefault(str(candidate["transition_support_signature_hash"]), []).append(candidate)

    ambiguities: list[dict[str, Any]] = []
    for role_signature in sorted(by_role):
        group = by_role[role_signature]
        behavior_signatures = sorted({str(item["transition_support_signature_hash"]) for item in group})
        if len(behavior_signatures) > 1:
            candidate_ids = sorted(str(item["transition_support_semantic_effect_correspondence_candidate_id"]) for item in group)
            ambiguities.append({
                "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_AMBIGUITY_SCHEMA,
                "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                "transition_support_semantic_effect_correspondence_ambiguity_id": _ambiguity_id(
                    "semantic_role_to_multiple_behavior_signatures", role_signature, candidate_ids
                ),
                "ambiguity_kind": "semantic_role_to_multiple_behavior_signatures",
                "semantic_precondition_effect_signature_hash": role_signature,
                "transition_support_signature_hashes": behavior_signatures,
                "candidate_ids": candidate_ids,
                "ambiguity_resolved": False,
                "candidate_selected": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

    for behavior_signature in sorted(by_behavior):
        group = by_behavior[behavior_signature]
        role_signatures = sorted({str(item["semantic_precondition_effect_signature_hash"]) for item in group})
        if len(role_signatures) > 1:
            candidate_ids = sorted(str(item["transition_support_semantic_effect_correspondence_candidate_id"]) for item in group)
            ambiguities.append({
                "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_AMBIGUITY_SCHEMA,
                "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
                "transition_support_semantic_effect_correspondence_ambiguity_id": _ambiguity_id(
                    "behavior_signature_to_multiple_semantic_roles", behavior_signature, candidate_ids
                ),
                "ambiguity_kind": "behavior_signature_to_multiple_semantic_roles",
                "transition_support_signature_hash": behavior_signature,
                "semantic_precondition_effect_signature_hashes": role_signatures,
                "candidate_ids": candidate_ids,
                "ambiguity_resolved": False,
                "candidate_selected": False,
                "semantic_truth_claimed": False,
                "capability_candidate_formed": False,
            })

    if len(ambiguities) > MAX_AMBIGUITIES:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_AMBIGUITY_LIMIT_EXCEEDED"
        )
    ambiguities.sort(
        key=lambda item: str(item["transition_support_semantic_effect_correspondence_ambiguity_id"])
    )

    payload_without_hash = {
        "schema": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA,
        "contract": SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT,
        "source_hd9f_schema": SUPERVISED_SEMANTIC_PRECONDITION_EFFECT_PROJECTION_SCHEMA,
        "source_hd9f_projections": [deepcopy(item) for item in sources],
        "source_hd9f_projection_count": len(sources),
        "transition_support_semantic_effect_correspondence_candidates": candidates,
        "transition_support_semantic_effect_correspondence_candidate_count": len(candidates),
        "transition_support_semantic_effect_correspondence_residuals": residuals,
        "transition_support_semantic_effect_correspondence_residual_count": len(residuals),
        "transition_support_semantic_effect_correspondence_ambiguities": ambiguities,
        "transition_support_semantic_effect_correspondence_ambiguity_count": len(ambiguities),
        "minimum_independent_grounded_subjects_required": MIN_INDEPENDENT_GROUNDED_SUBJECTS,
        "behavior_semantic_correspondence_evidence_formed": bool(candidates),
        "many_to_many_correspondence_ambiguity_preserved": True,
        "human_label_used_for_correspondence": False,
        "transition_support_signature_is_action_identity_truth": False,
        "transition_support_signature_is_semantic_identity_truth": False,
        "semantic_role_signature_is_verified_effect_truth": False,
        "correspondence_is_causal_binding": False,
        "action_identity_inferred": False,
        "executable_action_inferred": False,
        "source_identity_choice_performed": False,
        "semantic_state_truth_verified": False,
        "semantic_transition_verified": False,
        "semantic_precondition_verified": False,
        "semantic_effect_verified": False,
        "precondition_necessity_verified": False,
        "precondition_sufficiency_verified": False,
        "effect_causality_verified": False,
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


def validate_supervised_transition_support_semantic_effect_correspondence_evidence(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_PROJECTION_SCHEMA:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != SUPERVISED_TRANSITION_SUPPORT_SEMANTIC_EFFECT_CORRESPONDENCE_CONTRACT:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    sources = data.get("source_hd9f_projections")
    if not isinstance(sources, list):
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_SOURCE_HD9F_LIST_REQUIRED"
        )
    expected = project_supervised_transition_support_semantic_effect_correspondence_evidence(sources)
    if data != expected:
        raise SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError(
            "HD9G_PROJECTION_RECOMPUTE_MISMATCH"
        )
    return data
