from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_cross_document_debug import (
    run_subblueprint_cross_document_debug_self_test,
)
from automation_studio.ui_qt.panels.runtime_debug_panel import RuntimeDebugPanel
from automation_studio.ui_qt.windows.run_monitor_window import RunMonitorWindow


def test_debug_center_renders_failure_tree_and_emits_jump(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    report = run_subblueprint_cross_document_debug_self_test(tmp_path / "fixture", default_registry())
    panel = RuntimeDebugPanel()
    panel.show_subblueprint_cross_document_trace(report.to_dict(), raise_tab=False)
    app.processEvents()

    assert panel.subblueprint_trace_tree.topLevelItemCount() > 0
    assert "failures=" in panel.subblueprint_trace_summary.text()
    assert panel.subblueprint_trace_deepest_button.isEnabled()

    jumps: list[tuple[str, str]] = []
    panel.subblueprint_debug_jump_requested.connect(lambda project, node: jumps.append((project, node)))
    panel._jump_deepest_subblueprint_failure()
    assert Path(jumps[-1][0]).name == "stage_b.json"
    assert jumps[-1][1] == "call_leaf_b2"

    panel.deleteLater()
    app.processEvents()


def test_run_monitor_tracks_subblueprint_document_and_depth() -> None:
    app = QApplication.instance() or QApplication([])
    monitor = RunMonitorWindow()
    monitor.handle_runtime_event({
        "event": "subblueprint_call_push",
        "node_id": "call_stage_b",
        "run_id": "run_test",
        "state": "running",
        "depth": 0,
        "parent_project": "C:/project/root.json",
        "child_project": "C:/project/stage_b.json",
    })
    assert monitor.document_value.text().endswith("stage_b.json")
    assert monitor.call_depth_value.text() == "1"

    monitor.handle_runtime_event({
        "event": "subblueprint_nested_stack_event",
        "node_id": "call_leaf_b2",
        "run_id": "run_test",
        "state": "running",
        "stack_event": "push",
        "depth": 1,
        "parent_project": "C:/project/stage_b.json",
        "child_project": "C:/project/leaf_b2.json",
    })
    assert monitor.document_value.text().endswith("leaf_b2.json")
    assert monitor.call_depth_value.text() == "2"

    monitor.handle_runtime_event({
        "event": "subblueprint_call_pop",
        "node_id": "call_stage_b",
        "run_id": "run_test",
        "state": "running",
        "depth": 0,
        "parent_project": "C:/project/root.json",
    })
    assert monitor.document_value.text().endswith("root.json")
    assert monitor.call_depth_value.text() == "0"

    monitor.deleteLater()
    app.processEvents()
