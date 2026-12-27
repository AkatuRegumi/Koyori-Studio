from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_mainwindow_full_copy_paste_connect_extract_save_reopen_compile_chain(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog

    import automation_studio.ui_qt.main_window as main_window_module
    from automation_studio.blueprint_v2 import (
        BlueprintV2Node,
        BlueprintV2Project,
        load_blueprint_v2,
        save_blueprint_v2,
        validate_blueprint_v2,
    )
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunRequest,
        resolve_saved_blueprint_execution_bounds,
    )
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
    from automation_studio.selected_graph_subblueprint_authoring import SelectedGraphSubBlueprintRequest
    from automation_studio.ui_qt.main_window import ModularShellWindow
    from automation_studio.visual_target_click_module_authoring import (
        VisualTargetClickModuleRequest,
        build_visual_target_click_child_project,
    )
    from automation_studio.visual_target_click_product_surface import (
        DEFAULT_TARGET_RGB,
        SURFACE_TITLE,
    )
    from tests.qt_workspace_cleanup import clean_close_window

    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    settings.sync()

    source = build_visual_target_click_child_project(
        VisualTargetClickModuleRequest(
            module_id="ui_visual_source",
            display_name="UI Visual Source",
            title_match_mode="exact",
            title_match_value=SURFACE_TITLE,
            process_executable="python.exe",
            target_rgb=DEFAULT_TARGET_RGB,
            tolerance=4,
            min_pixels=8000,
            component_min_pixels=8000,
            component_max_instances=4,
            click_count=2,
            max_cycles=5000,
            wait_seconds=0.08,
        )
    )
    materialize_project_editing_identity(source, uid_factory=lambda: "1" * 32)
    source_path = tmp_path / "source" / "visual_source.blueprint_v2.json"
    source_path.parent.mkdir()
    save_blueprint_v2(source, source_path)

    parent = BlueprintV2Project(
        name="UI Product Parent",
        entry_node="start",
        nodes=[BlueprintV2Node("start", "core.start", "Start", Position(-360, 0))],
        settings={},
    )
    materialize_project_editing_identity(parent, uid_factory=lambda: "2" * 32)
    parent_path = tmp_path / "root.blueprint_v2.json"
    save_blueprint_v2(parent, parent_path)

    extraction_request = SelectedGraphSubBlueprintRequest(
        module_id="ui_visual_closure",
        display_name="UI Visual Closure",
    )

    class FakeExtractionDialog:
        def __init__(self, *, selected_count, suggested_module_id, parent=None):
            assert selected_count == 16

        def exec(self):
            return QDialog.Accepted

        def request(self):
            return extraction_request

    monkeypatch.setattr(
        main_window_module,
        "SelectedGraphSubBlueprintDialog",
        FakeExtractionDialog,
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
        source_doc = window.load_project(source_path, quiet=True)
        assert source_doc is not None

        window.canvas.select_nodes([node.id for node in source_doc.project.nodes], center=False)
        source_doc.selected_node_ids = [node.id for node in source_doc.project.nodes]
        window.selected_node_ids = list(source_doc.selected_node_ids)
        window.copy_selected_nodes()
        assert window._clipboard_payload is not None

        window.document_workspace.activate_document(parent_doc.document_id)
        app.processEvents()
        window._paste_clipboard_at(300.0, 180.0)
        app.processEvents()
        pasted_ids = list(parent_doc.selected_node_ids)
        assert len(pasted_ids) == 16
        gate = next(
            node
            for node in parent_doc.project.nodes
            if node.id in pasted_ids and node.spec == "orchestrator.bounded_cycle_gate"
        )

        source_port = SimpleNamespace(node_id="start", port_name="success", layer="exec")
        target_port = SimpleNamespace(node_id=gate.id, port_name="exec_in", layer="exec")
        ok, reason = window._validate_new_edge(source_port, target_port)
        assert ok is True, reason
        window._create_edge_from_ports(source_port, target_port)
        app.processEvents()

        window.canvas.select_nodes(pasted_ids, center=False)
        parent_doc.selected_node_ids = list(pasted_ids)
        window.selected_node_ids = list(pasted_ids)
        window.extract_selected_nodes_to_subblueprint_dialog()
        app.processEvents()
        assert window.selected_instance_id == "ui_visual_closure_instance"
        assert window._save_document(parent_doc) is True

        child_path = tmp_path / "modules" / "ui_visual_closure.blueprint_v2.json"
        reloaded_parent = load_blueprint_v2(parent_path)
        reloaded_child = load_blueprint_v2(child_path)
        report = validate_blueprint_v2(
            reloaded_parent,
            window.registry,
            source_path=parent_path,
        )
        assert report.ok, report.errors
        assert any(
            edge.src_node == "wait_copy"
            and edge.src_port == "success"
            and edge.dst_node == "gate_copy"
            and edge.dst_port == "exec_in"
            for edge in reloaded_child.edges
        )
        assert any(
            binding.internal_node_id == "gate_copy"
            and binding.internal_port_id == "exec_in"
            for binding in reloaded_child.blueprint_interface.bindings
        )
        plan = compile_blueprint_v2_to_runtime_plan(
            reloaded_parent,
            window.registry,
            source_path=parent_path,
        )
        assert any(node.id.endswith("/gate_copy") for node in plan.nodes)
        bounds = resolve_saved_blueprint_execution_bounds(
            CanonicalApplicationRunRequest(parent_path)
        )
        assert bounds.max_steps is not None and bounds.max_steps > 100
    finally:
        clean_close_window(window, app)
