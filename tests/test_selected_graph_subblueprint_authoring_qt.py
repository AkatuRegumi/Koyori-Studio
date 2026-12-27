from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
)
from automation_studio.ui_qt.dialogs.selected_graph_subblueprint_dialog import (
    SelectedGraphSubBlueprintDialog,
)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_selected_graph_dialog_builds_explicit_request() -> None:
    _app()
    dialog = SelectedGraphSubBlueprintDialog(
        selected_count=3,
        suggested_module_id="selected_flow",
    )
    dialog.display_name_edit.setText("Selected Flow")
    request = dialog.request()
    request.validate()
    assert request.module_id == "selected_flow"
    assert request.display_name == "Selected Flow"


def test_mainwindow_extracts_selected_nodes_as_one_undoable_parent_mutation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Edge,
        BlueprintV2Node,
        BlueprintV2Project,
        load_blueprint_v2,
        save_blueprint_v2,
        validate_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    parent = BlueprintV2Project(
        name="Flat Parent",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(-300, 0)),
            BlueprintV2Node("wait", "core.wait", "Wait", Position(0, 0), {"seconds": 0.01}),
            BlueprintV2Node("inside", "core.log", "Inside", Position(240, 0), {"message": "inside"}),
            BlueprintV2Node("outside", "core.log", "Outside", Position(600, 0), {"message": "outside"}),
        ],
        edges=[
            BlueprintV2Edge("e1", "exec", "start", "success", "wait", "exec_in"),
            BlueprintV2Edge("e2", "exec", "wait", "success", "inside", "exec_in"),
            BlueprintV2Edge("e3", "exec", "inside", "success", "outside", "exec_in"),
        ],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "e" * 32)
    parent_path = tmp_path / "flat_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    request = SelectedGraphSubBlueprintRequest(
        module_id="selected_flow",
        display_name="Selected Flow",
    )

    class FakeDialog:
        def __init__(self, *, selected_count, suggested_module_id, parent=None):
            assert selected_count == 2

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return request

    monkeypatch.setattr(main_window_module, "SelectedGraphSubBlueprintDialog", FakeDialog)

    def fail_message(parent, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert doc is not None
        doc.selected_node_ids = ["wait", "inside"]
        window.selected_node_ids = ["wait", "inside"]
        before_undo = len(doc.undo_stack)

        window.extract_selected_nodes_to_subblueprint_dialog()
        app.processEvents()

        assert {node.id for node in doc.project.nodes} == {"start", "outside"}
        assert [item.instance_id for item in doc.project.subblueprint_instances] == [
            "selected_flow_instance"
        ]
        assert doc.dirty is True
        assert len(doc.undo_stack) == before_undo + 1
        assert window.selected_instance_id == "selected_flow_instance"
        child_path = tmp_path / "modules" / "selected_flow.blueprint_v2.json"
        assert child_path.exists()
        child = load_blueprint_v2(child_path)
        assert {node.id for node in child.nodes} == {"wait", "inside"}
        report = validate_blueprint_v2(
            doc.project,
            window.registry,
            source_path=parent_path,
        )
        assert report.ok, report.errors
    finally:
        clean_close_window(window, app)


def test_mainwindow_extracts_gate_with_direct_continue_outgoing_boundary(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Edge,
        BlueprintV2Node,
        BlueprintV2Project,
        load_blueprint_v2,
        save_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(
        QSettings.IniFormat,
        QSettings.UserScope,
        str(tmp_path / "settings_direct_cycle_boundary"),
    )
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    parent = BlueprintV2Project(
        name="Direct Cycle Boundary Parent",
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
            BlueprintV2Node(
                "outside",
                "core.log",
                "Outside",
                Position(300, 0),
                {"message": "outside"},
            ),
        ],
        edges=[
            BlueprintV2Edge("start_gate", "exec", "start", "success", "gate", "exec_in"),
            BlueprintV2Edge("gate_outside", "exec", "gate", "continue", "outside", "exec_in"),
        ],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "d" * 32)
    parent_path = tmp_path / "direct_cycle_boundary_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    request = SelectedGraphSubBlueprintRequest(
        module_id="direct_cycle_boundary_child",
        display_name="Direct Cycle Boundary Child",
    )

    class FakeDialog:
        def __init__(self, *, selected_count, suggested_module_id, parent=None):
            assert selected_count == 1

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return request

    monkeypatch.setattr(main_window_module, "SelectedGraphSubBlueprintDialog", FakeDialog)

    def fail_message(parent_widget, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert doc is not None
        window.canvas.select_nodes(["gate"], center=False)
        app.processEvents()
        assert set(window.canvas.selected_node_ids()) == {"gate"}
        assert set(doc.selected_node_ids) == {"gate"}

        window.extract_selected_nodes_to_subblueprint_dialog()
        app.processEvents()

        child_path = tmp_path / "modules" / "direct_cycle_boundary_child.blueprint_v2.json"
        assert child_path.exists()
        child = load_blueprint_v2(child_path)
        assert child.blueprint_interface is not None
        assert any(
            binding.internal_node_id == "gate"
            and binding.internal_port_id == "continue"
            for binding in child.blueprint_interface.bindings
        )
        assert [item.instance_id for item in doc.project.subblueprint_instances] == [
            "direct_cycle_boundary_child_instance"
        ]
    finally:
        clean_close_window(window, app)
