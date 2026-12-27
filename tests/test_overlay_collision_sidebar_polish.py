from __future__ import annotations

import os
from copy import deepcopy

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication, QAbstractButton, QScrollArea, QSplitter
from shiboken6 import isValid as is_qt_object_valid

from automation_studio.blueprint_v2 import make_global_watcher_contract_demo_project
from automation_studio.nodes import default_registry
from automation_studio.ui_qt.main_window import ModularShellWindow
from automation_studio.ui_qt.widgets.capture_preview_overlay import CAPTURE_PREVIEW_LIFECYCLE_CONTRACT
from automation_studio.ui_qt.panels.global_watcher_panel import GlobalWatcherPanel


def test_runtime_island_uses_final_top_bar_and_compacts_when_needed(tmp_path) -> None:
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = QApplication.instance() or QApplication([])
    window = ModularShellWindow()
    try:
        window.resize(1500, 900)
        window.show()
        app.processEvents()

        host = window.final_workbench_shell
        host.show_panel("details", animate=False)
        app.processEvents()
        island = window.runtime_command_island
        assert island.parentWidget() is host.runtime_island_host
        assert host.right_stack.isHidden()
        assert host.right_region.isHidden()
        details_host = host.panel_host("details")
        assert details_host is not None
        assert details_host.isVisibleTo(host)
        assert details_host.active_key == "details"
        assert host.panel("details").parentWidget() is details_host.stack
        assert island.is_compact() is False

        window.resize(760, 620)
        app.processEvents()
        assert island.parentWidget() is host.runtime_island_host
        assert island.is_compact() is True

        host.close_all_drawers(animate=False)
        window.resize(1500, 900)
        app.processEvents()
        assert island.is_compact() is False
        assert host.runtime_summary_bar.isVisibleTo(host)
    finally:
        for document in window.document_manager.documents:
            document.dirty = False
        window.dirty = False
        window.close()
        app.processEvents()


def test_global_watcher_uses_scrollable_list_and_editor_pages() -> None:
    app = QApplication.instance() or QApplication([])
    project = make_global_watcher_contract_demo_project()
    source = project.watchers[0]
    for index in range(2, 13):
        watcher = deepcopy(source)
        watcher.id = f"global_watcher_{index}"
        watcher.name = f"监视器 {index}"
        watcher.priority = 100 - index
        project.watchers.append(watcher)

    panel = GlobalWatcherPanel()
    panel.resize(360, 720)
    panel.set_project(project, default_registry())
    panel.show()
    app.processEvents()

    assert panel.pages.currentWidget() is panel.list_page
    assert panel.watcher_list.count() == 12
    assert panel.findChildren(QSplitter) == []
    assert panel.editor_page.findChild(QScrollArea, "GlobalWatcherEditorScroll") is not None

    first_id = project.watchers[0].id
    panel.select_watcher(first_id, open_editor=True)
    app.processEvents()
    assert panel.pages.currentWidget() is panel.editor_page
    assert panel.selected_watcher_id() == first_id

    panel.show_list_page()
    panel.search_edit.setText("监视器 12")
    app.processEvents()
    assert panel.watcher_list.count() == 1

    panel.search_edit.clear()
    panel.filter_combo.setCurrentIndex(panel.filter_combo.findData("enabled"))
    app.processEvents()
    assert panel.watcher_list.count() == 12
    panel.close()
    app.processEvents()


def test_capture_preview_survives_document_canvas_lifecycle(tmp_path) -> None:
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = QApplication.instance() or QApplication([])
    window = ModularShellWindow()
    try:
        window.resize(1280, 760)
        window.show()
        app.processEvents()

        overlay = window.capture_preview_overlay
        assert CAPTURE_PREVIEW_LIFECYCLE_CONTRACT == "capture_preview_stable_owner_canvas_anchor_v0_1"
        first_document = window.active_document
        assert overlay.parentWidget() is window.overlay_workbench
        assert overlay._valid_anchor_widget() is first_document.canvas.viewport()

        window.show_capture_preview_overlay()
        window.new_blank_project()
        app.processEvents()
        second_document = window.active_document
        assert second_document.document_id != first_document.document_id
        assert overlay._valid_anchor_widget() is second_document.canvas.viewport()

        assert window.close_document(second_document.document_id) is True
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        assert is_qt_object_valid(overlay)
        assert window.capture_preview_overlay is overlay
        assert overlay.parentWidget() is window.overlay_workbench
        assert overlay._valid_anchor_widget() is window.active_document.canvas.viewport()
        assert overlay.isVisible()

        window.new_minimal_demo_project()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        assert window.active_document.dirty is False
        assert is_qt_object_valid(overlay)
        assert overlay._valid_anchor_widget() is window.active_document.canvas.viewport()
        overlay.update_position()
    finally:
        # A failed assertion must not leave an offscreen save-confirmation modal
        # or a leaked QApplication window behind.
        for document in window.document_manager.documents:
            document.dirty = False
        window.close()
        app.processEvents()


def test_final_shell_regions_runtime_reflow_and_optional_panel_pins(tmp_path) -> None:
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = QApplication.instance() or QApplication([])
    window = ModularShellWindow()
    try:
        window.resize(1500, 900)
        window.show()
        app.processEvents()

        host = window.final_workbench_shell
        tab_bar = window.document_workspace.tabBar()
        assert host.top_bar.geometry().bottom() < host.body.geometry().bottom()
        assert window.runtime_command_island.parentWidget() is host.runtime_island_host
        assert window.document_workspace.parentWidget() is host.center_region
        assert (
            window.unified_inspector_host.parentWidget()
            is host.contextual_surface.stack
        )

        host.show_panel("node_palette", animate=False)
        app.processEvents()
        assert host.panel_host("node_palette").active_key == "node_palette"

        idle_width = window.runtime_command_island.geometry().width()
        window.runtime_command_island.set_runtime_state(
            running=True, label="主运行 Dry-run", state="running", current_node="wait"
        )
        app.processEvents()
        app.processEvents()
        assert window.runtime_command_island.geometry().width() >= idle_width

        host.show_panel("details", animate=False)
        host.set_side_pinned("right", True)
        assert host.panel_host("details").active_key == "details"
        host.show_panel("project_diagnostics", animate=False)
        app.processEvents()
        assert host.panel_host("project_diagnostics").active_key == "project_diagnostics"
        assert host.is_side_pinned("right")
        assert host.close_unpinned_drawers(animate=False) is True
        assert not host.is_panel_visible("node_palette")
        assert host.is_panel_visible("details")
        assert host.is_panel_visible("project_diagnostics")

        state = host.export_state()
        assert state["schema_version"] == "canvas_first_independent_multi_overlay_workbench_shell_v0_4"
        assert state["pinned_by_side"]["right"] is True
        assert state["legacy_default_routes_retired"] is True

        close_buttons = [
            button
            for button in tab_bar.findChildren(QAbstractButton)
            if button.objectName() not in {"ScrollLeftButton", "ScrollRightButton"}
        ]
        assert close_buttons
        assert all(button.toolTip() == "关闭标签页" for button in close_buttons)
    finally:
        for document in window.document_manager.documents:
            document.dirty = False
        window.dirty = False
        window.close()
        app.processEvents()


def test_final_shell_optional_panel_state_restores_without_legacy_drawer_geometry(tmp_path) -> None:
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = QApplication.instance() or QApplication([])
    window = ModularShellWindow()
    try:
        window.resize(1400, 820)
        window.show()
        app.processEvents()
        window.final_workbench_shell.show_panel("details", animate=False)
        window.final_workbench_shell.set_side_pinned("right", True)
        window._save_workspace_layout()
    finally:
        for document in window.document_manager.documents:
            document.dirty = False
        window.dirty = False
        window.close()
        app.processEvents()

    restored = ModularShellWindow()
    try:
        restored.resize(1400, 820)
        restored.show()
        app.processEvents()
        shell = restored.final_workbench_shell
        assert shell.is_panel_visible("details")
        assert shell.is_side_pinned("right")
        assert restored.document_workspace.parentWidget() is shell.center_region
        assert shell.drawers == {}
    finally:
        for document in restored.document_manager.documents:
            document.dirty = False
        restored.dirty = False
        restored.close()
        app.processEvents()

