from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
    AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
)
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c
from automation_studio import supervised_semantic_state_predicate_proposal as hd9d
from automation_studio import supervised_semantic_state_pair_recurrence_evidence as hd9e
from automation_studio import supervised_semantic_precondition_effect_signature_proposal as hd9f
from automation_studio import supervised_transition_support_semantic_effect_correspondence_evidence as hd9g
from tests.support.hd9_manual_semantic_fixture import manual_hd9c_projection, manual_support_hash


def _canonical_json(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(payload) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _support_hash(tag: str) -> str:
    return manual_support_hash(tag)


def _ambient_receipt(
    *,
    subject: str,
    receipt_tag: str,
    support_tag: str,
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    label: str = "inventory_visibility_change",
    disposition: str = "grounded",
    ambiguous: bool = False,
):
    seed = sha256(receipt_tag.encode("utf-8")).hexdigest()
    evidence = {
        "schema": AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "source_pattern_hash": "sha256:" + seed,
        "source_pattern_candidate_id": f"ambient.pattern.{subject}",
        "transition_support_signature_hash": _support_hash(support_tag),
        "application_scope": r"c:\games\semantic-demo.exe",
        "source_learning_session_ids": [
            f"ambient.{receipt_tag}.1",
            f"ambient.{receipt_tag}.2",
            f"ambient.{receipt_tag}.3",
        ],
        "source_learning_provenance_hashes": [
            "sha256:" + sha256((receipt_tag + ":1").encode()).hexdigest(),
            "sha256:" + sha256((receipt_tag + ":2").encode()).hexdigest(),
            "sha256:" + sha256((receipt_tag + ":3").encode()).hexdigest(),
        ],
        "review_disposition": disposition,
        "human_semantic_label": label if disposition == "grounded" else "",
        "human_transition_description": "The reviewed interface changes between the explicitly described states." if disposition == "grounded" else "",
        "human_before_state_description": before if disposition == "grounded" else "",
        "human_after_state_description": after if disposition == "grounded" else "",
        "human_notes": "Human wording only." if disposition == "grounded" else ("Not semantically useful." if disposition == "reject" else ""),
        "human_authored": True,
        "human_review_completed": True,
        "within_session_transition_identity_ambiguous": ambiguous,
        "within_session_transition_choice_performed": False,
        "ambient_pattern_rewritten_as_hd9a": False,
        "ambient_pattern_rewritten_as_human_demonstration": False,
        "semantic_grounding_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_identity_inferred": False,
        "semantic_effect_inferred": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    evidence["evidence_hash"] = _digest(evidence)
    receipt = {
        "schema": AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "request_id": f"ambient.review.{receipt_tag}",
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "human_review_completed_at_ms": 100000 + int(seed[:6], 16),
        "ambient_semantic_grounding_evidence": evidence,
        "semantic_truth_claimed": False,
        "capability_candidate_formed": False,
        "runner_invoked": False,
        "input_dispatched": False,
    }
    receipt["receipt_hash"] = _digest(receipt)
    return receipt


def _hd9d_source(
    *,
    subject: str,
    receipt_tag: str,
    support_tag: str,
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    label: str = "inventory_visibility_change",
    disposition: str = "grounded",
    ambiguous: bool = False,
):
    hd9c_projection = manual_hd9c_projection(
        subject=subject,
        receipt_tag=receipt_tag,
        support_tag=support_tag,
        before=before,
        after=after,
        label=label,
        disposition=disposition,
        ambiguous=ambiguous,
    )
    return hd9d.project_supervised_semantic_state_predicate_proposals([hd9c_projection])


def _hd9f_projection(
    *,
    prefix: str,
    support_tags: tuple[str, ...],
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    labels: tuple[str, ...] | None = None,
    ambiguous_index: int | None = None,
):
    if labels is None:
        labels = tuple("inventory_visibility_change" for _ in support_tags)
    sources = []
    for index, support_tag in enumerate(support_tags):
        tag = f"{prefix}-{index}"
        sources.append(_hd9d_source(
            subject=tag,
            receipt_tag=tag,
            support_tag=support_tag,
            before=before,
            after=after,
            label=labels[index],
            ambiguous=index == ambiguous_index,
        ))
    hd9e_projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    return hd9f.project_supervised_semantic_precondition_effect_signature_proposals([hd9e_projection])


def test_same_behavior_signature_and_semantic_role_across_three_subjects_forms_correspondence() -> None:
    source = _hd9f_projection(prefix="same", support_tags=("open", "open", "open"))
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 1
    candidate = projection["transition_support_semantic_effect_correspondence_candidates"][0]
    assert candidate["transition_support_signature_hash"] == _support_hash("open")
    assert candidate["supporting_grounded_source_subject_count"] == 3
    assert candidate["complete_semantic_role_subject_coverage"] is True
    assert candidate["exact_transition_support_to_semantic_role_recurrence_observed"] is True
    assert candidate["correspondence_is_causal_binding"] is False
    assert candidate["capability_candidate_formed"] is False


def test_three_different_behavior_signatures_do_not_form_correspondence() -> None:
    source = _hd9f_projection(prefix="different", support_tags=("a", "b", "c"))
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 0
    assert any(
        item["residual_kind"] == "semantic_role_has_no_recurrent_exact_transition_support_signature"
        for item in projection["transition_support_semantic_effect_correspondence_residuals"]
    )


def test_partial_behavior_support_can_form_correspondence_without_claiming_full_coverage() -> None:
    source = _hd9f_projection(prefix="partial", support_tags=("open", "open", "open", "other"))
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 1
    candidate = projection["transition_support_semantic_effect_correspondence_candidates"][0]
    assert candidate["supporting_grounded_source_subject_count"] == 3
    assert candidate["total_grounded_source_subject_count_for_semantic_role"] == 4
    assert candidate["complete_semantic_role_subject_coverage"] is False


def test_one_semantic_role_with_two_recurrent_behavior_signatures_preserves_ambiguity() -> None:
    source = _hd9f_projection(prefix="multi-behavior", support_tags=("a", "a", "a", "b", "b", "b"))
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 2
    ambiguity = [
        item for item in projection["transition_support_semantic_effect_correspondence_ambiguities"]
        if item["ambiguity_kind"] == "semantic_role_to_multiple_behavior_signatures"
    ]
    assert len(ambiguity) == 1
    assert ambiguity[0]["ambiguity_resolved"] is False
    assert ambiguity[0]["candidate_selected"] is False


def test_one_behavior_signature_mapping_to_two_semantic_roles_preserves_cross_role_ambiguity() -> None:
    first = _hd9f_projection(prefix="role-a", support_tags=("shared", "shared", "shared"))
    second = _hd9f_projection(
        prefix="role-b",
        support_tags=("shared", "shared", "shared"),
        before="Map panel is hidden.",
        after="Map panel is visible.",
        labels=("show_map", "show_map", "show_map"),
    )
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([first, second])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 2
    ambiguity = [
        item for item in projection["transition_support_semantic_effect_correspondence_ambiguities"]
        if item["ambiguity_kind"] == "behavior_signature_to_multiple_semantic_roles"
    ]
    assert len(ambiguity) == 1
    assert ambiguity[0]["transition_support_signature_hash"] == _support_hash("shared")
    assert len(ambiguity[0]["semantic_precondition_effect_signature_hashes"]) == 2


def test_human_label_is_context_only_and_never_groups_behavior_correspondence() -> None:
    source = _hd9f_projection(
        prefix="labels",
        support_tags=("a", "b", "c"),
        labels=("open_inventory", "open_inventory", "open_inventory"),
    )
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 0
    assert projection["human_label_used_for_correspondence"] is False


def test_source_identity_ambiguity_is_preserved_without_hidden_choice() -> None:
    source = _hd9f_projection(prefix="amb", support_tags=("same", "same", "same"), ambiguous_index=1)
    candidate = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])[
        "transition_support_semantic_effect_correspondence_candidates"
    ][0]
    assert candidate["source_identity_ambiguity_present"] is True
    assert candidate["source_identity_choice_performed"] is False


def test_hd9f_residual_propagates_without_correspondence() -> None:
    hd9d_source = _hd9d_source(
        subject="reject",
        receipt_tag="reject",
        support_tag="reject",
        disposition="reject",
    )
    hd9e_projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([hd9d_source])
    hd9f_projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([hd9e_projection])
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([hd9f_projection])
    assert projection["transition_support_semantic_effect_correspondence_candidate_count"] == 0
    assert projection["transition_support_semantic_effect_correspondence_residual_count"] >= 1
    assert all(item["capability_candidate_formed"] is False for item in projection["transition_support_semantic_effect_correspondence_residuals"])


def test_duplicate_hd9f_source_is_rejected() -> None:
    source = _hd9f_projection(prefix="dup", support_tags=("same", "same", "same"))
    with pytest.raises(hd9g.SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError, match="HD9G_DUPLICATE_HD9F_SOURCE_HASH"):
        hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source, source])


def test_tampered_hd9f_source_is_rejected_by_upstream_validator() -> None:
    source = _hd9f_projection(prefix="tamper-source", support_tags=("same", "same", "same"))
    tampered = deepcopy(source)
    tampered["semantic_effect_verified"] = True
    with pytest.raises(Exception):
        hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([tampered])


def test_source_order_is_deterministic() -> None:
    first = _hd9f_projection(prefix="det-a", support_tags=("a", "a", "a"))
    second = _hd9f_projection(
        prefix="det-b",
        support_tags=("b", "b", "b"),
        before="Map hidden.",
        after="Map visible.",
    )
    left = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([first, second])
    right = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([second, first])
    assert left == right


def test_projection_tamper_is_rejected() -> None:
    source = _hd9f_projection(prefix="tamper-projection", support_tags=("same", "same", "same"))
    projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])
    tampered = deepcopy(projection)
    tampered["transition_support_semantic_effect_correspondence_candidates"][0]["correspondence_is_causal_binding"] = True
    with pytest.raises(hd9g.SupervisedTransitionSupportSemanticEffectCorrespondenceEvidenceError, match="HD9G_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9g.validate_supervised_transition_support_semantic_effect_correspondence_evidence(tampered)


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    path = Path(hd9g.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = (
        "runtime_plan.runner",
        "learned_capability_registry",
        "capture",
        "input_dispatch",
        "input_observer",
        "model_provider",
        "ollama",
        "openai",
    )
    assert not any(fragment in name for name in imported for fragment in forbidden_fragments)
