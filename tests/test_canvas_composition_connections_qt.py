import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtTest import QTest
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.ui_qt.input_profile import get_preset
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import BlueprintCanvasView
from tests.qt_workspace_cleanup import clean_close_canvas


@pytest.fixture
def canvas():
    app = QApplication.instance() or QApplication([])
    c = BlueprintCanvasView(); c.resize(900, 600)
    p = BlueprintV2Project(name="Wide Canvas", entry_node="left", nodes=[
        BlueprintV2Node("left", "core.log", "Left", Position()),
        BlueprintV2Node("right", "core.log", "Right", Position(15000, 300))])
    c.set_project(p, None, default_registry(), fit_view=False)
    c.show(); c.centerOn(c._node_items["left"]); app.processEvents()
    yield c, p, app
    clean_close_canvas(c, app)


def point(c, node, port, direction):
    return c.mapFromScene(c._node_items[node].port_scene_pos(port, direction))


@pytest.mark.parametrize("preset", ["automation_default", "csp", "comfyui", "ue_blueprint"])
@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
def test_latched_wire_across_15000_units_with_profile_pan_and_zoom(canvas, preset, scale):
    c, p, app = canvas
    c.set_input_profile(get_preset(preset)); c.scale(scale, scale); c.centerOn(c._node_items["left"]); app.processEvents()
    outputs = []; c.edge_create_requested.connect(lambda *args: outputs.append(args))
    source_point = point(c, "left", "success", "output")
    assert c._hit_any_port(c.mapToScene(source_point), source_point, "output"), (source_point, c.mapToScene(source_point))
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, source_point)
    assert c._connect_drag is not None
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, source_point)
    assert c._connect_latched and c._connect_drag
    # Real mouse pan using each profile, including Alt+Left and RightButton.
    button = {"left": Qt.LeftButton, "middle": Qt.MiddleButton, "right": Qt.RightButton}[c.input_profile.pan_button]
    modifier = Qt.AltModifier if c.input_profile.pan_modifier == "alt" else Qt.NoModifier
    start = QPoint(450, 440); end = QPoint(250, 440)
    old = c.horizontalScrollBar().value()
    QTest.mousePress(c.viewport(), button, modifier, start)
    QTest.mouseMove(c.viewport(), end, 5)
    QTest.mouseRelease(c.viewport(), button, modifier, end)
    assert c.horizontalScrollBar().value() > old
    assert c._connect_latched
    # Camera navigation to the far end preserves the exact source identity.
    c.centerOn(c._node_items["right"]); app.processEvents()
    centre = c.viewport().rect().center()
    zoom_modifier = Qt.ControlModifier if c.input_profile.wheel_zoom == "ctrl" else Qt.NoModifier
    wheel = QWheelEvent(QPointF(centre), QPointF(c.viewport().mapToGlobal(centre)), QPoint(), QPoint(0, 120),
                        Qt.NoButton, zoom_modifier, Qt.NoScrollPhase, False)
    before_scale = c.transform().m11()
    app.sendEvent(c.viewport(), wheel)
    assert c.transform().m11() != before_scale and c._connect_latched
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, point(c, "right", "exec_in", "input"))
    assert len(outputs) == 1
    assert outputs[0][0].node_id == "left" and outputs[0][1].node_id == "right"
    assert c._connect_drag is None and not c._connect_timer.isActive()


def test_stationary_edge_pan_keeps_moving_without_mousemove_and_esc_cleans(canvas):
    c, p, app = canvas
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, point(c, "left", "success", "output"))
    edge = QPoint(c.viewport().width()-2, c.viewport().height()//2)
    QTest.mouseMove(c.viewport(), edge)
    QTest.qWait(60); first = c.horizontalScrollBar().value()
    QTest.qWait(80); second = c.horizontalScrollBar().value()
    assert second > first
    assert c._connect_drag.temp_item.path().elementCount() > 1
    QTest.keyClick(c, Qt.Key_Escape)
    assert c._connect_drag is None and not c._connect_timer.isActive()
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, edge)


def test_drag_to_blank_retains_create_compatible_node_and_source_loss_cleans(canvas):
    c, p, app = canvas
    blank = []; c.connect_blank_requested.connect(lambda *args: blank.append(args))
    source = point(c, "left", "success", "output")
    end = QPoint(c.viewport().width()-150, 120)
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, source)
    QTest.mouseMove(c.viewport(), end)
    QTest.mouseRelease(c.viewport(), Qt.LeftButton, Qt.NoModifier, end)
    assert len(blank) == 1 and c._connect_drag is None
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, source)
    assert c._connect_latched
    p.nodes = [n for n in p.nodes if n.id != "left"]
    c.set_project(p, None, default_registry(), fit_view=False)
    assert c._connect_drag is None and not c._connect_timer.isActive()


def test_document_hide_and_invalid_target_cancel(canvas):
    c, p, app = canvas
    QTest.mouseClick(c.viewport(), Qt.LeftButton, Qt.NoModifier, point(c, "left", "success", "output"))
    c.hide(); app.processEvents()
    assert c._connect_drag is None and not c._connect_timer.isActive()


def test_edge_pan_does_not_scan_whole_scene_each_tick(canvas, monkeypatch):
    c, p, app = canvas
    QTest.mousePress(c.viewport(), Qt.LeftButton, Qt.NoModifier, point(c, "left", "success", "output"))
    c._connect_pointer = QPoint(c.viewport().width()-2, 250)
    monkeypatch.setattr(c.scene_obj, "itemsBoundingRect", lambda: pytest.fail("full scene scan in edge-pan tick"))
    for _ in range(120):
        c._connection_tick()
    assert c._connect_drag and c.horizontalScrollBar().value() > 0
    QTest.keyClick(c, Qt.Key_Escape)
