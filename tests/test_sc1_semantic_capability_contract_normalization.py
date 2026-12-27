from __future__ import annotations

from copy import deepcopy

import pytest

from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
)
from automation_studio.learned_capability_semantic_contract import (
    LearnedCapabilitySemanticContractError,
    normalize_scene_state_predicate,
    project_learned_capability_semantics,
)


def _manifest_payload(
    capability_id: str,
    *,
    revision: str = "rev.1",
    preconditions: list[dict] | None = None,
    effect_signature: dict | None = None,
    verification: dict | None = None,
    applicability: dict | None = None,
    admission_state: str = "promoted",
    side_effect_policy: str = "SEND_INPUT",
) -> dict:
    effect = deepcopy(
        effect_signature
        if effect_signature is not None
        else {
            "kind": "verified_scene_state_transition",
            "scene_path": "facts.done",
            "operator": "truthy",
            "expected": True,
        }
    )
    verify = deepcopy(
        verification
        if verification is not None
        else {
            "scene_path": "facts.done",
            "operator": "truthy",
            "expected": True,
            "require_fresh": True,
            "settle_seconds": 0.0,
        }
    )
    context = deepcopy(
        applicability
        if applicability is not None
        else {
            "learning_scope_id": "scope.generic",
            "environment_contract_id": "environment.generic",
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": ["generic_action"],
            "allowed_side_effect_policies": [side_effect_policy],
            "action_affordance": {"required_tags": ["generic"]},
        }
    )
    payload = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": revision,
        "content_hash": "pending",
        "intent_family": "generic_action",
        "intent_signature": {
            "goal_id": f"goal.{capability_id}",
            "allowed_goal_intents": ["generic_action"],
            "environment_contract_id": "environment.generic",
        },
        "typed_inputs": [],
        "typed_outputs": [],
        "preconditions": deepcopy(
            preconditions
            if preconditions is not None
            else [
                {"kind": "environment_contract", "contract_id": "environment.generic"},
                {"kind": "side_effect_policy", "one_of": [side_effect_policy]},
            ]
        ),
        "effect_signature": effect,
        "verification": verify,
        "applicability": context,
        "executable_blueprint_ref": {
            "blueprint_sha256": "sha256:" + "1" * 64,
            "project_uid": "",
            "definition_document_id": "definition.generic",
            "capability_export_id": capability_id,
            "capability_export_revision": revision,
            "interface_id": "interface.generic",
            "interface_revision": "interface.rev1",
            "relative_locator": f"{capability_id}.blueprint_v2.json",
        },
        "model_resource_refs": [],
        "observer_profile_refs": [],
        "dependency_refs": [],
        "provenance": {"source": "sc1-test"},
        "admission_state": admission_state,
        "display_name": capability_id,
        "description": "SC1 semantic contract fixture",
        "semantic_tags": ["sc1"],
        "role_tags": [],
        "side_effect_policy": side_effect_policy,
    }
    payload["content_hash"] = compute_learned_capability_content_hash(payload)
    return payload


def _manifest(capability_id: str, **kwargs) -> LearnedCapabilityManifest:
    return LearnedCapabilityManifest.from_dict(_manifest_payload(capability_id, **kwargs))


def test_sc1_current_promoted_shape_normalizes_without_rewriting_manifest_or_hash() -> None:
    manifest = _manifest("cap.current")
    before = manifest.to_dict()
    before_hash = manifest.content_hash

    projection = project_learned_capability_semantics(manifest)

    assert projection.planning_eligible is True
    assert projection.ineligibility_reasons == ()
    assert projection.required_state_predicates == ()
    assert len(projection.provided_effects) == 1
    assert projection.provided_effects[0].scene_path == "facts.done"
    assert projection.provided_effects[0].operator == "truthy"
    assert projection.provided_effects[0].expected is None
    assert len(projection.verification_facts) == 1
    assert projection.verification_facts[0].predicate.fact_key == projection.provided_effects[0].fact_key
    assert {item.key for item in projection.context_constraints} >= {
        "environment_contract_id",
        "side_effect_policy",
        "goal_intent",
    }
    assert manifest.to_dict() == before
    assert manifest.content_hash == before_hash
    assert compute_learned_capability_content_hash(manifest) == before_hash
    output = projection.to_dict()
    assert output["manifest_rewritten"] is False
    assert output["content_hash_changed"] is False
    assert output["planner_authority"] is False
    assert output["runtime_authority"] is False
    assert output["input_authority"] is False


def test_sc1_unnormalizable_legacy_manifest_stays_loadable_but_is_not_planning_eligible() -> None:
    payload = _manifest_payload(
        "cap.legacy",
        preconditions=[],
        effect_signature={"state": "done"},
        verification={"kind": "fixture"},
        applicability={"scope": "fixture"},
        side_effect_policy="OBSERVE",
    )
    manifest = LearnedCapabilityManifest.from_dict(payload)
    original_hash = manifest.content_hash

    projection = project_learned_capability_semantics(manifest)

    assert projection.planning_eligible is False
    reasons = "\n".join(projection.ineligibility_reasons)
    assert "effect_unusable" in reasons
    assert "verification_unusable" in reasons
    assert "applicability_unusable" in reasons
    assert manifest.content_hash == original_hash
    assert compute_learned_capability_content_hash(manifest) == original_hash


def test_sc1_two_unrelated_domains_normalize_required_and_provided_state_facts_deterministically() -> None:
    inventory = _manifest(
        "cap.inventory",
        preconditions=[
            {"kind": "environment_contract", "contract_id": "environment.generic"},
            {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
            {
                "kind": "scene_state_predicate",
                "scene_path": "warehouse.open",
                "operator": "==",
                "expected": True,
                "require_fresh": True,
            },
        ],
        effect_signature={
            "kind": "verified_scene_state_transition",
            "scene_path": "inventory.item_present",
            "operator": "==",
            "expected": True,
        },
        verification={
            "scene_path": "inventory.item_present",
            "operator": "==",
            "expected": True,
            "require_fresh": True,
            "settle_seconds": 0.1,
        },
    )
    document = _manifest(
        "cap.document",
        preconditions=[
            {"kind": "environment_contract", "contract_id": "environment.generic"},
            {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
            {
                "kind": "scene_state_predicate",
                "scene_path": "document.locked",
                "operator": "falsy",
                "expected": False,
                "require_fresh": True,
            },
        ],
        effect_signature={
            "kind": "verified_scene_state_transition",
            "scene_path": "document.saved",
            "operator": "eq",
            "expected": True,
        },
        verification={
            "scene_path": "document.saved",
            "operator": "==",
            "expected": True,
            "require_fresh": True,
            "settle_seconds": 0.0,
        },
    )

    first_inventory = project_learned_capability_semantics(inventory)
    second_inventory = project_learned_capability_semantics(inventory)
    document_projection = project_learned_capability_semantics(document)

    assert first_inventory.planning_eligible is True
    assert document_projection.planning_eligible is True
    assert first_inventory.semantic_projection_hash == second_inventory.semantic_projection_hash
    assert first_inventory.required_state_predicates[0].scene_path == "warehouse.open"
    assert first_inventory.required_state_predicates[0].operator == "eq"
    assert document_projection.required_state_predicates[0].scene_path == "document.locked"
    assert document_projection.required_state_predicates[0].operator == "falsy"
    assert first_inventory.provided_effects[0].fact_key != document_projection.provided_effects[0].fact_key


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"scene_path": "facts..done", "operator": "eq", "expected": True}, "SCENE_PATH_INVALID"),
        ({"scene_path": "facts.done", "operator": "regex", "expected": "x"}, "OPERATOR_UNSUPPORTED"),
        ({"scene_path": "facts.score", "operator": "gt", "expected": "high"}, "EXPECTED_NUMERIC_REQUIRED"),
        ({"scene_path": "facts.done", "operator": "eq", "expected": {"nested": True}}, "EXPECTED_SCALAR_REQUIRED"),
    ],
)
def test_sc1_invalid_operator_path_or_value_fails_closed_at_typed_parser_boundary(payload: dict, reason: str) -> None:
    with pytest.raises(LearnedCapabilitySemanticContractError, match=reason):
        normalize_scene_state_predicate(payload)


def test_sc1_effect_and_verification_mismatch_is_planning_ineligible_without_rewrite() -> None:
    manifest = _manifest(
        "cap.mismatch",
        effect_signature={
            "kind": "verified_scene_state_transition",
            "scene_path": "facts.after",
            "operator": "==",
            "expected": True,
        },
        verification={
            "scene_path": "facts.other",
            "operator": "==",
            "expected": True,
            "require_fresh": True,
            "settle_seconds": 0.0,
        },
    )
    original_hash = manifest.content_hash
    projection = project_learned_capability_semantics(manifest)
    assert projection.planning_eligible is False
    assert "effect_verification_fact_mismatch" in projection.ineligibility_reasons
    assert manifest.content_hash == original_hash


def test_sc1_nonfresh_verification_or_required_state_predicate_is_not_planning_eligible() -> None:
    stale_verification = _manifest(
        "cap.stale-verification",
        verification={
            "scene_path": "facts.done",
            "operator": "truthy",
            "expected": True,
            "require_fresh": False,
            "settle_seconds": 0.0,
        },
    )
    stale_precondition = _manifest(
        "cap.stale-precondition",
        preconditions=[
            {"kind": "environment_contract", "contract_id": "environment.generic"},
            {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
            {
                "kind": "scene_state_predicate",
                "scene_path": "facts.ready",
                "operator": "truthy",
                "expected": True,
                "require_fresh": False,
            },
        ],
    )

    first = project_learned_capability_semantics(stale_verification)
    second = project_learned_capability_semantics(stale_precondition)
    assert first.planning_eligible is False
    assert "verification_not_fresh" in first.ineligibility_reasons
    assert second.planning_eligible is False
    assert "required_state_predicate_not_fresh" in second.ineligibility_reasons


def test_sc1_context_preconditions_do_not_become_world_state_requirements() -> None:
    manifest = _manifest("cap.context-only")
    projection = project_learned_capability_semantics(manifest)
    assert projection.planning_eligible is True
    assert projection.required_state_predicates == ()
    assert any(item.context_kind == "environment" for item in projection.context_constraints)
    assert any(item.context_kind == "authority" for item in projection.context_constraints)


def test_sc1_deprecated_manifest_can_normalize_but_cannot_be_planning_eligible() -> None:
    manifest = _manifest("cap.deprecated", admission_state="deprecated")
    projection = project_learned_capability_semantics(manifest)
    assert projection.provided_effects
    assert projection.verification_facts
    assert projection.planning_eligible is False
    assert "admission_state_not_planning_admitted:deprecated" in projection.ineligibility_reasons
