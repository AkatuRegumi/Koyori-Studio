from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio import human_demonstration_capability_candidate_admission_assessment as hd10b
from automation_studio import human_demonstration_capability_candidate_proposal as hd10a
from tests.test_hd10a_human_demonstration_capability_candidate_proposal import _hd9i


def _hd10a(*, prefix: str, support_tags: tuple[str, ...], ambiguous_index: int | None = None):
    return hd10a.project_human_demonstration_capability_candidate_proposals([
        _hd9i(prefix=prefix, support_tags=support_tags, ambiguous_index=ambiguous_index)
    ])


def _hd10b(*, prefix: str, support_tags: tuple[str, ...], ambiguous_index: int | None = None):
    return hd10b.assess_human_demonstration_capability_candidate_admission_readiness([
        _hd10a(prefix=prefix, support_tags=support_tags, ambiguous_index=ambiguous_index)
    ])


def _candidate(source: dict) -> dict:
    return source["source_hd10a_projections"][0]["capability_candidate_proposals"][0]


def _assessment(source: dict) -> dict:
    return source["capability_candidate_admission_assessments"][0]


def _full_grounding_resolutions(source: dict) -> dict:
    candidate = _candidate(source)
    return {
        "stable_capability_identity_assignment": {
            "capability_id": "learned.capability.open_panel",
        },
        "intent_family_and_signature_grounding": {
            "intent_family": "open_panel",
            "intent_signature": {
                "goal_intent": "open_panel",
                "environment_contract_id": "env.test.panel",
            },
        },
        "typed_input_contract_grounding": {
            "ports": [
                {
                    "port_id": "target",
                    "direction": "input",
                    "edge_kind": "data",
                    "port_type": "TargetDescriptor",
                    "required": True,
                    "multiple": False,
                }
            ]
        },
        "typed_output_contract_grounding": {
            "ports": [
                {
                    "port_id": "result",
                    "direction": "output",
                    "edge_kind": "data",
                    "port_type": "OperationResult",
                    "required": False,
                    "multiple": False,
                }
            ]
        },
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_precondition_state_predicate_proposal_id"
            ],
            "predicate": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": False,
                "require_fresh": True,
            },
        },
        "canonical_effect_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_post_effect_state_predicate_proposal_id"
            ],
            "effect": {
                "kind": "verified_scene_state_transition",
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
            },
        },
        "applicability_contract_grounding": {
            "applicability": {
                "learning_scope_id": "scope.test",
                "environment_contract_id": "env.test.panel",
                "composition_family": "ui_interaction",
                "allowed_goal_intents": ["open_panel"],
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "action_affordance": {"kind": "bounded_ui_action"},
            }
        },
        "verification_contract_grounding": {
            "verification": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.05,
            }
        },
        "side_effect_policy_grounding": {
            "side_effect_policy": "SEND_INPUT",
        },
    }


def _packet(source: dict, *, resolutions: dict, suffix: str = "a") -> dict:
    assessment = _assessment(source)
    return {
        "schema": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
        "contract": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
        "source_hd10b_projection_hash": source["projection_hash"],
        "source_capability_candidate_admission_assessment_id": assessment[
            "capability_candidate_admission_assessment_id"
        ],
        "source_capability_candidate_proposal_id": assessment[
            "source_capability_candidate_proposal_id"
        ],
        "authority_kind": "explicit_human_authoring",
        "authority_reference": f"test.authority.{suffix}",
        "evidence_refs": [f"evidence:{suffix}"],
        "resolutions": resolutions,
    }


def test_hd10c_without_grounding_preserves_blocked_assessment_deterministically() -> None:
    source = _hd10b(prefix="none", support_tags=("same", "same", "same"))
    first = hd10c.resolve_human_demonstration_capability_candidate_grounding([source])
    second = hd10c.resolve_human_demonstration_capability_candidate_grounding([source])
    assert first == second
    assert first["capability_candidate_grounding_resolution_count"] == 1
    resolution = first["capability_candidate_grounding_resolutions"][0]
    assert resolution["grounded_requirement_count"] == 0
    assert resolution["grounding_scope_complete"] is False
    assert resolution["admission_ready"] is False
    assert first["admission_performed"] is False
    assert first["learned_capability_manifest_materialized"] is False
    assert first["registry_mutated"] is False


def test_hd10c_explicit_grounding_resolves_only_supported_manifest_facing_requirements() -> None:
    source = _hd10b(prefix="full", support_tags=("same", "same", "same"))
    packet = _packet(source, resolutions=_full_grounding_resolutions(source))
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])
    resolution = projection["capability_candidate_grounding_resolutions"][0]
    assert resolution["grounding_scope_complete"] is True
    assert set(resolution["grounded_requirement_ids"]) == set(hd10c.HD10C_SUPPORTED_REQUIREMENTS)
    assert resolution["stable_capability_identity_assigned"] is True
    assert resolution["revision_assigned"] is False
    assert resolution["admission_ready"] is False
    assert resolution["capability_candidate_admitted"] is False
    assert resolution["learned_capability_manifest_materialized"] is False
    assert resolution["registry_mutated"] is False
    assert set(resolution["deferred_blocking_requirement_ids"]) == {
        "executable_blueprint_reference_grounding",
        "semantic_precondition_verification",
        "semantic_effect_verification",
        "causal_binding_verification",
        "capability_boundary_verification",
        "capability_granularity_verification",
    }


def test_hd10c_grounding_matrix_keeps_policy_fact_and_attaches_explicit_evidence_refs() -> None:
    source = _hd10b(prefix="matrix", support_tags=("same", "same", "same"))
    packet = _packet(
        source,
        resolutions={
            "stable_capability_identity_assignment": {
                "capability_id": "learned.capability.matrix"
            }
        },
    )
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])
    matrix = {
        item["requirement_id"]: item
        for item in projection["capability_candidate_grounding_resolutions"][0][
            "updated_evidence_requirement_matrix"
        ]
    }
    assert matrix["explicit_admission_policy_evaluation"]["status"] == (
        "satisfied_by_hd10b_explicit_policy_evaluation"
    )
    identity = matrix["stable_capability_identity_assignment"]
    assert identity["status"] == "satisfied_by_hd10c_explicit_authority_grounding"
    assert identity["blocking"] is False
    assert identity["evidence_refs"] == ["evidence:a"]
    assert identity["grounding_authority_refs"] == ["explicit_human_authoring:test.authority.a"]
    assert identity["resolved_value"]["capability_id"] == "learned.capability.matrix"


def test_hd10c_uses_existing_lc1_port_contract_and_rejects_direction_mismatch() -> None:
    source = _hd10b(prefix="ports", support_tags=("same", "same", "same"))
    bad = _packet(
        source,
        resolutions={
            "typed_input_contract_grounding": {
                "ports": [
                    {
                        "port_id": "bad",
                        "direction": "output",
                        "edge_kind": "data",
                        "port_type": "str",
                    }
                ]
            }
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_TYPED_INPUTS_INVALID_DIRECTION_MISMATCH",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_sc1_semantic_mapping_is_explicit_and_fail_closed() -> None:
    source = _hd10b(prefix="semantic", support_tags=("same", "same", "same"))
    candidate = _candidate(source)
    bad = _packet(
        source,
        resolutions={
            "canonical_precondition_semantic_mapping": {
                "source_state_predicate_proposal_id": candidate[
                    "candidate_precondition_state_predicate_proposal_id"
                ],
                "predicate": {
                    "scene_path": "ui..broken",
                    "operator": "eq",
                    "expected": False,
                    "require_fresh": True,
                },
            }
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_PRECONDITION_SEMANTIC_INVALID",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_precondition_mapping_must_bind_exact_hd9_predicate_identity() -> None:
    source = _hd10b(prefix="bind", support_tags=("same", "same", "same"))
    bad = _packet(
        source,
        resolutions={
            "canonical_precondition_semantic_mapping": {
                "source_state_predicate_proposal_id": "hd9d.predicate.wrong",
                "predicate": {
                    "scene_path": "ui.panel.open",
                    "operator": "eq",
                    "expected": False,
                    "require_fresh": True,
                },
            }
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_PRECONDITION_SOURCE_PREDICATE_MISMATCH",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_effect_and_verification_must_describe_same_canonical_fact() -> None:
    source = _hd10b(prefix="verify", support_tags=("same", "same", "same"))
    candidate = _candidate(source)
    bad = _packet(
        source,
        resolutions={
            "canonical_effect_semantic_mapping": {
                "source_state_predicate_proposal_id": candidate[
                    "candidate_post_effect_state_predicate_proposal_id"
                ],
                "effect": {
                    "kind": "verified_scene_state_transition",
                    "scene_path": "ui.panel.open",
                    "operator": "eq",
                    "expected": True,
                },
            },
            "verification_contract_grounding": {
                "verification": {
                    "scene_path": "ui.panel.open",
                    "operator": "eq",
                    "expected": False,
                    "require_fresh": True,
                }
            },
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_EFFECT_VERIFICATION_FACT_MISMATCH",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_side_effect_policy_must_fit_grounded_applicability() -> None:
    source = _hd10b(prefix="authority", support_tags=("same", "same", "same"))
    bad = _packet(
        source,
        resolutions={
            "applicability_contract_grounding": {
                "applicability": {
                    "allowed_side_effect_policies": ["OBSERVE"],
                }
            },
            "side_effect_policy_grounding": {"side_effect_policy": "SEND_INPUT"},
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_SIDE_EFFECT_OUTSIDE_APPLICABILITY",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_does_not_allow_packet_to_resolve_deferred_verified_claims() -> None:
    source = _hd10b(prefix="deferred", support_tags=("same", "same", "same"))
    bad = _packet(
        source,
        resolutions={
            "semantic_effect_verification": {"verified": True},
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_REQUIREMENT_NOT_RESOLVABLE_IN_THIS_STAGE:semantic_effect_verification",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [bad])


def test_hd10c_multiple_packets_merge_disjoint_grounding_order_independently() -> None:
    source = _hd10b(prefix="merge", support_tags=("same", "same", "same"))
    a = _packet(
        source,
        suffix="a",
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.merge"}
        },
    )
    b = _packet(
        source,
        suffix="b",
        resolutions={
            "side_effect_policy_grounding": {"side_effect_policy": "OBSERVE"}
        },
    )
    assert hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [source], [a, b]
    ) == hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [b, a])


def test_hd10c_conflicting_grounding_for_same_requirement_fails_closed() -> None:
    source = _hd10b(prefix="conflict", support_tags=("same", "same", "same"))
    a = _packet(
        source,
        suffix="a",
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.a"}
        },
    )
    b = _packet(
        source,
        suffix="b",
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.b"}
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_CONFLICTING_GROUNDING_FOR_REQUIREMENT:stable_capability_identity_assignment",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [a, b])


def test_hd10c_grounding_packet_must_bind_exact_assessment_and_candidate() -> None:
    source = _hd10b(prefix="source-bind", support_tags=("same", "same", "same"))
    packet = _packet(
        source,
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.source"}
        },
    )
    packet["source_capability_candidate_proposal_id"] = "hd10a.candidate.wrong"
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_GROUNDING_SOURCE_CANDIDATE_MISMATCH",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])


def test_hd10c_counterevidence_and_source_ambiguity_survive_grounding() -> None:
    source = _hd10b(
        prefix="ambiguous-counter",
        support_tags=("a", "a", "a", "b", "b", "b"),
        ambiguous_index=1,
    )
    packet = _packet(
        source,
        resolutions={
            "stable_capability_identity_assignment": {
                "capability_id": "learned.capability.ambiguous"
            }
        },
    )
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])
    resolution = projection["capability_candidate_grounding_resolutions"][0]
    assert resolution["counterevidence_present"] is True
    assert resolution["counterevidence_preserved"] is True
    assert resolution["counterevidence_review_performed"] is False
    assert resolution["source_identity_ambiguity_present"] is True
    assert resolution["source_identity_ambiguity_preserved"] is True
    assert resolution["source_identity_resolution_performed"] is False
    assert "counterevidence_review_or_admission_policy_handling" in resolution[
        "blocking_requirement_ids"
    ]
    assert "source_identity_ambiguity_resolution_or_admission_policy_handling" in resolution[
        "blocking_requirement_ids"
    ]


def test_hd10c_behavior_variants_are_not_collapsed_by_grounding() -> None:
    source = _hd10b(prefix="variants", support_tags=("a", "a", "a", "b", "b", "b"))
    packet = _packet(
        source,
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.variant"}
        },
    )
    resolution = hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [source], [packet]
    )["capability_candidate_grounding_resolutions"][0]
    assert resolution["behavior_correspondence_variant_count"] == 2
    assert resolution["behavior_variant_selection_performed"] is False


def test_hd10c_residual_only_source_propagates_without_fabricating_candidate_resolution() -> None:
    source = _hd10b(prefix="residual", support_tags=("a", "b", "c"))
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding([source])
    assert projection["capability_candidate_grounding_resolution_count"] == 0
    assert projection["capability_candidate_grounding_residual_count"] >= 1
    assert projection["admission_ready_count"] == 0
    assert projection["admission_performed"] is False


def test_hd10c_projection_validation_recomputes_exactly() -> None:
    source = _hd10b(prefix="validate", support_tags=("same", "same", "same"))
    packet = _packet(source, resolutions=_full_grounding_resolutions(source))
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])
    assert hd10c.validate_human_demonstration_capability_candidate_grounding_resolution(
        projection
    ) == projection
    tampered = deepcopy(projection)
    tampered["capability_candidate_grounding_resolutions"][0]["admission_ready"] = True
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_PROJECTION_RECOMPUTE_MISMATCH",
    ):
        hd10c.validate_human_demonstration_capability_candidate_grounding_resolution(tampered)


def test_hd10c_duplicate_packet_is_rejected() -> None:
    source = _hd10b(prefix="dup", support_tags=("same", "same", "same"))
    packet = _packet(
        source,
        resolutions={
            "stable_capability_identity_assignment": {"capability_id": "learned.capability.dup"}
        },
    )
    with pytest.raises(
        hd10c.HumanDemonstrationCapabilityCandidateGroundingResolutionError,
        match="HD10C_DUPLICATE_GROUNDING_PACKET",
    ):
        hd10c.resolve_human_demonstration_capability_candidate_grounding(
            [source], [packet, packet]
        )


def test_hd10c_architecture_guard_has_no_registry_runtime_capture_input_or_model_authority_imports() -> None:
    tree = ast.parse(Path(hd10c.__file__).read_text(encoding="utf-8"))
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
