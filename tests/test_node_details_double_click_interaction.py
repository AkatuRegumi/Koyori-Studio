"""Real Qt pointer delivery through the active canvas and MainWindow inspector route."""
import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QStatusBar
from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.nodes.builtin import default_registry
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import BlueprintCanvasView
from automation_studio.ui_qt.documents.manager import DocumentManager
from automation_studio.ui_qt.input_profile import CanvasInputProfile
from automation_studio.ui_qt.main_window import ModularShellWindow
from automation_studio.ui_qt.panels.details_panel import DetailsPanel


@pytest.fixture
def editor(monkeypatch):
    app = QApplication.instance() or QApplication([])
    # Real MainWindow handlers/dialogs; omit startup services, settings, hotkeys
    # and model/capture creation. No second product instance or user writes.
    window = ModularShellWindow.__new__(ModularShellWindow)
    QMainWindow.__init__(window)
    window.registry = default_registry()
    window.document_manager = DocumentManager()
    project = BlueprintV2Project.from_dict({"schema": "blueprint_v2", "schema_version": 1,
        "name": "isolated editor", "entry_node": "a", "nodes": [
            {"id": "a", "spec": "core.start", "position": {"x": 0, "y": 0}, "params": {}},
            {"id": "b", "spec": "core.end", "position": {"x": 330, "y": 0}, "params": {}},
        ]})
    document = window.document_manager.add_document(project, project_path=None, dirty=False)
    window.input_profile = CanvasInputProfile("isolated", "Isolated")
    window.details = DetailsPanel(window)
    window.status = QStatusBar(window)
    window._details_inspector_windows = {}
    window._details_inspector_spawn_index = 0
    window._refresh_unified_inspector_projection = lambda: None
    window._wire_details_panel = lambda *a, **kw: None
    # Disposal of this isolated shell must not invoke normal persistence/stop.
    monkeypatch.setattr(ModularShellWindow, "closeEvent", lambda self, event: event.accept())
    canvas = BlueprintCanvasView()
    document.canvas = canvas
    window.setCentralWidget(canvas)
    window._configure_document_canvas(canvas)
    canvas.set_project(project, None, window.registry)
    window.resize(1000, 700)
    window.show()
    app.processEvents()
    exceptions = []
    monkeypatch.setattr(sys, "excepthook", lambda typ, value, tb: exceptions.append(value))
    yield window, app, exceptions
    for dialog, _ in list(window._details_inspector_windows.values()): dialog.close()
    window.close()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()


def _double_click(window, node_id):
    canvas = window.canvas
    item = canvas._node_items[node_id]
    point = canvas.mapFromScene(item.mapToScene(item.boundingRect().center()))
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
    QApplication.processEvents()
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, pos=point)
    QApplication.processEvents()


def test_node_double_click_opens_independent_move_resize_close_and_reopen(editor):
    window, app, errors = editor
    _double_click(window, "a")
    assert not errors, errors
    assert len(window._details_inspector_windows) == 1
    first = next(iter(window._details_inspector_windows.values()))[0]
    assert first.isVisible()
    _double_click(window, "b")
    assert not errors, errors
    assert len(window._details_inspector_windows) == 2

    first.move(first.pos() + QPoint(30, 20))
    old_size = first.size()
    first.resize(old_size.width() + 60, old_size.height() + 50)
    app.processEvents()
    assert first.width() > old_size.width() and first.height() > old_size.height()
    first.close()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    assert len(window._details_inspector_windows) == 1
    _double_click(window, "a")
    assert len(window._details_inspector_windows) == 2


@pytest.mark.parametrize("startup", ["open", "restore", "duplicate_open", "duplicate_restore"])
def test_complete_shell_double_click(tmp_path, monkeypatch, startup):
    from automation_studio.ui_qt import main_window as module
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from PySide6.QtCore import QSettings, QTimer
    app = QApplication.instance() or QApplication([])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(module, "QSettings", lambda *a: QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    monkeypatch.setattr(ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    monkeypatch.setattr(ModularShellWindow, "_restore_workspace_layout", lambda self: None)
    monkeypatch.setattr(ModularShellWindow, "closeEvent", lambda self, event: event.accept())
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    class Disconnected:
        def __init__(self, **kwargs): pass
        def __getattr__(self, name): return lambda *a, **k: {}
    monkeypatch.setattr(module, "KoyoriDesktopShellController", Disconnected)
    project = BlueprintV2Project.from_dict({"schema": "blueprint_v2", "schema_version": 1,
        "name": "Qt pointer regression", "entry_node": "a", "resources": [
            {"id": "region", "resource_type": "region", "value": {"x": 0, "y": 0, "width": 30, "height": 20}}], "nodes": [
            {"id": "a", "spec": "core.start", "position": {"x": 0, "y": 0}, "params": {}},
            {"id": "b", "spec": "core.end", "position": {"x": 330, "y": 0}, "params": {}},
        ]})
    path = tmp_path / "editor.blueprint_v2.json"
    if startup.startswith("duplicate"):
        from automation_studio.project_editing_identity import materialize_project_editing_identity
        materialize_project_editing_identity(project)
    save_blueprint_v2(project, path)
    second_path = tmp_path / "second.blueprint_v2.json"
    project.name = "Second document"
    save_blueprint_v2(project, second_path)
    if startup.endswith("restore"):
        settings = module.QSettings()
        settings.setValue("workspace/open_documents", [str(path), str(second_path)])
        settings.setValue("workspace/active_document", str(path))
        settings.sync()
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda typ, value, tb: errors.append(value))
    window = ModularShellWindow(None if startup.endswith("restore") else str(path))
    try:
        window.show()
        app.processEvents()
        # The shipped native menu bar is hidden; diagnostics must be discoverable
        # in the visible top command island, not only an unused native menu.
        actions = window.final_workbench_shell.window_menu.actions()
        assert any(a.text() == "读取界面与运行诊断（只读）" and a.isEnabled() for a in actions)
        first_id = window.active_document.document_id
        second = window.load_project(second_path)
        app.processEvents()
        assert second is window.active_document
        _double_click(window, "b")
        assert not errors, errors
        assert (second.document_id, "node", "b") in window._details_inspector_windows
        assert window._last_node_details_activation["status"] == "OPENED"
        tabs = window.document_workspace.tabBar()
        QTest.mouseClick(tabs, Qt.LeftButton, pos=tabs.tabRect(window.document_workspace.index_for_document(first_id)).center())
        app.processEvents()
        assert window.active_document.document_id == first_id
        _double_click(window, "b")
        assert not errors, errors
        assert (first_id, "node", "b") in window._details_inspector_windows
        assert window._interaction_runtime_diagnostics()["visible_document_id"] == first_id
        if startup.startswith("duplicate"):
            from automation_studio.workspace_project import WorkspaceValidationError
            # Reading the optional projection failed, not the formal Workspace
            # validation. Duplicate identities must not be silently merged or
            # rewritten simply to make the Details dialog open.
            with pytest.raises(WorkspaceValidationError): window._project_navigation_projects()
            assert "WORKSPACE_PROJECT_UID_DUPLICATE" in window._last_workspace_projection_error["issue_codes"]
            from automation_studio.project_editing_identity import require_project_uid
            assert require_project_uid(second.project) == require_project_uid(window.project)
        # A delayed hidden-canvas signal must not open an object with a matching
        # ID in another document.
        count = len(window._details_inspector_windows)
        second.canvas.node_detail_activated.emit("a")
        assert len(window._details_inspector_windows) == count
        assert window._last_node_details_activation["status"] == "REJECTED_INACTIVE_DOCUMENT"
        from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2SubBlueprintRef
        child_path = tmp_path / "child.blueprint_v2.json"
        save_blueprint_v2(project, child_path)
        window.project.subblueprints.append(BlueprintV2SubBlueprintRef(id="child", path=str(child_path), alias="Child"))
        window.project.nodes.append(BlueprintV2Node.from_dict({"id": "call", "spec": "subblueprint.call",
            "params": {"reference_id": "child"}, "position": {"x": 660, "y": 0}}))
        window.canvas.set_project(window.project, path, window.registry)
        _double_click(window, "call")
        assert not errors, errors
        assert window.active_document.project_path == child_path
        assert len(window._details_inspector_windows) == count
    finally:
        for dialog, _ in list(window._details_inspector_windows.values()): dialog.close()
        window.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.mark.parametrize("point_kind", ["title", "body"])
def test_noninteractive_guide_does_not_mask_node_double_click(editor, point_kind):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPath, QPen
    from PySide6.QtWidgets import QGraphicsPathItem
    window, app, errors = editor
    canvas = window.canvas
    node = canvas._node_items["a"]
    from automation_studio.ui_qt.input_profile import get_preset
    canvas.set_input_profile(get_preset("ue_blueprint"))
    local = QPointF(node.boundingRect().center().x(), 15 if point_kind == "title" else node.boundingRect().center().y())
    scene_point = node.mapToScene(local)
    # Same Qt properties as the render-only instance binding guides. Single
    # click passes through these items; itemAt alone still returns the guide.
    guide = QGraphicsPathItem()
    path = QPainterPath(scene_point - QPointF(200, 0))
    path.lineTo(scene_point + QPointF(200, 0))
    guide.setPath(path)
    guide.setPen(QPen(Qt.gray, 8))
    guide.setZValue(4)
    guide.setAcceptedMouseButtons(Qt.NoButton)
    canvas.scene().addItem(guide)
    point = canvas.mapFromScene(scene_point)
    assert canvas.itemAt(point) is guide
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
    assert window.selected_node_id == "a"
    QTest.mouseDClick(canvas.viewport(), Qt.LeftButton, pos=point)
    app.processEvents()
    assert not errors, errors
    assert len(window._details_inspector_windows) == 1


def test_resource_tree_real_double_click_keeps_existing_inspector_route(editor):
    from automation_studio.blueprint_v2 import BlueprintV2Resource
    from automation_studio.ui_qt.panels.resource_panel import ResourcePanel
    window, app, errors = editor
    window._show_workbench_panel = lambda *a: None
    window.project.resources.append(BlueprintV2Resource.from_dict({"id": "region",
        "resource_type": "region", "value": {"x": 0, "y": 0, "width": 30, "height": 20}}))
    panel = ResourcePanel()
    panel.resource_selected.connect(window._on_resource_selected)
    panel.resource_activated.connect(window._open_resource_details_inspector)
    panel.set_project(window.project)
    panel.resize(550, 400)
    panel.show()
    app.processEvents()
    try:
        tree = panel.tree
        tree.expandAll()
        app.processEvents()
        point = tree.visualItemRect(tree.topLevelItem(0).child(0)).center()
        assert tree.itemAt(point) is tree.topLevelItem(0).child(0)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=point)
        app.processEvents()
        QTest.qWait(30)
        QTest.mouseDClick(tree.viewport(), Qt.LeftButton, pos=point)
        QTest.mouseRelease(tree.viewport(), Qt.LeftButton, pos=point)
        app.processEvents()
        assert not errors, errors
        assert (window.active_document.document_id, "resource", "region") in window._details_inspector_windows
    finally:
        panel.close()
