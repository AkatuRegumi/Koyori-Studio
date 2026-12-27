from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run, effect_services

from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_promotion import (
    BEHAVIOR_PROMOTION_METADATA_SCHEMA,
    BehaviorPromotionError,
    BehaviorPromotionRequest,
    BehaviorPromotionService,
)
from automation_studio.behavior_reliability import (
    RELIABILITY_ELIGIBLE,
    BehaviorReliabilityEvaluator,
    BehaviorReliabilityPolicy,
)
from automation_studio.blueprint_draft_authoring import (
    BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    materialize_blueprint_draft,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import BlueprintV2Resource, Position
from automation_studio.canonical_authoring_contract import validate_blueprint_definition_document
from automation_studio.capability_discovery import (
    SOURCE_PROJECT_CAPABILITY,
    CapabilityQuery,
    CapabilityRequirement,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project(*, catalog_revision: str | None = None) -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="Phase 13C Learned Candidate",
        entry_node="seed_start",
        nodes=[
            BlueprintV2Node("seed_start", "core.start", "Seed Start", Position(-500, 0)),
            BlueprintV2Node(
                "action",
                "core.log",
                "Generated Action",
                Position(-180, 0),
                {"message": "do verified thing"},
            ),
            BlueprintV2Node(
                "success",
                "core.log",
                "Verified Success",
                Position(160, -80),
                {"message": "SELF_AUTHORED_GOAL_VERIFIED"},
            ),
            BlueprintV2Node(
                "failure",
                "core.fail",
                "Fail Closed",
                Position(160, 120),
                {"reason": "SELF_AUTHORED_POSTCONDITION_FAILED"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_seed_action", "exec", "seed_start", "success", "action", "exec_in"),
            BlueprintV2Edge("e_action_success", "exec", "action", "success", "success", "exec_in"),
            BlueprintV2Edge("e_action_failure", "exec", "action", "failure", "failure", "exec_in"),
        ],
        resources=[
            BlueprintV2Resource(
                id="window_binding",
                resource_type="window_binding",
                name="Portable target binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "window_binding:phase13c",
                    "title_match": {"mode": "exact", "value": "Portable Phase13C Target"},
                    "process_executable": "python.exe",
                    "resource_revision": "rev-1",
                },
            )
        ],
        meta={
            "contains_goal_behavior": True,
            "self_authoring_environment_seed_only": False,
            "self_authoring_draft": {
                "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
                "proposal_id": "proposal.phase13c",
                "recipe_id": "recipe.phase13c",
                "goal_id": "goal.semantic.phase13c",
                "catalog_revision": catalog_revision or _catalog_revision(),
                "seed_source_sha256": "sha256:seed-phase13c",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.phase13c",
                "composition_family": "verified_atomic_side_effect",
                "allowed_goal_intents": ["demo_action"],
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "action_affordance": {
                    "required_tags": ["input_action"],
                    "goal_parameter_bindings": {},
                    "literal_params": {},
                },
                "verification": {
                    "scene_path": "facts.done",
                    "operator": "truthy",
                    "expected": True,
                    "require_fresh": True,
                    "settle_seconds": 0.0,
                },
                "success_message": "SELF_AUTHORED_GOAL_VERIFIED",
                "failure_reason": "SELF_AUTHORED_POSTCONDITION_FAILED",
            },
        },
    ))


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _eligible(tmp_path: Path):
    source = tmp_path / "source.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        result = store.observe_terminal_receipt(source, _receipt(source, f"run-phase13c-{index}"), application_run_owner=owned_run(source, f"run-phase13c-{index}", negative=not (True))[0])
        assert result.committed is True
    evaluator = BehaviorReliabilityEvaluator(store)
    revision_id = store.evidence()[0].behavior_revision_id
    assessment = evaluator.assess_revision(
        revision_id,
        current_catalog_revision=_catalog_revision(),
        verify_source_integrity=True,
    )
    assert assessment.status == RELIABILITY_ELIGIBLE
    return source, store, evaluator, revision_id


def _request(revision_id: str, destination: Path, **kwargs) -> BehaviorPromotionRequest:
    return BehaviorPromotionRequest(
        behavior_revision_id=revision_id,
        destination_path=destination,
        explicit_promotion_requested=True,
        request_id="promotion.phase13c",
        **kwargs,
    )


def test_promotion_requires_explicit_request(tmp_path: Path) -> None:
    with pytest.raises(BehaviorPromotionError, match="EXPLICIT_REQUEST_REQUIRED"):
        BehaviorPromotionRequest(
            behavior_revision_id="behavior_revision.test",
            destination_path=tmp_path / "x.json",
        )


def test_eligible_revision_promotes_to_normal_reusable_blueprint_without_mutating_source(tmp_path: Path) -> None:
    source, _store, evaluator, revision_id = _eligible(tmp_path)
    source_before = source.read_bytes()
    destination = tmp_path / "library" / "learned.blueprint_v2.json"
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        _request(revision_id, destination),
        current_catalog_revision=_catalog_revision(),
    )

    assert source.read_bytes() == source_before
    assert destination.is_file()
    assert result.standard_definition_validation_ok is True
    assert result.standard_compile_preview_ok is True
    assert result.capability_discovery_ok is True
    payload = result.to_dict()
    assert payload["source_mutated"] is False
    assert payload["runtime_authority_copied"] is False
    assert payload["input_authority_granted"] is False
    assert payload["runner_authority_granted"] is False
    assert payload["behavior_reused"] is False

    source_project = load_blueprint_v2(source)
    promoted = load_blueprint_v2(destination)
    assert [item.to_dict() for item in promoted.nodes] == [item.to_dict() for item in source_project.nodes]
    assert [item.to_dict() for item in promoted.edges] == [item.to_dict() for item in source_project.edges]
    assert [item.to_dict() for item in promoted.resources] == [item.to_dict() for item in source_project.resources]
    assert promoted.settings == source_project.settings
    assert promoted.blueprint_interface is not None
    assert [(p.interface_port_id, p.direction, p.edge_kind) for p in promoted.blueprint_interface.ports] == [
        ("invoke", "input", "exec"),
        ("completed", "output", "exec"),
    ]
    assert [(b.interface_port_id, b.internal_node_id, b.internal_port_id) for b in promoted.blueprint_interface.bindings] == [
        ("invoke", "ic5_target", "exec_in"),
        ("completed", "success", "success"),
    ]
    assert len(promoted.project_capability_exports) == 1
    export = promoted.project_capability_exports[0]
    assert export.capability_id == result.capability_id
    assert export.metadata["schema"] == BEHAVIOR_PROMOTION_METADATA_SCHEMA
    assert export.metadata["behavior_revision_id"] == revision_id
    assert export.metadata["side_effect_policy"] == "SEND_INPUT"
    assert "learned_behavior" in export.metadata["capability_tags"]
    assert promoted.meta["behavior_promotion"]["source_mutated"] is False
    validation = validate_blueprint_definition_document(
        promoted,
        default_registry(),
        source_path=destination,
    )
    assert validation.ok, validation.errors


def test_promoted_asset_is_discoverable_by_learning_scope_without_granting_authority(tmp_path: Path) -> None:
    _source, store, evaluator, revision_id = _eligible(tmp_path)
    destination = tmp_path / "learned.blueprint_v2.json"
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        _request(revision_id, destination, capability_id="behavior.learned.phase13c"),
        current_catalog_revision=_catalog_revision(),
    )
    evidence = store.evidence()[0]
    catalog = build_capability_catalog_snapshot(default_registry(), blueprint_paths=[destination])
    query = CapabilityQuery(
        query_id="query.learned.phase13c",
        goal_id=evidence.goal_id,
        requirements=(
            CapabilityRequirement.create(
                "learned",
                required_tags=["learned_behavior", f"learning_scope:{evidence.learning_scope_id}"],
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                allowed_side_effect_policies=["SEND_INPUT"],
                require_declared_side_effect=True,
                require_runtime_mapping=True,
            ),
        ),
    )
    discovery = discover_capabilities(query, catalog)
    assert discovery.ok is True
    assert len(discovery.matches) == 1
    match = discovery.matches[0]
    assert match.capability_id == result.capability_id
    assert match.source_kind == SOURCE_PROJECT_CAPABILITY
    descriptor = next(item for item in catalog.descriptors if item.descriptor_id == match.descriptor_id)
    assert descriptor.side_effect_policy == "SEND_INPUT"
    assert descriptor.side_effect_declared is True
    assert descriptor.runtime_mapping_declared is True



def test_promoted_capability_can_be_composed_by_phase12c_and_standard_compiler(tmp_path: Path) -> None:
    _source, _store, evaluator, revision_id = _eligible(tmp_path)
    destination = tmp_path / "learned.blueprint_v2.json"
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        _request(revision_id, destination, capability_id="behavior.learned.phase13c.compile"),
        current_catalog_revision=_catalog_revision(),
    )
    catalog = build_capability_catalog_snapshot(default_registry(), blueprint_paths=[destination])
    query = CapabilityQuery(
        query_id="query.phase13c.compose",
        goal_id="goal.phase13c.compose",
        requirements=(
            CapabilityRequirement.create(
                "start",
                capability_id="core.start",
                accepted_source_kinds=["node_spec"],
            ),
            CapabilityRequirement.create(
                "learned",
                capability_id=result.capability_id,
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                allowed_side_effect_policies=["SEND_INPUT"],
            ),
        ),
    )
    proposal = propose_composition(query, catalog)
    assert proposal.ready_for_blueprint_draft is True
    draft = materialize_blueprint_draft(
        proposal,
        catalog,
        BlueprintDraftRecipe(
            recipe_id="recipe.phase13c.compose",
            project_name="Consume Learned Behavior",
            entry_requirement_id="start",
            objects=(
                BlueprintDraftObjectSpec.create("start", "start", x=0, y=0),
                BlueprintDraftObjectSpec.create("learned", "learned_instance", x=320, y=0),
            ),
            edges=(
                BlueprintDraftEdgeSpec(
                    "edge_start_learned",
                    "exec",
                    "start",
                    "success",
                    "learned",
                    "invoke",
                ),
            ),
        ),
        default_registry(),
        target_path=tmp_path / "parent.blueprint_v2.json",
    )
    assert draft.standard_validation_ok is True
    assert draft.standard_compile_preview_ok is True
    assert [item.capability_id for item in draft.project.project_capability_imports] == [result.capability_id]
    assert [item.instance_id for item in draft.project.subblueprint_instances] == ["learned_instance"]


def test_not_ready_revision_cannot_promote(tmp_path: Path) -> None:
    source = tmp_path / "source.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    store = BehaviorLearningEvidenceStore()
    assert store.observe_terminal_receipt(source, _receipt(source, "run-only-one"), application_run_owner=owned_run(source, "run-only-one", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id
    service = BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry())
    with pytest.raises(BehaviorPromotionError, match="REVISION_NOT_ELIGIBLE"):
        service.promote(
            _request(revision_id, tmp_path / "learned.json"),
            current_catalog_revision=_catalog_revision(),
        )


def test_destination_is_never_overwritten(tmp_path: Path) -> None:
    _source, _store, evaluator, revision_id = _eligible(tmp_path)
    destination = tmp_path / "exists.blueprint_v2.json"
    destination.write_text("do not overwrite", encoding="utf-8")
    service = BehaviorPromotionService(evaluator, default_registry())
    with pytest.raises(BehaviorPromotionError, match="DESTINATION_ALREADY_EXISTS"):
        service.promote(_request(revision_id, destination), current_catalog_revision=_catalog_revision())
    assert destination.read_text(encoding="utf-8") == "do not overwrite"


def test_runtime_window_handle_or_authorization_material_fails_closed(tmp_path: Path) -> None:
    project = _project()
    project.resources[0].value["hwnd"] = 123456
    source = tmp_path / "unsafe.blueprint_v2.json"
    save_blueprint_v2(project, source)
    owner, outcome = owned_run(source, "unsafe-run")
    assert outcome.receipt.runner_started is False
    assert "hwnd" in outcome.receipt.error
    store = BehaviorLearningEvidenceStore()
    observed = store.observe_terminal_receipt(source, outcome.receipt, application_run_owner=owner)
    assert observed.committed is False
    assert not store.evidence()


def test_ambiguous_success_boundary_fails_closed_instead_of_guessing(tmp_path: Path) -> None:
    project = _project()
    project.nodes.append(
        BlueprintV2Node("success2", "core.log", "Also Success", Position(160, -180), {"message": "also"})
    )
    project.edges.append(BlueprintV2Edge("e_action_success2", "exec", "action", "failure", "success2", "exec_in"))
    source = tmp_path / "ambiguous.blueprint_v2.json"
    save_blueprint_v2(project, source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        assert store.observe_terminal_receipt(source, _receipt(source, f"run-amb-{index}"), application_run_owner=owned_run(source, f"run-amb-{index}", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id
    with pytest.raises(BehaviorPromotionError, match="SUCCESS_BOUNDARY_AMBIGUOUS"):
        BehaviorPromotionService(BehaviorReliabilityEvaluator(store), default_registry()).promote(
            _request(revision_id, tmp_path / "ambiguous-promoted.json"),
            current_catalog_revision=_catalog_revision(),
        )


def test_policy_is_still_phase13b_data_and_promotion_service_does_not_lower_threshold(tmp_path: Path) -> None:
    source = tmp_path / "source.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(2):
        assert store.observe_terminal_receipt(source, _receipt(source, f"run-two-{index}"), application_run_owner=owned_run(source, f"run-two-{index}", negative=not (True))[0]).committed
    revision_id = store.evidence()[0].behavior_revision_id
    evaluator = BehaviorReliabilityEvaluator(
        store,
        policy=BehaviorReliabilityPolicy(
            policy_id="behavior.promotion.phase13c.two",
            min_verified_successes=2,
            max_verified_failures=0,
            min_success_ratio=1.0,
        ),
    )
    result = BehaviorPromotionService(evaluator, default_registry()).promote(
        _request(revision_id, tmp_path / "learned-two.json"),
        current_catalog_revision=_catalog_revision(),
    )
    assert result.policy_id == "behavior.promotion.phase13c.two"
