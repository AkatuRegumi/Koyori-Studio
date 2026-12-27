from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_draft_authoring import (
    BLUEPRINT_DRAFT_AUTHORING_CONTRACT,
    BlueprintDraftAuthoringError,
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    materialize_blueprint_draft,
    save_materialized_blueprint_draft,
)
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    ProjectCapabilityExport,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityQuery,
    CapabilityRequirement,
    build_capability_catalog_snapshot,
    propose_composition,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, ParamSpec, PortSpec, RuntimeMapping
from automation_studio.project_capability_composition import canonical_port_contracts
from automation_studio.project_editing_identity import has_explicit_project_editing_identity
from automation_studio.ui_qt.documents.manager import DocumentManager


def _registry() -> NodeRegistry:
    registry = NodeRegistry()
    registry.register(
        NodeSpec(
            spec_id="utility.observe_text",
            label="Observe Text",
            category="Perception",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[
                PortSpec("success", "Success", "exec", "output", "exec"),
                PortSpec("text", "Text", "string", "output", "data"),
            ],
            params=[
                ParamSpec("prefix", "Prefix", "string", default=""),
                ParamSpec("attempts", "Attempts", "int", default=1, min_value=1, max_value=4),
                ParamSpec("mode", "Mode", "choice", default="plain", choices=["plain", "compact"]),
            ],
            capabilities=["observe_text", "text_source"],
            role_tags=["perception"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    registry.register(
        NodeSpec(
            spec_id="utility.consume_text",
            label="Consume Text",
            category="Logic",
            inputs=[
                PortSpec("exec_in", "Exec", "exec", "input", "exec"),
                PortSpec("text", "Text", "string", "input", "data", required=True),
            ],
            outputs=[
                PortSpec("success", "Success", "exec", "output", "exec"),
                PortSpec("text", "Text", "string", "output", "data"),
            ],
            capabilities=["consume_text"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    return registry


def _saved_capability(path: Path, registry: NodeRegistry) -> BlueprintV2Project:
    interface = BlueprintInterfaceDefinition(
        interface_id="interface.text_echo",
        definition_document_id="definition.text_echo",
        revision_or_hash="sha256:text-echo-v1",
        ports=[
            BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
            BlueprintInterfacePort("text", "Text", "input", "data", "string", required=True),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
            BlueprintInterfacePort("result", "Result", "output", "data", "string"),
        ],
        bindings=[
            BlueprintInterfaceBinding("start", "consume", "exec_in"),
            BlueprintInterfaceBinding("text", "consume", "text"),
            BlueprintInterfaceBinding("completed", "consume", "success"),
            BlueprintInterfaceBinding("result", "consume", "text"),
        ],
    )
    export = ProjectCapabilityExport(
        capability_id="capability.text_echo",
        interface_id=interface.interface_id,
        interface_revision_or_hash=interface.revision_or_hash,
        capability_revision_or_hash="sha256:cap-text-echo-v1",
        display_name="Text Echo",
        description="Reusable saved text capability.",
        port_contracts=canonical_port_contracts(interface),
        metadata={
            "capability_tags": ["text", "echo", "reusable"],
            "role_tags": ["logic"],
            "side_effect_policy": "OBSERVE",
        },
    )
    project = BlueprintV2Project(
        name="Text Echo Capability",
        entry_node="",
        nodes=[BlueprintV2Node(id="consume", spec="utility.consume_text", params={})],
        blueprint_interface=interface,
        project_capability_exports=[export],
    )
    save_blueprint_v2(project, path)
    return project


def _proposal(tmp_path: Path):
    registry = _registry()
    child_path = tmp_path / "text_echo.blueprint_v2.json"
    _saved_capability(child_path, registry)
    catalog = build_capability_catalog_snapshot(registry, blueprint_paths=[child_path])
    query = CapabilityQuery(
        query_id="query.phase12c",
        goal_id="goal.phase12c",
        requirements=(
            CapabilityRequirement.create(
                "source",
                capability_id="utility.observe_text",
                accepted_source_kinds=[SOURCE_NODE_SPEC],
            ),
            CapabilityRequirement.create(
                "echo",
                capability_id="capability.text_echo",
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                allowed_side_effect_policies=["OBSERVE"],
            ),
        ),
    )
    return registry, catalog, query, propose_composition(query, catalog), child_path


def _recipe(*, attempts: int = 2, mode: str = "compact") -> BlueprintDraftRecipe:
    return BlueprintDraftRecipe(
        recipe_id="recipe.phase12c",
        project_name="Generated Text Flow",
        entry_requirement_id="source",
        objects=(
            BlueprintDraftObjectSpec.create(
                "source",
                "source_node",
                params={"prefix": "hello", "attempts": attempts, "mode": mode},
                x=0,
                y=0,
            ),
            BlueprintDraftObjectSpec.create(
                "echo",
                "echo_child",
                x=320,
                y=0,
            ),
        ),
        edges=(
            BlueprintDraftEdgeSpec(
                "edge_exec",
                "exec",
                "source",
                "success",
                "echo",
                "start",
            ),
            BlueprintDraftEdgeSpec(
                "edge_data",
                "data",
                "source",
                "text",
                "echo",
                "text",
            ),
        ),
    )


def test_phase12c_materializes_existing_blueprint_model_and_standard_compiler(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    target = tmp_path / "generated.blueprint_v2.json"
    draft = materialize_blueprint_draft(
        proposal,
        catalog,
        _recipe(),
        registry,
        target_path=target,
    )

    assert isinstance(draft.project, BlueprintV2Project)
    assert draft.contract == BLUEPRINT_DRAFT_AUTHORING_CONTRACT
    assert draft.standard_validation_ok is True
    assert draft.standard_compile_preview_ok is True
    assert draft.compile_preview_runtime_node_count == 2
    assert [node.id for node in draft.project.nodes] == ["source_node"]
    assert [item.instance_id for item in draft.project.subblueprint_instances] == ["echo_child"]
    assert [item.capability_id for item in draft.project.project_capability_imports] == [
        "capability.text_echo"
    ]
    assert draft.project.entry_node == "source_node"
    assert {(edge.kind, edge.src_node, edge.dst_node) for edge in draft.project.edges} == {
        ("exec", "source_node", "echo_child"),
        ("data", "source_node", "echo_child"),
    }
    payload = draft.to_dict()
    assert payload["normal_blueprint_v2_project"] is True
    assert payload["runner_created"] is False
    assert payload["dispatch_authority"] is False
    assert payload["input_authority"] is False
    assert payload["side_effect_policy_granted"] is False
    assert payload["new_nodespec_created"] is False
    assert has_explicit_project_editing_identity(draft.project) is True


def test_phase12c_save_reopen_uses_normal_serializer_and_standard_compile(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    target = tmp_path / "generated.blueprint_v2.json"
    draft = materialize_blueprint_draft(proposal, catalog, _recipe(), registry, target_path=target)
    saved = save_materialized_blueprint_draft(draft, registry)

    assert saved == target.resolve(strict=False)
    assert draft.saved is True
    assert draft.to_dict()["saved"] is True
    reopened = load_blueprint_v2(saved)
    assert reopened.to_dict() == draft.project.to_dict()
    assert validate_blueprint_v2(reopened, registry, source_path=saved).ok is True
    plan = compile_blueprint_authoring_preview(reopened, registry, source_path=saved)
    assert len(plan.nodes) == 2
    assert plan.meta["canonical_hierarchical_unique_runner"] is True



def test_phase12c_machine_materialization_never_overwrites_existing_blueprint(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    target = tmp_path / "existing.blueprint_v2.json"
    save_blueprint_v2(
        BlueprintV2Project(
            name="Existing",
            entry_node="source",
            nodes=[BlueprintV2Node(id="source", spec="utility.observe_text", params={})],
        ),
        target,
    )
    with pytest.raises(BlueprintDraftAuthoringError) as exc:
        materialize_blueprint_draft(
            proposal, catalog, _recipe(), registry, target_path=target
        )
    assert exc.value.code == "BLUEPRINT_DRAFT_TARGET_ALREADY_EXISTS"
    assert load_blueprint_v2(target).name == "Existing"

def test_phase12c_machine_draft_can_enter_existing_blueprint_document_manager(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    draft = materialize_blueprint_draft(
        proposal,
        catalog,
        _recipe(),
        registry,
        target_path=tmp_path / "generated.blueprint_v2.json",
    )
    manager = DocumentManager()
    document = manager.add_document(draft.project, dirty=True)

    assert document.project is draft.project
    assert document.dirty is True
    assert manager.active_document.document_id == document.document_id
    assert document.authoring_status in {"DIRTY", "EDITED", "UNSAVED", "STALE", "VALID"}


def test_phase12c_standard_validator_strictly_checks_param_type_choice_and_range() -> None:
    registry = _registry()
    project = BlueprintV2Project(
        name="Bad Params",
        entry_node="source",
        nodes=[
            BlueprintV2Node(
                id="source",
                spec="utility.observe_text",
                params={"prefix": 7, "attempts": 99, "mode": "invented"},
            )
        ],
    )
    result = validate_blueprint_v2(project, registry)
    text = "\n".join(result.errors)
    assert result.ok is False
    assert "PARAM_TYPE_MISMATCH" in text
    assert "PARAM_VALUE_ABOVE_MAX" in text
    assert "PARAM_CHOICE_INVALID" in text


@pytest.mark.parametrize(
    ("attempts", "mode", "expected"),
    [
        (0, "compact", "PARAM_VALUE_BELOW_MIN"),
        (2, "not-a-mode", "PARAM_CHOICE_INVALID"),
    ],
)
def test_phase12c_untrusted_recipe_param_violation_fails_before_save(
    tmp_path: Path,
    attempts: int,
    mode: str,
    expected: str,
) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    target = tmp_path / "must_not_exist.blueprint_v2.json"
    with pytest.raises(BlueprintDraftAuthoringError) as exc:
        materialize_blueprint_draft(
            proposal,
            catalog,
            _recipe(attempts=attempts, mode=mode),
            registry,
            target_path=target,
        )
    assert exc.value.code == "BLUEPRINT_DRAFT_PARAM_INVALID"
    assert expected in str(exc.value)
    assert target.exists() is False


def test_phase12c_recipe_cannot_use_unselected_capability_or_unknown_port(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, _child_path = _proposal(tmp_path)
    extra = BlueprintDraftRecipe(
        recipe_id="recipe.extra",
        project_name="Invalid",
        entry_requirement_id="source",
        objects=(
            BlueprintDraftObjectSpec.create("source", "source_node"),
            BlueprintDraftObjectSpec.create("echo", "echo_child"),
            BlueprintDraftObjectSpec.create("invented", "invented_node"),
        ),
    )
    with pytest.raises(BlueprintDraftAuthoringError) as exc:
        materialize_blueprint_draft(
            proposal,
            catalog,
            extra,
            registry,
            target_path=tmp_path / "bad.blueprint_v2.json",
        )
    assert exc.value.code == "BLUEPRINT_DRAFT_SELECTION_SET_MISMATCH"

    bad_port = BlueprintDraftRecipe(
        recipe_id="recipe.badport",
        project_name="Invalid Port",
        entry_requirement_id="source",
        objects=(
            BlueprintDraftObjectSpec.create("source", "source_node"),
            BlueprintDraftObjectSpec.create("echo", "echo_child"),
        ),
        edges=(
            BlueprintDraftEdgeSpec(
                "edge_invalid",
                "data",
                "source",
                "does_not_exist",
                "echo",
                "text",
            ),
        ),
    )
    with pytest.raises(BlueprintDraftAuthoringError) as exc2:
        materialize_blueprint_draft(
            proposal,
            catalog,
            bad_port,
            registry,
            target_path=tmp_path / "bad2.blueprint_v2.json",
        )
    assert exc2.value.code == "BLUEPRINT_DRAFT_SOURCE_PORT_UNKNOWN"


def test_phase12c_saved_capability_revision_change_fails_closed(tmp_path: Path) -> None:
    registry, catalog, _query, proposal, child_path = _proposal(tmp_path)
    child = load_blueprint_v2(child_path)
    child.project_capability_exports[0].capability_revision_or_hash = "sha256:changed"
    save_blueprint_v2(child, child_path)

    with pytest.raises(BlueprintDraftAuthoringError) as exc:
        materialize_blueprint_draft(
            proposal,
            catalog,
            _recipe(),
            registry,
            target_path=tmp_path / "stale.blueprint_v2.json",
        )
    assert exc.value.code == "BLUEPRINT_DRAFT_CAPABILITY_REVISION_CHANGED"


def test_phase12c_materializer_has_no_runner_input_or_model_authority_imports() -> None:
    source = (
        Path(__file__).resolve().parents[1] / "automation_studio" / "blueprint_draft_authoring.py"
    ).read_text(encoding="utf-8")
    forbidden_imports = [
        "from automation_studio.runtime_plan.runner",
        "import automation_studio.runtime_plan.runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "generic_input_product",
        "InputOwnership",
        "StrategyMemory",
        "subprocess",
        "os.system",
    ]
    assert all(token not in source for token in forbidden_imports)
