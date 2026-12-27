from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Watcher,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.selected_graph_subblueprint_authoring import (
    SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT,
    SelectedGraphSubBlueprintRequest,
    apply_selected_graph_subblueprint_extraction,
    extract_selected_graph_to_subblueprint,
)
from automation_studio.visual_target_click_module_authoring import (
    VisualTargetClickModuleRequest,
    build_visual_target_click_child_project,
)


def _simple_parent() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="Flat Flow",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)),
            BlueprintV2Node("wait", "core.wait", "Wait", Position(0, 0), {"seconds": 0.01}),
            BlueprintV2Node("inside_log", "core.log", "Inside Log", Position(240, 0), {"message": "inside"}),
            BlueprintV2Node("outside_log", "core.log", "Outside Log", Position(600, 0), {"message": "outside"}),
        ],
        edges=[
            BlueprintV2Edge("e_start_wait", "exec", "start", "success", "wait", "exec_in"),
            BlueprintV2Edge("e_wait_log", "exec", "wait", "success", "inside_log", "exec_in"),
            BlueprintV2Edge("e_log_out", "exec", "inside_log", "success", "outside_log", "exec_in"),
        ],
    )


def test_explicit_selection_extracts_canonical_child_and_reroutes_boundaries(tmp_path: Path) -> None:
    registry = default_registry()
    parent = _simple_parent()
    parent_path = tmp_path / "flat.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=["wait", "inside_log"],
        request=SelectedGraphSubBlueprintRequest(
            module_id="timed_logging",
            display_name="Timed Logging",
        ),
    )

    assert result.child_path == tmp_path / "modules" / "timed_logging.blueprint_v2.json"
    child = load_blueprint_v2(result.child_path)
    assert {node.id for node in child.nodes} == {"wait", "inside_log"}
    assert child.entry_node == ""
    assert child.meta["authoring_contract"] == SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT
    assert child.blueprint_interface is not None
    assert [port.direction for port in child.blueprint_interface.ports] == ["input", "output"]
    assert result.incoming_boundary_count == 1
    assert result.outgoing_boundary_count == 1

    apply_selected_graph_subblueprint_extraction(parent, result)
    save_blueprint_v2(parent, parent_path)
    reloaded = load_blueprint_v2(parent_path)
    assert {node.id for node in reloaded.nodes} == {"start", "outside_log"}
    assert [item.instance_id for item in reloaded.subblueprint_instances] == [
        "timed_logging_instance"
    ]
    instance = reloaded.subblueprint_instances[0]
    incoming_port = next(
        port.interface_port_id
        for port in instance.pinned_interface_snapshot.ports
        if port.direction == "input"
    )
    outgoing_port = next(
        port.interface_port_id
        for port in instance.pinned_interface_snapshot.ports
        if port.direction == "output"
    )
    assert any(
        edge.src_node == "start"
        and edge.dst_node == instance.instance_id
        and edge.dst_port == incoming_port
        for edge in reloaded.edges
    )
    assert any(
        edge.src_node == instance.instance_id
        and edge.src_port == outgoing_port
        and edge.dst_node == "outside_log"
        for edge in reloaded.edges
    )
    report = validate_blueprint_v2(reloaded, registry, source_path=parent_path)
    assert report.ok, report.errors
    plan = compile_blueprint_v2_to_runtime_plan(reloaded, registry, source_path=parent_path)
    assert any(node.id.endswith("/wait") and node.op == "wait" for node in plan.nodes)
    assert any(node.id.endswith("/inside_log") and node.op == "log" for node in plan.nodes)
    assert not plan.subblueprint_calls


def test_visual_control_selection_moves_first_class_resources_without_copying_runtime(tmp_path: Path) -> None:
    registry = default_registry()
    request = VisualTargetClickModuleRequest(
        module_id="source_visual",
        display_name="Source Visual",
        title_match_mode="contains",
        title_match_value="Stable Target Surface",
        window_class="Chrome_WidgetWin_1",
        process_executable="msedge.exe",
        target_rgb=(90, 180, 230),
        tolerance=8,
        min_pixels=32,
        component_min_pixels=32,
        component_max_instances=12,
        click_count=4,
        max_cycles=500,
    )
    source = build_visual_target_click_child_project(request)
    source.blueprint_interface = None
    source.entry_node = "start"
    source.nodes.insert(0, BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)))
    source.edges.insert(
        0,
        BlueprintV2Edge("e_start_gate", "exec", "start", "success", "gate", "exec_in"),
    )
    parent_path = tmp_path / "visual_flat.blueprint_v2.json"
    save_blueprint_v2(source, parent_path)
    selected = [node.id for node in source.nodes if node.id != "start"]

    result = extract_selected_graph_to_subblueprint(
        source,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=selected,
        request=SelectedGraphSubBlueprintRequest(
            module_id="visual_control",
            display_name="Visual Control",
        ),
    )
    child = load_blueprint_v2(result.child_path)
    assert set(result.moved_resource_ids) == {resource.id for resource in child.resources}
    assert len(child.resources) == 9
    assert all(node.spec != "visual_target_click" for node in child.nodes)
    apply_selected_graph_subblueprint_extraction(source, result)
    assert source.resources == []
    report = validate_blueprint_v2(source, registry, source_path=parent_path)
    assert report.ok, report.errors
    plan = compile_blueprint_v2_to_runtime_plan(source, registry, source_path=parent_path)
    assert any(node.id.endswith("/scene") and node.op == "scene_state_source" for node in plan.nodes)
    assert any(node.id.endswith("/click") and node.op == "mouse_click" for node in plan.nodes)
    assert all(node.op != "visual_target_click" for node in plan.nodes)


def test_extraction_rejects_root_entry_and_leaves_no_child(tmp_path: Path) -> None:
    parent = _simple_parent()
    parent_path = tmp_path / "flat.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    with pytest.raises(ValueError, match="root entry node"):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            selected_node_ids=["start", "wait"],
            request=SelectedGraphSubBlueprintRequest("bad_entry", "Bad Entry"),
        )
    assert not (tmp_path / "modules" / "bad_entry.blueprint_v2.json").exists()


def test_extraction_rejects_cross_boundary_watcher(tmp_path: Path) -> None:
    parent = _simple_parent()
    parent.watchers = [
        BlueprintV2Watcher(
            id="cross",
            name="Cross",
            watch_node="wait",
            target_node="outside_log",
        )
    ]
    parent_path = tmp_path / "flat.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    with pytest.raises(ValueError, match="crosses the selected boundary"):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            selected_node_ids=["wait", "inside_log"],
            request=SelectedGraphSubBlueprintRequest("bad_watcher", "Bad Watcher"),
        )


def test_child_collision_is_atomic_for_parent(tmp_path: Path) -> None:
    parent = _simple_parent()
    parent_path = tmp_path / "flat.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    module_dir = tmp_path / "modules"
    module_dir.mkdir()
    collision = module_dir / "existing.blueprint_v2.json"
    collision.write_text("{}", encoding="utf-8")
    before = deepcopy(parent.to_dict())
    with pytest.raises(FileExistsError):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            selected_node_ids=["wait", "inside_log"],
            request=SelectedGraphSubBlueprintRequest("existing", "Existing"),
        )
    assert parent.to_dict() == before
    assert collision.read_text(encoding="utf-8") == "{}"


def test_extraction_dialog_uses_supported_button_roles_without_pyside_runtime() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "ui_qt"
        / "dialogs"
        / "selected_graph_subblueprint_dialog.py"
    ).read_text(encoding="utf-8")
    assert "QDialogButtonBox.Create" not in source
    assert 'buttons.addButton("封装", QDialogButtonBox.AcceptRole)' in source


def test_mainwindow_exposes_explicit_selected_graph_extraction_action() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "ui_qt"
        / "main_window.py"
    ).read_text(encoding="utf-8")
    assert "将选中节点封装为子蓝图" in source
    assert "extract_selected_nodes_to_subblueprint_dialog" in source


def test_extraction_derives_typed_data_boundary_ports(tmp_path: Path) -> None:
    registry = default_registry()
    parent = BlueprintV2Project(
        name="Data Boundary",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-500, 0)),
            BlueprintV2Node("source", "logic.bool_not", "Source Bool", Position(-250, 0), {"default_value": False}),
            BlueprintV2Node("branch", "logic.branch", "Selected Branch", Position(0, 0), {"default_condition": False}),
            BlueprintV2Node("true_log", "core.log", "True", Position(350, -80), {"message": "true"}),
            BlueprintV2Node("false_log", "core.log", "False", Position(350, 80), {"message": "false"}),
        ],
        edges=[
            BlueprintV2Edge("e_start", "exec", "start", "success", "source", "exec_in"),
            BlueprintV2Edge("e_exec", "exec", "source", "success", "branch", "exec_in"),
            BlueprintV2Edge("e_data", "data", "source", "result", "branch", "condition"),
            BlueprintV2Edge("e_true", "exec", "branch", "true", "true_log", "exec_in"),
            BlueprintV2Edge("e_false", "exec", "branch", "false", "false_log", "exec_in"),
        ],
    )
    parent_path = tmp_path / "data_boundary.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=["branch"],
        request=SelectedGraphSubBlueprintRequest("branch_module", "Branch Module"),
    )
    child = load_blueprint_v2(result.child_path)
    assert child.blueprint_interface is not None
    assert {(port.direction, port.edge_kind, port.port_type) for port in child.blueprint_interface.ports} == {
        ("input", "exec", "exec"),
        ("input", "data", "bool"),
        ("output", "exec", "exec"),
    }
    apply_selected_graph_subblueprint_extraction(parent, result)
    report = validate_blueprint_v2(parent, registry, source_path=parent_path)
    assert report.ok, report.errors
    compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=parent_path)


def test_extraction_derives_typed_resource_boundary_port(tmp_path: Path) -> None:
    registry = default_registry()
    parent = BlueprintV2Project(
        name="Resource Boundary",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-400, 0)),
            BlueprintV2Node(
                "point",
                "resource.point",
                "Point",
                Position(-150, 180),
                {"x": 20, "y": 30, "coordinate_space": "screen", "name": "point"},
            ),
            BlueprintV2Node(
                "target",
                "target.from_resource_point",
                "Selected Target",
                Position(0, 0),
                {"offset_x": 0, "offset_y": 0},
            ),
            BlueprintV2Node("done", "core.log", "Done", Position(350, 0), {"message": "done"}),
        ],
        edges=[
            BlueprintV2Edge("e_exec", "exec", "start", "success", "target", "exec_in"),
            BlueprintV2Edge("e_resource", "resource", "point", "point", "target", "point"),
            BlueprintV2Edge("e_done", "exec", "target", "success", "done", "exec_in"),
        ],
    )
    parent_path = tmp_path / "resource_boundary.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=parent_path,
        registry=registry,
        selected_node_ids=["target"],
        request=SelectedGraphSubBlueprintRequest("target_module", "Target Module"),
    )
    child = load_blueprint_v2(result.child_path)
    assert child.blueprint_interface is not None
    assert any(
        port.direction == "input"
        and port.edge_kind == "resource"
        and port.port_type == "point"
        for port in child.blueprint_interface.ports
    )
    apply_selected_graph_subblueprint_extraction(parent, result)
    report = validate_blueprint_v2(parent, registry, source_path=parent_path)
    assert report.ok, report.errors
    compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=parent_path)


def test_extraction_collapses_byte_equivalent_selected_domain_identity_aliases(tmp_path: Path) -> None:
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
        build_visual_target_click_child_project,
    )

    child_graph = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="legacy_visual",
            display_name="Legacy Visual",
            title_match_mode="contains",
            title_match_value="Legacy Surface",
            process_executable="legacy.exe",
            target_rgb=(20, 40, 60),
            click_count=2,
            max_cycles=200,
        )
    )
    parent = deepcopy(child_graph)
    parent.name = "Legacy duplicate parent"
    parent.entry_node = "start"
    parent.blueprint_interface = None
    parent.nodes.insert(0, BlueprintV2Node("start", "core.start", "Start", Position(-220, 0)))
    parent.edges.append(BlueprintV2Edge("start_to_gate", "exec", "start", "success", "gate", "exec_in"))

    duplicate_specs = {
        "capture_source": "resource.capture_source",
        "capture_transport": "resource.capture_transport",
        "output_transport": "resource.output_transport",
    }
    for index, (resource_id, spec_id) in enumerate(duplicate_specs.items(), start=1):
        original = next(item for item in parent.resources if item.id == resource_id)
        duplicate = deepcopy(original)
        duplicate.id = f"{resource_id}_legacy_duplicate"
        parent.resources.append(duplicate)
        parent.nodes.append(
            BlueprintV2Node(
                f"{resource_id}_legacy_duplicate_node",
                spec_id,
                f"{resource_id} duplicate",
                Position(200 * index, 700),
                {"resource_id": duplicate.id},
            )
        )

    selected = [node.id for node in parent.nodes if node.id != "start"]
    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=tmp_path / "parent.blueprint_v2.json",
        registry=default_registry(),
        selected_node_ids=selected,
        request=SelectedGraphSubBlueprintRequest(
            module_id="deduped_legacy_visual",
            display_name="Deduped Legacy Visual",
        ),
    )

    domain_rows: list[tuple[str, str]] = []
    from automation_studio.formal_resource_authoring import formal_resource_identity

    for resource in result.child_project.resources:
        _key, identity = formal_resource_identity(resource.resource_type, resource.value)
        if not identity and resource.resource_type == "capture_source":
            identity = str(resource.value.get("source_id", "") or "")
        if identity:
            domain_rows.append((resource.resource_type, identity))
    assert len(domain_rows) == len(set(domain_rows))
    assert not any(item.id.endswith("_legacy_duplicate") for item in result.child_project.resources)
    resource_ids = {item.id for item in result.child_project.resources}
    for node in result.child_project.nodes:
        if node.spec.startswith("resource."):
            assert node.params.get("resource_id") in resource_ids


def test_extraction_rejects_selected_same_domain_identity_with_different_payloads(tmp_path: Path) -> None:
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
        build_visual_target_click_child_project,
    )

    child_graph = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="conflict_visual",
            display_name="Conflict Visual",
            title_match_mode="contains",
            title_match_value="Conflict Surface",
            process_executable="conflict.exe",
            target_rgb=(20, 40, 60),
            click_count=2,
            max_cycles=200,
        )
    )
    parent = deepcopy(child_graph)
    parent.entry_node = "start"
    parent.blueprint_interface = None
    parent.nodes.insert(0, BlueprintV2Node("start", "core.start", "Start", Position(-220, 0)))
    parent.edges.append(BlueprintV2Edge("start_to_gate", "exec", "start", "success", "gate", "exec_in"))
    original = next(item for item in parent.resources if item.id == "capture_transport")
    duplicate = deepcopy(original)
    duplicate.id = "capture_transport_conflicting_duplicate"
    duplicate.value["provider_id"] = "mss_window_client"
    parent.resources.append(duplicate)
    parent.nodes.append(
        BlueprintV2Node(
            "capture_transport_conflicting_duplicate_node",
            "resource.capture_transport",
            "Conflicting transport duplicate",
            Position(500, 700),
            {"resource_id": duplicate.id},
        )
    )
    before = parent.to_dict()
    with pytest.raises(ValueError, match="SELECTED_RESOURCE_DOMAIN_IDENTITY_CONFLICT"):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=tmp_path / "parent.blueprint_v2.json",
            registry=default_registry(),
            selected_node_ids=[node.id for node in parent.nodes if node.id != "start"],
            request=SelectedGraphSubBlueprintRequest(
                module_id="should_not_exist",
                display_name="Should Not Exist",
            ),
        )
    assert parent.to_dict() == before
    assert not (tmp_path / "modules" / "should_not_exist.blueprint_v2.json").exists()


def _flat_visual_parent_for_cycle_test() -> BlueprintV2Project:
    request = VisualTargetClickModuleRequest(
        module_id="cycle_visual",
        display_name="Cycle Visual",
        title_match_mode="contains",
        title_match_value="Stable Surface",
        process_executable="msedge.exe",
        target_rgb=(110, 190, 235),
        click_count=2,
        max_cycles=5000,
    )
    project = build_visual_target_click_child_project(request)
    project.blueprint_interface = None
    project.entry_node = "start"
    project.settings = {}
    project.nodes.insert(0, BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)))
    project.edges.insert(
        0,
        BlueprintV2Edge("parent_start_gate", "exec", "start", "success", "gate", "exec_in"),
    )
    return project


def test_extraction_preserves_bounded_cycle_reentry_and_derives_step_floor(tmp_path: Path) -> None:
    parent = _flat_visual_parent_for_cycle_test()
    parent_path = tmp_path / "cycle_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    selected = [node.id for node in parent.nodes if node.id != "start"]

    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=parent_path,
        registry=default_registry(),
        selected_node_ids=selected,
        request=SelectedGraphSubBlueprintRequest("cycle_child", "Cycle Child"),
    )

    child = load_blueprint_v2(result.child_path)
    assert any(
        edge.kind == "exec"
        and edge.src_node == "wait"
        and edge.src_port == "success"
        and edge.dst_node == "gate"
        and edge.dst_port == "exec_in"
        for edge in child.edges
    )
    assert child.settings["max_steps"] > 100


def test_extraction_rejects_bounded_cycle_that_lost_its_reentry(tmp_path: Path) -> None:
    parent = _flat_visual_parent_for_cycle_test()
    parent.edges = [edge for edge in parent.edges if edge.id != "e_wait_gate"]
    parent_path = tmp_path / "broken_cycle_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    selected = [node.id for node in parent.nodes if node.id != "start"]

    with pytest.raises(ValueError, match="SELECTED_GRAPH_BOUNDED_CYCLE_REENTRY_MISSING"):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            selected_node_ids=selected,
            request=SelectedGraphSubBlueprintRequest("broken_cycle", "Broken Cycle"),
        )
    assert not (tmp_path / "modules" / "broken_cycle.blueprint_v2.json").exists()


def _direct_cycle_boundary_parent(*, boundary_port: str = "continue", enabled: bool = True, kind: str = "exec") -> BlueprintV2Project:
    return BlueprintV2Project(
        name="Direct Cycle Boundary",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)),
            BlueprintV2Node(
                "gate",
                "orchestrator.bounded_cycle_gate",
                "Gate",
                Position(0, 0),
                {"max_cycles": 10, "max_elapsed_ms": 1000, "max_dispatches": 1},
            ),
            BlueprintV2Node(
                "outside",
                "core.log",
                "Outside",
                Position(300, 0),
                {"message": "outside"},
            ),
        ],
        edges=[
            BlueprintV2Edge("start_gate", "exec", "start", "success", "gate", "exec_in"),
            BlueprintV2Edge(
                "gate_outside",
                kind,
                "gate",
                boundary_port,
                "outside",
                "exec_in",
                enabled=enabled,
            ),
        ],
    )


def test_extraction_accepts_gate_continue_as_direct_outgoing_exec_boundary(tmp_path: Path) -> None:
    parent = _direct_cycle_boundary_parent()
    parent_path = tmp_path / "direct_boundary_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    result = extract_selected_graph_to_subblueprint(
        parent,
        parent_path=parent_path,
        registry=default_registry(),
        selected_node_ids=["gate"],
        request=SelectedGraphSubBlueprintRequest(
            "direct_boundary_child",
            "Direct Boundary Child",
        ),
    )

    child = load_blueprint_v2(result.child_path)
    assert result.incoming_boundary_count == 1
    assert result.outgoing_boundary_count == 1
    assert child.blueprint_interface is not None
    output_bindings = [
        binding
        for binding in child.blueprint_interface.bindings
        if binding.internal_node_id == "gate" and binding.internal_port_id == "continue"
    ]
    assert len(output_bindings) == 1
    output_port_id = output_bindings[0].interface_port_id
    output_port = next(
        port
        for port in child.blueprint_interface.ports
        if port.interface_port_id == output_port_id
    )
    assert output_port.direction == "output"
    assert output_port.edge_kind == "exec"

    apply_selected_graph_subblueprint_extraction(parent, result)
    save_blueprint_v2(parent, parent_path)
    report = validate_blueprint_v2(parent, default_registry(), source_path=parent_path)
    assert report.ok, report.errors
    compile_blueprint_v2_to_runtime_plan(
        parent,
        default_registry(),
        source_path=parent_path,
    )


@pytest.mark.parametrize(
    ("boundary_port", "enabled", "kind", "expected_error"),
    [
        ("failure", True, "exec", "SELECTED_GRAPH_BOUNDED_CYCLE_REENTRY_MISSING"),
        ("continue", False, "exec", "SELECTED_GRAPH_BOUNDED_CYCLE_REENTRY_MISSING"),
        ("continue", True, "data", "boundary edge kind 'data'"),
    ],
)
def test_extraction_rejects_nonqualifying_direct_cycle_boundaries(
    tmp_path: Path,
    boundary_port: str,
    enabled: bool,
    kind: str,
    expected_error: str,
) -> None:
    parent = _direct_cycle_boundary_parent(
        boundary_port=boundary_port,
        enabled=enabled,
        kind=kind,
    )
    parent_path = tmp_path / f"bad_direct_boundary_{boundary_port}_{enabled}_{kind}.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    with pytest.raises(ValueError, match=expected_error):
        extract_selected_graph_to_subblueprint(
            parent,
            parent_path=parent_path,
            registry=default_registry(),
            selected_node_ids=["gate"],
            request=SelectedGraphSubBlueprintRequest(
                f"bad_direct_boundary_{boundary_port}_{enabled}_{kind}",
                "Bad Direct Boundary",
            ),
        )
