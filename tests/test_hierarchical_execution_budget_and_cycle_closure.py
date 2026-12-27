from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,
    resolve_saved_blueprint_execution_bounds,
)
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation,
)
from automation_studio.nodes import default_registry
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
    apply_selected_graph_subblueprint_extraction,
    extract_selected_graph_to_subblueprint,
)
from automation_studio.visual_target_click_module_authoring import (
    VisualTargetClickModuleRequest,
    build_visual_target_click_child_project,
    create_visual_target_click_module,
)


def _request(module_id: str = "visual_budget") -> VisualTargetClickModuleRequest:
    return VisualTargetClickModuleRequest(
        module_id=module_id,
        display_name="Visual Budget",
        title_match_mode="contains",
        title_match_value="Stable Surface",
        process_executable="msedge.exe",
        target_rgb=(110, 190, 235),
        click_count=2,
        max_cycles=5000,
    )


def test_blank_parent_inherits_saved_child_step_requirement(tmp_path: Path) -> None:
    registry = default_registry()
    parent = BlueprintV2Project(
        name="Blank Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        settings={},
    )
    parent_path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    created = create_visual_target_click_module(
        parent,
        parent_path=parent_path,
        registry=registry,
        request=_request(),
        position=Position(240, 0),
    )
    instance = apply_canonical_parent_instance_creation(parent, created.parent_plan)
    parent.edges.append(
        BlueprintV2Edge("start_child", "exec", "start", "success", instance.instance_id, "exec_in")
    )
    save_blueprint_v2(parent, parent_path)

    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(parent_path)
    )
    assert resolved.max_steps is not None
    assert resolved.max_steps > 100
    assert resolved.max_steps >= int(created.child_project.settings["max_steps"])


def test_extracted_cycle_child_contributes_structurally_derived_step_requirement(tmp_path: Path) -> None:
    registry = default_registry()
    flat = build_visual_target_click_child_project(_request("source_cycle"))
    flat.blueprint_interface = None
    flat.entry_node = "start"
    flat.settings = {}
    flat.nodes.insert(0, BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)))
    flat.edges.insert(
        0,
        BlueprintV2Edge("start_gate", "exec", "start", "success", "gate", "exec_in"),
    )
    parent_path = tmp_path / "flat_parent.blueprint_v2.json"
    save_blueprint_v2(flat, parent_path)

    result = extract_selected_graph_to_subblueprint(
        flat,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=[node.id for node in flat.nodes if node.id != "start"],
        request=SelectedGraphSubBlueprintRequest("repacked_cycle", "Repacked Cycle"),
    )
    apply_selected_graph_subblueprint_extraction(flat, result)
    save_blueprint_v2(flat, parent_path)

    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(parent_path)
    )
    assert result.child_project.settings["max_steps"] > 100
    assert resolved.max_steps is not None
    assert resolved.max_steps >= result.child_project.settings["max_steps"]


def test_explicit_parent_step_budget_remains_authoritative(tmp_path: Path) -> None:
    parent = BlueprintV2Project(
        name="Explicit Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        settings={"max_steps": 777},
    )
    parent_path = tmp_path / "explicit_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(parent_path)
    )
    assert resolved.max_steps == 777
