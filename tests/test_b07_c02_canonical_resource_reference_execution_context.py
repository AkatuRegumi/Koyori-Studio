from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_authoring_query import (
    query_blueprint_authoring_capabilities,
)
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    save_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_COMPILE,
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION,
    EXECUTION_CONTEXT_SELF_CHECK,
    default_registry,
    runtime_plan_execution_context_requirements,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan


_C02_RESOURCE_SPECS = (
    "resource.region",
    "resource.template_image",
    "resource.capture_source",
    "resource.capture_transport",
    "resource.output_transport",
    "resource.supervised_desktop_io_policy",
)

_EXPECTED_RESOURCE_PORT_TYPES = {
    "resource.region": ("region", "region"),
    "resource.template_image": ("template", "template_image"),
    "resource.capture_source": ("capture_source", "capture_source"),
    "resource.capture_transport": ("capture_transport", "capture_transport"),
    "resource.output_transport": ("output_transport", "output_transport"),
    "resource.supervised_desktop_io_policy": (
        "supervised_desktop_io_policy",
        "supervised_desktop_io_policy",
    ),
}

_CHILD_DOCUMENT_ID = "definition.b07.c02.passive_resources"
_CHILD_REVISION = "sha256:b07-c02-passive-resources-v1"


def _resource_child() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 C02 Passive Resource Child",
        entry_node="entry",
        nodes=[
            BlueprintV2Node(
                "entry",
                "core.log",
                params={"message": "C02 child entered"},
            ),
            BlueprintV2Node(
                "region",
                "resource.region",
                params={
                    "x": 11,
                    "y": 22,
                    "width": 90,
                    "height": 30,
                    "space": "screen",
                },
            ),
            BlueprintV2Node(
                "template",
                "resource.template_image",
                params={
                    "path": "c02-template.png",
                    "name": "c02-template",
                    "threshold": 0.87,
                },
            ),
            BlueprintV2Node(
                "capture_source",
                "resource.capture_source",
                params={"source": "screen"},
            ),
            BlueprintV2Node(
                "capture_transport",
                "resource.capture_transport",
            ),
            BlueprintV2Node(
                "output_transport",
                "resource.output_transport",
            ),
            BlueprintV2Node(
                "supervised_policy",
                "resource.supervised_desktop_io_policy",
            ),
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id="b07_c02_resource_child",
            definition_document_id=_CHILD_DOCUMENT_ID,
            revision_or_hash=_CHILD_REVISION,
            ports=[
                BlueprintInterfacePort(
                    "start",
                    "Start",
                    "input",
                    "exec",
                    "exec",
                    required=True,
                ),
                BlueprintInterfacePort(
                    "success",
                    "Success",
                    "output",
                    "exec",
                    "exec",
                ),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "entry", "exec_in"),
                BlueprintInterfaceBinding("success", "entry", "success"),
            ],
        ),
    )


def _resource_parent() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="B07 C02 Resource Parent",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node(
                "done",
                "core.log",
                params={"message": "C02 parent done"},
            ),
        ],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="child_definition",
                path="c02_resource_child.blueprint_v2.json",
                alias="C02 Resource Child",
            ),
        ],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="child",
                definition_ref="child_definition",
                resolved_definition_document_id=_CHILD_DOCUMENT_ID,
                pinned_interface_revision_or_hash=_CHILD_REVISION,
            ),
        ],
        edges=[
            BlueprintV2Edge(
                "start_child",
                "exec",
                "start",
                "success",
                "child",
                "start",
            ),
            BlueprintV2Edge(
                "child_done",
                "exec",
                "child",
                "success",
                "done",
                "exec_in",
            ),
        ],
    )


def _save_hierarchy(tmp_path: Path) -> Path:
    child_path = tmp_path / "c02_resource_child.blueprint_v2.json"
    parent_path = tmp_path / "c02_resource_parent.blueprint_v2.json"
    save_blueprint_v2(_resource_child(), child_path)
    save_blueprint_v2(_resource_parent(), parent_path)
    return parent_path


def test_c02_b06_query_classifies_passive_resources_without_host_requirements() -> None:
    manifest = query_blueprint_authoring_capabilities(
        default_registry(),
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
        spec_ids=_C02_RESOURCE_SPECS,
        limit=64,
    )
    by_id = {item["spec_id"]: item for item in manifest["candidates"]}

    assert set(by_id) == set(_C02_RESOURCE_SPECS)
    for spec_id in _C02_RESOURCE_SPECS:
        assessment = by_id[spec_id]["context_assessment"]
        assert assessment["status"] == "supported", spec_id
        assert assessment["admissible"] is True, spec_id
        assert assessment["required_host_capabilities"] == [], spec_id
        assert assessment["missing_host_capabilities"] == [], spec_id


def test_c02_resource_facts_are_passive_and_keep_typed_ports() -> None:
    registry = default_registry()

    for spec_id in _C02_RESOURCE_SPECS:
        spec = registry.get(spec_id)
        compatibility = spec.execution_compatibility

        assert "resource_node" in spec.capabilities
        assert "not_runtime_node" in spec.capabilities
        assert spec.runtime is None

        output_name, output_type = _EXPECTED_RESOURCE_PORT_TYPES[spec_id]
        output = next(port for port in spec.outputs if port.name == output_name)
        assert output.layer == "resource"
        assert output.port_type == output_type

        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_COMPILE) == "supported"
        assert compatibility.status_for(EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT) == "supported"
        assert (
            compatibility.status_for(
                EXECUTION_CONTEXT_CANONICAL_SUBBLUEPRINT_COMPOSITION
            )
            == "supported"
        )
        assert compatibility.status_for(EXECUTION_CONTEXT_SELF_CHECK) == "supported"
        assert compatibility.requirements_for(
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
        ) == ()


def test_c02_parent_child_composition_materializes_passive_resources_without_host_claims(
    tmp_path: Path,
) -> None:
    parent_path = _save_hierarchy(tmp_path)
    registry = default_registry()

    plan = compile_blueprint_v2_to_runtime_plan(
        _resource_parent(),
        registry,
        source_path=parent_path,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=(),
    )

    assert plan.meta["canonical_hierarchical_unique_runner"] is True
    assert plan.meta["canonical_hierarchical_instance_count"] == 1

    resources = plan.resource_map()
    expected = {
        "child/region": "region",
        "child/template": "template_image",
        "child/capture_source": "capture_source",
        "child/capture_transport": "capture_transport",
        "child/output_transport": "output_transport",
        "child/supervised_policy": "supervised_desktop_io_policy",
    }
    for resource_id, resource_type in expected.items():
        assert resource_id in resources
        resource = resources[resource_id]
        assert resource.resource_type == resource_type
        assert resource.source == "blueprint_v2_resource_node"
        assert resource.source_node == resource_id
        assert resource.provenance["instance_path"] == "child"
        assert resource.provenance["definition_document_id"] == _CHILD_DOCUMENT_ID

    assert resources["child/region"].value["x"] == 11
    assert resources["child/region"].value["y"] == 22
    assert resources["child/template"].value["name"] == "c02-template"
    assert resources["child/capture_source"].value["source"] == "screen"

    runtime_nodes = plan.node_map()
    for resource_id in expected:
        assert resource_id not in runtime_nodes

    requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    assert requirements.required_host_capabilities == ()
    assert requirements.claims == ()


def test_c02_canonical_product_runs_same_hierarchy_without_resource_owned_authority(
    tmp_path: Path,
) -> None:
    parent_path = _save_hierarchy(tmp_path)

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=parent_path,
            max_steps=32,
            skip_wait=True,
        )
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.runner_started is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None and outcome.result.ok is True

    requirements = outcome.service_diagnostics["node_execution_context_requirements"]
    admission = outcome.service_diagnostics["node_execution_context_admission"]
    assert requirements["required_host_capabilities"] == []
    assert requirements["claim_count"] == 0
    assert admission["required_host_capabilities"] == []
    assert admission["issue_count"] == 0
