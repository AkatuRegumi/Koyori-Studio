"""Measure actual Qt raster stroke widths; no input, Runner or user documents."""
import importlib
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene, QStyleOptionGraphicsItem

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.same_canvas_runtime_projection import SameCanvasRuntimeProjection, RuntimeEdgeDecoration
from automation_studio.ui_qt.canvas.instance_child_detail import InstanceChildEdgeItem
from automation_studio.ui_qt.widgets.graph_canvas_minimap import GraphCanvasMinimap
from tests.qt_workspace_cleanup import clean_close_canvas

REGRESSION_META = {'tiers': ('focused',), 'area': 'canvas_connection_lod', 'serial': True,
    'parallel_safe': False, 'writes': ('tmp_path',)}
OWNERS = ['graph_canvas', 'graph_canvas_input_profile', 'child']


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


class PortItem(QGraphicsRectItem):
    def __init__(self, x):
        super().__init__()
        self.point = QPointF(x, 0)

    def port_scene_pos(self, *args):
        return self.point

    def port_parent_pos(self, *args):
        return self.point


def edge_item(owner):
    scene = QGraphicsScene()
    source = BlueprintV2Edge('line', 'exec', 'a', 'success', 'b', 'exec_in')
    a, b = PortItem(0), PortItem(10000)
    if owner == 'child':
        parent = QGraphicsRectItem()
        scene.addItem(parent)
        item = InstanceChildEdgeItem('instance/line', source, a, b, parent=parent)
    else:
        module = importlib.import_module('automation_studio.ui_qt.canvas.' + owner)
        item = module.EdgeItem(source, a, b, lambda _: None, lambda _: None)
        scene.addItem(item)
    return scene, item


def raster(item, scale, dpr=1, *, original=False):
    image = QImage(400, 120, QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(60.0 / dpr, 30)
    painter.scale(scale, scale)
    midpoint = item.path().pointAtPercent(.5)
    painter.translate(-midpoint.x(), -midpoint.y())
    if original:
        QGraphicsPathItem.paint(item, painter, QStyleOptionGraphicsItem())
    else:
        item.paint(painter, QStyleOptionGraphicsItem())
    painter.end()
    # Integrated alpha measures subpixel AA width, independently of pen metadata.
    pixels = [image.pixelColor(60, y) for y in range(image.height())]
    return sum(c.alphaF() for c in pixels), max(pixels, key=lambda c: c.alphaF()), image


def viewport_width(view, item, fraction):
    dpr = view.devicePixelRatioF()
    def capture():
        image = QImage(round(view.viewport().width() * dpr), round(view.viewport().height() * dpr),
            QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr); image.fill(Qt.transparent)
        painter = QPainter(image)
        view.viewport().render(painter, QPoint())
        painter.end()
        return image
    image = capture()
    item.setVisible(False)
    background = capture()  # Subtract the real grid/foreground, not a guessed solid color.
    item.setVisible(True)
    point = view.mapFromScene(item.mapToScene(item.path().pointAtPercent(fraction)))
    x, y = round(point.x() * dpr), round(point.y() * dpr)
    return sum(max(0, (image.pixelColor(x, row).redF() - background.pixelColor(x, row).redF()) /
                   (1-background.pixelColor(x, row).redF()))
        for row in range(y-7, y+8))


@pytest.mark.parametrize('owner', OWNERS)
@pytest.mark.parametrize('dpr', [1, 2])
@pytest.mark.parametrize('scale,white_width', [(.02, 1), (.08, 1), (.55, 1.98), (1, 3.6), (4, 3.6)])
def test_white_highlight_device_width_all_owners(app, monkeypatch, owner, dpr, scale, white_width):
    scene, item = edge_item(owner)
    item.set_selection_emphasis(True, False)
    before_pen, before_path = item.pen(), item.path()
    monkeypatch.setattr(item, 'update_path', lambda: pytest.fail('LOD recalculated geometry'))
    monkeypatch.setattr(item, 'setPath', lambda _: pytest.fail('LOD replaced path'))
    monkeypatch.setattr(item, 'setPen', lambda _: pytest.fail('paint changed shared item style'))
    width, color, _ = raster(item, scale, dpr)
    assert width == pytest.approx(white_width, abs=.05)
    assert color.redF() > .98 and color.greenF() > .98 and color.blueF() > .98
    assert item.pen() == before_pen and item.path() == before_path
    assert item._adjacent_selected and item._runtime_state == ''


@pytest.mark.parametrize('owner', OWNERS)
@pytest.mark.parametrize('scale', [.08, .55, 1])
def test_fatal_priority_background_and_normal_appearance(app, owner, scale):
    scene, item = edge_item(owner)
    background_width, _, _ = raster(item, scale)
    item.set_selection_emphasis(True, False)
    white_width, _, _ = raster(item, scale)
    item.set_runtime_state('fatal')
    red_width, red, _ = raster(item, scale)
    assert .5 <= background_width < white_width < red_width
    assert red.redF() > .98 and red.greenF() < .3
    item.set_selection_emphasis(False, False)
    assert raster(item, scale)[0] == pytest.approx(red_width, abs=.01)
    item.set_runtime_state('')
    # At 1:1 the existing unselected pen/brush pixels remain unchanged.
    assert raster(item, 1)[2] == raster(item, 1, original=True)[2]


@pytest.mark.parametrize('owner', OWNERS[:2])
@pytest.mark.parametrize('scale,expected', [(.08, 1), (.55, 1.98), (1, 3.6)])
def test_single_selected_edge_uses_same_lod(app, owner, scale, expected):
    scene, item = edge_item(owner)
    item.setSelected(True)
    assert item.isSelected() and not item._adjacent_selected
    assert raster(item, scale)[0] == pytest.approx(expected, abs=.05)


@pytest.mark.parametrize('owner', OWNERS[:2])
def test_zoom_fit_restore_and_shared_minimap_keep_state_and_geometry(app, monkeypatch, owner):
    module = importlib.import_module('automation_studio.ui_qt.canvas.' + owner)
    canvas = module.BlueprintCanvasView()
    canvas.resize(900, 600)
    project = BlueprintV2Project(name='Wide LOD fixture', entry_node='a',
        nodes=[BlueprintV2Node('a', 'core.log', position=Position(0, 0)),
               BlueprintV2Node('b', 'core.log', position=Position(10000, 0))],
        edges=[BlueprintV2Edge('line', 'exec', 'a', 'success', 'b', 'exec_in')])
    canvas.set_project(project, None, default_registry())
    canvas.show(); app.processEvents()
    canvas.select_node('a', center=False)
    item = canvas._edge_items['line']
    before = project.to_dict()
    path = item.path()
    monkeypatch.setattr(item, 'update_path', lambda: pytest.fail('zoom recalculated geometry'))
    monkeypatch.setattr(canvas, '_rebuild_scene', lambda **kw: pytest.fail('zoom rebuilt Scene'))
    monkeypatch.setattr(module, 'build_same_canvas_runtime_projection', lambda *_: pytest.fail('zoom processed Trace'))
    state = {'scale': .55, 'center_x': 5000, 'center_y': 70, 'selected_node_ids': ['a']}
    canvas.restore_view_state(state)
    assert raster(item, canvas.transform().m11())[0] == pytest.approx(1.98, abs=.05)
    point = canvas.viewport().rect().center()
    modifier = Qt.ControlModifier if canvas.input_profile.wheel_zoom == 'ctrl' else Qt.NoModifier
    wheel = QWheelEvent(QPointF(point), QPointF(canvas.viewport().mapToGlobal(point)), QPoint(), QPoint(0, -120),
        Qt.NoButton, modifier, Qt.NoScrollPhase, False)
    app.sendEvent(canvas.viewport(), wheel); app.processEvents()
    assert canvas.transform().m11() < .55
    assert raster(item, canvas.transform().m11())[0] < 1.98
    canvas.fit_all(); app.processEvents()
    assert canvas.transform().m11() < .278
    assert raster(item, canvas.transform().m11())[0] == pytest.approx(1, abs=.05)
    canvas.restore_view_state({**state, 'scale': 1})
    mini = GraphCanvasMinimap(); mini.resize(260, 200); mini.set_canvas(canvas); mini.show(); mini.fit_scene()
    app.processEvents()
    assert mini.view.scene() is canvas.scene()
    # Same exact EdgeItem, two cameras: painting the minimap cannot overwrite main LOD.
    assert raster(item, mini.view.transform().m11())[0] == pytest.approx(1, abs=.05)
    assert viewport_width(mini.view, item, .2) == pytest.approx(1, abs=.2)
    assert viewport_width(canvas, item, .5) == pytest.approx(3.6, abs=.2)
    mini.center_main_canvas(QPointF(3000, 70))
    assert raster(item, canvas.transform().m11())[0] == pytest.approx(3.6, abs=.05)
    projection = SameCanvasRuntimeProjection('test', 'readonly', 'run', 'FAILED', 1, True,
        edge_decorations=(RuntimeEdgeDecoration('a', 'b', 'fatal', 'line', 'success', 'exec_in'),))
    canvas.apply_same_canvas_runtime_projection(projection)
    canvas.restore_view_state({**state, 'scale': .08})
    red_width, color, _ = raster(item, canvas.transform().m11())
    assert red_width > 1 and color.greenF() < .3 and item._runtime_state == 'fatal'
    assert item in canvas._selected_connection_edges and item.path() == path and project.to_dict() == before
    mini.set_canvas(None); mini.close(); mini.deleteLater()
    clean_close_canvas(canvas, app)
