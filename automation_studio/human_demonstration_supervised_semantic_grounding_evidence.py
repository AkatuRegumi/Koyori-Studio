from __future__ import annotations

"""HD9B explicit-human supervised semantic-grounding evidence.

HD9A prepares compact exact-signature recurrence cores that are suitable for a
human to review.  HD9B is the first place where semantic words may enter the HD
learning stack, but only as explicit human-authored claims bound to an exact
HD9A projection/core/signature.  The system does not infer those words and does
not treat a human claim as verified semantic truth.

The review surface deliberately preserves within-Episode member ambiguity.  A
review applies to the recurrence core as a whole; it cannot secretly select one
same-signature hypothesis inside an Episode.  Grounded, rejected, and deferred
review outcomes all remain evidence.  No causal attribution, typed effect or
precondition truth, Capability boundary/granularity, CapabilityCandidate,
Registry promotion, Blueprint/RuntimePlan materialization, Runner invocation,
Capture ownership, input observation, or input dispatch is added here.
"""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.human_demonstration_stable_recurrence_core_evidence import (
    HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT,
    HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA,
    validate_human_demonstration_stable_recurrence_core_evidence,
)


HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_SCHEMA = (
    "human_demonstration_supervised_semantic_grounding_review_v0_1"
)
HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_ITEM_SCHEMA = (
    "human_demonstration_supervised_semantic_grounding_review_item_v0_1"
)
HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA = (
    "human_demonstration_supervised_semantic_grounding_evidence_projection_v0_1"
)
HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CLAIM_SCHEMA = (
    "human_demonstration_supervised_semantic_grounding_claim_v0_1"
)
HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_RESIDUAL_SCHEMA = (
    "human_demonstration_supervised_semantic_grounding_review_residual_v0_1"
)
HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT = (
    "explicit_human_supervised_hd9b_semantic_grounding_claims_over_exact_hd9a_stable_recurrence_"
    "cores_source_hash_and_signature_bound_all_core_review_outcomes_explicit_within_episode_member_"
    "ambiguity_preserved_human_words_are_evidence_not_truth_no_model_inference_no_causal_effect_"
    "precondition_cleanup_or_capability_boundary_granularity_candidate_registry_blueprint_runtime_"
    "capture_or_input_authority_v0_1"
)

REVIEW_DISPOSITION_GROUNDED = "grounded"
REVIEW_DISPOSITION_REJECT = "reject"
REVIEW_DISPOSITION_DEFER = "defer"
REVIEW_DISPOSITIONS = {
    REVIEW_DISPOSITION_GROUNDED,
    REVIEW_DISPOSITION_REJECT,
    REVIEW_DISPOSITION_DEFER,
}

MAX_LABEL_LENGTH = 160
MAX_TRANSITION_DESCRIPTION_LENGTH = 1200
MAX_STATE_DESCRIPTION_LENGTH = 1200
MAX_NOTES_LENGTH = 2400


class HumanDemonstrationSupervisedSemanticGroundingEvidenceError(RuntimeError):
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


def _member_key(member: Mapping[str, Any]) -> str:
    return f"{member['source_episode_id']}::{member['semantic_transition_hypothesis_id']}"


def _bounded_text(value: Any, *, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            f"HD9B_REVIEW_TEXT_REQUIRED:{field}"
        )
    if len(value) > maximum:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            f"HD9B_REVIEW_TEXT_TOO_LONG:{field}"
        )
    return value


def _review_template_id(source_hash: str, core_refs: list[dict[str, str]]) -> str:
    return (
        "hd9b.review."
        + _sha256({
            "source_hd9a_projection_hash": source_hash,
            "core_refs": core_refs,
            "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        })[7:31]
    )


def _claim_id(source_hash: str, item: Mapping[str, Any]) -> str:
    return (
        "hd9b.claim."
        + _sha256({
            "source_hd9a_projection_hash": source_hash,
            "stable_recurrence_core_candidate_id": item["stable_recurrence_core_candidate_id"],
            "transition_support_signature_hash": item["transition_support_signature_hash"],
            "human_semantic_label": item["human_semantic_label"],
            "human_transition_description": item["human_transition_description"],
            "human_before_state_description": item["human_before_state_description"],
            "human_after_state_description": item["human_after_state_description"],
            "human_notes": item["human_notes"],
            "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        })[7:31]
    )


def _residual_id(source_hash: str, item: Mapping[str, Any]) -> str:
    return (
        "hd9b.residual."
        + _sha256({
            "source_hd9a_projection_hash": source_hash,
            "stable_recurrence_core_candidate_id": item["stable_recurrence_core_candidate_id"],
            "transition_support_signature_hash": item["transition_support_signature_hash"],
            "review_disposition": item["review_disposition"],
            "human_notes": item["human_notes"],
            "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        })[7:31]
    )


def _core_context(source: Mapping[str, Any], core: Mapping[str, Any]) -> dict[str, Any]:
    hypothesis_by_key = {
        _member_key(item): item
        for item in source["source_hypotheses"]
        if isinstance(item, Mapping)
    }
    episode_contexts: list[dict[str, Any]] = []
    segment_kinds: set[str] = set()
    atom_kinds: set[str] = set()
    for episode_option in core["episode_member_options"]:
        option_contexts: list[dict[str, Any]] = []
        for member_ref in episode_option["member_hypothesis_options"]:
            key = _member_key(member_ref)
            hypothesis = hypothesis_by_key.get(key)
            if hypothesis is None:
                raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                    "HD9B_SOURCE_CORE_MEMBER_UNKNOWN"
                )
            kind = str(hypothesis.get("segment_candidate_kind", ""))
            atoms = sorted(str(value) for value in hypothesis.get("segment_atom_kinds", []))
            segment_kinds.add(kind)
            atom_kinds.update(atoms)
            visual_shape = hypothesis.get("visual_support_shape")
            changed_tile_count = 0
            if isinstance(visual_shape, Mapping):
                changed_tile_count = len(list(visual_shape.get("changed_tile_coordinates", [])))
            option_contexts.append({
                "semantic_transition_hypothesis_id": str(
                    hypothesis["semantic_transition_hypothesis_id"]
                ),
                "segment_candidate_kind": kind,
                "segment_atom_kinds": atoms,
                "support_kind": str(hypothesis.get("support_kind", "")),
                "visual_changed_tile_count": changed_tile_count,
                "causal_ambiguity_present": bool(
                    hypothesis.get("causal_ambiguity_present", False)
                ),
            })
        option_contexts.sort(key=lambda item: item["semantic_transition_hypothesis_id"])
        episode_contexts.append({
            "source_episode_id": str(episode_option["source_episode_id"]),
            "member_hypothesis_options": option_contexts,
            "member_hypothesis_option_count": len(option_contexts),
            "member_identity_resolved": bool(episode_option["member_identity_resolved"]),
        })
    episode_contexts.sort(key=lambda item: item["source_episode_id"])
    return {
        "support_kind": str(core["support_kind"]),
        "distinct_episode_count": int(core["distinct_episode_count"]),
        "total_member_hypothesis_option_count": int(
            core["total_member_hypothesis_option_count"]
        ),
        "within_episode_member_identity_ambiguous": bool(
            core["within_episode_member_identity_ambiguous"]
        ),
        "source_causal_ambiguity_present": bool(core["source_causal_ambiguity_present"]),
        "source_segment_candidate_kinds": sorted(segment_kinds),
        "source_segment_atom_kinds": sorted(atom_kinds),
        "episode_member_contexts": episode_contexts,
    }


def prepare_human_demonstration_supervised_semantic_grounding_review(
    source_hd9a_projection: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_stable_recurrence_core_evidence(
        source_hd9a_projection
    )
    cores = sorted(
        [deepcopy(dict(item)) for item in source["stable_recurrence_core_candidates"]],
        key=lambda item: str(item["stable_recurrence_core_candidate_id"]),
    )
    core_refs = [
        {
            "stable_recurrence_core_candidate_id": str(
                core["stable_recurrence_core_candidate_id"]
            ),
            "transition_support_signature_hash": str(
                core["transition_support_signature_hash"]
            ),
        }
        for core in cores
    ]
    items = []
    for core in cores:
        items.append({
            "schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_ITEM_SCHEMA,
            "stable_recurrence_core_candidate_id": str(
                core["stable_recurrence_core_candidate_id"]
            ),
            "transition_support_signature_hash": str(
                core["transition_support_signature_hash"]
            ),
            "review_context": _core_context(source, core),
            "review_disposition": REVIEW_DISPOSITION_DEFER,
            "human_semantic_label": "",
            "human_transition_description": "",
            "human_before_state_description": "",
            "human_after_state_description": "",
            "human_notes": "",
        })
    return {
        "schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        "source_hd9a_schema": str(source["schema"]),
        "source_hd9a_contract": str(source["contract"]),
        "source_hd9a_projection_hash": str(source["projection_hash"]),
        "review_template_id": _review_template_id(str(source["projection_hash"]), core_refs),
        "review_instructions": [
            "Review every stable recurrence core explicitly.",
            "Use review_disposition=grounded only for a human-authored semantic claim.",
            "Grounded requires human_semantic_label and human_transition_description.",
            "Use reject with human_notes when the core should not receive semantic grounding.",
            "Use defer with all human text fields empty when evidence is insufficient.",
            "Do not add or remove review items and do not select one ambiguous member hypothesis.",
            "Human wording is evidence only; it does not become verified semantic or Capability truth here.",
        ],
        "review_items": items,
        "review_item_count": len(items),
        "human_review_completed": False,
    }


def validate_human_demonstration_supervised_semantic_grounding_review(
    review_payload: Any,
    source_hd9a_projection: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_stable_recurrence_core_evidence(
        source_hd9a_projection
    )
    if not isinstance(review_payload, Mapping):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_OBJECT_REQUIRED"
        )
    review = deepcopy(dict(review_payload))
    expected_top_keys = {
        "schema",
        "contract",
        "source_hd9a_schema",
        "source_hd9a_contract",
        "source_hd9a_projection_hash",
        "review_template_id",
        "review_instructions",
        "review_items",
        "review_item_count",
        "human_review_completed",
    }
    if set(review) != expected_top_keys:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_TOP_LEVEL_SHAPE_INVALID"
        )
    if review.get("schema") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_SCHEMA:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_SCHEMA_UNSUPPORTED"
        )
    if review.get("contract") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_CONTRACT_UNSUPPORTED"
        )
    if review.get("source_hd9a_schema") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_SOURCE_SCHEMA_INVALID"
        )
    if review.get("source_hd9a_contract") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_SOURCE_CONTRACT_INVALID"
        )
    if review.get("source_hd9a_projection_hash") != source["projection_hash"]:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_SOURCE_HASH_MISMATCH"
        )

    cores = sorted(
        [dict(item) for item in source["stable_recurrence_core_candidates"]],
        key=lambda item: str(item["stable_recurrence_core_candidate_id"]),
    )
    core_by_id = {
        str(core["stable_recurrence_core_candidate_id"]): core for core in cores
    }
    core_refs = [
        {
            "stable_recurrence_core_candidate_id": str(
                core["stable_recurrence_core_candidate_id"]
            ),
            "transition_support_signature_hash": str(
                core["transition_support_signature_hash"]
            ),
        }
        for core in cores
    ]
    if review.get("review_template_id") != _review_template_id(
        str(source["projection_hash"]), core_refs
    ):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_TEMPLATE_ID_INVALID"
        )
    if review.get("human_review_completed") is not True:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_HUMAN_REVIEW_NOT_COMPLETED"
        )
    items = review.get("review_items")
    if not isinstance(items, list) or int(review.get("review_item_count", -1)) != len(items):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_ITEM_ACCOUNTING_INVALID"
        )
    if len(items) != len(cores):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_MUST_COVER_EVERY_CORE"
        )

    expected_item_keys = {
        "schema",
        "stable_recurrence_core_candidate_id",
        "transition_support_signature_hash",
        "review_context",
        "review_disposition",
        "human_semantic_label",
        "human_transition_description",
        "human_before_state_description",
        "human_after_state_description",
        "human_notes",
    }
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, Mapping) or set(raw) != expected_item_keys:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_ITEM_SHAPE_INVALID"
            )
        item = deepcopy(dict(raw))
        if item.get("schema") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_ITEM_SCHEMA:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_ITEM_SCHEMA_UNSUPPORTED"
            )
        core_id = str(item.get("stable_recurrence_core_candidate_id", ""))
        if core_id not in core_by_id or core_id in seen:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_CORE_ID_INVALID_OR_DUPLICATE"
            )
        seen.add(core_id)
        core = core_by_id[core_id]
        if item.get("transition_support_signature_hash") != core["transition_support_signature_hash"]:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_SIGNATURE_HASH_MISMATCH"
            )
        expected_context = _core_context(source, core)
        if item.get("review_context") != expected_context:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_CONTEXT_TAMPERED"
            )
        disposition = str(item.get("review_disposition", ""))
        if disposition not in REVIEW_DISPOSITIONS:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                "HD9B_REVIEW_DISPOSITION_INVALID"
            )
        label = _bounded_text(
            item.get("human_semantic_label"), field="human_semantic_label", maximum=MAX_LABEL_LENGTH
        )
        transition = _bounded_text(
            item.get("human_transition_description"),
            field="human_transition_description",
            maximum=MAX_TRANSITION_DESCRIPTION_LENGTH,
        )
        before = _bounded_text(
            item.get("human_before_state_description"),
            field="human_before_state_description",
            maximum=MAX_STATE_DESCRIPTION_LENGTH,
        )
        after = _bounded_text(
            item.get("human_after_state_description"),
            field="human_after_state_description",
            maximum=MAX_STATE_DESCRIPTION_LENGTH,
        )
        notes = _bounded_text(
            item.get("human_notes"), field="human_notes", maximum=MAX_NOTES_LENGTH
        )
        if disposition == REVIEW_DISPOSITION_GROUNDED:
            if not label.strip() or not transition.strip():
                raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                    "HD9B_GROUNDED_REVIEW_REQUIRES_LABEL_AND_TRANSITION_DESCRIPTION"
                )
        elif disposition == REVIEW_DISPOSITION_REJECT:
            if not notes.strip():
                raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                    "HD9B_REJECT_REVIEW_REQUIRES_HUMAN_NOTES"
                )
            if label or transition or before or after:
                raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                    "HD9B_REJECT_REVIEW_MUST_NOT_CARRY_GROUNDING_TEXT"
                )
        else:
            if label or transition or before or after or notes:
                raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                    "HD9B_DEFER_REVIEW_MUST_KEEP_HUMAN_TEXT_EMPTY"
                )
        normalized.append(item)

    if seen != set(core_by_id):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_REVIEW_CORE_COVERAGE_MISMATCH"
        )
    normalized.sort(key=lambda item: str(item["stable_recurrence_core_candidate_id"]))
    review["review_items"] = normalized
    return review


def _derive(source: Mapping[str, Any], review: Mapping[str, Any]) -> dict[str, Any]:
    source_hash = str(source["projection_hash"])
    core_by_id = {
        str(core["stable_recurrence_core_candidate_id"]): core
        for core in source["stable_recurrence_core_candidates"]
    }
    claims: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    for item in review["review_items"]:
        core_id = str(item["stable_recurrence_core_candidate_id"])
        core = core_by_id[core_id]
        disposition = str(item["review_disposition"])
        if disposition == REVIEW_DISPOSITION_GROUNDED:
            claims.append({
                "schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CLAIM_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
                "supervised_semantic_grounding_claim_id": _claim_id(source_hash, item),
                "source_hd9a_projection_hash": source_hash,
                "stable_recurrence_core_candidate_id": core_id,
                "transition_support_signature_hash": str(
                    item["transition_support_signature_hash"]
                ),
                "human_semantic_label": str(item["human_semantic_label"]),
                "human_transition_description": str(
                    item["human_transition_description"]
                ),
                "human_before_state_description": str(
                    item["human_before_state_description"]
                ),
                "human_after_state_description": str(
                    item["human_after_state_description"]
                ),
                "human_notes": str(item["human_notes"]),
                "human_authored": True,
                "applies_to_stable_recurrence_core_as_whole": True,
                "within_episode_member_identity_ambiguous": bool(
                    core["within_episode_member_identity_ambiguous"]
                ),
                "within_episode_member_choice_performed": False,
                "semantic_grounding_evidence_recorded": True,
                "semantic_grounding_verified": False,
                "human_claim_is_semantic_truth": False,
                "semantic_identity_claimed": False,
                "semantic_label_inferred": False,
                "causal_attribution_claimed": False,
                "semantic_effect_inferred": False,
                "semantic_precondition_inferred": False,
                "cleanup_semantics_inferred": False,
                "capability_boundary_inferred": False,
                "capability_granularity_inferred": False,
                "capability_candidate_formed": False,
                "promotion_eligible": False,
            })
        else:
            residuals.append({
                "schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_RESIDUAL_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
                "supervised_semantic_grounding_review_residual_id": _residual_id(
                    source_hash, item
                ),
                "source_hd9a_projection_hash": source_hash,
                "stable_recurrence_core_candidate_id": core_id,
                "transition_support_signature_hash": str(
                    item["transition_support_signature_hash"]
                ),
                "review_disposition": disposition,
                "human_notes": str(item["human_notes"]),
                "semantic_grounding_claim_formed": False,
                "semantic_identity_claimed": False,
                "capability_candidate_formed": False,
            })
    claims.sort(key=lambda item: str(item["supervised_semantic_grounding_claim_id"]))
    residuals.sort(
        key=lambda item: str(item["supervised_semantic_grounding_review_residual_id"])
    )
    grounded_ids = sorted(
        str(item["stable_recurrence_core_candidate_id"]) for item in claims
    )
    rejected_ids = sorted(
        str(item["stable_recurrence_core_candidate_id"])
        for item in residuals
        if item["review_disposition"] == REVIEW_DISPOSITION_REJECT
    )
    deferred_ids = sorted(
        str(item["stable_recurrence_core_candidate_id"])
        for item in residuals
        if item["review_disposition"] == REVIEW_DISPOSITION_DEFER
    )

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT,
        "source_hd9a_schema": str(source["schema"]),
        "source_hd9a_contract": str(source["contract"]),
        "source_hd9a_projection_hash": source_hash,
        "source_hd9a_projection": deepcopy(dict(source)),
        "source_human_review": deepcopy(dict(review)),
        "supervised_semantic_grounding_claims": claims,
        "supervised_semantic_grounding_claim_count": len(claims),
        "supervised_semantic_grounding_review_residuals": residuals,
        "supervised_semantic_grounding_review_residual_count": len(residuals),
        "grounded_stable_recurrence_core_candidate_ids": grounded_ids,
        "rejected_stable_recurrence_core_candidate_ids": rejected_ids,
        "deferred_stable_recurrence_core_candidate_ids": deferred_ids,
        "reviewed_stable_recurrence_core_candidate_count": len(review["review_items"]),
        "supervised_human_review_consumed": True,
        "human_semantic_grounding_evidence_recorded": bool(claims),
        "human_semantic_label_recorded": bool(claims),
        "human_transition_description_recorded": bool(claims),
        "human_claim_is_semantic_truth": False,
        "semantic_grounding_verified": False,
        "semantic_identity_inferred": False,
        "semantic_label_inferred": False,
        "causal_attribution_claimed": False,
        "semantic_effect_inferred": False,
        "semantic_precondition_inferred": False,
        "cleanup_semantics_inferred": False,
        "within_episode_member_choice_performed": False,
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
        "proposal_only": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def project_human_demonstration_supervised_semantic_grounding_evidence(
    source_hd9a_projection: Mapping[str, Any],
    human_review: Mapping[str, Any],
) -> dict[str, Any]:
    source = validate_human_demonstration_stable_recurrence_core_evidence(
        source_hd9a_projection
    )
    review = validate_human_demonstration_supervised_semantic_grounding_review(
        human_review, source
    )
    return _derive(source, review)


def validate_human_demonstration_supervised_semantic_grounding_evidence(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    source_raw = data.get("source_hd9a_projection")
    if not isinstance(source_raw, Mapping):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SOURCE_HD9A_PROJECTION_REQUIRED"
        )
    source = validate_human_demonstration_stable_recurrence_core_evidence(source_raw)
    if data.get("source_hd9a_schema") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_SCHEMA:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SOURCE_HD9A_SCHEMA_INVALID"
        )
    if data.get("source_hd9a_contract") != HUMAN_DEMONSTRATION_STABLE_RECURRENCE_CORE_EVIDENCE_CONTRACT:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SOURCE_HD9A_CONTRACT_INVALID"
        )
    if data.get("source_hd9a_projection_hash") != source["projection_hash"]:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SOURCE_HD9A_HASH_INVALID"
        )
    review_raw = data.get("source_human_review")
    if not isinstance(review_raw, Mapping):
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SOURCE_HUMAN_REVIEW_REQUIRED"
        )
    review = validate_human_demonstration_supervised_semantic_grounding_review(
        review_raw, source
    )

    forbidden_true = (
        "human_claim_is_semantic_truth",
        "semantic_grounding_verified",
        "semantic_identity_inferred",
        "semantic_label_inferred",
        "causal_attribution_claimed",
        "semantic_effect_inferred",
        "semantic_precondition_inferred",
        "cleanup_semantics_inferred",
        "within_episode_member_choice_performed",
        "capability_boundary_inferred",
        "capability_granularity_inferred",
        "capability_candidate_formed",
        "capability_induction_performed",
        "promotion_performed",
        "registry_mutated",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "second_capture_producer",
        "input_observed",
        "input_dispatched",
    )
    for field in forbidden_true:
        if data.get(field) is not False:
            raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
                f"HD9B_AUTHORITY_FENCE_VIOLATION:{field}"
            )
    if data.get("proposal_only") is not True:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_PROPOSAL_ONLY_FENCE_INVALID"
        )
    if data.get("supervised_human_review_consumed") is not True:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_SUPERVISED_HUMAN_REVIEW_REQUIRED"
        )

    expected = _derive(source, review)
    if data != expected:
        raise HumanDemonstrationSupervisedSemanticGroundingEvidenceError(
            "HD9B_PROJECTION_CONTENT_MISMATCH"
        )
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_SCHEMA",
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_REVIEW_ITEM_SCHEMA",
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA",
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CLAIM_SCHEMA",
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_SUPERVISED_SEMANTIC_GROUNDING_CONTRACT",
    "REVIEW_DISPOSITION_GROUNDED",
    "REVIEW_DISPOSITION_REJECT",
    "REVIEW_DISPOSITION_DEFER",
    "HumanDemonstrationSupervisedSemanticGroundingEvidenceError",
    "prepare_human_demonstration_supervised_semantic_grounding_review",
    "validate_human_demonstration_supervised_semantic_grounding_review",
    "project_human_demonstration_supervised_semantic_grounding_evidence",
    "validate_human_demonstration_supervised_semantic_grounding_evidence",
]
