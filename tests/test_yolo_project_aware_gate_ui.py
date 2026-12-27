from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_project_aware_yolo_gate_context() -> None:
    _app()
    panel = RuntimeDebugPanel()

    panel.set_yolo_project_requirements(runtime_node_count=1, watcher_node_count=0)
    assert panel.yolo_runtime_enable_check.isEnabled() is False
    assert panel.yolo_watcher_monitor_enable_check.isEnabled() is False
    assert "检测 1｜Watcher 0｜由正式运行连接后端" in panel.yolo_gate_context_label.text()

    panel.set_yolo_project_requirements(runtime_node_count=0, watcher_node_count=1)
    assert panel.yolo_runtime_enable_check.isEnabled() is False
    assert panel.yolo_watcher_monitor_enable_check.isEnabled() is False
    assert "检测 0｜Watcher 1｜由正式运行连接后端" in panel.yolo_gate_context_label.text()
