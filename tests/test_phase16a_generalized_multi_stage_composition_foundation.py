from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    ProjectCapabilityExport,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
from automation_studio.capability_discovery import SOURCE_NODE_SPEC, SOURCE_PROJECT_CAPABILITY
from automation_studio.generalized_multi_stage_authoring import (
    GENERALIZED_MULTI_STAGE_CONTRACT,
    SELECTION_ROLE_ATOMIC,
    SELECTION_ROLE_LEARNED_BEHAVIOR,
    SELECTION_ROLE_SUBBLUEPRINT,
    GeneralizedMultiStageAuthoringError,
    MultiStageCapabilityStage,
    MultiStageConnection,
    materialize_generalized_multi_stage_blueprint,
    plan_generalized_multi_stage_composition,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, PortSpec, RuntimeMapping
from automation_studio.project_capability_composition import canonical_port_contracts


def _registry() -> NodeRegistry:
    registry = NodeRegistry()
    registry.register(
        NodeSpec(
            spec_id="phase16.atomic_prepare",
            label="Atomic Prepare",
            category="Phase16",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[PortSpec("success", "Success", "exec", "output", "exec")],
            capabilities=["phase16_prepare", "atomic"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    registry.register(
        NodeSpec(
            spec_id="phase16.child_body",
            label="Child Body",
            category="Phase16",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[PortSpec("success", "Success", "exec", "output", "exec")],
            capabilities=["phase16_child_body"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    return registry


def _saved_capability(
    path: Path,
    registry: NodeRegistry,
    *,
    capability_id: str,
    capability_tags: list[str],
    learned: bool,
) -> None:
    interface = BlueprintInterfaceDefinition(
        interface_id=f"interface.{capability_id.replace('.', '_')}",
        definition_document_id=f"definition.{capability_id.replace('.', '_')}",
        revision_or_hash=f"sha256:{capability_id}:interface:v1",
        ports=[
            BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
        ],
        bindings=[
            BlueprintInterfaceBinding("start", "body", "exec_in"),
            BlueprintInterfaceBinding("completed", "body", "success"),
        ],
    )
    export = ProjectCapabilityExport(
        capability_id=capability_id,
        interface_id=interface.interface_id,
        interface_revision_or_hash=interface.revision_or_hash,
        capability_revision_or_hash=f"sha256:{capability_id}:v1",
        display_name=capability_id,
        description="Phase16 reusable capability",
        port_contracts=canonical_port_contracts(interface),
        metadata={
            "capability_tags": capability_tags,
            "role_tags": ["logic"],
            "side_effect_policy": "OBSERVE",
        },
    )
    project = BlueprintV2Project(
        name=capability_id,
        entry_node="",
        nodes=[BlueprintV2Node(id="body", spec="phase16.child_body", params={})],
        blueprint_interface=interface,
        project_capability_exports=[export],
        meta=(
            {
                "behavior_promotion": {
                    "schema": "behavior_promotion_metadata_v0_1",
                    "contract": "test_phase16_learned_provenance",
                }
            }
            if learned
            else {}
        ),
    )
    save_blueprint_v2(project, path)


def _three_stage_plan(tmp_path: Path):
    registry = _registry()
    learned = tmp_path / "learned.blueprint_v2.json"
    sub = tmp_path / "sub.blueprint_v2.json"
    _saved_capability(
        learned,
        registry,
        capability_id="capability.phase16_learned",
        capability_tags=["phase16_learned", "reusable"],
        learned=True,
    )
    _saved_capability(
        sub,
        registry,
        capability_id="capability.phase16_sub",
        capability_tags=["phase16_sub", "reusable"],
        learned=False,
    )
    stages = (
        MultiStageCapabilityStage.create(
            "prepare",
            object_id="prepare_atomic",
            capability_id="phase16.atomic_prepare",
            accepted_source_kinds=[SOURCE_NODE_SPEC],
            required_input_signatures=["input:exec:exec"],
            required_output_signatures=["output:exec:exec"],
            require_runtime_mapping=True,
            x=0,
        ),
        MultiStageCapabilityStage.create(
            "learned",
            object_id="learned_child",
            capability_id="capability.phase16_learned",
            accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
            required_input_signatures=["input:exec:exec"],
            required_output_signatures=["output:exec:exec"],
            allowed_side_effect_policies=["OBSERVE"],
            require_declared_side_effect=True,
            require_runtime_mapping=True,
            x=320,
        ),
        MultiStageCapabilityStage.create(
            "sub",
            object_id="sub_child",
            capability_id="capability.phase16_sub",
            accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
            required_input_signatures=["input:exec:exec"],
            required_output_signatures=["output:exec:exec"],
            allowed_side_effect_policies=["OBSERVE"],
            require_declared_side_effect=True,
            require_runtime_mapping=True,
            x=640,
        ),
    )
    connections = (
        MultiStageConnection("edge_prepare_learned", "exec", "prepare", "success", "learned", "start"),
        MultiStageConnection("edge_learned_sub", "exec", "learned", "completed", "sub", "start"),
    )
    plan = plan_generalized_multi_stage_composition(
        "goal.phase16.multi",
        registry,
        project_name="Phase16 Multi Stage",
        entry_stage_id="prepare",
        stages=stages,
        connections=connections,
        capability_blueprint_paths=[learned, sub],
    )
    return registry, plan, learned, sub


def test_phase16a_composes_atomic_learned_and_subblueprint_into_normal_saved_blueprint(tmp_path: Path) -> None:
    registry, plan, learned, sub = _three_stage_plan(tmp_path)
    assert plan.ready_for_materialization is True
    assert plan.gaps == ()
    assert {item.stage_id: item.selection_role for item in plan.selections} == {
        "prepare": SELECTION_ROLE_ATOMIC,
        "learned": SELECTION_ROLE_LEARNED_BEHAVIOR,
        "sub": SELECTION_ROLE_SUBBLUEPRINT,
    }
    assert {Path(item.source_path) for item in plan.selections if item.source_path} == {
        learned.resolve(), sub.resolve()
    }

    target = tmp_path / "composed.blueprint_v2.json"
    result = materialize_generalized_multi_stage_blueprint(plan, registry, target_path=target)
    assert result.contract == GENERALIZED_MULTI_STAGE_CONTRACT
    assert result.saved_path == target.resolve(strict=False)
    assert result.draft.standard_validation_ok is True
    assert result.draft.standard_compile_preview_ok is True

    saved = load_blueprint_v2(target)
    assert [node.spec for node in saved.nodes] == ["phase16.atomic_prepare"]
    assert [item.instance_id for item in saved.subblueprint_instances] == ["learned_child", "sub_child"]
    assert [item.capability_id for item in saved.project_capability_imports] == [
        "capability.phase16_learned",
        "capability.phase16_sub",
    ]
    plan_preview = compile_blueprint_authoring_preview(saved, registry, source_path=target)
    assert len(plan_preview.nodes) == 3
    assert plan_preview.meta["canonical_hierarchical_unique_runner"] is True
    meta = saved.meta["generalized_multi_stage_authoring"]
    assert meta["runtime_authority"] is False
    assert meta["input_authority"] is False
    assert meta["selection_roles"]["learned"] == SELECTION_ROLE_LEARNED_BEHAVIOR


def test_phase16a_missing_stage_is_typed_capability_gap_and_never_materializes(tmp_path: Path) -> None:
    registry = _registry()
    plan = plan_generalized_multi_stage_composition(
        "goal.phase16.gap",
        registry,
        project_name="Gap",
        entry_stage_id="missing",
        stages=(
            MultiStageCapabilityStage.create(
                "missing",
                object_id="missing_obj",
                capability_id="capability.does_not_exist",
            ),
        ),
    )
    assert plan.ready_for_materialization is False
    assert plan.gaps[0].code == "CAPABILITY_GAP_NO_TYPED_MATCH"
    target = tmp_path / "must_not_exist.blueprint_v2.json"
    with pytest.raises(GeneralizedMultiStageAuthoringError) as exc:
        materialize_generalized_multi_stage_blueprint(plan, registry, target_path=target)
    assert exc.value.code == "MULTI_STAGE_PLAN_HAS_CAPABILITY_GAPS"
    assert target.exists() is False


def test_phase16a_invalid_connection_becomes_typed_gap_before_blueprint_mutation(tmp_path: Path) -> None:
    registry, base, learned, sub = _three_stage_plan(tmp_path)
    plan = plan_generalized_multi_stage_composition(
        base.goal_id,
        registry,
        project_name=base.project_name,
        entry_stage_id=base.entry_stage_id,
        stages=base.stages,
        connections=(
            MultiStageConnection("bad_port", "exec", "prepare", "invented", "learned", "start"),
        ),
        capability_blueprint_paths=[learned, sub],
    )
    assert plan.ready_for_materialization is False
    assert [gap.code for gap in plan.gaps] == [
        "CAPABILITY_GAP_CONNECTION_SOURCE_PORT_MISSING",
        "CAPABILITY_GAP_REQUIRED_INPUT_UNBOUND",
    ]
    assert plan.to_dict()["runtime_plan_generated"] is False
    assert plan.to_dict()["runner_created"] is False



def test_phase16a_required_non_exec_input_must_be_bound_before_materialization(tmp_path: Path) -> None:
    registry = _registry()
    registry.register(
        NodeSpec(
            spec_id="phase16.needs_context",
            label="Needs Context",
            category="Phase16",
            inputs=[
                PortSpec("exec_in", "Exec", "exec", "input", "exec", required=True),
                PortSpec("context", "Context", "phase16_context", "input", "data", required=True),
            ],
            outputs=[PortSpec("success", "Success", "exec", "output", "exec")],
            capabilities=["phase16_context_required"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    plan = plan_generalized_multi_stage_composition(
        "goal.phase16.required_input",
        registry,
        project_name="Required Input Closure",
        entry_stage_id="prepare",
        stages=(
            MultiStageCapabilityStage.create(
                "prepare", object_id="prepare_node", capability_id="phase16.atomic_prepare"
            ),
            MultiStageCapabilityStage.create(
                "middle", object_id="middle_node", capability_id="phase16.needs_context"
            ),
            MultiStageCapabilityStage.create(
                "finish", object_id="finish_node", capability_id="phase16.atomic_prepare"
            ),
        ),
        connections=(
            MultiStageConnection("edge_prepare_middle", "exec", "prepare", "success", "middle", "exec_in"),
            MultiStageConnection("edge_middle_finish", "exec", "middle", "success", "finish", "exec_in"),
        ),
    )
    assert plan.ready_for_materialization is False
    assert [gap.code for gap in plan.gaps] == ["CAPABILITY_GAP_REQUIRED_INPUT_UNBOUND"]
    assert "middle.context" in plan.gaps[0].detail
    target = tmp_path / "must_not_materialize_required_input_gap.blueprint_v2.json"
    with pytest.raises(GeneralizedMultiStageAuthoringError):
        materialize_generalized_multi_stage_blueprint(plan, registry, target_path=target)
    assert target.exists() is False

def test_phase16a_plan_identity_is_deterministic_for_same_catalog_and_typed_structure(tmp_path: Path) -> None:
    registry, first, learned, sub = _three_stage_plan(tmp_path)
    second = plan_generalized_multi_stage_composition(
        first.goal_id,
        registry,
        project_name=first.project_name,
        entry_stage_id=first.entry_stage_id,
        stages=first.stages,
        connections=first.connections,
        capability_blueprint_paths=[learned, sub],
    )
    assert first.plan_id == second.plan_id
    assert first.catalog.catalog_revision == second.catalog.catalog_revision
    assert first.proposal.to_dict() == second.proposal.to_dict()


def test_phase16a_reusable_saved_capability_wins_equal_tag_match_without_inventing_new_capability(tmp_path: Path) -> None:
    registry = _registry()
    reusable = tmp_path / "reusable.blueprint_v2.json"
    _saved_capability(
        reusable,
        registry,
        capability_id="capability.preferred_reuse",
        capability_tags=["phase16_prepare", "atomic", "reusable"],
        learned=False,
    )
    plan = plan_generalized_multi_stage_composition(
        "goal.phase16.preference",
        registry,
        project_name="Preference",
        entry_stage_id="stage",
        stages=(
            MultiStageCapabilityStage.create(
                "stage",
                object_id="stage_obj",
                required_tags=["phase16_prepare"],
                accepted_source_kinds=[SOURCE_NODE_SPEC, SOURCE_PROJECT_CAPABILITY],
                required_input_signatures=["input:exec:exec"],
                required_output_signatures=["output:exec:exec"],
                require_runtime_mapping=True,
            ),
        ),
        capability_blueprint_paths=[reusable],
    )
    assert plan.ready_for_materialization is True
    assert plan.selections[0].source_kind == SOURCE_PROJECT_CAPABILITY
    assert plan.selections[0].selection_role == SELECTION_ROLE_SUBBLUEPRINT


def test_phase16a_module_has_no_runtime_runner_input_provider_or_shell_authority_imports() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "generalized_multi_stage_authoring.py"
    ).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "CanonicalProductRunService",
        "generic_input_product",
        "supervised_desktop_io",
        "InputOwnership",
        "goal_model_provider_host",
        "subprocess",
        "os.system",
        "StrategyMemory",
    )
    assert all(token not in source for token in forbidden)
