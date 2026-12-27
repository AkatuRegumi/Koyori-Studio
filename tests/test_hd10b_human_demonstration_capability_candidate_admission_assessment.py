from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio import human_demonstration_capability_candidate_admission_assessment as hd10b
from automation_studio import human_demonstration_capability_candidate_proposal as hd10a
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
)
from automation_studio.learned_capability_semantic_contract import LEARNED_CAPABILITY_SEMANTIC_CONTRACT
from tests.test_hd10a_human_demonstration_capability_candidate_proposal import _hd9i


def _hd10a(*, prefix: str, support_tags: tuple[str, ...], ambiguous_index: int | None = None):
    return hd10a.project_human_demonstration_capability_candidate_proposals([
        _hd9i(prefix=prefix, support_tags=support_tags, ambiguous_index=ambiguous_index)
    ])


def test_hd10b_applies_one_deterministic_explicit_policy_without_admitting() -> None:
    source = _hd10a(prefix="policy", support_tags=("open", "open", "open"))
    first = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    second = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assert first == second
    assert first["policy_evaluation_performed"] is True
    assert first["explicit_policy_requirement_resolved"] is True
    assert first["admission_performed"] is False
    assert first["registry_mutated"] is False
    assert first["learned_capability_manifest_materialized"] is False
    assert first["capability_candidate_admission_assessment_count"] == 1


def test_hd10b_policy_aligns_with_existing_manifest_and_sc1_contracts() -> None:
    source = _hd10a(prefix="alignment", support_tags=("same", "same", "same"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    policy = projection["admission_policy"]
    assert policy["target_manifest_schema"] == LEARNED_CAPABILITY_MANIFEST_SCHEMA
    assert policy["target_manifest_contract"] == LEARNED_CAPABILITY_MANIFEST_CONTRACT
    assert policy["target_semantic_projection_contract"] == LEARNED_CAPABILITY_SEMANTIC_CONTRACT
    assert policy["automatic_trust_or_admission_allowed"] is False
    assert policy["manifest_materialization_allowed"] is False
    assert policy["registry_mutation_allowed"] is False


def test_hd10b_resolves_only_explicit_policy_evaluation_requirement() -> None:
    source = _hd10a(prefix="requirements", support_tags=("same", "same", "same"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assessment = projection["capability_candidate_admission_assessments"][0]
    assert assessment["requirements_satisfied_by_current_stage"] == [
        "explicit_admission_policy_evaluation"
    ]
    matrix = {item["requirement_id"]: item for item in assessment["evidence_requirement_matrix"]}
    assert matrix["explicit_admission_policy_evaluation"]["blocking"] is False
    assert matrix["explicit_admission_policy_evaluation"]["status"] == (
        "satisfied_by_hd10b_explicit_policy_evaluation"
    )
    assert matrix["canonical_precondition_semantic_mapping"]["blocking"] is True
    assert matrix["canonical_effect_semantic_mapping"]["blocking"] is True
    assert matrix["stable_capability_identity_assignment"]["blocking"] is True
    assert assessment["admission_ready"] is False
    assert assessment["admission_readiness"] == "blocked_pending_grounding_evidence"


def test_hd10b_materializes_typed_evidence_requirements_not_freeform_readiness() -> None:
    source = _hd10a(prefix="matrix", support_tags=("same", "same", "same"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assessment = projection["capability_candidate_admission_assessments"][0]
    matrix = {item["requirement_id"]: item for item in assessment["evidence_requirement_matrix"]}
    assert matrix["typed_input_contract_grounding"]["required_evidence_kind"] == (
        "typed_input_contract_evidence"
    )
    assert matrix["verification_contract_grounding"]["required_evidence_kind"] == (
        "typed_verification_contract_evidence"
    )
    assert matrix["executable_blueprint_reference_grounding"]["required_evidence_kind"] == (
        "canonical_saved_blueprint_reference_evidence"
    )
    assert all(isinstance(item["evidence_refs"], list) for item in matrix.values())
    assert projection["authoritative_grounding_evidence_consumed"] is False


def test_hd10b_counterevidence_is_preserved_and_requires_explicit_review() -> None:
    source = _hd10a(prefix="counter", support_tags=("a", "a", "a", "b", "b", "b"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assessment = projection["capability_candidate_admission_assessments"][0]
    assert assessment["counterevidence_present"] is True
    assert assessment["counterevidence_preserved"] is True
    assert assessment["counterevidence_review_required"] is True
    assert "counterevidence_review_or_admission_policy_handling" in assessment[
        "blocking_requirement_ids"
    ]
    assert projection["admission_policy"]["zero_observed_counterevidence_proves_exclusivity"] is False


def test_hd10b_source_identity_ambiguity_is_preserved_and_requires_review() -> None:
    source = _hd10a(
        prefix="ambiguous",
        support_tags=("same", "same", "same"),
        ambiguous_index=1,
    )
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assessment = projection["capability_candidate_admission_assessments"][0]
    assert assessment["source_identity_ambiguity_present"] is True
    assert assessment["source_identity_ambiguity_preserved"] is True
    assert assessment["source_identity_review_required"] is True
    assert "source_identity_ambiguity_resolution_or_admission_policy_handling" in assessment[
        "blocking_requirement_ids"
    ]


def test_hd10b_multiple_behavior_variants_do_not_force_action_identity_selection() -> None:
    source = _hd10a(prefix="variants", support_tags=("a", "a", "a", "b", "b", "b"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assessment = projection["capability_candidate_admission_assessments"][0]
    assert assessment["behavior_correspondence_variant_count"] == 2
    assert assessment["behavior_variant_selection_performed"] is False
    assert assessment["behavior_variant_selection_required_for_semantic_candidate_identity"] is False
    assert projection["admission_policy"][
        "behavior_variant_selection_required_for_semantic_candidate_identity"
    ] is False


def test_hd10b_residual_only_source_propagates_without_fabricating_assessment() -> None:
    source = _hd10a(prefix="none", support_tags=("a", "b", "c"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    assert projection["capability_candidate_admission_assessment_count"] == 0
    assert projection["capability_candidate_admission_residual_count"] >= 1
    assert projection["admission_ready_count"] == 0
    assert projection["admission_performed"] is False


def test_hd10b_source_order_is_deterministic() -> None:
    first = _hd10a(prefix="det-a", support_tags=("a", "a", "a"))
    second = _hd10a(prefix="det-b", support_tags=("b", "b", "b"))
    assert hd10b.assess_human_demonstration_capability_candidate_admission_readiness(
        [first, second]
    ) == hd10b.assess_human_demonstration_capability_candidate_admission_readiness(
        [second, first]
    )


def test_hd10b_duplicate_hd10a_source_is_rejected() -> None:
    source = _hd10a(prefix="dup", support_tags=("same", "same", "same"))
    with pytest.raises(
        hd10b.HumanDemonstrationCapabilityCandidateAdmissionAssessmentError,
        match="HD10B_DUPLICATE_HD10A_SOURCE_HASH",
    ):
        hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source, source])


def test_hd10b_tampered_hd10a_source_is_rejected_by_upstream_validator() -> None:
    source = _hd10a(prefix="tamper-source", support_tags=("same", "same", "same"))
    tampered = deepcopy(source)
    tampered["admission_policy_applied"] = True
    with pytest.raises(Exception):
        hd10b.assess_human_demonstration_capability_candidate_admission_readiness([tampered])


def test_hd10b_projection_tamper_is_rejected() -> None:
    source = _hd10a(prefix="tamper-projection", support_tags=("same", "same", "same"))
    projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness([source])
    tampered = deepcopy(projection)
    tampered["capability_candidate_admission_assessments"][0]["admission_ready"] = True
    with pytest.raises(
        hd10b.HumanDemonstrationCapabilityCandidateAdmissionAssessmentError,
        match="HD10B_PROJECTION_RECOMPUTE_MISMATCH",
    ):
        hd10b.validate_human_demonstration_capability_candidate_admission_assessment(tampered)


def test_hd10b_architecture_guard_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    tree = ast.parse(Path(hd10b.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = (
        "learned_capability_registry",
        "learned_capability_package_admission",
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
