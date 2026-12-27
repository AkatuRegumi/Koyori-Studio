from __future__ import annotations

import os
from pathlib import Path
import shutil
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QImage, QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QDialog, QGraphicsSceneContextMenuEvent, QInputDialog, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
)

from automation_studio.blueprint_live_patch import build_stage_context_packet
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2Watcher,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.hierarchical_authoring_compile import BlueprintAuthoringRevision
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
    preflight_selected_graph_subblueprint_extraction,
    suggest_stable_module_id,
)
from automation_studio.ui_qt.canvas import graph_canvas_input_profile as canvas_ui
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import (
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
    EDGE_ROUTING_ORTHOGONAL,
    edge_waypoints,
)
from automation_studio.ui_qt.dialogs.selected_graph_subblueprint_dialog import (
    SelectedGraphSubBlueprintDialog,
)
from automation_studio.ui_qt.dialogs import stage_ai_dialog
from tests.test_blueprint_debug_navigation import app, isolated, shell
from tests.test_subblueprint_inline_expand_ux_qt import _make_parent_with_instances


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "graph_canvas_group_and_subblueprint_extraction",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _small_groupable_project(tmp_path: Path) -> Path:
    proj = BlueprintV2Project(
        name="Small Group Extraction Demo",
        entry_node="n_entry",
        nodes=[
            BlueprintV2Node("n_entry", "core.log", "根入口", Position(0, 0), {"message": "entry"}),
            BlueprintV2Node("n_step1", "core.log", "步骤一", Position(360, 0), {"message": "step1"}),
            BlueprintV2Node("n_step2", "core.log", "步骤二", Position(720, 40), {"message": "step2"}),
            BlueprintV2Node("n_exit", "core.log", "结束", Position(1120, 0), {"message": "exit"}),
        ],
        edges=[
            BlueprintV2Edge("e_in", "exec", "n_entry", "success", "n_step1", "exec_in"),
            BlueprintV2Edge("e_mid", "exec", "n_step1", "success", "n_step2", "exec_in"),
            BlueprintV2Edge("e_out", "exec", "n_step2", "success", "n_exit", "exec_in"),
        ],
    )
    path = tmp_path / "small_group_demo.blueprint_v2.json"
    save_blueprint_v2(proj, path)
    return path


def _plan_exec_payload(project: BlueprintV2Project, registry, *, source_path: Path | None = None) -> dict:
    payload = compile_blueprint_v2_to_runtime_plan(project, registry, source_path=source_path).to_dict()
    payload.pop("meta", None)
    return payload


def _canvas_menu(window):
    return next(action.menu() for action in window.menuBar().actions() if action.text() == "画布")


def _press_canvas_undo(window, app):
    window.activateWindow()
    window.canvas.setFocus()
    app.processEvents()
    QTest.keyClick(window.canvas.viewport(), Qt.Key_Z, Qt.ControlModifier)


@pytest.mark.parametrize("source", ["context_menu", "menu_bar"])
def test_create_empty_stage_group_at_canvas_position_and_undo(shell, app, tmp_path, monkeypatch, source):
    shell.load_project(_small_groupable_project(tmp_path))
    canvas = shell.canvas
    canvas.centerOn(QPointF(400, 310))
    point = canvas.viewport().rect().center()
    expected = canvas.mapToScene(point)
    initial_undo = len(shell.undo_stack)

    class CreateMenu(QMenu):
        def exec(self, *_args):
            assert not next(action for action in self.actions() if action.text() == "全部折叠分组").isEnabled()
            return next(action for action in self.actions() if action.text() == "新建空白阶段分组…")

    def fill_fields():
        dialog = app.activeModalWidget()
        dialog.findChild(QLineEdit).setText("阶段一")
        dialog.findChild(QPlainTextEdit).setPlainText("等待画面稳定")
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "创建").click()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(fill_fields)
    if source == "context_menu":
        monkeypatch.setattr(canvas_ui, "QMenu", CreateMenu)
        assert canvas.itemAt(point) is None
        timer.start(0)
        canvas.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Mouse, point, canvas.viewport().mapToGlobal(point)))
    else:
        menu = _canvas_menu(shell)
        assert not next(action for action in menu.actions() if action.text() == "全部展开分组").isEnabled()
        timer.start(0)
        next(action for action in menu.actions() if action.text() == "新建空白阶段分组…").trigger()
    timer.stop()

    group, = shell.project.groups
    assert (group.title, group.width, group.height, group.node_ids) == ("阶段一", 440, 280, [])
    assert group.position == Position(expected.x(), expected.y())
    assert group.ui["stage_brief"] == "等待画面稳定"
    assert shell.canvas._group_items[group.id].isSelected()
    assert len(shell.undo_stack) == initial_undo + 1
    _press_canvas_undo(shell, app)
    assert shell.project.groups == []


def test_canvas_stage_group_reviews_scoped_mcp_patch_and_undoes_in_place(shell, app, isolated, tmp_path, monkeypatch):
    path = _small_groupable_project(tmp_path / "examples")
    project = load_blueprint_v2(path)
    project.groups = [
        BlueprintV2Group("empty", "空白阶段", position=Position(0, 280)),
        BlueprintV2Group("other", "其他阶段", node_ids=["n_step1"]),
    ]
    project.resources.append(BlueprintV2Resource("shared", "region", value={"x": 1, "y": 1, "width": 20, "height": 20}))
    project.nodes.append(BlueprintV2Node("roi", "resource.region", params={"resource_id": "shared"}))
    save_blueprint_v2(project, path)
    shell.load_project(path)
    shell.canvas.select_group("empty")
    panel = shell.details
    panel._group_stage_brief_edit.setPlainText("识别共享区域内的标记")
    next(button for button in panel.findChildren(QPushButton) if button.text() == "应用分组修改").click()
    shell._toggle_group_collapsed("empty", True)
    shell.save_project()
    assert load_blueprint_v2(path).groups[0].ui["stage_brief"] == "识别共享区域内的标记"
    packet = build_stage_context_packet(shell.project, path, group_id="empty", registry=shell.registry)
    assert packet["brief"] == "识别共享区域内的标记"
    assert packet["nodes"] == []
    assert not panel._group_review_button.isEnabled()

    monkeypatch.setattr(stage_ai_dialog, "create_stage_provider_host",
                        lambda: SimpleNamespace(diagnostics=lambda: {"registered_identities": []}))
    next(button for button in panel.findChildren(QPushButton) if button.text() == "交给 AI 修改").click()
    ai_dialog = shell.findChild(stage_ai_dialog.StageAIDialog)
    assert ai_dialog.packet["scope_group_id"] == "empty"
    assert "koyori_propose_blueprint_patch" in ai_dialog.packet["mcp_handoff_prompt"]
    ai_dialog.close()

    next(button for button in panel.findChildren(QPushButton) if button.text() == "导出上下文").click()
    context = next(dialog for dialog in shell.findChildren(QDialog) if dialog.windowTitle() == "阶段上下文")
    assert packet["brief"] in context.findChild(QPlainTextEdit).toPlainText()
    context.close()

    gateway = KoyoriMcpGateway(tmp_path)
    for outside_op in (
        {"op": "update_node_params", "node_id": "n_step1", "params": {"message": "越界"}},
        {"op": "update_resource_value", "resource_id": "shared", "value": {"x": 3}},
    ):
        denied = gateway.koyori_propose_blueprint_patch(str(path), packet["base_sha256"], [outside_op],
                                                       scope_group_id="empty")
        assert not denied["ok"]
        assert denied["issues"][0]["code"] == "PATCH_OUT_OF_STAGE_SCOPE"

    original = path.read_bytes()
    operations = [
        {"op": "add_node", "node": {"id": "observe", "spec": "watcher.color_match"}},
        {"op": "add_node", "node": {"id": "log", "spec": "core.log", "params": {"message": "识别完成"}}},
        {"op": "add_edge", "edge": {"id": "observe_log", "kind": "exec", "src_node": "observe",
                                   "src_port": "success", "dst_node": "log", "dst_port": "exec_in"}},
        {"op": "add_edge", "edge": {"id": "roi_observe", "kind": "resource", "src_node": "roi",
                                   "src_port": "region", "dst_node": "observe", "dst_port": "region"}},
    ]
    proposal = gateway.koyori_propose_blueprint_patch(str(path), packet["base_sha256"], operations,
                                                     scope_group_id="empty")
    assert proposal["ok"], proposal
    shell._check_external_blueprint_changes()
    item = shell.canvas._group_items["empty"]
    assert item.pending_patch_label == "1 条待审"
    assert panel._group_review_button.isEnabled()
    assert panel._group_review_button.text() == "审阅补丁 (1)"
    assert shell._find_group("empty").node_ids == []

    assert item.group.collapsed
    initial_undo = len(shell.undo_stack)

    class ReviewMenu(QMenu):
        def exec(self, *_args):
            actions = {action.text(): action for action in self.actions()}
            assert actions["导出此分组上下文…"].isEnabled()
            assert actions["交给 AI 修改此分组…"].isEnabled()
            review = actions["审阅此分组补丁 (1)"]
            assert review.isEnabled()
            return review

    monkeypatch.setattr(canvas_ui, "QMenu", ReviewMenu)
    shell.canvas._group_items["empty"].contextMenuEvent(QGraphicsSceneContextMenuEvent())
    review = next(dialog for dialog in shell.findChildren(QDialog) if dialog.windowTitle() == "外部蓝图提案差异")
    next(button for button in review.findChildren(QPushButton) if button.text() == "应用到当前画布").click()
    assert shell._find_group("empty").node_ids == ["observe", "log"]
    assert shell._find_group("other").node_ids == ["n_step1"]
    assert {"observe_log", "roi_observe"} <= {edge.id for edge in shell.project.edges}
    assert gateway.koyori_get_patch_status(proposal["proposal_id"])["status"] == "applied"
    assert shell.canvas._group_items["empty"].pending_patch_label == ""
    assert len(shell.undo_stack) == initial_undo + 1
    app.processEvents()
    QTest.keyClick(shell.canvas.viewport(), Qt.Key_Z, Qt.ControlModifier)
    assert shell._find_group("empty").node_ids == []
    assert not {"observe", "log"} & shell.project.node_map().keys()
    assert path.read_bytes() == original
    assert list(path.parent.glob("*.blueprint_v2.json")) == [path]


def test_canvas_bulk_groups_toggle_and_undo_preserve_mixed_state_and_brief(shell, app, tmp_path):
    path = _small_groupable_project(tmp_path)
    project = load_blueprint_v2(path)
    project.groups = [
        BlueprintV2Group("open", "阶段一", node_ids=["n_step1"], ui={"stage_brief": "先读取状态"}),
        BlueprintV2Group("closed", "阶段二", node_ids=["n_step2"], collapsed=True, position=Position(650, 0)),
    ]
    save_blueprint_v2(project, path)
    shell.load_project(path)
    menu = _canvas_menu(shell)
    actions = {action.text(): action for action in menu.actions()}
    initial_undo = len(shell.undo_stack)

    class RecordingPainter(QPainter):
        def __init__(self, image):
            super().__init__(image)
            self.labels = []

        def drawText(self, rect, flags, label):
            self.labels.append(label)
            super().drawText(rect, flags, label)

    for label, collapsed in (("全部折叠分组", True), ("全部展开分组", False)):
        assert actions[label].isEnabled()
        actions[label].trigger()
        assert [group.collapsed for group in shell.project.groups] == [collapsed, collapsed]
        assert len(shell.undo_stack) == initial_undo + 1
        assert shell.canvas._node_items["n_step1"].isVisible() is not collapsed
        if collapsed:
            item = shell.canvas._group_items["open"]
            image = QImage(440, 280, QImage.Format_ARGB32)
            painter = RecordingPainter(image)
            item.paint(painter, None)
            painter.end()
            assert "先读取状态" in painter.labels
        _press_canvas_undo(shell, app)
        assert [group.collapsed for group in shell.project.groups] == [False, True]


def _drag_to(canvas, item, position, app):
    grip = QPointF(95, 20)
    start = item.mapToScene(grip)
    end = position + grip
    canvas.resetTransform()
    canvas.scale(0.6, 0.6)
    canvas.centerOn((start + end) * 0.5)
    app.processEvents()
    view = canvas.viewport()
    start_view = canvas.mapFromScene(start)
    end_view = canvas.mapFromScene(end)
    assert view.rect().contains(start_view)
    assert canvas._graph_object_item_at(start_view) is item
    for kind, point, button, buttons in (
        (QEvent.MouseButtonPress, start_view, Qt.LeftButton, Qt.LeftButton),
        (QEvent.MouseMove, (start_view + end_view) / 2, Qt.NoButton, Qt.LeftButton),
        (QEvent.MouseMove, end_view, Qt.NoButton, Qt.LeftButton),
        (QEvent.MouseButtonRelease, end_view, Qt.LeftButton, Qt.NoButton),
    ):
        app.sendEvent(view, QMouseEvent(kind, QPointF(point), QPointF(view.mapToGlobal(point)),
                                        button, buttons, Qt.NoModifier))
        app.processEvents()
    assert (item.pos() - position).manhattanLength() < 5, (item.pos(), position)


def test_node_drag_detaches_rejoins_and_changes_group_with_one_undo(shell, app, tmp_path):
    path = _small_groupable_project(tmp_path)
    project = load_blueprint_v2(path)
    project.groups = [
        BlueprintV2Group("first", "A", Position(300, -48), 360, 220, node_ids=["n_step1"]),
        BlueprintV2Group("second", "B", Position(800, -48), 370, 220),
    ]
    save_blueprint_v2(project, path)
    shell.load_project(path)
    initial_undo = len(shell.undo_stack)
    item = shell.canvas._node_items["n_step1"]
    start = item.pos()
    _drag_to(shell.canvas, item, QPointF(610, 360), app)
    assert not shell._find_group("first").node_ids
    assert not shell._find_group("second").node_ids
    _drag_to(shell.canvas, item, start, app)
    assert shell._find_group("first").node_ids == ["n_step1"]
    rejoined = item.pos()
    _drag_to(shell.canvas, item, QPointF(840, 0), app)
    assert not shell._find_group("first").node_ids
    assert shell._find_group("second").node_ids == ["n_step1"]
    assert len(shell.undo_stack) == initial_undo + 3
    shell.undo()
    assert shell._find_group("first").node_ids == ["n_step1"]
    assert not shell._find_group("second").node_ids
    assert shell.canvas._node_items["n_step1"].pos() == rejoined


def test_overlap_keeps_owner_and_admits_unowned_to_smallest_later_group(shell, app, tmp_path):
    path = _small_groupable_project(tmp_path)
    project = load_blueprint_v2(path)
    project.groups = [
        BlueprintV2Group("original", "原组", Position(300, -80), 460, 310, node_ids=["n_step1"]),
        BlueprintV2Group("earlier", "较小", Position(340, -50), 300, 230),
        BlueprintV2Group("later", "同面积靠后", Position(340, -50), 300, 230),
        BlueprintV2Group("closed", "折叠组", Position(365, -10), 185, 145, collapsed=True),
    ]
    save_blueprint_v2(project, path)
    shell.load_project(path)
    canvas = shell.canvas
    _drag_to(canvas, canvas._node_items["n_step1"], QPointF(390, 18), app)
    assert shell._find_group("original").node_ids == ["n_step1"]
    assert not shell._find_group("later").node_ids
    _drag_to(canvas, canvas._node_items["n_step2"], QPointF(450, 60), app)
    assert shell._find_group("later").node_ids == ["n_step2"]
    assert not shell._find_group("earlier").node_ids
    assert not shell._find_group("closed").node_ids


def test_mixed_group_moves_collapses_fits_and_rejoins_expanded_instance(shell, app, tmp_path):
    path, child_path = _make_parent_with_instances(tmp_path, two_instances=True)
    child = load_blueprint_v2(child_path)
    child.edges = [edge for edge in child.edges if edge.kind == "exec"]
    save_blueprint_v2(child, child_path)
    project = load_blueprint_v2(path)
    project.edges[0].src_port = "success"
    save_blueprint_v2(project, path)
    shell.load_project(path)
    canvas = shell.canvas
    canvas.set_instance_expanded("inst_a", True)
    instance = canvas._instance_items["inst_a"]
    canvas._node_items["start"].setSelected(True)
    instance.setSelected(True)
    QTest.keyClick(canvas, Qt.Key_G, Qt.ControlModifier)
    group, = shell.project.groups
    group_id = group.id
    assert group.node_ids == ["start", "inst_a"]
    assert canvas.is_instance_expanded("inst_a")

    group_item = canvas._group_items[group_id]
    instance = canvas._instance_items["inst_a"]
    original_position = instance.pos()
    original_depth = len(shell.undo_stack)
    group_item._on_move_begin(group_id)
    group_item.setPos(group_item.pos() + QPointF(70, 30))
    group_item._on_move_end(group_id)
    assert len(shell.undo_stack) == original_depth + 1
    assert instance.pos() == original_position + QPointF(70, 30)
    model = shell.project.subblueprint_instance_map()["inst_a"]
    assert QPointF(model.position.x, model.position.y) == instance.pos()
    shell.undo()
    assert canvas._instance_items["inst_a"].pos() == original_position

    shell._fit_group_to_members(group_id)
    assert shell._find_group(group_id).node_ids == ["start", "inst_a"]
    group_item = canvas._group_items[group_id]
    instance = canvas._instance_items["inst_a"]
    assert group_item.sceneBoundingRect().contains(instance.sceneBoundingRect())
    registry = default_registry()
    before_semantics = BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint
    before_plan = _plan_exec_payload(shell.project, registry, source_path=path)
    internal = canvas._edge_items["e_start_a"]
    boundary = canvas._edge_items["e_a_b"]
    child_items = list(instance.child_node_items.values())
    child_edges = list(instance.child_edge_items.values())
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    canvas.select_group(group_id, center=False)
    assert child_items and child_edges and all(item.isVisible() for item in child_edges)
    assert internal.isVisible() and boundary.isVisible()

    shell._toggle_group_collapsed(group_id, True)
    assert canvas.is_instance_expanded("inst_a")
    assert not instance.isVisible() and not internal.isVisible()
    assert all(not item.isVisible() for item in [*child_items, *child_edges])
    assert boundary.isVisible()
    assert boundary._collapsed_src_anchor == group_item.collapsed_anchor_scene_pos("output")
    assert BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint == before_semantics
    assert _plan_exec_payload(shell.project, registry, source_path=path) == before_plan
    shell._toggle_group_collapsed(group_id, False)
    assert instance.isVisible() and internal.isVisible() and boundary._collapsed_src_anchor is None
    assert all(item.isVisible() for item in [*child_items, *child_edges])
    assert _plan_exec_payload(shell.project, registry, source_path=path) == before_plan

    canvas.scene_obj.clearSelection()
    _drag_to(canvas, instance, original_position + QPointF(0, 620), app)
    assert shell._find_group(group_id).node_ids == ["start"]
    left_position = instance.pos()
    _drag_to(canvas, instance, original_position, app)
    assert shell._find_group(group_id).node_ids == ["start", "inst_a"]
    shell.undo()
    assert canvas._instance_items["inst_a"].pos() == left_position
    assert shell._find_group(group_id).node_ids == ["start"]


def test_absorb_menu_claims_only_unowned_nodes_and_instances_and_refuses_extraction(shell, tmp_path, monkeypatch):
    path, _ = _make_parent_with_instances(tmp_path, two_instances=True)
    project = load_blueprint_v2(path)
    project.groups = [
        BlueprintV2Group("target", "吸纳组", Position(-50, -10), 1260, 320),
        BlueprintV2Group("owner", "原分组", Position(855, 35), 320, 250, node_ids=["inst_b"]),
    ]
    save_blueprint_v2(project, path)
    shell.load_project(path)
    item = shell.canvas._group_items["target"]
    event = QGraphicsSceneContextMenuEvent()
    selected = "吸纳框内未分组对象"

    class SelectingMenu(QMenu):
        def exec(self, _point):
            return next(action for action in self.actions() if action.text() == selected)

    monkeypatch.setattr(canvas_ui, "QMenu", SelectingMenu)
    depth = len(shell.undo_stack)
    item.contextMenuEvent(event)
    assert shell._find_group("target").node_ids == ["start", "inst_a"]
    assert shell._find_group("owner").node_ids == ["inst_b"]
    assert len(shell.undo_stack) == depth + 1
    assert "已吸纳 2 个对象" in shell.status.currentMessage()
    item.contextMenuEvent(event)
    assert len(shell.undo_stack) == depth + 1
    assert "框内无未分组对象" in shell.status.currentMessage()

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: warnings.append(text))
    selected = "封装为子蓝图..."
    item.contextMenuEvent(event)
    assert warnings and "分组包含子蓝图实例" in warnings[0]
    assert len(shell.undo_stack) == depth + 1
    shell.undo()
    assert not shell._find_group("target").node_ids
    assert shell._find_group("owner").node_ids == ["inst_b"]


def test_ctrl_g_group_creation_bounds_move_resize_rename_and_undo(shell, tmp_path, monkeypatch):
    path = _small_groupable_project(tmp_path)
    shell.load_project(path)
    canvas = shell.canvas

    # Add a P1 manual waypoint on internal edge e_mid before grouping
    assert canvas.add_edge_waypoint("e_mid", QPointF(620.0, -70.0)) == 0

    # Select n_step1 and n_step2, trigger real Ctrl+G shortcut on canvas
    canvas.select_nodes(["n_step1", "n_step2"], center=False)
    QTest.keyClick(canvas, Qt.Key_G, Qt.ControlModifier)
    assert len(shell.project.groups) == 1
    group = shell.project.groups[0]
    assert set(group.node_ids) == {"n_step1", "n_step2"}

    # Bounding box fully encloses actual BlueprintNodeItem rects with clean padding
    item1 = canvas._node_items["n_step1"]
    item2 = canvas._node_items["n_step2"]
    assert group.position.x < 360.0
    assert group.position.y < 0.0
    assert group.position.x + group.width > 720.0 + item2.boundingRect().width()
    assert group.position.y + group.height > 40.0 + item2.boundingRect().height()

    # Whole-group move records ONE single Undo entry and moves member nodes + internal waypoints
    undo_before = len(shell.undo_stack)
    orig_gpos = (group.position.x, group.position.y)
    orig_n1 = (shell._find_node("n_step1").position.x, shell._find_node("n_step1").position.y)
    orig_wp = edge_waypoints(shell._find_edge("e_mid"))

    g_item = canvas._group_items[group.id]
    g_item._on_move_begin(group.id)
    g_item.setPos(QPointF(orig_gpos[0] + 60.0, orig_gpos[1] + 30.0))
    g_item.setPos(QPointF(orig_gpos[0] + 100.0, orig_gpos[1] + 50.0))
    g_item._on_move_end(group.id)

    assert len(shell.undo_stack) == undo_before + 1
    assert (shell._find_node("n_step1").position.x, shell._find_node("n_step1").position.y) == pytest.approx(
        (orig_n1[0] + 100.0, orig_n1[1] + 50.0)
    )
    assert edge_waypoints(shell._find_edge("e_mid")) == [
        (round(orig_wp[0][0] + 100.0, 1), round(orig_wp[0][1] + 50.0, 1))
    ]

    # Single Ctrl+Z reverts group, member nodes, and internal waypoints together
    shell.undo()
    assert (shell._find_node("n_step1").position.x, shell._find_node("n_step1").position.y) == pytest.approx(orig_n1)
    assert edge_waypoints(shell._find_edge("e_mid")) == orig_wp

    # Resize region atomically + fit back to members + rename title
    g_id = shell.project.groups[0].id
    shell._on_canvas_group_resize_begin(g_id)
    shell._on_canvas_group_resized(g_id, 900.0, 420.0)
    shell._on_canvas_group_resize_end(g_id)
    assert (shell._find_group(g_id).width, shell._find_group(g_id).height) == (900.0, 420.0)

    shell._fit_group_to_members(g_id)
    assert shell._find_group(g_id).width < 900.0

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **kw: ("战斗处理模块", True)))
    shell._rename_group_dialog(g_id)
    assert shell._find_group(g_id).title == "战斗处理模块"


def test_group_visual_collapse_expand_preserves_positions_p1_wires_and_compilation(shell, tmp_path):
    path = _small_groupable_project(tmp_path)
    shell.load_project(path)
    registry = default_registry()
    canvas = shell.canvas

    # Add P1 waypoint on internal edge and boundary edge, then create group
    canvas.add_edge_waypoint("e_mid", QPointF(620.0, -60.0))
    canvas.add_edge_waypoint("e_in", QPointF(240.0, -40.0))
    shell._create_group_from_selection(["n_step1", "n_step2"])
    group = shell.project.groups[0]
    g_id = group.id
    orig_w, orig_h = group.width, group.height
    orig_n1 = (shell._find_node("n_step1").position.x, shell._find_node("n_step1").position.y)
    orig_n2 = (shell._find_node("n_step2").position.x, shell._find_node("n_step2").position.y)
    orig_mid_wp = edge_waypoints(shell._find_edge("e_mid"))
    orig_in_wp = edge_waypoints(shell._find_edge("e_in"))

    before_sem = BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint
    before_plan = _plan_exec_payload(shell.project, registry)
    before_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(shell.project, registry))

    # Pure visual collapse
    shell._toggle_group_collapsed(g_id, True)
    assert shell._find_group(g_id).collapsed is True
    assert (shell._find_group(g_id).width, shell._find_group(g_id).height) == (orig_w, orig_h)
    assert not canvas._node_items["n_step1"].isVisible()
    assert not canvas._node_items["n_step2"].isVisible()
    assert not canvas._edge_items["e_mid"].isVisible()
    assert all(not h.isVisible() for h in canvas.edge_waypoint_handles("e_mid"))
    assert canvas._edge_items["e_in"].isVisible()
    assert canvas._edge_items["e_out"].isVisible()
    assert canvas._group_items[g_id]._boundary_summary == (1, 1, 1)

    # Hidden internal edge cannot be falsely picked while collapsed
    hidden_wp_view = canvas.mapFromScene(QPointF(620.0, -60.0))
    picked = canvas._nearest_edge_item_at(hidden_wp_view)
    assert picked is None or picked.edge.id != "e_mid"

    # P1 denoise & orthogonal routing remain compatible with collapsed group
    shell.set_canvas_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_SELECTED_ONLY)
    canvas.select_group(g_id, center=False)
    assert canvas._edge_items["e_in"].isVisible()
    assert canvas._edge_items["e_out"].isVisible()
    assert not canvas._edge_items["e_mid"].isVisible()

    # Compilation, semantic fingerprint, and execution remain 100% identical while collapsed
    assert BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint == before_sem
    assert _plan_exec_payload(shell.project, registry) == before_plan
    collapsed_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(shell.project, registry))
    assert collapsed_run.ok == before_run.ok and collapsed_run.visited == before_run.visited

    # Save -> reload preserves collapsed visual state cleanly
    shell.save_project()
    shell.new_blank_project()
    shell.load_project(path)
    assert shell._find_group(g_id).collapsed is True
    assert not shell.canvas._node_items["n_step1"].isVisible()
    assert not shell.canvas._edge_items["e_mid"].isVisible()

    # Expand restores all member nodes, exact positions, internal edge, and P1 waypoints
    shell._toggle_group_collapsed(g_id, False)
    assert shell._find_group(g_id).collapsed is False
    assert shell.canvas._node_items["n_step1"].isVisible()
    assert shell.canvas._node_items["n_step2"].isVisible()
    assert (shell._find_node("n_step1").position.x, shell._find_node("n_step1").position.y) == pytest.approx(orig_n1)
    assert (shell._find_node("n_step2").position.x, shell._find_node("n_step2").position.y) == pytest.approx(orig_n2)
    assert edge_waypoints(shell._find_edge("e_mid")) == orig_mid_wp
    assert edge_waypoints(shell._find_edge("e_in")) == orig_in_wp
    assert len(shell.canvas.edge_waypoint_handles("e_mid")) == 1


def test_group_extract_to_subblueprint_preflight_chinese_errors_and_undo_file_lifecycle(shell, tmp_path, monkeypatch):
    path = _small_groupable_project(tmp_path)
    shell.load_project(path)
    registry = default_registry()

    # 1. Stable ASCII module_id suggestion from pure Chinese name
    cid = suggest_stable_module_id("神秘商店购票", parent_project=shell.project, parent_path=path)
    assert cid.isascii() and cid[0].isalpha()

    # 2. Preflight rejects root entry node with explicit Chinese explanation
    pf_entry = preflight_selected_graph_subblueprint_extraction(
        shell.project,
        parent_path=path,
        registry=registry,
        selected_node_ids=["n_entry", "n_step1"],
    )
    assert not pf_entry.eligible
    assert "根入口" in pf_entry.reason_zh

    # 3. Preflight rejects cross-boundary Watcher with explicit Chinese explanation
    shell.project.watchers.append(
        BlueprintV2Watcher(id="w_cross", name="跨界监视器", watch_node="n_entry", target_node="n_step1")
    )
    pf_watch = preflight_selected_graph_subblueprint_extraction(
        shell.project,
        parent_path=path,
        registry=registry,
        selected_node_ids=["n_step1", "n_step2"],
    )
    assert not pf_watch.eligible
    assert "Watcher" in pf_watch.reason_zh
    shell.project.watchers.clear()

    # 4. Preflight rejects selection with no incoming boundary edges
    pf_no_in = preflight_selected_graph_subblueprint_extraction(
        shell.project,
        parent_path=path,
        registry=registry,
        selected_node_ids=["n_step2"],
    )
    # n_step2 DOES have incoming e_mid; test isolated node with no incoming edge
    shell.project.nodes.append(BlueprintV2Node("n_iso", "core.log", "孤立节点", Position(0, 400), {"message": "x"}))
    pf_iso = preflight_selected_graph_subblueprint_extraction(
        shell.project,
        parent_path=path,
        registry=registry,
        selected_node_ids=["n_iso"],
    )
    assert not pf_iso.eligible
    assert "进入连线" in pf_iso.reason_zh
    shell.project.nodes = [n for n in shell.project.nodes if n.id != "n_iso"]

    # 5. Real extraction directly from a Group via canonical selected_graph_subblueprint_authoring
    before_run = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(shell.project, registry))
    shell._create_group_from_selection(["n_step1", "n_step2"])
    g_id = shell.project.groups[0].id
    shell._find_group(g_id).title = "双步处理子流程"

    captured_dialog_args = {}

    def _fake_exec(self_dialog):
        captured_dialog_args["module_id"] = self_dialog.module_id_edit.text()
        captured_dialog_args["display_name"] = self_dialog.display_name_edit.text()
        self_dialog.module_id_edit.setText("two_step_child")
        return QDialog.Accepted

    monkeypatch.setattr(SelectedGraphSubBlueprintDialog, "exec", _fake_exec)
    shell.extract_group_to_subblueprint_dialog(g_id)

    assert captured_dialog_args["display_name"] == "双步处理子流程"
    assert captured_dialog_args["module_id"].isascii()

    child_file = path.parent / "modules" / "two_step_child.blueprint_v2.json"
    assert child_file.is_file()
    assert len(shell.project.subblueprint_instances) == 1
    assert shell._find_node("n_step1") is None
    assert shell._find_node("n_step2") is None

    # Validate, compile, and execute through canonical Runner -> identical behavior
    shell.save_project()
    reloaded_parent = load_blueprint_v2(path)
    assert validate_blueprint_v2(reloaded_parent, registry, source_path=path).ok
    after_run = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(reloaded_parent, registry, source_path=path)
    )
    assert after_run.ok == before_run.ok
    assert [l for l in after_run.log_lines if not l.startswith("[RUN]")] == [
        l for l in before_run.log_lines if not l.startswith("[RUN]")
    ]

    # 6. Undo restores parent Blueprint structure cleanly while child file remains independent on disk
    shell.undo()
    assert shell.project.subblueprint_instances == []
    assert shell._find_node("n_step1") is not None
    assert shell._find_node("n_step2") is not None
    assert shell._find_group(g_id) is not None
    assert child_file.is_file()


def test_real_dnf_98_node_blueprint_group_collapse_and_extraction_preflight(shell, tmp_path, monkeypatch):
    dnf_src = Path(
        r"<optional-local-fixture-dir>\start_unified_live_io_budget100k_goal_driven.blueprint_v2.json"
    )
    if not dnf_src.is_file():
        pytest.skip("Local DNF 98-node blueprint fixture not present on this machine")

    work_copy = tmp_path / dnf_src.name
    shutil.copy2(dnf_src, work_copy)
    registry = default_registry()

    shell.load_project(work_copy)
    before_sem = BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint
    before_plan = _plan_exec_payload(shell.project, registry, source_path=work_copy)

    # 1. Collapse & expand grp_04_merchant cleanly with P1 dim_resources + orthogonal active
    shell.set_canvas_edge_display_mode(EDGE_DISPLAY_MODE_DIM_RESOURCES)
    shell.set_canvas_edge_routing_style(EDGE_ROUTING_ORTHOGONAL)
    shell._toggle_group_collapsed("grp_04_merchant", True)
    merchant_group = shell._find_group("grp_04_merchant")
    assert merchant_group is not None and merchant_group.collapsed is True
    assert all(not shell.canvas._node_items[nid].isVisible() for nid in merchant_group.node_ids)
    assert BlueprintAuthoringRevision.capture(shell.project).semantic_fingerprint == before_sem
    assert _plan_exec_payload(shell.project, registry, source_path=work_copy) == before_plan

    shell._toggle_group_collapsed("grp_04_merchant", False)
    assert all(shell.canvas._node_items[nid].isVisible() for nid in merchant_group.node_ids)

    # 2. Root-entry group grp_01_run_loop fails preflight closed with clear Chinese explanation
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda _p, _t, msg: warnings.append(str(msg))))
    shell.extract_group_to_subblueprint_dialog("grp_01_run_loop")
    assert warnings and "根入口" in warnings[0]

    # 3. Real merchant group preflight check (must either fail closed with explicit Chinese reason
    # or extract cleanly into a valid compiled parent + child without bypassing any check)
    pf_merchant = preflight_selected_graph_subblueprint_extraction(
        shell.project,
        parent_path=work_copy,
        registry=registry,
        selected_node_ids=merchant_group.node_ids,
    )
    if pf_merchant.eligible:
        monkeypatch.setattr(SelectedGraphSubBlueprintDialog, "exec", lambda _self: QDialog.Accepted)
        shell.extract_group_to_subblueprint_dialog("grp_04_merchant")
        assert len(shell.project.subblueprint_instances) == 1
        assert validate_blueprint_v2(shell.project, registry, source_path=work_copy).ok
        compile_blueprint_v2_to_runtime_plan(shell.project, registry, source_path=work_copy)
        shell.undo()
        assert len(shell.project.nodes) == 98
        assert len(shell.project.edges) == 228
    else:
        assert pf_merchant.reason_zh and "无法封装" in pf_merchant.reason_zh
