from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    ProjectCapabilityExport,
    save_blueprint_v2,
)
from automation_studio.capability_discovery import (
    CAPABILITY_DISCOVERY_CONTRACT,
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityDiscoveryError,
    CapabilityQuery,
    CapabilityRequirement,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, ParamSpec, PortSpec, RuntimeMapping
from automation_studio.project_capability_composition import canonical_port_contracts


def _registry() -> NodeRegistry:
    registry = NodeRegistry()
    registry.register(
        NodeSpec(
            spec_id="utility.observe_text",
            label="Observe Text",
            category="Perception",
            description="Read one text value without side effects.",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[
                PortSpec("success", "Success", "exec", "output", "exec"),
                PortSpec("text", "Text", "string", "output", "data"),
            ],
            params=[ParamSpec("prefix", "Prefix", "string", default="")],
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
        nodes=[
            BlueprintV2Node(
                id="consume",
                spec="utility.consume_text",
                title="Consume",
                params={},
            )
        ],
        blueprint_interface=interface,
        project_capability_exports=[export],
    )
    save_blueprint_v2(project, path)
    return project


def test_phase12b_catalog_is_immutable_deterministic_and_reads_only_declared_sources(tmp_path: Path) -> None:
    registry = _registry()
    child_path = tmp_path / "text_echo.blueprint_v2.json"
    _saved_capability(child_path, registry)

    first = build_capability_catalog_snapshot(registry, blueprint_paths=[child_path])
    second = build_capability_catalog_snapshot(registry, blueprint_paths=[child_path])

    assert first.contract == CAPABILITY_DISCOVERY_CONTRACT
    assert first.catalog_revision == second.catalog_revision
    assert first.to_dict() == second.to_dict()
    assert first.to_dict()["blueprint_mutated"] is False
    assert first.to_dict()["runtime_plan_generated"] is False
    assert first.to_dict()["dispatch_authority"] is False
    assert {item.source_kind for item in first.descriptors} == {
        SOURCE_NODE_SPEC,
        SOURCE_PROJECT_CAPABILITY,
    }
    with pytest.raises(FrozenInstanceError):
        first.catalog_revision = "changed"  # type: ignore[misc]


def test_phase12b_nodespec_discovery_uses_exact_capability_tags_and_port_contracts() -> None:
    catalog = build_capability_catalog_snapshot(_registry())
    query = CapabilityQuery(
        query_id="query.observe",
        goal_id="goal.observe",
        requirements=(
            CapabilityRequirement.create(
                "observe",
                capability_id="utility.observe_text",
                required_tags=["observe_text", "perception"],
                accepted_source_kinds=[SOURCE_NODE_SPEC],
                required_input_signatures=["input:exec:exec"],
                required_output_signatures=["output:data:string"],
                require_runtime_mapping=True,
            ),
        ),
    )

    result = discover_capabilities(query, catalog)
    matches = result.matches_for("observe")
    assert result.ok is True
    assert len(matches) == 1
    assert matches[0].capability_id == "utility.observe_text"
    assert "exact_capability_id" in matches[0].reasons
    assert "required_tags" in matches[0].reasons
    assert "output_contracts" in matches[0].reasons


def test_phase12b_saved_blueprint_capability_exposes_typed_side_effect_and_exact_interface(tmp_path: Path) -> None:
    registry = _registry()
    child_path = tmp_path / "text_echo.blueprint_v2.json"
    _saved_capability(child_path, registry)
    catalog = build_capability_catalog_snapshot(registry, blueprint_paths=[child_path])

    query = CapabilityQuery(
        query_id="query.echo",
        goal_id="goal.echo",
        requirements=(
            CapabilityRequirement.create(
                "echo",
                capability_id="capability.text_echo",
                required_tags=["echo", "reusable"],
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                required_input_signatures=["input:data:string", "input:exec:exec"],
                required_output_signatures=["output:data:string", "output:exec:exec"],
                allowed_side_effect_policies=["OBSERVE"],
                require_declared_side_effect=True,
                require_runtime_mapping=True,
            ),
        ),
    )
    result = discover_capabilities(query, catalog)
    matches = result.matches_for("echo")
    assert result.ok is True
    assert len(matches) == 1
    descriptor = next(item for item in catalog.descriptors if item.descriptor_id == matches[0].descriptor_id)
    assert descriptor.side_effect_policy == "OBSERVE"
    assert descriptor.side_effect_declared is True
    assert {port.contract_id for port in descriptor.ports if port.contract_id} == {
        "as.contract.exec.exec.v1",
        "as.contract.data.string.v1",
    }


def test_phase12b_does_not_infer_nodespec_side_effect_authority() -> None:
    catalog = build_capability_catalog_snapshot(_registry())
    query = CapabilityQuery(
        query_id="query.side-effect",
        goal_id="goal.side-effect",
        requirements=(
            CapabilityRequirement.create(
                "observe",
                capability_id="utility.observe_text",
                allowed_side_effect_policies=["OBSERVE"],
                require_declared_side_effect=True,
            ),
        ),
    )
    result = discover_capabilities(query, catalog)
    assert result.ok is False
    assert result.gaps[0].code == "CAPABILITY_GAP_NO_TYPED_MATCH"


def test_phase12b_capability_gap_is_explicit_and_never_invents_missing_ability() -> None:
    catalog = build_capability_catalog_snapshot(_registry())
    query = CapabilityQuery(
        query_id="query.missing",
        goal_id="goal.missing",
        requirements=(
            CapabilityRequirement.create(
                "missing",
                capability_id="system.teleport_anywhere",
            ),
        ),
    )
    result = discover_capabilities(query, catalog)
    proposal = propose_composition(query, catalog, result)
    assert result.ok is False
    assert proposal.ready_for_blueprint_draft is False
    assert proposal.selections == ()
    assert proposal.gaps[0].code == "CAPABILITY_GAP_NO_TYPED_MATCH"
    assert proposal.to_dict()["runtime_plan_generated"] is False
    assert proposal.to_dict()["dispatch_authority"] is False
    assert proposal.to_dict()["side_effect_policy_granted"] is False


def test_phase12b_composition_proposal_is_deterministic_reference_only(tmp_path: Path) -> None:
    registry = _registry()
    child_path = tmp_path / "text_echo.blueprint_v2.json"
    original = _saved_capability(child_path, registry).to_dict()
    catalog = build_capability_catalog_snapshot(registry, blueprint_paths=[child_path])
    query = CapabilityQuery(
        query_id="query.compose",
        goal_id="goal.compose",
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

    first = propose_composition(query, catalog)
    second = propose_composition(query, catalog)
    assert first.ready_for_blueprint_draft is True
    assert first.proposal_id == second.proposal_id
    assert [item.requirement_id for item in first.selections] == ["source", "echo"]
    payload = first.to_dict()
    assert payload["blueprint_mutated"] is False
    assert payload["blueprint_document_generated"] is False
    assert payload["runtime_plan_generated"] is False
    assert payload["runner_created"] is False
    assert payload["input_authority"] is False
    assert payload["strategy_memory_write"] is False
    # Re-load proves proposal generation did not mutate the Saved Blueprint asset.
    from automation_studio.blueprint_v2 import load_blueprint_v2
    assert load_blueprint_v2(child_path).to_dict() == original


def test_phase12b_catalog_fails_closed_on_invalid_saved_blueprint(tmp_path: Path) -> None:
    registry = _registry()
    broken = BlueprintV2Project(
        name="Broken",
        entry_node="missing",
        nodes=[],
    )
    path = tmp_path / "broken.blueprint_v2.json"
    save_blueprint_v2(broken, path)
    with pytest.raises(CapabilityDiscoveryError) as exc:
        build_capability_catalog_snapshot(registry, blueprint_paths=[path])
    assert "CAPABILITY_BLUEPRINT_INVALID" in str(exc.value)


def test_phase12b_contract_module_has_no_runtime_or_qt_execution_imports() -> None:
    source = (Path(__file__).resolve().parents[1] / "automation_studio" / "capability_discovery.py").read_text(encoding="utf-8")
    forbidden = [
        "runtime_plan.runner",
        "runtime_plan.compiler",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "ui_qt.main_window",
        "InputOwnership",
        "generic_input_product",
        "StrategyMemory",
    ]
    assert all(token not in source for token in forbidden)
