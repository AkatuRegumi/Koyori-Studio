from __future__ import annotations

import json

import pytest
from pathlib import Path

from automation_studio.blueprint_v2 import (
    SUBBLUEPRINT_CONTRACT,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.demo import make_minimal_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_AUDIT_SCHEMA,
    SUBBLUEPRINT_RUNTIME_ENABLED,
    audit_subblueprint_graph,
    create_subblueprint_contract_demo,
    validate_subblueprint_contract,
)


def test_subblueprint_model_roundtrip_is_optional_and_backward_compatible() -> None:
    legacy = make_minimal_demo_project()
    legacy_payload = legacy.to_dict()
    assert "interface" not in legacy_payload
    assert "subblueprints" not in legacy_payload

    project = BlueprintV2Project.from_dict(legacy_payload)
    project.interface = BlueprintV2Interface(
        description="typed interface",
        inputs=[BlueprintV2InterfacePort("count", "number", "data", required=True)],
        outputs=[BlueprintV2InterfacePort("done", "bool", "data")],
    )
    project.subblueprints = [
        BlueprintV2SubBlueprintRef("child", "flows/child.blueprint_v2.json", "Child")
    ]

    restored = BlueprintV2Project.from_dict(project.to_dict())
    assert restored.interface.contract == SUBBLUEPRINT_CONTRACT
    assert restored.interface.inputs[0].name == "count"
    assert restored.interface.outputs[0].port_type == "bool"
    assert restored.subblueprints[0].path == "flows/child.blueprint_v2.json"


def test_local_contract_rejects_invalid_interface_and_absolute_reference() -> None:
    project = make_minimal_demo_project()
    project.interface = BlueprintV2Interface(
        inputs=[
            BlueprintV2InterfacePort("bad name", "number", "exec"),
            BlueprintV2InterfacePort("bad name", "number", "data"),
        ]
    )
    project.subblueprints = [BlueprintV2SubBlueprintRef("Child-1", "C:/unsafe/child.txt")]

    report = validate_subblueprint_contract(project)
    codes = {issue.code for issue in report.errors}
    assert "SUBBLUEPRINT_INTERFACE_PORT_NAME_INVALID" in codes
    assert "SUBBLUEPRINT_INTERFACE_PORT_DUPLICATE" in codes
    assert "SUBBLUEPRINT_INTERFACE_PORT_LAYER_INVALID" in codes
    assert "SUBBLUEPRINT_REFERENCE_ID_INVALID" in codes
    assert "SUBBLUEPRINT_REFERENCE_PATH_ABSOLUTE" in codes
    assert "SUBBLUEPRINT_REFERENCE_EXTENSION_INVALID" in codes



def test_plain_json_subblueprint_reference_is_accepted_by_content(tmp_path: Path) -> None:
    child = make_minimal_demo_project()
    child.name = "Plain JSON Child"
    child_path = tmp_path / "child.json"
    save_blueprint_v2(child, child_path)

    root = make_minimal_demo_project()
    root.subblueprints = [BlueprintV2SubBlueprintRef("child", "child.json", "Plain JSON Child")]
    root_path = tmp_path / "root.json"
    save_blueprint_v2(root, root_path)

    local = validate_subblueprint_contract(root, project_label=str(root_path))
    assert "SUBBLUEPRINT_REFERENCE_EXTENSION_INVALID" not in {issue.code for issue in local.errors}
    report = audit_subblueprint_graph(root_path, default_registry())
    assert report.ok is True
    assert report.dependencies[0].status == "resolved"


def test_recursive_audit_resolves_valid_graph_and_runtime_stays_disabled(tmp_path: Path) -> None:
    root_path = create_subblueprint_contract_demo(tmp_path / "demo")
    report = audit_subblueprint_graph(root_path, default_registry())

    assert report.audit_schema == SUBBLUEPRINT_AUDIT_SCHEMA
    assert report.runtime_enabled is SUBBLUEPRINT_RUNTIME_ENABLED is False
    assert report.ok is True
    assert len(report.projects) == 2
    assert len(report.dependencies) == 1
    assert report.dependencies[0].status == "resolved"

    root = load_blueprint_v2(root_path)
    assert len(report.calls) == 1
    assert report.calls[0].status == "resolved"
    with pytest.raises(ValueError, match="SUBBLUEPRINT_CALL_RUNTIME_DISABLED"):
        compile_blueprint_v2_to_runtime_plan(root, default_registry())


def test_recursive_audit_rejects_missing_file(tmp_path: Path) -> None:
    project = make_minimal_demo_project()
    project.subblueprints = [
        BlueprintV2SubBlueprintRef("missing", "flows/missing.blueprint_v2.json")
    ]
    root = tmp_path / "root.blueprint_v2.json"
    save_blueprint_v2(project, root)

    report = audit_subblueprint_graph(root, default_registry())
    assert report.ok is False
    assert "SUBBLUEPRINT_REFERENCE_FILE_MISSING" in {issue.code for issue in report.errors}


def test_recursive_audit_rejects_cycle(tmp_path: Path) -> None:
    a = make_minimal_demo_project()
    a.name = "A"
    a.subblueprints = [BlueprintV2SubBlueprintRef("to_b", "b.blueprint_v2.json")]
    b = make_minimal_demo_project()
    b.name = "B"
    b.subblueprints = [BlueprintV2SubBlueprintRef("to_a", "a.blueprint_v2.json")]
    a_path = tmp_path / "a.blueprint_v2.json"
    b_path = tmp_path / "b.blueprint_v2.json"
    save_blueprint_v2(a, a_path)
    save_blueprint_v2(b, b_path)

    report = audit_subblueprint_graph(a_path, default_registry())
    assert report.ok is False
    assert "SUBBLUEPRINT_CYCLE_DETECTED" in {issue.code for issue in report.errors}
    assert any(edge.status == "cycle" for edge in report.dependencies)


def test_normal_blueprint_validation_includes_local_subblueprint_contract() -> None:
    project = make_minimal_demo_project()
    project.subblueprints = [BlueprintV2SubBlueprintRef("bad id", "child.blueprint_v2.json")]

    result = validate_blueprint_v2(project, default_registry())
    assert result.ok is False
    assert any("SUBBLUEPRINT_REFERENCE_ID_INVALID" in item for item in result.errors)
