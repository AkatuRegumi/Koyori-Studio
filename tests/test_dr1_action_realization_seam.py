from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.action_realization import (
    ACTION_REALIZATION_CANDIDATE_SCHEMA,
    ACTION_REALIZATION_CONTRACT,
    ActionRealizationError,
    ActionRealizationService,
)
from automation_studio.human_demonstration_action_realization_provider import (
    HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
    HumanDemonstrationActionRealizationProvider,
)
from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a
from automation_studio import human_demonstration_supervised_semantic_grounding_evidence as hd9b
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c
from automation_studio import supervised_semantic_state_predicate_proposal as hd9d
from automation_studio import supervised_semantic_state_pair_recurrence_evidence as hd9e
from automation_studio import supervised_semantic_precondition_effect_signature_proposal as hd9f
from automation_studio import supervised_transition_support_semantic_effect_correspondence_evidence as hd9g
from automation_studio import supervised_correspondence_contrast_counterevidence as hd9h
from automation_studio import supervised_semantic_capability_boundary_hypothesis as hd9i
from automation_studio import human_demonstration_capability_candidate_admission_assessment as hd10b
from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio import human_demonstration_capability_candidate_proposal as hd10a
from tests.test_hd9c_supervised_typed_semantic_transition_proposal import _ambient_receipt, _build_hd7


def _manual_hd9b_projection(
    tmp_path: Path,
    *,
    prefix: str,
    before: str,
    after: str,
    label: str,
) -> dict:
    hd7_sources = [
        _build_hd7(tmp_path, tag=f"{prefix}-{suffix}")
        for suffix in ("a", "bb", "ccc")
    ]
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(hd7_sources)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    stable = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert stable["stable_recurrence_core_candidate_count"] == 1

    review = hd9b.prepare_human_demonstration_supervised_semantic_grounding_review(stable)
    review["human_review_completed"] = True
    item = review["review_items"][0]
    item["review_disposition"] = "grounded"
    item["human_semantic_label"] = label
    item["human_transition_description"] = f"The reviewed interface changes from {before} to {after}."
    item["human_before_state_description"] = before
    item["human_after_state_description"] = after
    item["human_notes"] = "Explicit human wording only for DR1 source-boundary verification."
    projection = hd9b.project_human_demonstration_supervised_semantic_grounding_evidence(
        stable, review
    )
    assert projection["supervised_semantic_grounding_claim_count"] == 1
    return projection


def _manual_hd9i_projection(
    tmp_path: Path,
    *,
    prefix: str,
    before: str,
    after: str,
) -> dict:
    # Three independent manually grounded recurrence subjects are required by the
    # existing HD9E/HD9G recurrence gates.  Each subject itself is backed by three
    # independent real HumanDemonstration episodes from the existing HD fixture path.
    hd9b_sources = [
        _manual_hd9b_projection(
            tmp_path,
            prefix=f"{prefix}-subject-{index}",
            before=before,
            after=after,
            label=f"{prefix}_manual_label_{index}",
        )
        for index in range(3)
    ]
    hd9d_sources = []
    for source in hd9b_sources:
        typed = hd9c.project_supervised_typed_semantic_transition_proposals(
            manual_hd9b_projections=[source]
        )
        assert typed["typed_semantic_transition_proposal_count"] == 1
        assert typed["typed_semantic_transition_proposals"][0]["source_kind"] == (
            hd9c.SOURCE_KIND_MANUAL_HD9B
        )
        hd9d_sources.append(
            hd9d.project_supervised_semantic_state_predicate_proposals([typed])
        )

    recurrence = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(hd9d_sources)
    signatures = hd9f.project_supervised_semantic_precondition_effect_signature_proposals(
        [recurrence]
    )
    correspondence = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence(
        [signatures]
    )
    contrast = hd9h.project_supervised_correspondence_contrast_counterevidence(
        [correspondence]
    )
    projection = hd9i.project_supervised_semantic_capability_boundary_hypotheses([contrast])
    assert projection["semantic_capability_boundary_hypothesis_count"] == 1
    hypothesis = projection["semantic_capability_boundary_hypotheses"][0]
    assert {
        item["source_kind"] for item in hypothesis["supporting_grounded_source_subjects"]
    } == {hd9c.SOURCE_KIND_MANUAL_HD9B}
    return projection


def _ground_hd9i_projection(
    hd9i_projection: dict,
    *,
    prefix: str,
    semantic_role: str,
    scene_path: str,
    environment_contract_id: str,
) -> tuple[dict, str]:
    hd10a_projection = hd10a.project_human_demonstration_capability_candidate_proposals(
        [hd9i_projection]
    )
    hd10b_projection = hd10b.assess_human_demonstration_capability_candidate_admission_readiness(
        [hd10a_projection]
    )
    candidate = hd10a_projection["capability_candidate_proposals"][0]
    assessment = hd10b_projection["capability_candidate_admission_assessments"][0]
    grounding = {
        "stable_capability_identity_assignment": {
            "capability_id": f"learned.capability.{semantic_role}",
        },
        "intent_family_and_signature_grounding": {
            "intent_family": semantic_role,
            "intent_signature": {
                "goal_intent": semantic_role,
                "environment_contract_id": environment_contract_id,
            },
        },
        "typed_input_contract_grounding": {"ports": []},
        "typed_output_contract_grounding": {"ports": []},
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_precondition_state_predicate_proposal_id"
            ],
            "predicate": {
                "scene_path": scene_path,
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
                "scene_path": scene_path,
                "operator": "eq",
                "expected": True,
            },
        },
        "applicability_contract_grounding": {
            "applicability": {
                "learning_scope_id": f"scope.{semantic_role}",
                "environment_contract_id": environment_contract_id,
                "composition_family": "ui_interaction",
                "allowed_goal_intents": [semantic_role],
                "allowed_side_effect_policies": ["SEND_INPUT"],
            }
        },
        "verification_contract_grounding": {
            "verification": {
                "scene_path": scene_path,
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.05,
            }
        },
        "side_effect_policy_grounding": {"side_effect_policy": "SEND_INPUT"},
    }
    packet = {
        "schema": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
        "contract": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
        "source_hd10b_projection_hash": hd10b_projection["projection_hash"],
        "source_capability_candidate_admission_assessment_id": assessment[
            "capability_candidate_admission_assessment_id"
        ],
        "source_capability_candidate_proposal_id": assessment[
            "source_capability_candidate_proposal_id"
        ],
        "authority_kind": "explicit_human_authoring",
        "authority_reference": f"dr1.fixture.{prefix}",
        "evidence_refs": [f"dr1:evidence:{prefix}"],
        "resolutions": grounding,
    }
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [hd10b_projection], [packet]
    )
    resolution_id = projection["capability_candidate_grounding_resolutions"][0][
        "capability_candidate_grounding_resolution_id"
    ]
    return projection, resolution_id


def _manual_grounded_projection(
    tmp_path: Path,
    *,
    prefix: str,
    semantic_role: str,
    scene_path: str,
    environment_contract_id: str,
) -> tuple[dict, str]:
    hd9i_projection = _manual_hd9i_projection(
        tmp_path,
        prefix=prefix,
        before=f"{semantic_role} before",
        after=f"{semantic_role} after",
    )
    return _ground_hd9i_projection(
        hd9i_projection,
        prefix=prefix,
        semantic_role=semantic_role,
        scene_path=scene_path,
        environment_contract_id=environment_contract_id,
    )


def _ambient_grounded_projection(
    *,
    prefix: str,
    semantic_role: str,
    scene_path: str,
    environment_contract_id: str,
) -> tuple[dict, str]:
    # Ambient GR2 is itself a reviewed >=3-session recurrence object.  HD9C
    # expands its exact source sessions into three independent grounded subjects,
    # so one valid GR2 receipt is sufficient to exercise the real Ambient source
    # authority through the generic HD9D->HD10C chain.
    receipt = _ambient_receipt(
        suffix=(prefix or "a"),
        before=f"{semantic_role} before",
        after=f"{semantic_role} after",
    )
    typed = hd9c.project_supervised_typed_semantic_transition_proposals(
        ambient_gr2_receipts=[receipt]
    )
    predicates = hd9d.project_supervised_semantic_state_predicate_proposals([typed])
    recurrence = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([predicates])
    signatures = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([recurrence])
    correspondence = hd9g.project_supervised_transition_support_semantic_effect_correspondence_evidence([signatures])
    contrast = hd9h.project_supervised_correspondence_contrast_counterevidence([correspondence])
    source = hd9i.project_supervised_semantic_capability_boundary_hypotheses([contrast])
    hypothesis = source["semantic_capability_boundary_hypotheses"][0]
    assert {item["source_kind"] for item in hypothesis["supporting_grounded_source_subjects"]} == {
        hd9c.SOURCE_KIND_AMBIENT_GR2
    }
    return _ground_hd9i_projection(
        source,
        prefix=prefix,
        semantic_role=semantic_role,
        scene_path=scene_path,
        environment_contract_id=environment_contract_id,
    )


def _service() -> ActionRealizationService:
    return ActionRealizationService([HumanDemonstrationActionRealizationProvider()])


def test_dr1_two_independent_manual_hd_evidence_fixtures_share_one_source_neutral_candidate_shape(
    tmp_path: Path,
) -> None:
    first_projection, first_resolution = _manual_grounded_projection(
        tmp_path,
        prefix="panel",
        semantic_role="open_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.panel",
    )
    second_projection, second_resolution = _manual_grounded_projection(
        tmp_path,
        prefix="map",
        semantic_role="open_map",
        scene_path="ui.map.open",
        environment_contract_id="env.fixture.map",
    )
    service = _service()
    first = service.realize(
        source_kind=HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
        source_payload={"projection": first_projection, "resolution_id": first_resolution},
    )
    second = service.realize(
        source_kind=HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
        source_payload={"projection": second_projection, "resolution_id": second_resolution},
    )

    first_candidate = first.to_dict()["candidates"][0]
    second_candidate = second.to_dict()["candidates"][0]
    assert first_candidate["schema"] == ACTION_REALIZATION_CANDIDATE_SCHEMA
    assert second_candidate["schema"] == ACTION_REALIZATION_CANDIDATE_SCHEMA
    assert first_candidate["contract"] == ACTION_REALIZATION_CONTRACT
    assert second_candidate["contract"] == ACTION_REALIZATION_CONTRACT
    assert set(first_candidate) == set(second_candidate)
    assert first_candidate["semantic_action_role"] == "open_panel"
    assert second_candidate["semantic_action_role"] == "open_map"
    assert first_candidate["environment_contract_id"] == "env.fixture.panel"
    assert second_candidate["environment_contract_id"] == "env.fixture.map"
    assert first_candidate["candidate_id"] != second_candidate["candidate_id"]
    assert first_candidate["support"]["grounded_source_kinds"] == [
        hd9c.SOURCE_KIND_MANUAL_HD9B
    ]
    assert first_candidate["support"]["pure_human_demonstration_source"] is True
    assert first_candidate["primitive_requirements"]
    assert second_candidate["primitive_requirements"]
    assert all(
        item["mapping_status"] == "unresolved"
        for item in first_candidate["primitive_requirements"]
    )
    assert all(
        item["mapping_status"] == "unresolved"
        for item in second_candidate["primitive_requirements"]
    )


def test_dr1_candidate_is_deterministic_and_preserves_exact_grounded_semantics_without_execution_authority(
    tmp_path: Path,
) -> None:
    projection, resolution_id = _manual_grounded_projection(
        tmp_path,
        prefix="deterministic",
        semantic_role="open_inventory",
        scene_path="ui.inventory.open",
        environment_contract_id="env.fixture.inventory",
    )
    service = _service()
    first = service.realize(
        source_kind="human_demonstration",
        source_payload={"projection": projection, "resolution_id": resolution_id},
    ).to_dict()
    second = service.realize(
        source_kind="human_demonstration",
        source_payload={"projection": projection, "resolution_id": resolution_id},
    ).to_dict()
    assert first == second
    candidate = first["candidates"][0]
    assert candidate["precondition_signature"] == {
        "kind": "scene_state_predicate",
        "scene_path": "ui.inventory.open",
        "operator": "eq",
        "expected": False,
        "require_fresh": True,
    }
    assert candidate["effect_signature"] == {
        "kind": "verified_scene_state_transition",
        "scene_path": "ui.inventory.open",
        "operator": "eq",
        "expected": True,
    }
    assert candidate["confidence"] == {"kind": "not_scored", "value": None}
    assert candidate["provenance"]["ambient_evidence_relabelled_as_human_demonstration"] is False
    for key in (
        "nodespec_selection_performed",
        "param_mapping_performed",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_authority",
        "input_authority",
        "execution_authority",
        "registry_mutated",
        "admission_performed",
    ):
        assert candidate[key] is False
    assert first["provider_execution_authority"] is False
    assert first["runner_invoked"] is False
    assert first["input_authority"] is False


def test_dr1_human_provider_rejects_ambient_grounded_chain_instead_of_relabelling_source() -> None:
    projection, resolution_id = _ambient_grounded_projection(
        prefix="ambient-negative",
        semantic_role="open_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.ambient",
    )
    with pytest.raises(
        ActionRealizationError,
        match="HD_REALIZATION_SOURCE_KIND_NOT_PURE_HUMAN_DEMONSTRATION",
    ):
        _service().realize(
            source_kind="human_demonstration",
            source_payload={"projection": projection, "resolution_id": resolution_id},
        )


def test_dr1_missing_environment_grounding_fails_closed(tmp_path: Path) -> None:
    projection, resolution_id = _manual_grounded_projection(
        tmp_path,
        prefix="missing-env",
        semantic_role="open_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.original",
    )
    tampered = deepcopy(projection)
    resolution = tampered["capability_candidate_grounding_resolutions"][0]
    resolution["grounded_manifest_facing_facts"]["applicability_contract_grounding"][
        "applicability"
    ].pop("environment_contract_id")
    # Upstream HD10C projection is immutable/recomputed; tampering must be rejected
    # before the realization provider can guess a replacement environment identity.
    with pytest.raises(Exception):
        _service().realize(
            source_kind="human_demonstration",
            source_payload={"projection": tampered, "resolution_id": resolution_id},
        )


def test_dr1_unknown_source_kind_and_duplicate_provider_fail_closed() -> None:
    service = _service()
    with pytest.raises(ActionRealizationError, match="ACTION_REALIZATION_PROVIDER_UNAVAILABLE"):
        service.realize(source_kind="unknown", source_payload={})
    with pytest.raises(
        ActionRealizationError, match="ACTION_REALIZATION_SOURCE_KIND_PROVIDER_AMBIGUOUS"
    ):
        service.register_provider(HumanDemonstrationActionRealizationProvider())


def test_dr1_architecture_surface_imports_no_runtime_runner_blueprint_materializer_input_or_registry_authority() -> None:
    from automation_studio import action_realization as seam
    from automation_studio import human_demonstration_action_realization_provider as provider

    imported: set[str] = set()
    for module in (seam, provider):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
    forbidden = (
        "runtime_plan.runner",
        "canonical_product_run",
        "blueprint_draft_authoring",
        "generalized_multi_stage_authoring",
        "learned_capability_registry",
        "input_dispatch",
        "input_service",
        "capture_backend",
        "mss_window_capture",
        "native_wgc",
        "ollama",
        "openai",
    )
    assert not any(fragment in name for name in imported for fragment in forbidden)
