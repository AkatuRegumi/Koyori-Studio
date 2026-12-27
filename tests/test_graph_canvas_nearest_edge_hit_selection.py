from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from automation_studio.blueprint_v2 import BlueprintV2Edge
import automation_studio.ui_qt.canvas.graph_canvas_input_profile as graph_canvas_module
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import (
    BlueprintCanvasView,
    EDGE_PICK_RADIUS_PX,
    EdgeItem,
    _path_distance,
)


class _PortOwner:
    def __init__(self, point: QPointF) -> None:
        self.point = QPointF(point)

    def port_scene_pos(self, _port_name: str, _direction: str) -> QPointF:
        return QPointF(self.point)


def _edge(edge_id: str, y: float, on_selected) -> EdgeItem:
    return EdgeItem(
        BlueprintV2Edge(
            id=edge_id,
            kind="exec",
            src_node=f"{edge_id}_src",
            src_port="success",
            dst_node=f"{edge_id}_dst",
            dst_port="exec_in",
        ),
        _PortOwner(QPointF(0.0, y)),
        _PortOwner(QPointF(300.0, y)),
        on_selected,
        lambda _edge_id: None,
    )


def test_path_distance_uses_actual_curve_segments() -> None:
    edge = _edge("edge", 10.0, lambda _edge: None)
    assert _path_distance(edge.path(), QPointF(150.0, 12.0)) == pytest.approx(
        2.0,
        abs=0.15,
    )
    assert _path_distance(edge.path(), QPointF(150.0, 40.0)) > 20.0


def test_dense_parallel_edge_click_selects_nearest_not_later_stacking_item() -> None:
    app = QApplication.instance() or QApplication([])
    selected: list[str] = []
    view = BlueprintCanvasView()
    try:
        view.resize(800, 500)
        view.scene_obj.setSceneRect(-100.0, -150.0, 500.0, 300.0)

        view.edge_selected.connect(lambda edge: selected.append(edge.id))
        near = _edge("a_near", 0.0, lambda _edge: None)
        farther = _edge("z_farther", 7.0, lambda _edge: None)
        # Add farther second so legacy equal-z item-stack ordering is free to
        # prefer it even though the pointer is geometrically closer to near.
        view.scene_obj.addItem(near)
        view.scene_obj.addItem(farther)
        view._edge_items = {
            near.edge.id: near,
            farther.edge.id: farther,
        }

        view.show()
        view.centerOn(QPointF(150.0, 0.0))
        app.processEvents()
        pointer = view.mapFromScene(QPointF(150.0, 2.0))

        assert view._nearest_edge_item_at(pointer) is near
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=pointer)
        app.processEvents()

        assert view.selected_edge_ids() == ["a_near"]
        assert selected == ["a_near"]
    finally:
        view.close()
        app.processEvents()


def test_edge_pick_radius_is_screen_space_stable_across_zoom() -> None:
    app = QApplication.instance() or QApplication([])
    view = BlueprintCanvasView()
    try:
        edge = _edge("edge", 0.0, lambda _edge: None)
        view.scene_obj.addItem(edge)
        view._edge_items = {"edge": edge}
        view.scene_obj.setSceneRect(-100.0, -150.0, 500.0, 300.0)
        view.resize(800, 500)
        view.show()
        view.centerOn(QPointF(150.0, 0.0))
        app.processEvents()

        for scale in (0.5, 1.0, 2.0):
            view.resetTransform()
            view.scale(scale, scale)
            view.centerOn(QPointF(150.0, 0.0))
            app.processEvents()
            center = view.mapFromScene(QPointF(150.0, 0.0))
            inside = center + QPointF(0.0, EDGE_PICK_RADIUS_PX - 1.0).toPoint()
            outside = center + QPointF(0.0, EDGE_PICK_RADIUS_PX + 3.0).toPoint()
            assert view._nearest_edge_item_at(inside) is edge
            assert view._nearest_edge_item_at(outside) is None
    finally:
        view.close()
        app.processEvents()


def test_right_click_delete_reuses_nearest_edge_pick(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    deleted: list[str] = []
    view = BlueprintCanvasView()
    try:
        view.resize(800, 500)
        view.scene_obj.setSceneRect(-100.0, -150.0, 500.0, 300.0)

        near = _edge("a_near", 0.0, lambda _edge: None)
        farther = _edge("z_farther", 7.0, lambda _edge: None)
        view.scene_obj.addItem(near)
        view.scene_obj.addItem(farther)
        view._edge_items = {
            near.edge.id: near,
            farther.edge.id: farther,
        }
        view.edge_delete_requested.connect(deleted.append)

        view.show()
        view.centerOn(QPointF(150.0, 0.0))
        app.processEvents()
        pointer = view.mapFromScene(QPointF(150.0, 2.0))

        class _FakeMenu:
            def __init__(self) -> None:
                self._actions: list[object] = []

            def addAction(self, _text: str):
                action = object()
                self._actions.append(action)
                return action

            def exec(self, *_args, **_kwargs):
                return self._actions[0]

        monkeypatch.setattr(graph_canvas_module, "QMenu", _FakeMenu)
        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse,
            pointer,
            view.viewport().mapToGlobal(pointer),
        )
        view.contextMenuEvent(event)
        app.processEvents()

        assert view.selected_edge_ids() == ["a_near"]
        assert deleted == ["a_near"]
    finally:
        view.close()
        app.processEvents()
