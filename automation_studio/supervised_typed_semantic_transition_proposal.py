from __future__ import annotations

"""HD9C proposal-only typed semantic-transition structuring.

HD9B/GR2 are the first places where explicit human semantic words may enter the
learning stack.  HD9C does not infer any new meaning from those words.  It only
normalizes already-grounded human evidence into a typed before -> transition ->
after proposal *when the human supplied both before and after state
Descriptions*.

Grounded evidence that lacks one or both state descriptions remains an explicit
refinement residual.  Rejected/deferred review outcomes remain non-grounded
residuals.  Matching labels across sources are never merged into identity
truth.  Source member/transition ambiguity is preserved and no hidden member
selection is performed.

No causal attribution, verified semantic effect/precondition, cleanup meaning,
Capability boundary/granularity, CapabilityCandidate, Registry promotion,
Blueprint/RuntimePlan materialization, Runner invocation, Capture ownership,
input observation/dispatch, or model inference is introduced here.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from automation_studio.human_demonstration_supervised_semantic_grounding_evidence import (
    HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
    REVIEW_DISPOSITION_DEFER,
    REVIEW_DISPOSITION_GROUNDED,
    REVIEW_DISPOSITION_REJECT,
    validate_human_demonstration_supervised_semantic_grounding_evidence,
)
from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
    AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
)


SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA = (
    "supervised_typed_semantic_transition_proposal_projection_v0_1"
)
SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROPOSAL_SCHEMA = (
    "supervised_typed_semantic_transition_proposal_v0_1"
)
SUPERVISED_TYPED_SEMANTIC_TRANSITION_RESIDUAL_SCHEMA = (
    "supervised_typed_semantic_transition_residual_v0_1"
)
SUPERVISED_TYPED_SEMANTIC_STATE_DESCRIPTION_SCHEMA = (
    "supervised_typed_semantic_state_description_v0_1"
)
SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT = (
    "deterministic_readonly_hd9c_structural_typing_over_explicit_human_grounding_evidence_"
    "from_manual_hd9b_or_ambient_gr2_exact_source_hash_bound_grounded_requires_explicit_"
    "human_before_and_after_state_descriptions_missing_state_pair_remains_refinement_"
    "residual_reject_defer_remain_non_grounded_residuals_no_natural_language_parsing_or_"
    "semantic_identity_merge_no_hidden_member_selection_no_causal_or_verified_effect_"
    "precondition_cleanup_capability_boundary_granularity_candidate_registry_blueprint_"
    "runtime_runner_capture_input_or_model_authority_v0_1"
)

SOURCE_KIND_MANUAL_HD9B = "manual_hd9b_supervised_semantic_grounding"
SOURCE_KIND_AMBIENT_GR2 = "ambient_gr2_supervised_semantic_grounding"
SOURCE_KINDS = {SOURCE_KIND_MANUAL_HD9B, SOURCE_KIND_AMBIENT_GR2}

RESIDUAL_REJECTED = "human_review_rejected"
RESIDUAL_DEFERRED = "human_review_deferred"
RESIDUAL_MISSING_STATE_PAIR = "grounded_but_before_and_after_state_missing"
RESIDUAL_INCOMPLETE_STATE_PAIR = "grounded_but_before_or_after_state_missing"

MAX_SOURCES = 128
MAX_GROUNDING_ITEMS = 4096
MAX_TEXT_LENGTH = 4096


class SupervisedTypedSemanticTransitionProposalError(RuntimeError):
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


def _bounded_text(value: Any, *, field: str, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise SupervisedTypedSemanticTransitionProposalError(
            f"HD9C_TEXT_REQUIRED:{field}"
        )
    if len(value) > MAX_TEXT_LENGTH:
        raise SupervisedTypedSemanticTransitionProposalError(
            f"HD9C_TEXT_TOO_LONG:{field}"
        )
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in value):
        raise SupervisedTypedSemanticTransitionProposalError(
            f"HD9C_TEXT_CONTROL_CHARACTER:{field}"
        )
    if not allow_empty and not value.strip():
        raise SupervisedTypedSemanticTransitionProposalError(
            f"HD9C_TEXT_NONEMPTY_REQUIRED:{field}"
        )
    return value


def _validate_false_authority_fields(payload: Mapping[str, Any], fields: Sequence[str], *, code: str) -> None:
    for field in fields:
        if payload.get(field) not in (False, None):
            raise SupervisedTypedSemanticTransitionProposalError(f"{code}:{field}")


def validate_ambient_grounding_receipt_for_hd9c(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_RECEIPT_OBJECT_REQUIRED"
        )
    receipt = deepcopy(dict(payload))
    if receipt.get("schema") != AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_RECEIPT_SCHEMA_UNSUPPORTED"
        )
    if receipt.get("contract") != AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_RECEIPT_CONTRACT_UNSUPPORTED"
        )
    expected_receipt_hash = str(receipt.get("receipt_hash", ""))
    without_receipt_hash = deepcopy(receipt)
    without_receipt_hash.pop("receipt_hash", None)
    if expected_receipt_hash != _sha256(without_receipt_hash):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_RECEIPT_HASH_MISMATCH"
        )
    evidence_raw = receipt.get("ambient_semantic_grounding_evidence")
    if not isinstance(evidence_raw, Mapping):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_GROUNDING_EVIDENCE_REQUIRED"
        )
    evidence = deepcopy(dict(evidence_raw))
    if evidence.get("schema") != AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_GROUNDING_EVIDENCE_SCHEMA_UNSUPPORTED"
        )
    if evidence.get("contract") != AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_GROUNDING_EVIDENCE_CONTRACT_UNSUPPORTED"
        )
    expected_evidence_hash = str(evidence.get("evidence_hash", ""))
    without_evidence_hash = deepcopy(evidence)
    without_evidence_hash.pop("evidence_hash", None)
    if expected_evidence_hash != _sha256(without_evidence_hash):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_GROUNDING_EVIDENCE_HASH_MISMATCH"
        )
    disposition = str(evidence.get("review_disposition", ""))
    if disposition not in {
        REVIEW_DISPOSITION_GROUNDED,
        REVIEW_DISPOSITION_REJECT,
        REVIEW_DISPOSITION_DEFER,
    }:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_REVIEW_DISPOSITION_INVALID"
        )
    if evidence.get("human_authored") is not True or evidence.get("human_review_completed") is not True:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_HUMAN_REVIEW_NOT_EXPLICIT"
        )
    if evidence.get("within_session_transition_choice_performed") is not False:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_HIDDEN_TRANSITION_CHOICE_FORBIDDEN"
        )
    _validate_false_authority_fields(
        evidence,
        (
            "semantic_grounding_verified",
            "human_claim_is_semantic_truth",
            "semantic_identity_inferred",
            "semantic_effect_inferred",
            "causal_attribution_claimed",
            "capability_candidate_formed",
            "registry_mutated",
            "blueprint_materialized",
            "runtime_plan_constructed",
            "runner_invoked",
            "capture_owned",
            "input_observed",
            "input_dispatched",
        ),
        code="HD9C_AMBIENT_AUTHORITY_ESCALATION_FORBIDDEN",
    )
    label = _bounded_text(evidence.get("human_semantic_label", ""), field="ambient.human_semantic_label")
    transition = _bounded_text(evidence.get("human_transition_description", ""), field="ambient.human_transition_description")
    before = _bounded_text(evidence.get("human_before_state_description", ""), field="ambient.human_before_state_description")
    after = _bounded_text(evidence.get("human_after_state_description", ""), field="ambient.human_after_state_description")
    notes = _bounded_text(evidence.get("human_notes", ""), field="ambient.human_notes")
    if disposition == REVIEW_DISPOSITION_GROUNDED:
        if not label.strip() or not transition.strip():
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_AMBIENT_GROUNDED_LABEL_TRANSITION_REQUIRED"
            )
    elif disposition == REVIEW_DISPOSITION_REJECT:
        if any((label, transition, before, after)) or not notes.strip():
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_AMBIENT_REJECT_TEXT_INVALID"
            )
    else:
        if any((label, transition, before, after, notes)):
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_AMBIENT_DEFER_TEXT_INVALID"
            )
    return receipt


def _manual_source_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
    projection = validate_human_demonstration_supervised_semantic_grounding_evidence(payload)
    return {
        "source_kind": SOURCE_KIND_MANUAL_HD9B,
        "source_hash": str(projection["projection_hash"]),
        "payload": projection,
    }


def _ambient_source_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
    receipt = validate_ambient_grounding_receipt_for_hd9c(payload)
    return {
        "source_kind": SOURCE_KIND_AMBIENT_GR2,
        "source_hash": str(receipt["receipt_hash"]),
        "payload": receipt,
    }


def _normalize_sources(
    manual_hd9b_projections: Sequence[Mapping[str, Any]],
    ambient_gr2_receipts: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if len(manual_hd9b_projections) + len(ambient_gr2_receipts) > MAX_SOURCES:
        raise SupervisedTypedSemanticTransitionProposalError("HD9C_SOURCE_LIMIT_EXCEEDED")
    bundles = [_manual_source_bundle(item) for item in manual_hd9b_projections]
    bundles.extend(_ambient_source_bundle(item) for item in ambient_gr2_receipts)
    hashes = [str(item["source_hash"]) for item in bundles]
    if len(hashes) != len(set(hashes)):
        raise SupervisedTypedSemanticTransitionProposalError("HD9C_DUPLICATE_SOURCE_HASH")
    bundles.sort(key=lambda item: (str(item["source_kind"]), str(item["source_hash"])))
    return bundles


def _manual_grounding_items(bundle: Mapping[str, Any]) -> list[dict[str, Any]]:
    projection = bundle["payload"]
    items: list[dict[str, Any]] = []
    for claim in projection["supervised_semantic_grounding_claims"]:
        items.append({
            "source_kind": SOURCE_KIND_MANUAL_HD9B,
            "source_hash": str(bundle["source_hash"]),
            "source_subject_id": str(claim["stable_recurrence_core_candidate_id"]),
            "source_grounding_item_id": str(claim["supervised_semantic_grounding_claim_id"]),
            "transition_support_signature_hash": str(claim["transition_support_signature_hash"]),
            "review_disposition": REVIEW_DISPOSITION_GROUNDED,
            "human_semantic_label": str(claim["human_semantic_label"]),
            "human_transition_description": str(claim["human_transition_description"]),
            "human_before_state_description": str(claim["human_before_state_description"]),
            "human_after_state_description": str(claim["human_after_state_description"]),
            "human_notes": str(claim["human_notes"]),
            "source_identity_ambiguity_present": bool(claim["within_episode_member_identity_ambiguous"]),
            "source_identity_choice_performed": bool(claim["within_episode_member_choice_performed"]),
            "source_provenance_refs": {
                "source_hd9a_projection_hash": str(claim["source_hd9a_projection_hash"]),
                "stable_recurrence_core_candidate_id": str(claim["stable_recurrence_core_candidate_id"]),
            },
        })
    for residual in projection["supervised_semantic_grounding_review_residuals"]:
        items.append({
            "source_kind": SOURCE_KIND_MANUAL_HD9B,
            "source_hash": str(bundle["source_hash"]),
            "source_subject_id": str(residual["stable_recurrence_core_candidate_id"]),
            "source_grounding_item_id": str(residual["supervised_semantic_grounding_review_residual_id"]),
            "transition_support_signature_hash": str(residual["transition_support_signature_hash"]),
            "review_disposition": str(residual["review_disposition"]),
            "human_semantic_label": "",
            "human_transition_description": "",
            "human_before_state_description": "",
            "human_after_state_description": "",
            "human_notes": str(residual["human_notes"]),
            "source_identity_ambiguity_present": False,
            "source_identity_choice_performed": False,
            "source_provenance_refs": {
                "source_hd9a_projection_hash": str(residual["source_hd9a_projection_hash"]),
                "stable_recurrence_core_candidate_id": str(residual["stable_recurrence_core_candidate_id"]),
            },
        })
    return items


def _ambient_grounding_items(bundle: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Project one reviewed stable ambient pattern into its independent session subjects.

    GR2 is already a cross-session recurrence object: one reviewed stable pattern is
    backed by at least three distinct Ambient Learning sessions.  Downstream HD9E
    counts independence by ``source_kind + source_subject_id``.  Treating the whole
    GR2 receipt as one subject would incorrectly require three separately reviewed
    stable patterns (effectively nine sessions) before a capability candidate could
    form.  We therefore preserve the reviewed pattern as the shared semantic claim
    while exposing each exact source session as its own grounded subject.

    This is structural expansion only.  It does not invent extra observations,
    semantic truth, causal input, or hidden transition selection.
    """

    receipt = bundle["payload"]
    evidence = receipt["ambient_semantic_grounding_evidence"]
    session_ids = [str(value) for value in evidence["source_learning_session_ids"]]
    provenance_hashes = [str(value) for value in evidence["source_learning_provenance_hashes"]]
    if len(session_ids) != len(provenance_hashes) or len(session_ids) < 3:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_INDEPENDENT_SESSION_PROVENANCE_INVALID"
        )
    if len(set(session_ids)) != len(session_ids):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_AMBIENT_INDEPENDENT_SESSION_ID_DUPLICATE"
        )

    pattern_id = str(evidence["source_pattern_candidate_id"])
    evidence_hash = str(evidence["evidence_hash"])
    items: list[dict[str, Any]] = []
    for session_id, provenance_hash in zip(session_ids, provenance_hashes, strict=True):
        subject_id = f"{pattern_id}@{session_id}"
        grounding_item_id = "ambient.session.subject." + _sha256({
            "evidence_hash": evidence_hash,
            "source_learning_session_id": session_id,
            "source_learning_provenance_hash": provenance_hash,
            "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
        })[7:31]
        items.append({
            "source_kind": SOURCE_KIND_AMBIENT_GR2,
            "source_hash": str(bundle["source_hash"]),
            "source_subject_id": subject_id,
            "source_grounding_item_id": grounding_item_id,
            "transition_support_signature_hash": str(evidence["transition_support_signature_hash"]),
            "review_disposition": str(evidence["review_disposition"]),
            "human_semantic_label": str(evidence["human_semantic_label"]),
            "human_transition_description": str(evidence["human_transition_description"]),
            "human_before_state_description": str(evidence["human_before_state_description"]),
            "human_after_state_description": str(evidence["human_after_state_description"]),
            "human_notes": str(evidence["human_notes"]),
            "source_identity_ambiguity_present": bool(evidence["within_session_transition_identity_ambiguous"]),
            "source_identity_choice_performed": bool(evidence["within_session_transition_choice_performed"]),
            "source_provenance_refs": {
                "source_pattern_hash": str(evidence["source_pattern_hash"]),
                "source_pattern_candidate_id": pattern_id,
                "application_scope": str(evidence["application_scope"]),
                "source_learning_session_id": session_id,
                "source_learning_provenance_hash": provenance_hash,
                "ambient_pattern_review_evidence_hash": evidence_hash,
                "ambient_pattern_session_subject_expansion": True,
            },
        })
    return items


def _proposal_id(item: Mapping[str, Any]) -> str:
    return "hd9c.transition." + _sha256({
        "source_kind": item["source_kind"],
        "source_hash": item["source_hash"],
        "source_grounding_item_id": item["source_grounding_item_id"],
        "transition_support_signature_hash": item["transition_support_signature_hash"],
        "human_semantic_label": item["human_semantic_label"],
        "human_transition_description": item["human_transition_description"],
        "human_before_state_description": item["human_before_state_description"],
        "human_after_state_description": item["human_after_state_description"],
        "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
    })[7:31]


def _residual_id(item: Mapping[str, Any], reason: str) -> str:
    return "hd9c.residual." + _sha256({
        "source_kind": item["source_kind"],
        "source_hash": item["source_hash"],
        "source_grounding_item_id": item["source_grounding_item_id"],
        "reason": reason,
        "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
    })[7:31]


def _state_description(role: str, text: str) -> dict[str, Any]:
    return {
        "schema": SUPERVISED_TYPED_SEMANTIC_STATE_DESCRIPTION_SCHEMA,
        "state_role": role,
        "representation_kind": "explicit_human_natural_language",
        "human_state_description": text,
        "predicate_parsing_performed": False,
        "state_truth_verified": False,
    }


def _derive(bundles: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    grounding_items: list[dict[str, Any]] = []
    for bundle in bundles:
        if bundle["source_kind"] == SOURCE_KIND_MANUAL_HD9B:
            grounding_items.extend(_manual_grounding_items(bundle))
        elif bundle["source_kind"] == SOURCE_KIND_AMBIENT_GR2:
            grounding_items.extend(_ambient_grounding_items(bundle))
        else:
            raise SupervisedTypedSemanticTransitionProposalError("HD9C_SOURCE_KIND_UNSUPPORTED")
    if len(grounding_items) > MAX_GROUNDING_ITEMS:
        raise SupervisedTypedSemanticTransitionProposalError("HD9C_GROUNDING_ITEM_LIMIT_EXCEEDED")
    grounding_items.sort(
        key=lambda item: (
            str(item["source_kind"]),
            str(item["source_hash"]),
            str(item["source_grounding_item_id"]),
        )
    )

    proposals: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    for item in grounding_items:
        disposition = str(item["review_disposition"])
        if item["source_identity_choice_performed"] is not False:
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_HIDDEN_SOURCE_IDENTITY_CHOICE_FORBIDDEN"
            )
        if disposition == REVIEW_DISPOSITION_GROUNDED:
            before = str(item["human_before_state_description"])
            after = str(item["human_after_state_description"])
            if before.strip() and after.strip():
                proposals.append({
                    "schema": SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROPOSAL_SCHEMA,
                    "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
                    "typed_semantic_transition_proposal_id": _proposal_id(item),
                    "source_kind": str(item["source_kind"]),
                    "source_hash": str(item["source_hash"]),
                    "source_subject_id": str(item["source_subject_id"]),
                    "source_grounding_item_id": str(item["source_grounding_item_id"]),
                    "transition_support_signature_hash": str(item["transition_support_signature_hash"]),
                    "source_provenance_refs": deepcopy(dict(item["source_provenance_refs"])),
                    "human_semantic_label": str(item["human_semantic_label"]),
                    "human_transition_description": str(item["human_transition_description"]),
                    "human_notes": str(item["human_notes"]),
                    "before_state": _state_description("before", before),
                    "after_state": _state_description("after", after),
                    "transition_representation_kind": "explicit_human_before_after_state_change",
                    "human_authored": True,
                    "structural_typing_only": True,
                    "natural_language_predicate_parsing_performed": False,
                    "source_identity_ambiguity_present": bool(item["source_identity_ambiguity_present"]),
                    "source_identity_choice_performed": False,
                    "semantic_transition_proposal_formed": True,
                    "semantic_transition_verified": False,
                    "human_claim_is_semantic_truth": False,
                    "semantic_identity_inferred": False,
                    "semantic_label_inferred": False,
                    "semantic_effect_proposal_formed": True,
                    "semantic_effect_verified": False,
                    "semantic_effect_inferred": False,
                    "semantic_precondition_proposal_formed": False,
                    "semantic_precondition_verified": False,
                    "cleanup_semantics_proposal_formed": False,
                    "causal_attribution_claimed": False,
                    "capability_boundary_inferred": False,
                    "capability_granularity_inferred": False,
                    "capability_candidate_formed": False,
                    "promotion_eligible": False,
                })
                continue
            reason = (
                RESIDUAL_MISSING_STATE_PAIR
                if not before.strip() and not after.strip()
                else RESIDUAL_INCOMPLETE_STATE_PAIR
            )
        elif disposition == REVIEW_DISPOSITION_REJECT:
            reason = RESIDUAL_REJECTED
        elif disposition == REVIEW_DISPOSITION_DEFER:
            reason = RESIDUAL_DEFERRED
        else:
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_REVIEW_DISPOSITION_INVALID"
            )
        residuals.append({
            "schema": SUPERVISED_TYPED_SEMANTIC_TRANSITION_RESIDUAL_SCHEMA,
            "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
            "typed_semantic_transition_residual_id": _residual_id(item, reason),
            "source_kind": str(item["source_kind"]),
            "source_hash": str(item["source_hash"]),
            "source_subject_id": str(item["source_subject_id"]),
            "source_grounding_item_id": str(item["source_grounding_item_id"]),
            "transition_support_signature_hash": str(item["transition_support_signature_hash"]),
            "source_provenance_refs": deepcopy(dict(item["source_provenance_refs"])),
            "review_disposition": disposition,
            "residual_reason": reason,
            "human_semantic_label": str(item["human_semantic_label"]),
            "human_transition_description": str(item["human_transition_description"]),
            "human_before_state_description": str(item["human_before_state_description"]),
            "human_after_state_description": str(item["human_after_state_description"]),
            "human_notes": str(item["human_notes"]),
            "source_identity_ambiguity_present": bool(item["source_identity_ambiguity_present"]),
            "source_identity_choice_performed": False,
            "typed_semantic_transition_proposal_formed": False,
            "semantic_truth_claimed": False,
            "capability_candidate_formed": False,
        })

    proposals.sort(key=lambda item: str(item["typed_semantic_transition_proposal_id"]))
    residuals.sort(key=lambda item: str(item["typed_semantic_transition_residual_id"]))
    manual_source_count = sum(item["source_kind"] == SOURCE_KIND_MANUAL_HD9B for item in bundles)
    ambient_source_count = sum(item["source_kind"] == SOURCE_KIND_AMBIENT_GR2 for item in bundles)
    incomplete_count = sum(
        item["residual_reason"] in {RESIDUAL_MISSING_STATE_PAIR, RESIDUAL_INCOMPLETE_STATE_PAIR}
        for item in residuals
    )
    rejected_count = sum(item["residual_reason"] == RESIDUAL_REJECTED for item in residuals)
    deferred_count = sum(item["residual_reason"] == RESIDUAL_DEFERRED for item in residuals)

    payload_without_hash = {
        "schema": SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA,
        "contract": SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT,
        "source_grounding_evidence": [deepcopy(dict(item)) for item in bundles],
        "source_grounding_evidence_count": len(bundles),
        "manual_hd9b_source_count": manual_source_count,
        "ambient_gr2_source_count": ambient_source_count,
        "grounding_item_count": len(grounding_items),
        "typed_semantic_transition_proposals": proposals,
        "typed_semantic_transition_proposal_count": len(proposals),
        "typed_semantic_transition_residuals": residuals,
        "typed_semantic_transition_residual_count": len(residuals),
        "grounded_but_typed_state_detail_incomplete_count": incomplete_count,
        "human_review_rejected_count": rejected_count,
        "human_review_deferred_count": deferred_count,
        "explicit_human_before_after_required": True,
        "natural_language_predicate_parsing_performed": False,
        "human_label_equality_is_semantic_identity_truth": False,
        "cross_source_semantic_identity_merge_performed": False,
        "source_identity_choice_performed": False,
        "typed_semantic_transition_proposal_formed": bool(proposals),
        "semantic_transition_verified": False,
        "semantic_grounding_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_identity_inferred": False,
        "semantic_label_inferred": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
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


def project_supervised_typed_semantic_transition_proposals(
    *,
    manual_hd9b_projections: Sequence[Mapping[str, Any]] = (),
    ambient_gr2_receipts: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    bundles = _normalize_sources(manual_hd9b_projections, ambient_gr2_receipts)
    return _derive(bundles)


def validate_supervised_typed_semantic_transition_proposals(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    source_raw = data.get("source_grounding_evidence")
    if not isinstance(source_raw, list):
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_SOURCE_GROUNDING_EVIDENCE_LIST_REQUIRED"
        )
    manual: list[Mapping[str, Any]] = []
    ambient: list[Mapping[str, Any]] = []
    for bundle_raw in source_raw:
        if not isinstance(bundle_raw, Mapping):
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_SOURCE_BUNDLE_OBJECT_REQUIRED"
            )
        bundle = dict(bundle_raw)
        kind = str(bundle.get("source_kind", ""))
        source_hash = str(bundle.get("source_hash", ""))
        source_payload = bundle.get("payload")
        if not isinstance(source_payload, Mapping):
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_SOURCE_PAYLOAD_REQUIRED"
            )
        if kind == SOURCE_KIND_MANUAL_HD9B:
            validated = validate_human_demonstration_supervised_semantic_grounding_evidence(source_payload)
            if source_hash != validated["projection_hash"]:
                raise SupervisedTypedSemanticTransitionProposalError(
                    "HD9C_MANUAL_SOURCE_HASH_MISMATCH"
                )
            manual.append(validated)
        elif kind == SOURCE_KIND_AMBIENT_GR2:
            validated = validate_ambient_grounding_receipt_for_hd9c(source_payload)
            if source_hash != validated["receipt_hash"]:
                raise SupervisedTypedSemanticTransitionProposalError(
                    "HD9C_AMBIENT_SOURCE_HASH_MISMATCH"
                )
            ambient.append(validated)
        else:
            raise SupervisedTypedSemanticTransitionProposalError(
                "HD9C_SOURCE_KIND_UNSUPPORTED"
            )
    expected = project_supervised_typed_semantic_transition_proposals(
        manual_hd9b_projections=manual,
        ambient_gr2_receipts=ambient,
    )
    if data != expected:
        raise SupervisedTypedSemanticTransitionProposalError(
            "HD9C_PROJECTION_RECOMPUTE_MISMATCH"
        )
    return data


__all__ = [
    "SOURCE_KIND_AMBIENT_GR2",
    "SOURCE_KIND_MANUAL_HD9B",
    "SUPERVISED_TYPED_SEMANTIC_STATE_DESCRIPTION_SCHEMA",
    "SUPERVISED_TYPED_SEMANTIC_TRANSITION_CONTRACT",
    "SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROJECTION_SCHEMA",
    "SUPERVISED_TYPED_SEMANTIC_TRANSITION_PROPOSAL_SCHEMA",
    "SUPERVISED_TYPED_SEMANTIC_TRANSITION_RESIDUAL_SCHEMA",
    "SupervisedTypedSemanticTransitionProposalError",
    "project_supervised_typed_semantic_transition_proposals",
    "validate_ambient_grounding_receipt_for_hd9c",
    "validate_supervised_typed_semantic_transition_proposals",
]
