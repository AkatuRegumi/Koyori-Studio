from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_mainwindow_cross_document_copy_pastes_resource_facts_atomically(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Node,
        BlueprintV2Project,
        save_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
        build_visual_target_click_child_project,
    )
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    parent = BlueprintV2Project(
        name="Clipboard Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "a" * 32)
    parent_path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    child = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="clipboard_child",
            display_name="Clipboard Child",
            title_match_mode="contains",
            title_match_value="Stable Surface",
            process_executable="msedge.exe",
            target_rgb=(90, 180, 230),
            click_count=2,
            max_cycles=200,
        )
    )
    materialize_project_editing_identity(child, uid_factory=lambda: "b" * 32)
    child_path = tmp_path / "modules" / "clipboard_child.blueprint_v2.json"
    child_path.parent.mkdir()
    save_blueprint_v2(child, child_path)

    def fail_message(parent_widget, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        parent_doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert parent_doc is not None
        child_doc = window.load_project(child_path, quiet=True)
        assert child_doc is not None
        child_doc.selected_node_ids = [node.id for node in child_doc.project.nodes]
        window.selected_node_ids = list(child_doc.selected_node_ids)
        window.copy_selected_nodes()
        assert window._clipboard_payload is not None
        assert len(window._clipboard_payload["resources"]) == 9

        window.document_workspace.activate_document(parent_doc.document_id)
        app.processEvents()
        assert window.active_document.document_id == parent_doc.document_id
        before_undo = len(parent_doc.undo_stack)
        window._paste_clipboard_at(300.0, 200.0)
        app.processEvents()

        assert len(parent_doc.project.resources) == 9
        assert len(parent_doc.undo_stack) == before_undo + 1
        assert parent_doc.dirty is True
        resource_ids = {item.id for item in parent_doc.project.resources}
        pasted_resource_nodes = [
            node
            for node in parent_doc.project.nodes
            if node.id != "start" and node.spec.startswith("resource.")
        ]
        assert pasted_resource_nodes
        assert all(node.params.get("resource_id") in resource_ids for node in pasted_resource_nodes)
    finally:
        clean_close_window(window, app)


def test_mainwindow_allows_parent_entry_and_cycle_reentry_on_same_exec_input(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Edge,
        BlueprintV2Node,
        BlueprintV2Project,
        save_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings_exec_join"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    project = BlueprintV2Project(
        name="Exec Predecessor Join",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)),
            BlueprintV2Node(
                "gate",
                "orchestrator.bounded_cycle_gate",
                "Gate",
                Position(0, 0),
                {"max_cycles": 10, "max_elapsed_ms": 1000, "max_dispatches": 1},
            ),
            BlueprintV2Node("wait", "core.wait", "Wait", Position(260, 0), {"seconds": 0.001}),
        ],
        edges=[
            BlueprintV2Edge("gate_wait", "exec", "gate", "continue", "wait", "exec_in"),
            BlueprintV2Edge("wait_gate", "exec", "wait", "success", "gate", "exec_in"),
        ],
    )
    materialize_project_editing_identity(project, uid_factory=lambda: "c" * 32)
    project_path = tmp_path / "exec_join.blueprint_v2.json"
    save_blueprint_v2(project, project_path)

    def fail_message(parent_widget, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        doc = window.load_project(project_path, replace_active=True, quiet=True)
        assert doc is not None
        source = SimpleNamespace(node_id="start", port_name="success", layer="exec")
        target = SimpleNamespace(node_id="gate", port_name="exec_in", layer="exec")

        ok, reason = window._validate_new_edge(source, target)
        assert ok is True, reason
        window._create_edge_from_ports(source, target)
        app.processEvents()

        incoming = [
            edge
            for edge in doc.project.edges
            if edge.dst_node == "gate" and edge.dst_port == "exec_in"
        ]
        assert {(edge.src_node, edge.src_port) for edge in incoming} == {
            ("start", "success"),
            ("wait", "success"),
        }
    finally:
        clean_close_window(window, app)
