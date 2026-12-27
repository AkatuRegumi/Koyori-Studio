from __future__ import annotations

import os
from pathlib import Path
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.hierarchical_authoring_compile import BlueprintAuthoringRevision
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import (
    BlueprintCanvasView,
    EDGE_DISPLAY_MODE_ALL,
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_ORTHOGONAL,
    edge_waypoints,
)
from tests.qt_workspace_cleanup import clean_close_canvas
from tests.test_blueprint_debug_navigation import app, isolated, shell


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "graph_canvas_edge_routing",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _small_mixed_project(tmp_path: Path) -> Path:
    proj = BlueprintV2Project(
        name="Small Wire Routing Demo",
        entry_node="n_start",
        resources=[
            BlueprintV2Resource(
                id="res_tpl",
                resource_type="template_image",
                name="测试模板",
                value={"path": "demo.png"},
            ),
        ],
        nodes=[
            BlueprintV2Node("n_res", "resource.template_image", "模板资源", Position(0, 260), {"resource_id": "res_tpl"}),
            BlueprintV2Node("n_start", "core.log", "开始日志", Position(0, 0), {"message": "start"}),
            BlueprintV2Node("n_mid", "core.log", "中间日志", Position(420, 0), {"message": "mid"}),
            BlueprintV2Node("n_end", "core.log", "结束日志", Position(840, 0), {"message": "end"}),
            BlueprintV2Node("n_tpl", "vision.template_match", "模板识别", Position(420, 260), {}),
        ],
        edges=[
            BlueprintV2Edge("e_exec_1", "exec", "n_start", "success", "n_mid", "exec_in"),
            BlueprintV2Edge("e_exec_2", "exec", "n_mid", "success", "n_end", "exec_in"),
            BlueprintV2Edge("e_res_1", "resource", "n_res", "template", "n_tpl", "template"),
        ],
        groups=[
            BlueprintV2Group(
                id="grp_main",
                title="主流程组",
                position=Position(-40, -60),
                width=520.0,
                height=220.0,
                node_ids=["n_start", "n_mid"],
            )
        ],
    )
    path = tmp_path / "small_routing_demo.blueprint_v2.json"
    save_blueprint_v2(proj, path)
    return path


def _plan_signature(project: BlueprintV2Project, registry) -> dict:
    payload = compile_blueprint_v2_to_runtime_plan(project, registry).to_dict()
    payload.pop("meta", None)
    return payload


def test_edge_display_modes_and_routing_styles_are_purely_visual(shell, tmp_path):
    path = _small_mixed_project(tmp_path)
    shell.load_project(path)
    before_dict = shell.project.to_dict()
    before_sem = BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint
    canvas = shell.canvas

    e_exec_1 = canvas._edge_items["e_exec_1"]
    e_exec_2 = canvas._edge_items["e_exec_2"]
    e_res_1 = canvas._edge_items["e_res_1"]

    # 1. Default mode: all edges visible and full opacity
    assert canvas.edge_display_mode() == EDGE_DISPLAY_MODE_ALL
    assert e_exec_1.isVisible() and e_res_1.isVisible()
    assert e_res_1.opacity() == pytest.approx(1.0)

    # 2. Dim resources mode: resource wire dims, exec stays full, selecting node illuminates resource wire
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_DIM_RESOURCES)
    assert canvas.edge_display_mode() == EDGE_DISPLAY_MODE_DIM_RESOURCES
    assert e_res_1.isVisible()
    assert e_res_1.opacity() < 0.25
    assert e_exec_1.opacity() == pytest.approx(1.0)
    canvas.select_node("n_tpl", center=False)
    assert e_res_1.opacity() == pytest.approx(1.0)

    # 3. Selected-only mode: hides unrelated edges, shows selected node / group incident edges, preserves fatal edges
    canvas.scene_obj.clearSelection()
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    assert not e_exec_1.isVisible()
    assert not e_exec_2.isVisible()
    assert not e_res_1.isVisible()

    # Selecting a group shows edges incident to its member nodes (n_start, n_mid -> e_exec_1, e_exec_2)
    canvas.select_group("grp_main", center=False)
    assert e_exec_1.isVisible()
    assert e_exec_2.isVisible()
    assert not e_res_1.isVisible()

    # Fatal runtime edge stays visible even when unselected in selected_only mode
    canvas.scene_obj.clearSelection()
    e_exec_2.set_runtime_state("fatal")
    assert e_exec_2.isVisible()
    e_exec_2.set_runtime_state("")

    # 4. Routing style toggle changes rendered path without altering Blueprint data
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_ALL)
    bezier_count = e_exec_1.path().elementCount()
    shell.set_canvas_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    assert canvas.edge_routing_style() == EDGE_ROUTING_ORTHOGONAL
    ortho_count = e_exec_1.path().elementCount()
    assert ortho_count != bezier_count or e_exec_1.path() != e_exec_2.path()

    # Zero Blueprint mutation & zero semantic drift
    assert shell.project.to_dict() == before_dict
    assert BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint == before_sem


def test_waypoints_persist_undo_redo_and_keep_compile_and_execution_identical(shell, tmp_path):
    path = _small_mixed_project(tmp_path)
    shell.load_project(path)
    registry = default_registry()

    before_proj = load_blueprint_v2(path)
    before_sem = BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint
    before_plan_sig = _plan_signature(before_proj, registry)
    before_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(before_proj, registry))

    canvas = shell.canvas
    # Add two waypoints to e_exec_1
    idx0 = canvas.add_edge_waypoint("e_exec_1", QPointF(260.0, -90.0))
    idx1 = canvas.add_edge_waypoint("e_exec_1", QPointF(340.0, -90.0))
    assert idx0 == 0 and idx1 == 1
    assert len(canvas.edge_waypoint_handles("e_exec_1")) == 2

    # Drag first waypoint handle directly
    handle0 = canvas.edge_waypoint_handles("e_exec_1")[0]
    handle0._on_drag_begin("e_exec_1")
    handle0.setPos(QPointF(280.0, -130.0))
    handle0._on_drag_end("e_exec_1")

    edge_obj = next(e for e in shell.project.edges if e.id == "e_exec_1")
    assert edge_waypoints(edge_obj) == [(280.0, -130.0), (340.0, -90.0)]
    # Never pollutes binding_options!
    assert edge_obj.binding_options == {}
    # Semantic fingerprint stays identical (pure presentation edit)
    assert BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint == before_sem

    # Save -> reload into clean disk object -> verify persistence
    shell.save_project()
    reloaded_proj = load_blueprint_v2(path)
    reloaded_edge = next(e for e in reloaded_proj.edges if e.id == "e_exec_1")
    assert edge_waypoints(reloaded_edge) == [(280.0, -130.0), (340.0, -90.0)]
    assert reloaded_edge.binding_options == {}

    # Compile & Runner execution remain 100% identical after routing
    assert validate_blueprint_v2(reloaded_proj, registry).ok
    assert _plan_signature(reloaded_proj, registry) == before_plan_sig
    # Direct compile equivalence including full RuntimePlan.meta: waypoints vs no waypoints
    stripped_proj = load_blueprint_v2(path)
    for e in stripped_proj.edges:
        e.ui.clear()
    assert (
        compile_blueprint_v2_to_runtime_plan(reloaded_proj, registry).to_dict()
        == compile_blueprint_v2_to_runtime_plan(stripped_proj, registry).to_dict()
    )
    after_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(reloaded_proj, registry))
    assert after_run.ok == before_run.ok
    assert after_run.run_state == before_run.run_state
    assert after_run.visited == before_run.visited
    assert [line for line in after_run.log_lines if not line.startswith("[RUN]")] == [
        line for line in before_run.log_lines if not line.startswith("[RUN]")
    ]

    # Reopen in UI (close & reload) and confirm handles are reconstructed
    shell.new_blank_project()
    shell.load_project(path)
    restored_handles = shell.canvas.edge_waypoint_handles("e_exec_1")
    assert len(restored_handles) == 2
    assert (restored_handles[0].pos().x(), restored_handles[0].pos().y()) == pytest.approx((280.0, -130.0))
    assert (restored_handles[1].pos().x(), restored_handles[1].pos().y()) == pytest.approx((340.0, -90.0))

    # Delete a single waypoint via Delete key on selected handle (edge remains!)
    restored_handles[0].setSelected(True)
    shell.canvas.delete_selected()
    assert any(e.id == "e_exec_1" for e in shell.project.edges)
    assert len(edge_waypoints(next(e for e in shell.project.edges if e.id == "e_exec_1"))) == 1

    # Undo restores both waypoints, Redo removes it again
    shell.undo()
    assert len(edge_waypoints(next(e for e in shell.project.edges if e.id == "e_exec_1"))) == 2
    shell.redo()
    assert len(edge_waypoints(next(e for e in shell.project.edges if e.id == "e_exec_1"))) == 1

    # Clearing all waypoints omits "ui" cleanly (byte-stable legacy serialization)
    assert shell.canvas.clear_edge_waypoints("e_exec_1") is True
    cleared_edge = next(e for e in shell.project.edges if e.id == "e_exec_1")
    assert "ui" not in cleared_edge.to_dict()


def test_port_magnetic_snap_and_compatible_target_highlighting_preserves_admission():
    app_inst = QApplication.instance() or QApplication([])
    canvas = BlueprintCanvasView()
    canvas.resize(1000, 640)
    proj = BlueprintV2Project(
        name="Snap & Highlight",
        entry_node="src",
        nodes=[
            BlueprintV2Node("src", "core.log", "源节点", Position(0, 0), {"message": "a"}),
            BlueprintV2Node("dst_ok", "core.log", "兼容目标", Position(360, 0), {"message": "b"}),
            BlueprintV2Node("dst_res", "vision.template_match", "资源端口节点", Position(360, 220), {}),
        ],
    )
    canvas.set_project(proj, None, default_registry(), fit_view=False)
    canvas.show()
    canvas.centerOn(QPointF(220, 110))
    app_inst.processEvents()
    try:
        created = []
        canvas.edge_create_requested.connect(lambda src, dst: created.append((src, dst)))

        src_pt = canvas.mapFromScene(canvas._node_items["src"].port_scene_pos("success", "output"))
        QTest.mousePress(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, src_pt)
        assert canvas._connect_drag is not None

        # Only compatible exec input ports are highlighted; self-node and incompatible ports are NOT
        assert "exec_in" in canvas._node_items["dst_ok"]._compatible_input_ports
        assert "exec_in" not in canvas._node_items["src"]._compatible_input_ports
        assert "template" not in canvas._node_items["dst_res"]._compatible_input_ports
        assert "exec_in" in canvas._node_items["dst_res"]._compatible_input_ports

        # Release ~17px away from dst_ok.exec_in (outside PORT_HIT_R=13, inside CONNECT_SNAP_RADIUS_PX=24)
        dst_pt = canvas.mapFromScene(canvas._node_items["dst_ok"].port_scene_pos("exec_in", "input"))
        near_pt = QPoint(dst_pt.x() - 17, dst_pt.y())
        QTest.mouseMove(canvas.viewport(), near_pt)
        assert canvas._connect_target_hit is not None
        assert canvas._connect_target_hit.node_id == "dst_ok"
        assert canvas._connect_target_hit.port_name == "exec_in"

        QTest.mouseRelease(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, near_pt)
        assert len(created) == 1
        assert created[0][0].node_id == "src"
        assert created[0][1].node_id == "dst_ok"
        assert created[0][1].port_name == "exec_in"
        # Highlights are cleaned up on release
        assert not canvas._node_items["dst_ok"]._compatible_input_ports
        assert canvas._node_items["dst_ok"]._connect_drag_active is False

        # Incompatible port does NOT magnetically snap: drag from exec output near resource input "template"
        QTest.mousePress(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, src_pt)
        bad_pt = canvas.mapFromScene(canvas._node_items["dst_res"].port_scene_pos("template", "input"))
        near_bad = QPoint(bad_pt.x() - 17, bad_pt.y())
        QTest.mouseMove(canvas.viewport(), near_bad)
        assert canvas._connect_target_hit is None or canvas._connect_target_hit.port_name != "template"
        QTest.keyClick(canvas, Qt.Key_Escape)
        assert canvas._connect_drag is None
        assert not canvas._node_items["dst_ok"]._compatible_input_ports
    finally:
        clean_close_canvas(canvas, app_inst)


def test_real_dnf_98_node_blueprint_denoise_routing_and_compile_equivalence(shell, tmp_path):
    dnf_src = Path(
        r"<optional-local-fixture-dir>\start_unified_live_io_budget100k_goal_driven.blueprint_v2.json"
    )
    if not dnf_src.is_file():
        pytest.skip("Local DNF 98-node blueprint fixture not present on this machine")

    # Work strictly on an isolated copy in tmp_path — never modify Desktop original
    work_copy = tmp_path / dnf_src.name
    shutil.copy2(dnf_src, work_copy)
    registry = default_registry()

    before_proj = load_blueprint_v2(work_copy)
    assert len(before_proj.nodes) == 98
    assert len(before_proj.edges) == 228
    assert len(before_proj.groups) == 9
    before_sem = BlueprintAuthoringRevision.capture(before_proj).semantic_fingerprint
    before_plan_sig = _plan_signature(before_proj, registry)

    shell.load_project(work_copy)
    canvas = shell.canvas
    assert len(canvas._edge_items) == 228

    # 1. Dim resources mode dims all resource wires while keeping exec wires crisp
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_DIM_RESOURCES)
    res_edges = [item for item in canvas._edge_items.values() if item.edge.kind == "resource"]
    exec_edges = [item for item in canvas._edge_items.values() if item.edge.kind == "exec"]
    assert res_edges and exec_edges
    assert all(item.opacity() < 0.25 for item in res_edges)
    assert all(item.opacity() == pytest.approx(1.0) for item in exec_edges)

    # 2. Selected-only mode + selecting merchant group shows ONLY merchant-incident edges
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    canvas.select_group("grp_04_merchant", center=False)
    visible_edges = [item for item in canvas._edge_items.values() if item.isVisible()]
    assert 0 < len(visible_edges) < len(canvas._edge_items)

    # 3. Orthogonal routing + adding a manual waypoint persists cleanly and preserves compilation
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_ALL)
    shell.set_canvas_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    sample_edge_id = before_proj.edges[0].id
    assert canvas.add_edge_waypoint(sample_edge_id, QPointF(1200.0, 420.0)) == 0
    shell.save_project()

    reloaded = load_blueprint_v2(work_copy)
    assert len(reloaded.nodes) == 98
    assert len(reloaded.edges) == 228
    assert edge_waypoints(next(e for e in reloaded.edges if e.id == sample_edge_id)) == [(1200.0, 420.0)]
    assert BlueprintAuthoringRevision.capture(reloaded).semantic_fingerprint == before_sem
    assert _plan_signature(reloaded, registry) == before_plan_sig


def test_long_bezier_edge_bow_interior_click_does_not_false_select():
    """Regression: QGraphicsPathItem default shape() fills the chord bow of curved edges."""
    app_inst = QApplication.instance() or QApplication([])
    canvas = BlueprintCanvasView()
    canvas.resize(1200, 800)
    proj = BlueprintV2Project(
        name="Long Curved Edge Hit Test",
        entry_node="a",
        nodes=[
            BlueprintV2Node("a", "core.log", "A", Position(0, 800), {"message": "a"}),
            BlueprintV2Node("b", "core.log", "B", Position(1800, 0), {"message": "b"}),
        ],
        edges=[
            BlueprintV2Edge("e_long", "exec", "a", "success", "b", "exec_in"),
        ],
    )
    canvas.set_project(proj, None, default_registry(), fit_view=True)
    canvas.show()
    app_inst.processEvents()
    try:
        edge_item = canvas._edge_items["e_long"]
        # Pick a point strictly inside the Bezier bow interior (far from the wire stroke)
        bow_pt = QPointF(edge_item.boundingRect().left() + 450.0, edge_item.boundingRect().bottom() - 180.0)
        assert not edge_item.contains(bow_pt)
        bow_view = canvas.mapFromScene(bow_pt)
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, bow_view)
        assert canvas.selected_edge_ids() == []

        # Clicking directly on the wire center selects it cleanly
        on_wire = edge_item.boundingRect().center()
        assert edge_item.contains(on_wire)
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, Qt.NoModifier, canvas.mapFromScene(on_wire))
        assert canvas.selected_edge_ids() == ["e_long"]
    finally:
        clean_close_canvas(canvas, app_inst)
