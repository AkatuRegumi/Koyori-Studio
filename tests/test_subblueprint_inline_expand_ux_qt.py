"""Focused Qt regression tests for P3 SubBlueprintInstance inline expansion UX."""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
    apply_selected_graph_subblueprint_extraction,
    extract_selected_graph_to_subblueprint,
)
from automation_studio.ui_qt.canvas.edge_routing import (
    EDGE_DISPLAY_MODE_ALL,
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_ORTHOGONAL,
)
from tests.qt_workspace_cleanup import clean_close_window


def _make_child_with_waypoints(path: Path) -> BlueprintV2Project:
    interface = BlueprintInterfaceDefinition(
        interface_id="worker_iface",
        definition_document_id="definition.worker_p3",
        revision_or_hash="",
        ports=[
            BlueprintInterfacePort(
                interface_port_id="in_exec",
                display_name="进入",
                direction="input",
                edge_kind="exec",
                port_type="exec",
            ),
            BlueprintInterfacePort(
                interface_port_id="out_exec",
                display_name="完成",
                direction="output",
                edge_kind="exec",
                port_type="exec",
            ),
        ],
        bindings=[
            BlueprintInterfaceBinding(
                interface_port_id="in_exec",
                internal_node_id="step_a",
                internal_port_id="exec_in",
            ),
            BlueprintInterfaceBinding(
                interface_port_id="out_exec",
                internal_node_id="step_b",
                internal_port_id="success",
            ),
        ],
    )
    interface.revision_or_hash = canonical_interface_revision(interface)
    child = BlueprintV2Project(
        name="步骤子蓝图",
        entry_node="",
        nodes=[
            BlueprintV2Node(
                id="step_a",
                spec="core.log",
                title="步骤A",
                position=Position(0.0, 0.0),
                params={"message": "A"},
            ),
            BlueprintV2Node(
                id="step_b",
                spec="core.log",
                title="步骤B",
                position=Position(320.0, 0.0),
                params={"message": "B"},
            ),
            BlueprintV2Node(
                id="res_node",
                spec="core.log",
                title="辅助节点",
                position=Position(0.0, 150.0),
                params={"message": "aux"},
            ),
        ],
        edges=[
            BlueprintV2Edge(
                id="e_ab",
                src_node="step_a",
                src_port="success",
                dst_node="step_b",
                dst_port="exec_in",
                kind="exec",
                ui={"waypoints": [{"x": 160.0, "y": -45.0}]},
            ),
            BlueprintV2Edge(
                id="e_res",
                src_node="res_node",
                src_port="success",
                dst_node="step_b",
                dst_port="exec_in",
                kind="resource",
            ),
        ],
        blueprint_interface=interface,
    )
    save_blueprint_v2(child, path)
    return child


def _make_parent_with_instances(
    tmp_path: Path,
    *,
    two_instances: bool = False,
) -> tuple[Path, Path]:
    child_path = tmp_path / "modules" / "worker_p3.blueprint_v2.json"
    child = _make_child_with_waypoints(child_path)
    rev = child.blueprint_interface.revision_or_hash
    instances = [
        SubBlueprintInstance(
            instance_id="inst_a",
            definition_ref="worker_p3",
            position=Position(280.0, 60.0),
            resolved_definition_document_id="definition.worker_p3",
            pinned_interface_revision_or_hash=rev,
        )
    ]
    edges = [
        BlueprintV2Edge(
            id="e_start_a",
            src_node="start",
            src_port="exec_out",
            dst_node="inst_a",
            dst_port="in_exec",
            kind="exec",
        )
    ]
    if two_instances:
        instances.append(
            SubBlueprintInstance(
                instance_id="inst_b",
                definition_ref="worker_p3",
                position=Position(900.0, 60.0),
                resolved_definition_document_id="definition.worker_p3",
                pinned_interface_revision_or_hash=rev,
            )
        )
        edges.append(
            BlueprintV2Edge(
                id="e_a_b",
                src_node="inst_a",
                src_port="out_exec",
                dst_node="inst_b",
                dst_port="in_exec",
                kind="exec",
            )
        )
    parent = BlueprintV2Project(
        name="ParentP3",
        entry_node="start",
        nodes=[
            BlueprintV2Node(
                id="start",
                spec="core.start",
                title="开始",
                position=Position(0.0, 60.0),
            )
        ],
        edges=edges,
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="worker_p3",
                path="modules/worker_p3.blueprint_v2.json",
            )
        ],
        subblueprint_instances=instances,
    )
    parent_path = tmp_path / "parent_p3.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    return parent_path, child_path


@pytest.fixture
def window_env(tmp_path, monkeypatch):
    import automation_studio.ui_qt.main_window as module

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    QSettings("AutomationStudio", "AutomationStudio").clear()
    app = QApplication.instance() or QApplication([])
    window = module.ModularShellWindow()
    window.resize(1280, 820)
    window.show()
    app.processEvents()
    errors: list = []
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *a, **k: errors.append(a[1:]))
    monkeypatch.setattr(module.QMessageBox, "critical", lambda *a, **k: errors.append(a[1:]))
    yield window, app, errors
    clean_close_window(window, app)


def _drag_viewport(canvas, start_view: QPoint, end_view: QPoint, app) -> None:
    vp = canvas.viewport()
    press = QMouseEvent(
        QEvent.MouseButtonPress,
        QPointF(start_view),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(vp, press)
    app.processEvents()
    mid = QPoint((start_view.x() + end_view.x()) // 2, (start_view.y() + end_view.y()) // 2)
    for pt in (mid, end_view):
        move = QMouseEvent(
            QEvent.MouseMove,
            QPointF(pt),
            Qt.NoButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        QApplication.sendEvent(vp, move)
        app.processEvents()
    release = QMouseEvent(
        QEvent.MouseButtonRelease,
        QPointF(end_view),
        Qt.LeftButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    QApplication.sendEvent(vp, release)
    app.processEvents()


def test_double_click_expand_ctrl_open_header_drag_undo_save_reopen(window_env, tmp_path):
    window, app, errors = window_env
    parent_path, child_path = _make_parent_with_instances(tmp_path, two_instances=False)
    parent_doc = window.load_project(parent_path, replace_active=True, quiet=True)
    app.processEvents()

    canvas = window.canvas
    item = canvas._instance_items["inst_a"]
    canvas.centerOn(item)
    app.processEvents()
    scale_before = float(canvas.transform().m11())

    # 1. Plain double-click toggles inline expansion without switching tabs or double-firing.
    card_pt = canvas.mapFromScene(item.mapToScene(QPointF(90.0, 24.0)))
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, card_pt)
    app.processEvents()
    assert window.active_document is parent_doc
    assert canvas.is_instance_expanded("inst_a")
    assert canvas._last_double_click_diagnostic["branch"] == "INSTANCE_TOGGLE_EXPANDED"
    assert abs(float(canvas.transform().m11()) - scale_before) < 1e-6

    # Default expanded position sits close below parent card (~28px gap, left aligned).
    comp_rect = item.composite_scene_rect()
    detail_rect = item.detail_scene_rect()
    assert detail_rect.isValid()
    vertical_gap = detail_rect.top() - comp_rect.bottom()
    assert 12.0 <= vertical_gap <= 60.0
    assert abs(detail_rect.left() - comp_rect.left()) <= 5.0

    # 2. Double-clicking an internal child node still navigates to that child node.
    child_node_item = item.child_node_items["inst_a/step_a"]
    canvas.centerOn(child_node_item)
    app.processEvents()
    child_pt = canvas.mapFromScene(child_node_item.mapToScene(QPointF(60.0, 24.0)))
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, child_pt)
    app.processEvents()
    assert Path(window.active_document.project_path).resolve() == child_path.resolve()
    assert window.selected_node_id == "step_a"
    window.navigate_back_from_subblueprint()
    app.processEvents()
    assert window.active_document is parent_doc

    # 3. Click an internal child node (sets inline focus), then drag expanded header bar.
    canvas = window.canvas
    item = canvas._instance_items["inst_a"]
    assert canvas.is_instance_expanded("inst_a")
    child_node_item = item.child_node_items["inst_a/step_a"]
    orig_child_source_pos = (
        float(child_node_item.source_position().x()),
        float(child_node_item.source_position().y()),
    )
    child_click = canvas.mapFromScene(child_node_item.mapToScene(QPointF(50.0, 20.0)))
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, child_click)
    app.processEvents()

    header_rect = item.detail_header_scene_rect()
    assert header_rect.isValid()
    canvas.centerOn(header_rect.center())
    app.processEvents()
    start_pt = canvas.mapFromScene(header_rect.center())
    end_pt = QPoint(start_pt.x() + 90, start_pt.y() + 60)
    undo_before = len(parent_doc.undo_stack)
    _drag_viewport(canvas, start_pt, end_pt, app)

    inst_model = parent_doc.project.subblueprint_instances[0]
    assert abs(inst_model.inline_detail_offset.x) > 30.0
    assert abs(inst_model.inline_detail_offset.y) > 20.0
    # Single drag -> single Undo entry on parent document.
    assert len(parent_doc.undo_stack) == undo_before + 1
    # Child node formal source coordinates were NOT altered.
    assert (
        round(child_node_item.source_position().x(), 2),
        round(child_node_item.source_position().y(), 2),
    ) == (round(orig_child_source_pos[0], 2), round(orig_child_source_pos[1], 2))

    # 4. Ctrl+Z reverts parent inline_detail_offset cleanly even though child node was clicked earlier!
    saved_drag_offset = (inst_model.inline_detail_offset.x, inst_model.inline_detail_offset.y)
    window.undo()
    app.processEvents()
    inst_after_undo = parent_doc.project.subblueprint_instances[0]
    assert abs(inst_after_undo.inline_detail_offset.x) < 1e-6
    assert abs(inst_after_undo.inline_detail_offset.y) < 1e-6

    # Redo restores offset, save & reopen preserves it.
    window.redo()
    app.processEvents()
    inst_after_redo = parent_doc.project.subblueprint_instances[0]
    assert abs(inst_after_redo.inline_detail_offset.x - saved_drag_offset[0]) < 1e-3
    assert abs(inst_after_redo.inline_detail_offset.y - saved_drag_offset[1]) < 1e-3
    window.save_project()
    reloaded = load_blueprint_v2(parent_path)
    assert abs(reloaded.subblueprint_instances[0].inline_detail_offset.x - saved_drag_offset[0]) < 1e-3
    assert abs(reloaded.subblueprint_instances[0].inline_detail_offset.y - saved_drag_offset[1]) < 1e-3

    # 5. Reset offset action resets cleanly to (0, 0) with Undo support.
    window.reset_inline_detail_offset_for_instance("inst_a")
    app.processEvents()
    assert abs(parent_doc.project.subblueprint_instances[0].inline_detail_offset.x) < 1e-6
    assert abs(parent_doc.project.subblueprint_instances[0].inline_detail_offset.y) < 1e-6

    # 6. Plain double-click collapses; Ctrl+DoubleClick opens child definition.
    item = window.canvas._instance_items["inst_a"]
    window.canvas.centerOn(item)
    app.processEvents()
    card_pt = window.canvas.mapFromScene(item.mapToScene(QPointF(90.0, 24.0)))
    QTest.mouseDClick(window.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, card_pt)
    app.processEvents()
    assert not window.canvas.is_instance_expanded("inst_a")

    card_pt = window.canvas.mapFromScene(item.mapToScene(QPointF(90.0, 24.0)))
    QTest.mouseDClick(window.canvas.viewport(), Qt.LeftButton, Qt.ControlModifier, card_pt)
    app.processEvents()
    assert Path(window.active_document.project_path).resolve() == child_path.resolve()
    assert not errors


def test_camera_gentle_pan_preserves_zoom_and_focus_detail(window_env, tmp_path):
    window, app, errors = window_env
    parent_path, _child_path = _make_parent_with_instances(tmp_path, two_instances=False)
    window.load_project(parent_path, replace_active=True, quiet=True)
    app.processEvents()

    canvas = window.canvas
    item = canvas._instance_items["inst_a"]
    # Zoom in moderately and position parent card near bottom of viewport so expanded box starts off-screen.
    canvas.resetTransform()
    canvas.scale(1.35, 1.35)
    scale_before = float(canvas.transform().m11())
    comp = item.composite_scene_rect()
    visible_h = canvas.mapToScene(canvas.viewport().rect()).boundingRect().height()
    canvas.centerOn(QPointF(comp.center().x(), comp.bottom() - visible_h * 0.45))
    app.processEvents()
    center_before = canvas.mapToScene(canvas.viewport().rect().center())

    canvas.set_instance_expanded("inst_a", True)
    app.processEvents()
    scale_after = float(canvas.transform().m11())
    center_after = canvas.mapToScene(canvas.viewport().rect().center())
    visible_after = canvas.mapToScene(canvas.viewport().rect()).boundingRect()

    # Zoom must NOT be changed; camera gently pans downward so expanded header is visible.
    assert abs(scale_after - scale_before) < 1e-6
    assert center_after.y() > center_before.y() + 10.0
    assert visible_after.intersects(item.detail_header_scene_rect())

    # Pan far away then invoke focus_instance_detail(): brings detail back without altering zoom.
    canvas.centerOn(QPointF(-3000.0, -3000.0))
    app.processEvents()
    assert canvas.focus_instance_detail("inst_a")
    app.processEvents()
    assert abs(float(canvas.transform().m11()) - scale_before) < 1e-6
    visible_focused = canvas.mapToScene(canvas.viewport().rect()).boundingRect()
    assert visible_focused.intersects(item.detail_scene_rect())
    assert not errors


def test_internal_edges_inherit_p1_routing_waypoints_and_denoise(window_env, tmp_path):
    window, app, errors = window_env
    parent_path, child_path = _make_parent_with_instances(tmp_path, two_instances=False)
    window.load_project(parent_path, replace_active=True, quiet=True)
    app.processEvents()

    canvas = window.canvas
    canvas.set_instance_expanded("inst_a", True)
    app.processEvents()

    item = canvas._instance_items["inst_a"]
    exec_edge = item.child_edge_items["inst_a/e_ab"]
    res_edge = item.child_edge_items["inst_a/e_res"]

    # Waypoint from child edge.ui=(160, -45) is projected into parent-instance local coords!
    origin = item.child_node_items["inst_a/step_a"].projection_origin()
    wps = exec_edge.projected_waypoints()
    assert len(wps) == 1
    assert abs(wps[0][0] - (origin.x() + 160.0)) < 1e-4
    assert abs(wps[0][1] - (origin.y() - 45.0)) < 1e-4

    # Moving inline_detail_offset shifts projected waypoints in lockstep without editing child edge.ui.
    item.set_inline_detail_offset(QPointF(50.0, 40.0), notify=False)
    wps_shifted = exec_edge.projected_waypoints()
    assert abs(wps_shifted[0][0] - (wps[0][0] + 50.0)) < 1e-4
    assert abs(wps_shifted[0][1] - (wps[0][1] + 40.0)) < 1e-4
    assert load_blueprint_v2(child_path).edges[0].ui == {"waypoints": [{"x": 160.0, "y": -45.0}]}

    # Routing style toggle updates BOTH internal edges AND interface binding guides!
    binding_guide = next(iter(item.interface_binding_items.values()))
    bezier_count = exec_edge.path().elementCount()
    guide_bezier_count = binding_guide.path().elementCount()
    canvas.set_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    app.processEvents()
    ortho_count = exec_edge.path().elementCount()
    guide_ortho_count = binding_guide.path().elementCount()
    assert exec_edge._routing_style == EDGE_ROUTING_ORTHOGONAL
    assert binding_guide._routing_style == EDGE_ROUTING_ORTHOGONAL
    assert ortho_count != bezier_count
    assert guide_ortho_count != guide_bezier_count

    # Dim resources mode dims internal resource edges while keeping exec edges opaque.
    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_DIM_RESOURCES)
    app.processEvents()
    assert res_edge.opacity() < 0.3
    assert exec_edge.opacity() > 0.9

    # Selected-only mode hides unselected internal edges, then reveals edges adjacent to selected child node.
    canvas.scene_obj.clearSelection()
    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    app.processEvents()
    assert not exec_edge.isVisible()
    assert not res_edge.isVisible()

    # Selecting step_a highlights e_ab only; e_res remains hidden.
    item.child_node_items["inst_a/step_a"].setSelected(True)
    app.processEvents()
    assert exec_edge.isVisible()
    assert not res_edge.isVisible()

    # Selecting expanded parent instance reveals its internal edges consistently with GroupItem.
    canvas.scene_obj.clearSelection()
    item.setSelected(True)
    app.processEvents()
    assert exec_edge.isVisible()
    assert res_edge.isVisible()

    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_ALL)
    canvas.set_edge_routing_style(EDGE_ROUTING_BEZIER)
    assert not errors


def test_two_shared_instances_independent_expand_offset_and_live_sync(window_env, tmp_path):
    window, app, errors = window_env
    parent_path, _child_path = _make_parent_with_instances(tmp_path, two_instances=True)
    parent_doc = window.load_project(parent_path, replace_active=True, quiet=True)
    app.processEvents()

    canvas = window.canvas
    # Independent expand state
    canvas.set_instance_expanded("inst_a", True)
    app.processEvents()
    assert canvas.is_instance_expanded("inst_a")
    assert not canvas.is_instance_expanded("inst_b")

    canvas.set_instance_expanded("inst_b", True)
    app.processEvents()
    assert canvas.is_instance_expanded("inst_a")
    assert canvas.is_instance_expanded("inst_b")

    # Independent inline_detail_offset
    item_a = canvas._instance_items["inst_a"]
    item_b = canvas._instance_items["inst_b"]
    window._on_inline_detail_offset_move_begin("inst_a")
    item_a.set_inline_detail_offset(QPointF(140.0, 90.0), notify=True)
    window._on_inline_detail_offset_move_end("inst_a")
    app.processEvents()

    model_a = next(i for i in parent_doc.project.subblueprint_instances if i.instance_id == "inst_a")
    model_b = next(i for i in parent_doc.project.subblueprint_instances if i.instance_id == "inst_b")
    assert abs(model_a.inline_detail_offset.x - 140.0) < 1e-4
    assert abs(model_a.inline_detail_offset.y - 90.0) < 1e-4
    assert abs(model_b.inline_detail_offset.x) < 1e-6
    assert abs(model_b.inline_detail_offset.y) < 1e-6

    # Shared definition sync: moving step_a in inst_a updates step_a in inst_b without altering offsets.
    child_a = item_a.child_node_items["inst_a/step_a"]
    child_b = item_b.child_node_items["inst_b/step_a"]
    window._on_inline_child_object_move_begin(child_a.address)
    window._on_inline_child_object_moved(child_a.address, 48.0, 36.0)
    window._on_inline_child_object_move_end(child_a.address)
    app.processEvents()

    assert abs(child_b.source_position().x() - 48.0) < 1e-4
    assert abs(child_b.source_position().y() - 36.0) < 1e-4
    assert abs(model_a.inline_detail_offset.x - 140.0) < 1e-4
    assert abs(model_b.inline_detail_offset.x) < 1e-6
    assert not errors


def test_dnf_complex_blueprint_extract_expand_denoise_and_compile(window_env, tmp_path):
    dnf_src = Path(
        r"<optional-local-fixture-dir>\start_unified_live_io_budget100k_goal_driven.blueprint_v2.json"
    )
    if not dnf_src.is_file():
        pytest.skip("DNF benchmark blueprint not present on this machine")

    window, app, errors = window_env
    registry = default_registry()
    orig = load_blueprint_v2(dnf_src)
    baseline_plan = compile_blueprint_v2_to_runtime_plan(orig, registry, source_path=dnf_src)

    # Copy DNF blueprint to tmp_path so we never modify user project files.
    work_parent = tmp_path / dnf_src.name
    save_blueprint_v2(orig, work_parent)

    # Find an extractable multi-node subset (non-entry, non-watcher-crossing, with incoming edge).
    # Pick downstream ordinary log/action nodes that do not share resources across boundary.
    watched = {
        str(w.watch_node or "") for w in orig.watchers
    } | {
        str(w.target_node or "") for w in orig.watchers if w.target_node
    }
    entry_id = str(orig.entry_node or "")
    candidate_ids: list[str] = []
    for node in orig.nodes:
        if node.id == entry_id or node.id in watched:
            continue
        if node.spec in {"core.log", "core.delay", "core.branch", "core.counter_inc"}:
            has_in = any(e.dst_node == node.id and e.src_node != node.id for e in orig.edges)
            if has_in:
                candidate_ids.append(node.id)
                if len(candidate_ids) >= 3:
                    break
    if not candidate_ids:
        pytest.skip("No simple extractable subset found in DNF blueprint")

    # Try subsets of increasing size until one satisfies canonical extraction boundaries.
    extraction = None
    for size in range(len(candidate_ids), 0, -1):
        try:
            extraction = extract_selected_graph_to_subblueprint(
                orig,
                parent_path=work_parent,
                registry=registry,
                selected_node_ids=candidate_ids[:size],
                request=SelectedGraphSubBlueprintRequest(
                    module_id="dnf_p3_sub",
                    display_name="DNF内联展开测试",
                ),
            )
            break
        except Exception:
            continue
    assert extraction is not None

    apply_selected_graph_subblueprint_extraction(orig, extraction)
    save_blueprint_v2(orig, work_parent)
    report = validate_blueprint_v2(orig, registry, source_path=work_parent)
    assert report.ok, report.errors
    compiled = compile_blueprint_v2_to_runtime_plan(orig, registry, source_path=work_parent)
    assert len(compiled.nodes) == len(baseline_plan.nodes)

    window.load_project(work_parent, replace_active=True, quiet=True)
    app.processEvents()
    canvas = window.canvas
    inst_id = orig.subblueprint_instances[-1].instance_id
    scale_before = float(canvas.transform().m11())
    canvas.set_instance_expanded(inst_id, True)
    app.processEvents()

    assert canvas.is_instance_expanded(inst_id)
    assert abs(float(canvas.transform().m11()) - scale_before) < 1e-6
    canvas.set_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_DIM_RESOURCES)
    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    canvas.set_edge_display_mode(EDGE_DISPLAY_MODE_ALL)
    app.processEvents()
    # Extracted child groups must be refitted tightly to extracted members (never giant 2480px parent shells).
    child_doc_loaded = load_blueprint_v2(extraction.child_path)
    for grp in child_doc_loaded.groups:
        assert grp.width < 1800.0
    assert not errors


def test_inline_node_move_detaches_from_left_group_and_group_drag_no_ghost_tether(window_env, tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Group

    window, app, errors = window_env
    parent_path, child_path = _make_parent_with_instances(tmp_path, two_instances=False)
    # Add two visual groups to the child blueprint, placing res_node inside a far-away lower group.
    child = load_blueprint_v2(child_path)
    res_node = next(n for n in child.nodes if n.id == "res_node")
    res_node.position.x = 0.0
    res_node.position.y = 1400.0
    child.groups = [
        BlueprintV2Group(
            id="grp_top",
            title="顶部区",
            position=Position(-40.0, -52.0),
            width=620.0,
            height=220.0,
            node_ids=["step_a", "step_b"],
        ),
        BlueprintV2Group(
            id="grp_bottom",
            title="底部区",
            position=Position(-40.0, 1348.0),
            width=320.0,
            height=220.0,
            node_ids=["res_node"],
        ),
    ]
    save_blueprint_v2(child, child_path)

    parent_doc = window.load_project(parent_path, replace_active=True, quiet=True)
    app.processEvents()

    # Expand instance inline and drag res_node UP next to step_a (far outside grp_bottom).
    canvas = window.canvas
    canvas.set_instance_expanded("inst_a", True)
    app.processEvents()
    inst_item = canvas._instance_items["inst_a"]
    res_child_item = inst_item.child_node_items["inst_a/res_node"]
    window._on_inline_child_object_move_begin(res_child_item.address)
    window._on_inline_child_object_moved(res_child_item.address, 120.0, 60.0)
    window._on_inline_child_object_move_end(res_child_item.address)
    app.processEvents()

    # Open child definition tab: res_node must already be detached from grp_bottom!
    child_doc = window.open_subblueprint_from_instance("inst_a")
    app.processEvents()
    assert child_doc is not None
    grp_bottom = next(g for g in child_doc.project.groups if g.id == "grp_bottom")
    assert "res_node" not in grp_bottom.node_ids

    # Dragging the empty grp_bottom box must NOT pull res_node along!
    res_before = (
        float(next(n for n in child_doc.project.nodes if n.id == "res_node").position.x),
        float(next(n for n in child_doc.project.nodes if n.id == "res_node").position.y),
    )
    g_item = child_doc.canvas._group_items["grp_bottom"]
    g_item._on_move_begin("grp_bottom")
    g_item.setPos(QPointF(grp_bottom.position.x + 200.0, grp_bottom.position.y - 400.0))
    g_item._on_move_end("grp_bottom")
    app.processEvents()
    res_after = (
        float(next(n for n in child_doc.project.nodes if n.id == "res_node").position.x),
        float(next(n for n in child_doc.project.nodes if n.id == "res_node").position.y),
    )
    assert res_after == pytest.approx(res_before)

    # Also verify child-tab gateway binding guides follow orthogonal routing style.
    window.set_canvas_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    app.processEvents()
    for guide in child_doc.canvas._interface_gateway_projection.binding_items.values():
        assert guide._routing_style == EDGE_ROUTING_ORTHOGONAL

    # Also verify dragging a node directly out of grp_top on canvas detaches it cleanly, and Undo restores it.
    step_a_item = child_doc.canvas._node_items["step_a"]
    window._on_canvas_node_move_begin(["step_a"])
    step_a_item.setPos(QPointF(2000.0, 2000.0))
    window._on_canvas_node_move_end()
    app.processEvents()
    grp_top = next(g for g in child_doc.project.groups if g.id == "grp_top")
    assert "step_a" not in grp_top.node_ids

    window.undo()
    app.processEvents()
    grp_top_restored = next(g for g in child_doc.project.groups if g.id == "grp_top")
    assert "step_a" in grp_top_restored.node_ids
    assert not errors

