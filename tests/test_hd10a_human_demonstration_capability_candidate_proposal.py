from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio import human_demonstration_capability_candidate_proposal as hd10a
from automation_studio import supervised_semantic_capability_boundary_hypothesis as hd9i
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
)
from automation_studio.learned_capability_semantic_contract import LEARNED_CAPABILITY_SEMANTIC_CONTRACT
from tests.test_hd9i_semantic_capability_boundary_hypothesis import _hd9h


def _hd9i(*, prefix: str, support_tags: tuple[str, ...], before: str = "Inventory panel is closed.", after: str = "Inventory panel is visible.", ambiguous_index: int | None = None):
    return hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(
            prefix=prefix,
            support_tags=support_tags,
            before=before,
            after=after,
            ambiguous_index=ambiguous_index,
        )
    ])


def test_hd10a_forms_deterministic_candidate_proposal_without_admission() -> None:
    source = _hd9i(prefix="candidate", support_tags=("open", "open", "open"))
    first = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    second = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    assert first == second
    assert first["capability_candidate_proposal_count"] == 1
    candidate = first["capability_candidate_proposals"][0]
    assert candidate["capability_candidate_proposal_formed"] is True
    assert candidate["capability_candidate_admitted"] is False
    assert candidate["admission_policy_applied"] is False
    assert candidate["admission_ready"] is False
    assert candidate["stable_capability_identity_assigned"] is False
    assert first["registry_mutated"] is False


def test_hd10a_preserves_opaque_before_after_literals_without_scene_semantic_guessing() -> None:
    source = _hd9i(prefix="opaque", support_tags=("open", "open", "open"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    candidate = projection["capability_candidate_proposals"][0]
    assert candidate["candidate_precondition_normalized_human_literal"] == "Inventory panel is closed."
    assert candidate["candidate_post_effect_normalized_human_literal"] == "Inventory panel is visible."
    assert candidate["semantic_contract_mapping"] == {
        "status": "unresolved_opaque_human_state_literals",
        "automatic_scene_path_inference_performed": False,
        "automatic_operator_inference_performed": False,
        "automatic_expected_value_inference_performed": False,
        "sc1_projection_performed": False,
    }
    alignment = candidate["learned_capability_manifest_alignment"]
    assert alignment["preconditions"]["canonical_scene_state_predicate"] is None
    assert alignment["effect_signature"]["canonical_verified_scene_state_transition"] is None


def test_hd10a_aligns_to_existing_manifest_and_sc1_contracts_without_materializing_manifest() -> None:
    source = _hd9i(prefix="manifest", support_tags=("same", "same", "same"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    candidate = projection["capability_candidate_proposals"][0]
    alignment = candidate["learned_capability_manifest_alignment"]
    assert alignment["target_manifest_schema"] == LEARNED_CAPABILITY_MANIFEST_SCHEMA
    assert alignment["target_manifest_contract"] == LEARNED_CAPABILITY_MANIFEST_CONTRACT
    assert alignment["target_semantic_projection_contract"] == LEARNED_CAPABILITY_SEMANTIC_CONTRACT
    assert alignment["typed_inputs"] == {"status": "unresolved", "items": []}
    assert alignment["typed_outputs"] == {"status": "unresolved", "items": []}
    assert alignment["applicability"] == {"status": "unresolved", "value": None}
    assert alignment["verification"] == {"status": "unresolved", "value": None}
    assert candidate["learned_capability_manifest_materialized"] is False
    assert projection["learned_capability_manifest_materialized"] is False


def test_hd10a_preserves_multiple_behavior_variants_and_counterevidence_without_selection() -> None:
    source = _hd9i(prefix="variants", support_tags=("a", "a", "a", "b", "b", "b"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    candidate = projection["capability_candidate_proposals"][0]
    assert candidate["behavior_correspondence_variant_count"] == 2
    assert candidate["distinct_transition_support_signature_count"] == 2
    assert candidate["behavior_variant_selection_performed"] is False
    assert candidate["observed_counterevidence_present"] is True
    assert "counterevidence_review_or_admission_policy_handling" in candidate["unresolved_admission_requirements"]
    assert all(item["behavior_variant_selected"] is False for item in candidate["behavior_correspondence_variants"])


def test_hd10a_preserves_source_identity_ambiguity_as_unresolved_admission_requirement() -> None:
    source = _hd9i(
        prefix="amb",
        support_tags=("same", "same", "same"),
        ambiguous_index=1,
    )
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    candidate = projection["capability_candidate_proposals"][0]
    assert candidate["source_identity_ambiguity_present"] is True
    assert candidate["source_identity_choice_performed"] is False
    assert "source_identity_ambiguity_resolution_or_admission_policy_handling" in candidate[
        "unresolved_admission_requirements"
    ]


def test_hd10a_requires_all_manifest_admission_expectations_to_remain_unresolved() -> None:
    source = _hd9i(prefix="requirements", support_tags=("same", "same", "same"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    requirements = set(projection["capability_candidate_proposals"][0]["unresolved_admission_requirements"])
    expected = {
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
    assert expected.issubset(requirements)


def test_hd10a_residual_only_source_does_not_fabricate_candidate() -> None:
    source = _hd9i(prefix="none", support_tags=("a", "b", "c"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    assert projection["capability_candidate_proposal_count"] == 0
    assert projection["capability_candidate_proposal_residual_count"] >= 1
    assert projection["candidate_proposals_formed"] is False


def test_hd10a_same_behavior_across_different_semantic_roles_remains_two_candidates() -> None:
    first = _hd9i(prefix="role-a", support_tags=("shared", "shared", "shared"))
    second = _hd9i(
        prefix="role-b",
        support_tags=("shared", "shared", "shared"),
        before="Map hidden.",
        after="Map visible.",
    )
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([first, second])
    assert projection["capability_candidate_proposal_count"] == 2
    assert len(
        {
            item["semantic_precondition_effect_signature_hash"]
            for item in projection["capability_candidate_proposals"]
        }
    ) == 2
    assert all(item["action_identity_inferred"] is False for item in projection["capability_candidate_proposals"])


def test_hd10a_source_order_is_deterministic() -> None:
    first = _hd9i(prefix="det-a", support_tags=("a", "a", "a"))
    second = _hd9i(
        prefix="det-b",
        support_tags=("b", "b", "b"),
        before="Map hidden.",
        after="Map visible.",
    )
    assert hd10a.project_human_demonstration_capability_candidate_proposals([first, second]) == hd10a.project_human_demonstration_capability_candidate_proposals([second, first])


def test_hd10a_duplicate_hd9i_source_is_rejected() -> None:
    source = _hd9i(prefix="dup", support_tags=("same", "same", "same"))
    with pytest.raises(
        hd10a.HumanDemonstrationCapabilityCandidateProposalError,
        match="HD10A_DUPLICATE_HD9I_SOURCE_HASH",
    ):
        hd10a.project_human_demonstration_capability_candidate_proposals([source, source])


def test_hd10a_tampered_hd9i_source_is_rejected_by_upstream_validator() -> None:
    source = _hd9i(prefix="tamper-source", support_tags=("same", "same", "same"))
    tampered = deepcopy(source)
    tampered["capability_candidate_formed"] = True
    with pytest.raises(Exception):
        hd10a.project_human_demonstration_capability_candidate_proposals([tampered])


def test_hd10a_projection_tamper_is_rejected() -> None:
    source = _hd9i(prefix="tamper-projection", support_tags=("same", "same", "same"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    tampered = deepcopy(projection)
    tampered["capability_candidate_proposals"][0]["admission_ready"] = True
    with pytest.raises(
        hd10a.HumanDemonstrationCapabilityCandidateProposalError,
        match="HD10A_PROJECTION_RECOMPUTE_MISMATCH",
    ):
        hd10a.validate_human_demonstration_capability_candidate_proposals(tampered)


def test_hd10a_candidate_identity_is_evidence_bound_not_human_label_bound() -> None:
    source = _hd9i(prefix="identity", support_tags=("same", "same", "same"))
    projection = hd10a.project_human_demonstration_capability_candidate_proposals([source])
    candidate = projection["capability_candidate_proposals"][0]
    assert candidate["capability_candidate_proposal_id"].startswith("hd10a.candidate.")
    assert candidate["human_labels_used_for_candidate_identity"] is False
    assert candidate["stable_capability_identity_assigned"] is False


def test_hd10a_architecture_guard_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    tree = ast.parse(Path(hd10a.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = (
        "learned_capability_registry",
        "runtime_plan.runner",
        "canonical_product_run",
        "capture",
        "input_dispatch",
        "input_observer",
        "model_provider",
        "ollama",
        "openai",
    )
    assert not any(fragment in name for name in imported for fragment in forbidden)
