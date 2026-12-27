from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_mainwindow_keeps_original_resource_child_while_copy_paste_extract_repackages_graph(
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
        save_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
    from automation_studio.selected_graph_subblueprint_authoring import (
        SelectedGraphSubBlueprintRequest,
    )
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
    )
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    parent = BlueprintV2Project(
        name="Hierarchical Qt Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "9" * 32)
    parent_path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    visual_request = VisualTargetClickModuleRequest(
        module_id="visual_target_click",
        display_name="Visual Target Click",
        title_match_mode="contains",
        title_match_value="Stable Surface",
        window_class="Chrome_WidgetWin_1",
        process_executable="msedge.exe",
        target_rgb=(90, 180, 230),
        tolerance=8,
        min_pixels=32,
        component_min_pixels=32,
        component_max_instances=12,
        click_count=4,
        max_cycles=500,
    )

    class FakeVisualDialog:
        def __init__(self, *, window_service=None, parent=None):
            pass

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return visual_request

    extraction_request = SelectedGraphSubBlueprintRequest(
        module_id="repacked_visual",
        display_name="Repacked Visual",
    )

    class FakeExtractionDialog:
        def __init__(self, *, selected_count, suggested_module_id, parent=None):
            assert selected_count > 0

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return extraction_request

    monkeypatch.setattr(main_window_module, "VisualTargetClickModuleDialog", FakeVisualDialog)
    monkeypatch.setattr(
        main_window_module, "SelectedGraphSubBlueprintDialog", FakeExtractionDialog
    )

    def fail_message(parent_widget, title, text, *args, **kwargs):
        pytest.fail(f"unexpected message box: {title}: {text}")

    monkeypatch.setattr(main_window_module.QMessageBox, "warning", fail_message)
    monkeypatch.setattr(main_window_module.QMessageBox, "critical", fail_message)

    app = _app()
    window = ModularShellWindow()
    try:
        parent_doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert parent_doc is not None
        window.create_visual_target_click_module_dialog()
        app.processEvents()
        original_instance_id = "visual_target_click_instance"
        parent_doc.project.edges.append(
            BlueprintV2Edge(
                "start_original",
                "exec",
                "start",
                "success",
                original_instance_id,
                "exec_in",
            )
        )

        child_path = tmp_path / "modules" / "visual_target_click.blueprint_v2.json"
        child_doc = window.load_project(child_path, quiet=True)
        assert child_doc is not None
        selected_child_ids = [node.id for node in child_doc.project.nodes]
        child_doc.selected_node_ids = selected_child_ids
        window.selected_node_ids = list(selected_child_ids)
        window.copy_selected_nodes()
        assert window._clipboard_payload is not None

        window.document_workspace.activate_document(parent_doc.document_id)
        app.processEvents()
        before_nodes = {node.id for node in parent_doc.project.nodes}
        window._paste_clipboard_at(420.0, 220.0)
        app.processEvents()
        pasted_node_ids = [
            node.id for node in parent_doc.project.nodes if node.id not in before_nodes
        ]
        assert pasted_node_ids
        gate_id = next(
            node.id
            for node in parent_doc.project.nodes
            if node.id in pasted_node_ids
            and node.spec == "orchestrator.bounded_cycle_gate"
        )
        parent_doc.project.edges.append(
            BlueprintV2Edge(
                "start_pasted",
                "exec",
                "start",
                "success",
                gate_id,
                "exec_in",
            )
        )
        parent_doc.selected_node_ids = list(pasted_node_ids)
        window.selected_node_ids = list(pasted_node_ids)

        window.extract_selected_nodes_to_subblueprint_dialog()
        app.processEvents()

        instance_ids = {
            item.instance_id for item in parent_doc.project.subblueprint_instances
        }
        assert original_instance_id in instance_ids
        assert "repacked_visual_instance" in instance_ids
        assert (tmp_path / "modules" / "repacked_visual.blueprint_v2.json").exists()
        compile_blueprint_v2_to_runtime_plan(
            parent_doc.project,
            window.registry,
            source_path=parent_path,
        )
    finally:
        clean_close_window(window, app)
