from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio import supervised_correspondence_contrast_counterevidence as hd9h
from automation_studio import supervised_semantic_capability_boundary_hypothesis as hd9i
from automation_studio import supervised_transition_support_semantic_effect_correspondence_evidence as hd9g
from tests.test_hd9g_transition_support_semantic_effect_correspondence_evidence import _hd9f_projection


def _hd9h(*, prefix: str, support_tags: tuple[str, ...], before: str = "Inventory panel is closed.", after: str = "Inventory panel is visible.", ambiguous_index: int | None = None):
    hd9f_source = _hd9f_projection(prefix=prefix, support_tags=support_tags, before=before, after=after, ambiguous_index=ambiguous_index)
    hd9g_projection = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([hd9f_source])
    return hd9h.project_supervised_correspondence_contrast_counterevidence([hd9g_projection])


def test_clean_semantic_role_forms_effect_shaped_boundary_hypothesis_only() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="clean", support_tags=("open", "open", "open"))
    ])
    assert projection["semantic_capability_boundary_hypothesis_count"] == 1
    hypothesis = projection["semantic_capability_boundary_hypotheses"][0]
    assert hypothesis["boundary_is_semantic_effect_shaped"] is True
    assert hypothesis["action_count_used_for_boundary"] is False
    assert hypothesis["capability_boundary_verified"] is False
    assert hypothesis["capability_candidate_formed"] is False


def test_multiple_behavior_variants_remain_one_semantic_boundary_hypothesis() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="variants", support_tags=("a", "a", "a", "b", "b", "b"))
    ])
    assert projection["semantic_capability_boundary_hypothesis_count"] == 1
    hypothesis = projection["semantic_capability_boundary_hypotheses"][0]
    assert hypothesis["distinct_transition_support_signature_count"] == 2
    assert hypothesis["behavior_variant_selection_performed"] is False
    assert hypothesis["observed_counterevidence_present"] is True


def test_same_behavior_across_two_semantic_roles_forms_two_semantic_boundaries() -> None:
    first = _hd9h(prefix="role-a", support_tags=("shared", "shared", "shared"))
    second = _hd9h(prefix="role-b", support_tags=("shared", "shared", "shared"), before="Map hidden.", after="Map visible.")
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([first, second])
    assert projection["semantic_capability_boundary_hypothesis_count"] == 2
    assert len({item["semantic_precondition_effect_signature_hash"] for item in projection["semantic_capability_boundary_hypotheses"]}) == 2
    assert all(item["action_identity_inferred"] is False for item in projection["semantic_capability_boundary_hypotheses"])


def test_partial_coverage_counterevidence_is_carried_into_boundary_hypothesis() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="gap", support_tags=("open", "open", "open", "other"))
    ])
    hypothesis = projection["semantic_capability_boundary_hypotheses"][0]
    assert "semantic_role_subject_without_candidate_behavior_observed" in hypothesis["observed_counterevidence_kinds"]
    assert hypothesis["absence_of_counterevidence_is_boundary_truth"] is False


def test_source_identity_ambiguity_remains_unresolved() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="amb", support_tags=("same", "same", "same"), ambiguous_index=1)
    ])
    hypothesis = projection["semantic_capability_boundary_hypotheses"][0]
    assert hypothesis["source_identity_ambiguity_present"] is True
    assert hypothesis["source_identity_choice_performed"] is False


def test_no_correspondence_only_propagates_residual_and_forms_no_boundary() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="none", support_tags=("a", "b", "c"))
    ])
    assert projection["semantic_capability_boundary_hypothesis_count"] == 0
    assert projection["semantic_capability_boundary_residual_count"] >= 1


def test_duplicate_hd9h_source_is_rejected() -> None:
    source = _hd9h(prefix="dup", support_tags=("same", "same", "same"))
    with pytest.raises(hd9i.SupervisedSemanticCapabilityBoundaryHypothesisError, match="HD9I_DUPLICATE_HD9H_SOURCE_HASH"):
        hd9i.project_supervised_semantic_capability_boundary_hypotheses([source, source])


def test_tampered_hd9h_source_is_rejected_by_upstream_validator() -> None:
    source = _hd9h(prefix="tamper-source", support_tags=("same", "same", "same"))
    tampered = deepcopy(source)
    tampered["closed_world_assumption_used"] = True
    with pytest.raises(Exception):
        hd9i.project_supervised_semantic_capability_boundary_hypotheses([tampered])


def test_source_order_is_deterministic() -> None:
    first = _hd9h(prefix="det-a", support_tags=("a", "a", "a"))
    second = _hd9h(prefix="det-b", support_tags=("b", "b", "b"), before="Map hidden.", after="Map visible.")
    assert hd9i.project_supervised_semantic_capability_boundary_hypotheses([first, second]) == hd9i.project_supervised_semantic_capability_boundary_hypotheses([second, first])


def test_projection_tamper_is_rejected() -> None:
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([
        _hd9h(prefix="tamper-projection", support_tags=("same", "same", "same"))
    ])
    tampered = deepcopy(projection)
    tampered["semantic_capability_boundary_hypotheses"][0]["capability_candidate_formed"] = True
    with pytest.raises(hd9i.SupervisedSemanticCapabilityBoundaryHypothesisError, match="HD9I_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9i.validate_supervised_semantic_capability_boundary_hypotheses(tampered)


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    tree = ast.parse(Path(hd9i.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = ("runtime_plan.runner", "learned_capability_registry", "capture", "input_dispatch", "input_observer", "model_provider", "ollama", "openai")
    assert not any(fragment in name for name in imported for fragment in forbidden)
