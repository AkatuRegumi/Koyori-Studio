from __future__ import annotations

import os

import pytest

from tests.qt_workspace_cleanup import clean_close_window as _clean_close

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDockWidget

from automation_studio.ui_qt.main_window import ModularShellWindow
from automation_studio.ui_qt.widgets.final_workbench_shell import FINAL_SHELL_LAYOUT_SCHEMA



def test_final_workbench_shell_runtime_smoke(tmp_path) -> None:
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

        shell = window.final_workbench_shell
        assert window.centralWidget() is shell
        assert window.overlay_workbench is shell
        assert window.document_workspace.parentWidget() is shell.center_region
        assert window.findChildren(QDockWidget) == []
        assert set(shell.panel_keys()) == {
            "node_palette",
            "global_watcher",
            "details",
            "resources",
            "runtime_debug",
            "project_diagnostics",
            "self_authoring",
            "minimap",
            "graph_canvas_performance",
        }
        inspector = window.unified_inspector_host
        assert inspector.parentWidget() is shell.contextual_surface.stack
        assert shell.right_region.isHidden()
        assert shell.runtime_summary_bar.isVisibleTo(shell)

        center_identity = id(shell.center_region)
        workspace_identity = id(window.document_workspace)
        for key in ("node_palette", "details", "runtime_debug"):
            shell.show_panel(key)
            app.processEvents()
            assert shell.is_panel_visible(key)
            assert id(shell.center_region) == center_identity
            assert id(window.document_workspace) == workspace_identity
            assert window.document_workspace.parentWidget() is shell.center_region
            assert inspector.parentWidget() is shell.contextual_surface.stack
            panel_host = shell.panel_host(key)
            assert panel_host is not None
            assert panel_host.active_key == key
            shell.close_all_drawers(animate=False)
            app.processEvents()
            assert window.document_workspace.parentWidget() is shell.center_region
            assert shell.runtime_summary_bar.isVisibleTo(shell)

        for _ in range(3):
            window.showMaximized()
            app.processEvents()
            window.showNormal()
            app.processEvents()
            assert window.document_workspace.parentWidget() is shell.center_region
            assert inspector.parentWidget() is shell.contextual_surface.stack

        shell.show_panel("details")
        window._save_workspace_layout()
        assert settings.value("workspace/layout_schema") == FINAL_SHELL_LAYOUT_SCHEMA
        assert settings.value("workspace/final_workbench_shell")
        assert settings.value("workspace/overlay_workbench") is None
    finally:
        _clean_close(window, app)

    restored = ModularShellWindow()
    try:
        restored.resize(1500, 900)
        restored.show()
        app.processEvents()
        assert restored.final_workbench_shell.is_panel_visible("details")
        assert restored.document_workspace.parentWidget() is restored.final_workbench_shell.center_region
        assert (
            restored.unified_inspector_host.parentWidget()
            is restored.final_workbench_shell.contextual_surface.stack
        )
    finally:
        _clean_close(restored, app)

    settings.setValue("workspace/layout_schema", "damaged_layout")
    settings.setValue("workspace/final_workbench_shell", "broken")
    settings.sync()
    fallback = ModularShellWindow()
    try:
        fallback.resize(1500, 900)
        fallback.show()
        app.processEvents()
        app.processEvents()
        assert fallback.final_workbench_shell.active_panel_key() == ""
        assert fallback.document_workspace.parentWidget() is fallback.final_workbench_shell.center_region
        assert fallback.final_workbench_shell.runtime_summary_bar.isVisibleTo(
            fallback.final_workbench_shell
        )
    finally:
        _clean_close(fallback, app)


def test_graph_canvas_performance_panel_preserves_scroll_position_on_live_refresh() -> None:
    from automation_studio.ui_qt.widgets.graph_canvas_performance_panel import (
        GraphCanvasPerformancePanel,
    )

    class _FakeCanvas:
        def __init__(self) -> None:
            self.tick = 0
            self.enabled = False

        def set_performance_recording_enabled(self, enabled: bool) -> None:
            self.enabled = bool(enabled)

        def performance_snapshot(self) -> dict:
            self.tick += 1
            return {
                "enabled": self.enabled,
                "state": {
                    "document_name": "scroll_test.blueprint_v2.json",
                    "viewport_update_mode": "MinimalViewportUpdate",
                    "semantic_detail_level": "full",
                    "scale": 1.0,
                    "nodes": 120 + self.tick,
                    "edges": 240,
                },
                "durations": {
                    f"stage_{i:02d}": {
                        "count": self.tick + i,
                        "average_ms": 0.42,
                        "p50_ms": 0.40,
                        "p95_ms": 0.70,
                        "max_ms": 1.10,
                    }
                    for i in range(25)
                },
                "counters": {f"counter_{i:02d}": self.tick * 10 + i for i in range(20)},
            }

    app = QApplication.instance() or QApplication([])
    canvas = _FakeCanvas()
    panel = GraphCanvasPerformancePanel(lambda: canvas)
    try:
        panel.resize(420, 260)
        panel.show()
        app.processEvents()
        vbar = panel.summary.verticalScrollBar()
        assert vbar.maximum() > 5
        mid_scroll = max(3, vbar.maximum() // 2)
        vbar.setValue(mid_scroll)
        app.processEvents()
        assert vbar.value() == mid_scroll

        # Live refresh updates numbers without yanking the user back to top.
        panel.refresh_snapshot()
        app.processEvents()
        assert vbar.value() == mid_scroll
        assert "122" in panel.summary.toPlainText()

        # Active user text selection pauses non-forced overwrite.
        cursor = panel.summary.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(8, cursor.MoveMode.KeepAnchor)
        panel.summary.setTextCursor(cursor)
        snapshot_before_select = panel.summary.toPlainText()
        panel.refresh_snapshot()
        assert panel.summary.toPlainText() == snapshot_before_select
    finally:
        panel.close()
        app.processEvents()
