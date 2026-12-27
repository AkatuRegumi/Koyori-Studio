import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt, QSettings, QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QPushButton

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.subblueprint_authoring import adapt_ordinary_definition
from automation_studio.ui_qt.canvas.graph_canvas_input_profile import PortHit
from tests.test_subblueprint_product_authoring import ordinary, completed_child
from tests.qt_workspace_cleanup import clean_close_window


@pytest.fixture
def editor(tmp_path, monkeypatch):
    import automation_studio.ui_qt.main_window as module
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path/"settings"))
    settings = QSettings("AutomationStudio", "AutomationStudio")
    settings.clear()
    app = QApplication.instance() or QApplication([])
    window = module.ModularShellWindow()
    window.show()
    path = tmp_path / "parent.blueprint_v2.json"
    save_blueprint_v2(ordinary("Parent"), path)
    window.load_project(path, replace_active=True, quiet=True)
    app.processEvents()
    errors = []
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *a, **k: errors.append(a[1:]))
    monkeypatch.setattr(module.QMessageBox, "critical", lambda *a, **k: errors.append(a[1:]))
    yield window, app, module, path, errors
    clean_close_window(window, app)


def test_normal_menu_create_edit_back_undo_redo_reopen_and_double_click(editor, monkeypatch):
    window, app, module, path, errors = editor
    monkeypatch.setattr(module.QInputDialog, "getText", lambda *a, **k: ("My Module", True))
    actions = window.menuBar().actions()
    menu = next(a.menu() for a in actions if a.text() == "子蓝图")
    assert [a.text() for a in menu.actions()][:5] == ["创建子蓝图", "插入已有蓝图", "将选中节点封装为子蓝图", "管理子蓝图", "返回父蓝图"]
    parent_doc = window.active_document
    menu.actions()[0].trigger()
    app.processEvents()
    assert not errors
    assert window.active_document is not parent_doc
    child_doc = window.active_document
    child_path = Path(child_doc.project_path)
    assert child_path.parent == path.parent/"modules"
    assert child_doc.project.blueprint_interface
    # Save a completed body via the real document save boundary. The two pinned
    # ports stay identical, so body edits require no implicit repin.
    window._add_node_from_spec(window.registry.get("core.log"))
    body = window.selected_node_id
    window._create_edge_from_ports(
        PortHit("entry", "success", "output", "exec", "exec", "connectable", "strict", QPointF()),
        PortHit(body, "exec_in", "input", "exec", "exec", "connectable", "strict", QPointF()))
    window._create_edge_from_ports(
        PortHit(body, "success", "output", "exec", "exec", "connectable", "strict", QPointF()),
        PortHit("completed", "exec_in", "input", "exec", "exec", "connectable", "strict", QPointF()))
    assert len(child_doc.project.edges) == 2
    window.save_project()
    window.navigate_back_from_subblueprint()
    app.processEvents()
    assert window.active_document is parent_doc
    instance = parent_doc.project.subblueprint_instances[0]
    window.undo()
    assert not parent_doc.project.subblueprint_instances and child_path.is_file()
    window.redo()
    assert len(parent_doc.project.subblueprint_instances) == 1
    assert child_path.is_file()
    window.save_project()
    # Open another independent document then return: route must use the active
    # canvas's exact document, not the most recently created canvas.
    other_path = path.parent/"other.json"
    save_blueprint_v2(ordinary("Other"), other_path)
    other_doc = window.load_project(other_path, activate=True, quiet=True)
    window.load_project(path, activate=True, quiet=True)
    app.processEvents()
    item = window.canvas._instance_items[instance.instance_id]
    window.canvas.centerOn(item)
    app.processEvents()
    point = window.canvas.mapFromScene(item.mapToScene(QPointF(95, 22)))
    QTest.mouseDClick(window.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    app.processEvents()
    assert window.active_document is parent_doc
    assert window.canvas.is_instance_expanded(instance.instance_id)
    point = window.canvas.mapFromScene(item.mapToScene(QPointF(95, 22)))
    QTest.mouseDClick(window.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    app.processEvents()
    assert not window.canvas.is_instance_expanded(instance.instance_id)
    point = window.canvas.mapFromScene(item.mapToScene(QPointF(95, 22)))
    QTest.mouseDClick(window.canvas.viewport(), Qt.LeftButton, Qt.ControlModifier, point)
    app.processEvents()
    assert Path(window.active_document.project_path) == child_path
    assert window.active_document is not other_doc
    window.navigate_back_from_subblueprint()
    assert window.active_document is parent_doc
    assert load_blueprint_v2(path).subblueprint_instances[0].definition_ref == instance.definition_ref
    assert not errors


def test_insert_ordinary_cancel_then_confirm_creates_real_instance(editor, monkeypatch):
    window, app, module, path, errors = editor
    source = path.parent/"ordinary.json"
    save_blueprint_v2(ordinary("Existing"), source)
    original = source.read_bytes()
    monkeypatch.setattr(module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), ""))
    monkeypatch.setattr(module.QMessageBox, "question", lambda *a, **k: module.QMessageBox.No)
    window.insert_existing_blueprint_dialog()
    assert not window.project.subblueprint_instances
    assert not list(path.parent.glob("module_*.json"))
    monkeypatch.setattr(module.QMessageBox, "question", lambda *a, **k: module.QMessageBox.Yes)
    window.insert_existing_blueprint_dialog()
    app.processEvents()
    assert not errors
    assert len(window.project.subblueprint_instances) == 1
    ref = window.project.subblueprints[0]
    definition = (path.parent/ref.path).resolve()
    assert definition != source and definition.parent == source.parent
    assert source.read_bytes() == original
    assert window.project.subblueprint_instances[0].instance_id in window.canvas._instance_items
    window.open_subblueprint_from_instance(window.project.subblueprint_instances[0].instance_id)
    assert Path(window.project_path) == definition


def test_visual_interface_boundary_dialog_real_accept_and_cancel(editor):
    window, app, module, path, errors = editor
    source = path.parent/"ordinary.json"
    save_blueprint_v2(ordinary(), source)
    child, _, _ = adapt_ordinary_definition(source, window.registry)
    dialog = module.CanonicalBlueprintInterfaceManagerDialog(child, window.registry, window)
    dialog.show()
    app.processEvents()
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Save), Qt.LeftButton)
    assert dialog.result() == QDialog.Accepted
    assert dialog.result_definition().definition_document_id == child.blueprint_interface.definition_document_id
    dialog = module.CanonicalBlueprintInterfaceManagerDialog(child, window.registry, window)
    dialog.show()
    app.processEvents()
    buttons = dialog.findChild(QDialogButtonBox)
    QTest.mouseClick(buttons.button(QDialogButtonBox.Cancel), Qt.LeftButton)
    assert dialog.result() == QDialog.Rejected
    assert not errors


def test_blank_cancel_and_active_run_rejection_have_no_files(editor, monkeypatch):
    window, app, module, path, errors = editor
    monkeypatch.setattr(module.QInputDialog, "getText", lambda *a, **k: ("Cancelled", False))
    window.create_blank_subblueprint_dialog()
    assert not (path.parent/"modules").exists()
    monkeypatch.setattr(window, "_allow_destructive_edit", lambda *a, **k: False)
    monkeypatch.setattr(module.QInputDialog, "getText", lambda *a, **k: pytest.fail("must reject before dialog"))
    window.create_blank_subblueprint_dialog()
    assert not window.project.subblueprint_instances


def test_shared_interface_change_needs_explicit_per_instance_repin(editor, monkeypatch):
    from automation_studio.canonical_interface_authoring import apply_canonical_interface_definition
    from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
    window, app, module, path, errors = editor
    target = path.parent / "shared.json"
    child = completed_child(window.registry)
    save_blueprint_v2(child, target)
    monkeypatch.setattr(module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(target), ""))
    window.insert_existing_blueprint_dialog()
    window.insert_existing_blueprint_dialog()
    assert len(window.project.subblueprint_instances) == 2
    first, second = window.project.subblueprint_instances
    old = first.pinned_interface_revision_or_hash
    child.blueprint_interface.ports[1].display_name = "Finished"
    apply_canonical_interface_definition(child, child.blueprint_interface, window.registry)
    save_blueprint_v2(child, target)
    window._refresh_project_views("definition changed")
    assert window.canvas.instance_authoring_projections()[first.instance_id].interface_stale
    window.selected_instance_id = first.instance_id
    monkeypatch.setattr(module.QMessageBox, "question", lambda *a, **k: module.QMessageBox.No)
    window.repin_selected_instance_interface()
    assert first.pinned_interface_revision_or_hash == old
    monkeypatch.setattr(module.QMessageBox, "question", lambda *a, **k: module.QMessageBox.Yes)
    window.repin_selected_instance_interface()
    assert first.pinned_interface_revision_or_hash == child.blueprint_interface.revision_or_hash
    assert second.pinned_interface_revision_or_hash == old
    report = validate_canonical_subblueprint_instances(window.project, window.registry, source_path=path)
    assert any(i.instance_id == second.instance_id and "PIN_MISMATCH" in i.code for i in report.issues)
    assert not errors
