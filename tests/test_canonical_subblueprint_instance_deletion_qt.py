from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _saved_parent_with_visual_instance(tmp_path: Path, registry):
    from automation_studio.blueprint_v2 import (
        BlueprintV2Edge,
        BlueprintV2Node,
        BlueprintV2Project,
        save_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.canonical_parent_instance_authoring import (
        apply_canonical_parent_instance_creation,
    )
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
        create_visual_target_click_module,
    )

    parent = BlueprintV2Project(
        name="Delete Instance Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "d" * 32)
    parent_path = tmp_path / "delete_instance_parent.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)
    result = create_visual_target_click_module(
        parent,
        parent_path=parent_path,
        registry=registry,
        request=VisualTargetClickModuleRequest(
            module_id="delete_visual",
            title_match_value="Stable Surface",
            process_executable="msedge.exe",
            click_count=1,
        ),
        position=Position(320, 0),
    )
    apply_canonical_parent_instance_creation(parent, result.parent_plan)
    parent.edges.append(
        BlueprintV2Edge(
            "start_to_visual",
            "exec",
            "start",
            "success",
            "delete_visual_instance",
            "exec_in",
        )
    )
    save_blueprint_v2(parent, parent_path)
    return parent_path, result.child_path


def test_delete_key_removes_selected_subblueprint_instance_but_keeps_definition(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = _app()
    window = ModularShellWindow()
    try:
        parent_path, child_path = _saved_parent_with_visual_instance(tmp_path, window.registry)
        doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert doc is not None
        assert "delete_visual_instance" in window.canvas._instance_items
        before_undo = len(doc.undo_stack)

        monkeypatch.setattr(
            main_window_module.QMessageBox,
            "question",
            lambda *args, **kwargs: QMessageBox.Yes,
        )

        window.canvas.select_instance("delete_visual_instance")
        window.canvas.delete_selected()
        app.processEvents()

        assert doc.project.subblueprint_instances == []
        assert all(
            edge.src_node != "delete_visual_instance"
            and edge.dst_node != "delete_visual_instance"
            for edge in doc.project.edges
        )
        assert [ref.id for ref in doc.project.subblueprints] == ["delete_visual"]
        assert child_path.exists()
        assert doc.dirty is True
        assert len(doc.undo_stack) == before_undo + 1

        window.undo()
        app.processEvents()
        assert [item.instance_id for item in doc.project.subblueprint_instances] == [
            "delete_visual_instance"
        ]
        assert any(
            edge.src_node == "delete_visual_instance"
            or edge.dst_node == "delete_visual_instance"
            for edge in doc.project.edges
        )
    finally:
        clean_close_window(window, app)


def test_delete_selected_mixed_nodes_instances_and_edges_is_one_transaction(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, save_blueprint_v2
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings2"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    app = _app()
    window = ModularShellWindow()
    try:
        parent_path, child_path = _saved_parent_with_visual_instance(tmp_path, window.registry)
        doc = window.load_project(parent_path, replace_active=True, quiet=True)
        assert doc is not None
        doc.project.nodes.append(
            BlueprintV2Node("extra", "core.log", "Extra", Position(100, 250), {"message": "x"})
        )
        doc.project.edges.append(
            BlueprintV2Edge("extra_edge", "exec", "start", "success", "extra", "exec_in")
        )
        save_blueprint_v2(doc.project, parent_path)
        window._refresh_project_views("test refresh")
        app.processEvents()

        monkeypatch.setattr(
            main_window_module.QMessageBox,
            "question",
            lambda *args, **kwargs: QMessageBox.Yes,
        )
        before_undo = len(doc.undo_stack)
        window.canvas._node_items["extra"].setSelected(True)
        window.canvas._instance_items["delete_visual_instance"].setSelected(True)
        window.canvas.delete_selected()
        app.processEvents()

        assert {node.id for node in doc.project.nodes} == {"start"}
        assert doc.project.subblueprint_instances == []
        assert doc.project.edges == []
        assert child_path.exists()
        assert len(doc.undo_stack) == before_undo + 1
    finally:
        clean_close_window(window, app)
