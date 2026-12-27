from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio import supervised_correspondence_contrast_counterevidence as hd9h
from automation_studio import supervised_transition_support_semantic_effect_correspondence_evidence as hd9g
from tests.test_hd9g_transition_support_semantic_effect_correspondence_evidence import (
    _hd9f_projection,
    _support_hash,
)


def _hd9g(*, prefix: str, support_tags: tuple[str, ...], before: str = "Inventory panel is closed.", after: str = "Inventory panel is visible.", ambiguous_index: int | None = None):
    source = _hd9f_projection(prefix=prefix, support_tags=support_tags, before=before, after=after, ambiguous_index=ambiguous_index)
    return hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([source])


def test_clean_recurrent_correspondence_forms_contrast_profile_without_claiming_exclusivity() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="clean", support_tags=("open", "open", "open"))
    ])
    assert projection["correspondence_contrast_profile_count"] == 1
    profile = projection["correspondence_contrast_profiles"][0]
    assert profile["observed_counterevidence_present"] is False
    assert profile["contrast_profile_status"] == "no_observed_counterevidence_in_bounded_evidence"
    assert profile["absence_of_observed_counterevidence_is_exclusivity_proof"] is False
    assert profile["absence_of_observed_counterevidence_is_causality_proof"] is False


def test_partial_semantic_role_coverage_is_explicit_counterevidence() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="gap", support_tags=("open", "open", "open", "other"))
    ])
    profile = projection["correspondence_contrast_profiles"][0]
    assert profile["semantic_role_subject_without_candidate_behavior_count"] == 1
    assert "semantic_role_subject_without_candidate_behavior_observed" in profile["observed_counterevidence_kinds"]


def test_alternative_recurrent_behaviors_for_same_role_are_preserved() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="alt", support_tags=("a", "a", "a", "b", "b", "b"))
    ])
    assert projection["correspondence_contrast_profile_count"] == 2
    for profile in projection["correspondence_contrast_profiles"]:
        assert len(profile["alternative_recurrent_behavior_signature_hashes_for_same_semantic_role"]) == 1
        assert "alternative_recurrent_behavior_for_same_semantic_role_observed" in profile["observed_counterevidence_kinds"]


def test_same_behavior_with_other_semantic_role_is_preserved() -> None:
    first = _hd9g(prefix="role1", support_tags=("shared", "shared", "shared"))
    second = _hd9g(prefix="role2", support_tags=("shared", "shared", "shared"), before="Map hidden.", after="Map visible.")
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([first, second])
    assert projection["correspondence_contrast_profile_count"] == 2
    for profile in projection["correspondence_contrast_profiles"]:
        assert profile["transition_support_signature_hash"] == _support_hash("shared")
        assert len(profile["other_semantic_role_signature_hashes_for_same_behavior"]) == 1
        assert "candidate_behavior_with_other_semantic_role_observed" in profile["observed_counterevidence_kinds"]


def test_source_identity_ambiguity_is_counterevidence_without_hidden_choice() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="amb", support_tags=("same", "same", "same"), ambiguous_index=1)
    ])
    profile = projection["correspondence_contrast_profiles"][0]
    assert profile["source_identity_ambiguity_present"] is True
    assert profile["source_identity_choice_performed"] is False
    assert "source_identity_ambiguity_present" in profile["observed_counterevidence_kinds"]


def test_hd9g_residuals_propagate_without_profile() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="residual", support_tags=("a", "b", "c"))
    ])
    assert projection["correspondence_contrast_profile_count"] == 0
    assert projection["correspondence_contrast_residual_count"] >= 1
    assert all(item["capability_candidate_formed"] is False for item in projection["correspondence_contrast_residuals"])


def test_duplicate_hd9g_source_is_rejected() -> None:
    source = _hd9g(prefix="dup", support_tags=("same", "same", "same"))
    with pytest.raises(hd9h.SupervisedCorrespondenceContrastCounterevidenceError, match="HD9H_DUPLICATE_HD9G_SOURCE_HASH"):
        hd9h.project_supervised_correspondence_contrast_counterevidence([source, source])


def test_tampered_hd9g_source_is_rejected_by_upstream_validator() -> None:
    source = _hd9g(prefix="tamper-source", support_tags=("same", "same", "same"))
    tampered = deepcopy(source)
    tampered["correspondence_is_causal_binding"] = True
    with pytest.raises(Exception):
        hd9h.project_supervised_correspondence_contrast_counterevidence([tampered])


def test_source_order_is_deterministic() -> None:
    first = _hd9g(prefix="det-a", support_tags=("a", "a", "a"))
    second = _hd9g(prefix="det-b", support_tags=("b", "b", "b"), before="Map hidden.", after="Map visible.")
    assert hd9h.project_supervised_correspondence_contrast_counterevidence([first, second]) == hd9h.project_supervised_correspondence_contrast_counterevidence([second, first])


def test_projection_tamper_is_rejected() -> None:
    projection = hd9h.project_supervised_correspondence_contrast_counterevidence([
        _hd9g(prefix="tamper-projection", support_tags=("same", "same", "same"))
    ])
    tampered = deepcopy(projection)
    tampered["correspondence_contrast_profiles"][0]["absence_of_observed_counterevidence_is_causality_proof"] = True
    with pytest.raises(hd9h.SupervisedCorrespondenceContrastCounterevidenceError, match="HD9H_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9h.validate_supervised_correspondence_contrast_counterevidence(tampered)


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    tree = ast.parse(Path(hd9h.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden = ("runtime_plan.runner", "learned_capability_registry", "capture", "input_dispatch", "input_observer", "model_provider", "ollama", "openai")
    assert not any(fragment in name for name in imported for fragment in forbidden)
