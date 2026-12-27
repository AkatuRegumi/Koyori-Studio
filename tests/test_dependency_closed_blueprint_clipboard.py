from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2SubBlueprintRef,
    BlueprintV2Watcher,
    SubBlueprintInstance,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    Position,
)
from automation_studio.dependency_closed_blueprint_clipboard import (
    DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_CONTRACT,
    build_dependency_closed_clipboard,
    paste_dependency_closed_clipboard,
)
from automation_studio.nodes import default_registry
from automation_studio.visual_target_click_module_authoring import (
    VisualTargetClickModuleRequest,
    build_visual_target_click_child_project,
)


def _visual_child() -> BlueprintV2Project:
    return build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="clipboard_visual",
            display_name="Clipboard Visual",
            title_match_mode="contains",
            title_match_value="Stable Surface",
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
    )


def test_cross_document_copy_carries_visual_resource_closure() -> None:
    source = _visual_child()
    selected = [node.id for node in source.nodes if not node.spec.startswith("resource.")]
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=selected,
        registry=default_registry(),
        source_document_id="child-doc",
        source_project_path="/tmp/project/modules/clipboard_visual.blueprint_v2.json",
    )
    assert payload.contract == DEPENDENCY_CLOSED_BLUEPRINT_CLIPBOARD_CONTRACT
    assert len(payload.resources) == 9
    assert len(payload.nodes) == len(source.nodes)  # incoming resource providers auto-expand

    target = BlueprintV2Project(
        name="Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    result = paste_dependency_closed_clipboard(
        target,
        payload,
        target_x=300,
        target_y=200,
        target_project_path="/tmp/project/parent.blueprint_v2.json",
    )
    assert len(result.resource_ids) == 9
    assert len(result.node_ids) == len(source.nodes)
    resources = {item.id for item in result.project.resources}
    for node in result.project.nodes:
        if node.id not in result.node_ids or not node.spec.startswith("resource."):
            continue
        assert node.params["resource_id"] in resources
    report = validate_blueprint_v2(
        result.project,
        default_registry(),
        source_path=Path("/tmp/project/parent.blueprint_v2.json"),
    )
    # The pasted module graph is intentionally not wired to the parent Start,
    # but its resource facts and all resource-node bindings must be valid.
    assert not any("RESOURCE" in item or "resource" in item.lower() for item in report.errors), report.errors


def test_resource_id_and_domain_identity_conflicts_are_cloned_and_rebound() -> None:
    source = BlueprintV2Project(
        name="Source",
        entry_node="",
        nodes=[
            BlueprintV2Node(
                "window_node",
                "resource.window_binding",
                "Window",
                Position(0, 0),
                {"resource_id": "window_binding"},
            ),
            BlueprintV2Node(
                "capture_node",
                "resource.capture_source",
                "Capture",
                Position(200, 0),
                {"resource_id": "capture_source"},
            ),
        ],
        resources=[
            BlueprintV2Resource(
                id="window_binding",
                resource_type="window_binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "binding:shared",
                    "title_match": {"mode": "contains", "value": "Source"},
                    "window_class": "",
                    "process_executable": "source.exe",
                    "selected_window_role": "primary",
                    "ambiguity_policy": "fail_closed",
                    "resource_revision": "rev-0001",
                },
            ),
            BlueprintV2Resource(
                id="capture_source",
                resource_type="capture_source",
                value={
                    "schema": "capture_source_resource_v0_1",
                    "source_id": "capture:source",
                    "source_kind": "window_client",
                    "coordinate_space": "window_client",
                    "roi": {"unit": "normalized", "x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
                    "window_binding_id": "binding:shared",
                    "resource_revision": "rev-0001",
                },
            ),
        ],
    )
    target = BlueprintV2Project(
        name="Target",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="window_binding",
                resource_type="window_binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "binding:shared",
                    "title_match": {"mode": "contains", "value": "Target"},
                    "window_class": "",
                    "process_executable": "target.exe",
                    "selected_window_role": "primary",
                    "ambiguity_policy": "fail_closed",
                    "resource_revision": "rev-0001",
                },
            )
        ],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=["window_node", "capture_node"],
        registry=default_registry(),
    )
    result = paste_dependency_closed_clipboard(target, payload, target_x=0, target_y=0)
    copied_window = next(
        item for item in result.project.resources if item.id != "window_binding" and item.resource_type == "window_binding"
    )
    copied_capture = next(item for item in result.project.resources if item.resource_type == "capture_source")
    assert copied_window.value["binding_id"] != "binding:shared"
    assert copied_capture.value["window_binding_id"] == copied_window.value["binding_id"]
    pasted_window_node = next(
        item for item in result.project.nodes if item.id in result.node_ids and item.spec == "resource.window_binding"
    )
    assert pasted_window_node.params["resource_id"] == copied_window.id


def test_internal_watcher_is_carried_and_remapped() -> None:
    source = BlueprintV2Project(
        name="Watcher Source",
        entry_node="a",
        nodes=[
            BlueprintV2Node("a", "core.start", "A", Position(0, 0)),
            BlueprintV2Node("b", "core.log", "B", Position(200, 0), {"message": "b"}),
        ],
        edges=[BlueprintV2Edge("e", "exec", "a", "success", "b", "exec_in")],
        watchers=[BlueprintV2Watcher(id="w", name="W", watch_node="a", target_node="b")],
    )
    payload = build_dependency_closed_clipboard(source, selected_node_ids=["a", "b"])
    result = paste_dependency_closed_clipboard(
        BlueprintV2Project(name="Target", entry_node=""),
        payload,
        target_x=0,
        target_y=0,
    )
    assert len(result.watcher_ids) == 1
    watcher = next(item for item in result.project.watchers if item.id in result.watcher_ids)
    assert watcher.watch_node in result.node_ids
    assert watcher.target_node in result.node_ids


def test_canonical_instance_definition_ref_is_rebased_and_required_input_must_be_closed(tmp_path: Path) -> None:
    child_dir = tmp_path / "source" / "modules"
    child_dir.mkdir(parents=True)
    source_path = tmp_path / "source" / "parent.blueprint_v2.json"
    target_path = tmp_path / "target" / "target.blueprint_v2.json"
    target_path.parent.mkdir(parents=True)

    interface = BlueprintInterfaceDefinition(
        interface_id="child_interface",
        definition_document_id="definition.child",
        revision_or_hash="rev",
        ports=[
            BlueprintInterfacePort(
                interface_port_id="exec_in",
                direction="input",
                edge_kind="exec",
                port_type="exec",
                required=True,
            )
        ],
    )
    source = BlueprintV2Project(
        name="Source",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        edges=[BlueprintV2Edge("e", "exec", "start", "success", "child_instance", "exec_in")],
        subblueprints=[BlueprintV2SubBlueprintRef("child_ref", "modules/child.blueprint_v2.json")],
        subblueprint_instances=[
            SubBlueprintInstance(
                instance_id="child_instance",
                definition_ref="child_ref",
                resolved_definition_document_id="definition.child",
                pinned_interface_revision_or_hash="rev",
                pinned_interface_snapshot=interface,
                position=Position(200, 0),
            )
        ],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=["start"],
        selected_instance_ids=["child_instance"],
        source_project_path=source_path,
    )
    result = paste_dependency_closed_clipboard(
        BlueprintV2Project(name="Target", entry_node=""),
        payload,
        target_x=0,
        target_y=0,
        target_project_path=target_path,
    )
    assert len(result.instance_ids) == 1
    ref = next(item for item in result.project.subblueprints if item.id in result.subblueprint_ref_ids)
    expected = Path("..") / "source" / "modules" / "child.blueprint_v2.json"
    assert Path(ref.path) == expected
    instance = next(item for item in result.project.subblueprint_instances if item.instance_id in result.instance_ids)
    assert any(edge.dst_node == instance.instance_id and edge.dst_port == "exec_in" for edge in result.project.edges)

    instance_only = build_dependency_closed_clipboard(
        source,
        selected_instance_ids=["child_instance"],
        source_project_path=source_path,
    )
    with pytest.raises(ValueError, match="REQUIRED_INPUT_UNBOUND"):
        paste_dependency_closed_clipboard(
            BlueprintV2Project(name="Target", entry_node=""),
            instance_only,
            target_x=0,
            target_y=0,
            target_project_path=target_path,
        )


def test_mainwindow_routes_copy_paste_through_dependency_closed_planner() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "ui_qt"
        / "main_window.py"
    ).read_text(encoding="utf-8")
    assert "build_dependency_closed_clipboard(" in source
    assert "paste_dependency_closed_clipboard(" in source
    assert "self._clipboard_payload" in source
    assert "已复制依赖闭合图" in source
    assert "已粘贴依赖闭合图" in source


def _domain_identity_rows(project: BlueprintV2Project) -> list[tuple[str, str, str]]:
    from automation_studio.dependency_closed_blueprint_clipboard import _resource_domain_identity

    rows: list[tuple[str, str, str]] = []
    for resource in project.resources:
        _key, identity = _resource_domain_identity(resource.resource_type, resource.value)
        if identity:
            rows.append((resource.resource_type, identity, resource.id))
    return rows


def test_repeated_visual_paste_reuses_semantic_resources_with_different_outer_ids() -> None:
    from automation_studio.capture_source_registry import CaptureSourceRegistry
    from automation_studio.io_transport_resources import validate_project_io_transport_bindings

    existing = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="existing_visual",
            display_name="Existing Visual",
            title_match_mode="contains",
            title_match_value="Existing Surface",
            process_executable="existing.exe",
            target_rgb=(10, 20, 30),
            click_count=2,
            max_cycles=200,
        )
    )
    source = _visual_child()
    target = BlueprintV2Project(
        name="Parent with occupied outer resource IDs",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        resources=[BlueprintV2Resource.from_dict(item.to_dict()) for item in existing.resources],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=[node.id for node in source.nodes],
        registry=default_registry(),
    )

    first = paste_dependency_closed_clipboard(target, payload, target_x=200, target_y=100)
    # The identity-less temporal profile is byte-for-byte identical and may be
    # safely shared; all identity-bearing module resources are cloned.
    assert len(first.resource_ids) == 8
    assert first.reused_resource_count == 1
    assert len(first.project.resources) == 17

    second = paste_dependency_closed_clipboard(first.project, payload, target_x=600, target_y=100)
    assert len(second.resource_ids) == 0
    assert second.reused_resource_count == 9
    assert len(second.project.resources) == 17

    rows = _domain_identity_rows(second.project)
    typed = [(resource_type, identity) for resource_type, identity, _outer in rows]
    assert len(typed) == len(set(typed))
    CaptureSourceRegistry.from_project(second.project)
    assert validate_project_io_transport_bindings(second.project) == []


def test_conflicting_visual_resource_facts_clone_only_changed_domain_facts_and_rebind_consumers() -> None:
    from automation_studio.capture_source_registry import CaptureSourceRegistry
    from automation_studio.io_transport_resources import validate_project_io_transport_bindings

    source = _visual_child()
    conflicting = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="clipboard_visual",
            display_name="Conflicting Visual",
            title_match_mode="contains",
            title_match_value="Different Surface",
            process_executable="different.exe",
            target_rgb=(1, 2, 3),
            tolerance=3,
            min_pixels=16,
            component_min_pixels=16,
            component_max_instances=4,
            click_count=1,
            max_cycles=100,
        )
    )
    target = BlueprintV2Project(
        name="Conflicting target",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        resources=[BlueprintV2Resource.from_dict(item.to_dict()) for item in conflicting.resources],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=[node.id for node in source.nodes],
        registry=default_registry(),
    )
    result = paste_dependency_closed_clipboard(target, payload, target_x=200, target_y=100)

    rows = _domain_identity_rows(result.project)
    typed = [(resource_type, identity) for resource_type, identity, _outer in rows]
    assert len(typed) == len(set(typed))
    CaptureSourceRegistry.from_project(result.project)
    assert validate_project_io_transport_bindings(result.project) == []

    pasted_nodes = {node.spec: node for node in result.project.nodes if node.id in result.node_ids}
    pasted_resources = {resource.id: resource for resource in result.project.resources}
    capture_node = pasted_nodes["resource.capture_source"]
    window_node = pasted_nodes["resource.window_binding"]
    policy_node = pasted_nodes["resource.supervised_desktop_io_policy"]
    scene_node = pasted_nodes["orchestrator.scene_state_source"]

    copied_capture = pasted_resources[capture_node.params["resource_id"]]
    copied_window = pasted_resources[window_node.params["resource_id"]]
    copied_policy = pasted_resources[policy_node.params["resource_id"]]
    assert copied_capture.value["window_binding_id"] == copied_window.value["binding_id"]
    assert copied_policy.value["window_binding_id"] == copied_window.value["binding_id"]
    assert any(
        edge.kind == "resource"
        and edge.src_node == capture_node.id
        and edge.dst_node == scene_node.id
        and edge.dst_port == "capture_source"
        for edge in result.project.edges
    )


def test_paste_rejects_preexisting_typed_domain_identity_duplicates_before_mutation() -> None:
    source = _visual_child()
    duplicate_a = BlueprintV2Resource.from_dict(source.resources[1].to_dict())
    duplicate_b = BlueprintV2Resource.from_dict(source.resources[1].to_dict())
    duplicate_b.id = "capture_source_duplicate"
    target = BlueprintV2Project(
        name="Invalid target",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        resources=[duplicate_a, duplicate_b],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=[node.id for node in source.nodes],
        registry=default_registry(),
    )
    before = target.to_dict()
    with pytest.raises(ValueError, match="duplicate capture_source domain identity"):
        paste_dependency_closed_clipboard(target, payload, target_x=0, target_y=0)
    assert target.to_dict() == before


def test_pasted_visual_graph_can_be_extracted_after_outer_and_domain_conflict_repair(tmp_path: Path) -> None:
    from automation_studio.selected_graph_subblueprint_authoring import (
        SelectedGraphSubBlueprintRequest,
        extract_selected_graph_to_subblueprint,
    )

    existing = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="existing_visual",
            display_name="Existing Visual",
            title_match_mode="contains",
            title_match_value="Existing Surface",
            process_executable="existing.exe",
            target_rgb=(10, 20, 30),
            click_count=2,
            max_cycles=200,
        )
    )
    source = _visual_child()
    target = BlueprintV2Project(
        name="Extraction Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        resources=[BlueprintV2Resource.from_dict(item.to_dict()) for item in existing.resources],
    )
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=[node.id for node in source.nodes],
        registry=default_registry(),
    )
    pasted = paste_dependency_closed_clipboard(target, payload, target_x=240, target_y=140)
    gate_id = next(
        node.id
        for node in pasted.project.nodes
        if node.id in pasted.node_ids and node.spec == "orchestrator.bounded_cycle_gate"
    )
    pasted.project.edges.append(
        BlueprintV2Edge("parent_to_pasted_gate", "exec", "start", "success", gate_id, "exec_in")
    )
    parent_path = tmp_path / "parent.blueprint_v2.json"
    result = extract_selected_graph_to_subblueprint(
        pasted.project,
        parent_path=parent_path,
        registry=default_registry(),
        selected_node_ids=pasted.node_ids,
        request=SelectedGraphSubBlueprintRequest(
            module_id="repacked_visual",
            display_name="Repacked Visual",
        ),
    )
    assert result.child_path.exists()
    rows = _domain_identity_rows(result.child_project)
    typed = [(resource_type, identity) for resource_type, identity, _outer in rows]
    assert len(typed) == len(set(typed))


def test_visual_clipboard_preserves_every_internal_exec_edge_including_cycle_reentry() -> None:
    source = _visual_child()
    payload = build_dependency_closed_clipboard(
        source,
        selected_node_ids=[node.id for node in source.nodes],
        registry=default_registry(),
    )
    source_edge_ids = {edge.id for edge in source.edges}
    payload_edge_ids = {str(edge["id"]) for edge in payload.edges}
    assert payload_edge_ids == source_edge_ids
    assert "e_wait_gate" in payload_edge_ids

    target = BlueprintV2Project(
        name="Cycle Paste",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    pasted = paste_dependency_closed_clipboard(target, payload, target_x=100, target_y=100)
    pasted_cycle_edges = [
        edge
        for edge in pasted.project.edges
        if edge.id.startswith("e_wait_gate_copy")
    ]
    assert len(pasted_cycle_edges) == 1
