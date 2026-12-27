from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_parent_instance_authoring import apply_canonical_parent_instance_creation
from automation_studio.formal_resource_authoring import FORMAL_RESOURCE_TYPE_IDS
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.visual_target_click_module_authoring import (
    VISUAL_TARGET_CLICK_MODULE_CONTRACT,
    VisualTargetClickModuleRequest,
    build_visual_target_click_child_project,
    create_visual_target_click_module,
)


def _request(module_id: str = "visual_target_click") -> VisualTargetClickModuleRequest:
    return VisualTargetClickModuleRequest(
        module_id=module_id,
        display_name="Visual Target Click Loop",
        title_match_mode="contains",
        title_match_value="Target Surface",
        window_class="Chrome_WidgetWin_1",
        process_executable="msedge.exe",
        target_rgb=(110, 190, 235),
        tolerance=12,
        min_pixels=48,
        multi_instance=True,
        component_min_pixels=48,
        component_max_instances=64,
        click_count=30,
    )


def test_scene_profiles_are_first_class_formal_resources_and_nodes() -> None:
    registry = default_registry()
    expected = {
        "observer_profile": "resource.observer_profile",
        "evidence_resolution_profile": "resource.evidence_resolution_profile",
        "evidence_fusion_profile": "resource.evidence_fusion_profile",
        "temporal_scene_profile": "resource.temporal_scene_profile",
    }
    assert set(expected).issubset(set(FORMAL_RESOURCE_TYPE_IDS))
    scene_spec = registry.get("orchestrator.scene_state_source")
    scene_ports = {item.name: item.port_type for item in scene_spec.inputs if item.layer == "resource"}
    for resource_type, spec_id in expected.items():
        spec = registry.get(spec_id)
        output = next(item for item in spec.outputs if item.layer == "resource")
        assert output.port_type == resource_type
        assert scene_ports[resource_type] == resource_type


def test_visual_target_click_child_uses_standard_nodes_and_first_class_profiles(tmp_path: Path) -> None:
    project = build_visual_target_click_child_project(_request())
    result = validate_blueprint_v2(
        project,
        default_registry(),
        source_path=tmp_path / "visual_target_click.blueprint_v2.json",
        require_entry_node=False,
    )
    assert result.ok, result.errors
    assert project.meta["authoring_contract"] == VISUAL_TARGET_CLICK_MODULE_CONTRACT
    assert project.blueprint_interface is not None
    assert [item.interface_port_id for item in project.blueprint_interface.ports] == ["exec_in", "success"]

    scene = next(item for item in project.nodes if item.id == "scene")
    assert scene.params["perception_profile"] == {}
    assert scene.params["evidence_resolution_profile"] == {}
    assert scene.params["evidence_fusion_profile"] == {}
    assert scene.params["temporal_scene_profile"] == {}

    bound_ports = {
        edge.dst_port
        for edge in project.edges
        if edge.kind == "resource" and edge.dst_node == "scene"
    }
    assert {
        "capture_source",
        "capture_transport",
        "observer_profile",
        "evidence_resolution_profile",
        "evidence_fusion_profile",
        "temporal_scene_profile",
    }.issubset(bound_ports)
    specs = {item.spec for item in project.nodes}
    assert "orchestrator.scene_state_source" in specs
    assert "input.mouse_click" in specs
    assert not any("human_benchmark" in item.lower() or "aim_trainer" in item.lower() for item in specs)


def test_standard_compiler_resolves_profile_resource_edges_without_new_runtime(tmp_path: Path) -> None:
    child_path = tmp_path / "visual_target_click.blueprint_v2.json"
    project = build_visual_target_click_child_project(_request())
    save_blueprint_v2(project, child_path)
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=child_path,
    )
    scene = next(item for item in plan.nodes if item.id == "scene")
    assert scene.op == "scene_state_source"
    assert scene.params["observer_profile_id"] == "observer_profile:visual_target_click"
    assert scene.params["capture_source_id"] == "capture_source:visual_target_click"
    assert scene.params["evidence_resolution_profile"]["profile_id"] == "evidence_resolution:visual_target_click"
    assert scene.params["evidence_fusion_profile"]["profile_id"] == "evidence_fusion:visual_target_click"
    assert scene.params["temporal_scene_profile"]["enabled"] is False
    assert all(item.op != "visual_target_click" for item in plan.nodes)


def test_atomic_authoring_creates_expandable_child_and_compiles_parent(tmp_path: Path) -> None:
    registry = default_registry()
    parent_path = tmp_path / "root.blueprint_v2.json"
    parent = BlueprintV2Project(
        name="Root",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)),
            BlueprintV2Node("done", "core.log", "Done", Position(600, 0), {"message": "done"}),
        ],
    )
    save_blueprint_v2(parent, parent_path)

    result = create_visual_target_click_module(
        parent,
        parent_path=parent_path,
        registry=registry,
        request=_request(),
        position=Position(120, 0),
    )
    assert result.child_path == tmp_path / "modules" / "visual_target_click.blueprint_v2.json"
    assert result.child_path.exists()
    assert not parent.subblueprint_instances

    instance = apply_canonical_parent_instance_creation(parent, result.parent_plan)
    parent.edges.extend(
        [
            BlueprintV2Edge("start_module", "exec", "start", "success", instance.instance_id, "exec_in"),
            BlueprintV2Edge("module_done", "exec", instance.instance_id, "success", "done", "exec_in"),
        ]
    )
    save_blueprint_v2(parent, parent_path)
    reloaded = load_blueprint_v2(parent_path)
    report = validate_blueprint_v2(reloaded, registry, source_path=parent_path)
    assert report.ok, report.errors
    plan = compile_blueprint_v2_to_runtime_plan(reloaded, registry, source_path=parent_path)
    assert any(item.id.endswith("/scene") and item.op == "scene_state_source" for item in plan.nodes)
    assert any(item.id.endswith("/click") and item.op == "mouse_click" for item in plan.nodes)
    assert not plan.subblueprint_calls



@pytest.mark.parametrize(
    ("module_id", "title_value", "target_rgb", "click_count"),
    [
        ("browser_target_click", "Stable Browser Surface", (110, 190, 235), 30),
        ("desktop_button_click", "Independent Desktop Surface", (220, 80, 60), 3),
    ],
)
def test_generic_composite_compiles_for_two_independent_scenarios(
    tmp_path: Path,
    module_id: str,
    title_value: str,
    target_rgb: tuple[int, int, int],
    click_count: int,
) -> None:
    request = VisualTargetClickModuleRequest(
        module_id=module_id,
        display_name=module_id,
        title_match_mode="contains",
        title_match_value=title_value,
        window_class="Chrome_WidgetWin_1" if "browser" in module_id else "Qt5152QWindowIcon",
        process_executable="msedge.exe" if "browser" in module_id else "independent_surface.exe",
        target_rgb=target_rgb,
        tolerance=9,
        min_pixels=24,
        multi_instance=True,
        component_min_pixels=24,
        component_max_instances=16,
        click_count=click_count,
        max_cycles=max(500, click_count * 100),
    )
    project = build_visual_target_click_child_project(request)
    source_path = tmp_path / f"{module_id}.blueprint_v2.json"
    save_blueprint_v2(project, source_path)
    report = validate_blueprint_v2(project, default_registry(), source_path=source_path, require_entry_node=False)
    assert report.ok, report.errors
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=source_path)
    scene = next(item for item in plan.nodes if item.id == "scene")
    observer = scene.params["perception_profile"]["observers"][0]
    assert observer["params"]["target_rgb"] == list(target_rgb)
    gate = next(item for item in plan.nodes if item.id == "gate")
    assert gate.params["max_dispatches"] == click_count
    assert gate.params["complete_on_dispatch_budget"] is True
    assert all("human_benchmark" not in item.id.lower() and "aim_trainer" not in item.id.lower() for item in plan.nodes)

def test_child_path_collision_fails_without_parent_mutation(tmp_path: Path) -> None:
    parent_path = tmp_path / "root.blueprint_v2.json"
    parent = BlueprintV2Project(name="Root", entry_node="")
    save_blueprint_v2(parent, parent_path)
    first = create_visual_target_click_module(
        parent,
        parent_path=parent_path,
        registry=default_registry(),
        request=_request("collision_test"),
    )
    assert first.child_path.exists()
    before_refs = list(parent.subblueprints)
    before_instances = list(parent.subblueprint_instances)
    with pytest.raises(FileExistsError):
        create_visual_target_click_module(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            request=_request("collision_test"),
        )
    assert parent.subblueprints == before_refs
    assert parent.subblueprint_instances == before_instances


def test_qt_dialog_uses_supported_dialog_button_roles_without_pyside_runtime() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "ui_qt"
        / "dialogs"
        / "visual_target_click_module_dialog.py"
    ).read_text(encoding="utf-8")
    assert "QDialogButtonBox.Create" not in source
    assert 'buttons.addButton("创建", QDialogButtonBox.AcceptRole)' in source
