from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from automation_studio.blueprint_v2 import (
    BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.ui_qt import main_window as ui


@pytest.fixture
def editor(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    previous_format = QSettings.defaultFormat()
    previous_settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "AutomationStudio", "AutomationStudio")
    previous_root = str(Path(previous_settings.fileName()).parents[1])
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    for name in ("InputProfileStore", "RuntimeHotkeyPreferenceStore", "SpatialDisplayPreferenceStore"):
        constructor = getattr(ui, name)
        monkeypatch.setattr(ui, name, lambda ctor=constructor, key=name: ctor(tmp_path / f"{key}.json"))
    controller = ui.KoyoriDesktopShellController
    monkeypatch.setattr(ui, "KoyoriDesktopShellController", lambda **kwargs: controller(
        project_root=tmp_path, state_dir=tmp_path / "resident",
    ))
    monkeypatch.setattr(controller, "_request_result", lambda *args, **kwargs: pytest.fail("No Resident requests"))
    monkeypatch.setattr(ui.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    monkeypatch.setattr(ui.ModularShellWindow, "_setup_system_tray", lambda self: None)
    messages = []
    for name in ("warning", "critical", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, lambda *args: messages.append(args) or QMessageBox.Cancel)
    window = ui.ModularShellWindow()

    def open_document(name, *, replace=True, formal_identity=True):
        path = tmp_path / f"{name}.blueprint_v2.json"
        project = BlueprintV2Project(
            name=name, entry_node="start",
            nodes=[BlueprintV2Node("start", "core.start", "Start", Position(0, 0))],
        )
        if formal_identity:
            from automation_studio.project_editing_identity import materialize_project_editing_identity
            materialize_project_editing_identity(project)
        save_blueprint_v2(project, path)
        document = window.load_project(path, replace_active=replace, quiet=True)
        assert document is not None
        return document

    yield SimpleNamespace(window=window, app=application, open=open_document, messages=messages, root=tmp_path)
    from tests.qt_workspace_cleanup import clean_close_window
    clean_close_window(window, application)
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    application.processEvents()
    QSettings.setDefaultFormat(previous_format)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, previous_root)


def _move(document, x=140, y=-80):
    canvas = document.canvas
    canvas.node_move_begin_requested.emit(["start"])
    canvas._node_items["start"].setPos(x, y)
    canvas.node_move_end_requested.emit()
    assert document.project.nodes[0].position == Position(x, y)


def test_canvas_move_undo_returns_to_clean_saved_revision(editor):
    doc = editor.open("saved")
    saved = copy.deepcopy(doc.project.to_dict())
    _move(doc)
    assert doc.dirty
    assert len(doc.undo_stack) == 1
    editor.window.undo()
    assert doc.project.to_dict() == saved
    assert not doc.dirty
    assert not doc.has_unsaved_semantic_change
    assert "*" not in doc.tab_title()
    editor.window.redo()
    assert doc.dirty
    assert doc.project.nodes[0].position == Position(140, -80)


def test_redo_matches_new_saved_revision_not_original_revision(editor):
    doc = editor.open("saved-after-move")
    _move(doc)
    camera = doc.canvas.export_view_state()
    assert editor.window._save_document(doc)
    after_camera = doc.canvas.export_view_state()
    for key in ("scale", "center_x", "center_y", "selected_node_ids", "selected_edge_ids"):
        assert after_camera[key] == camera[key]
    assert not doc.dirty
    editor.window.undo()
    assert doc.dirty
    assert doc.project.nodes[0].position == Position(0, 0)
    editor.window.redo()
    assert not doc.dirty
    assert doc.project.to_dict() == load_blueprint_v2(doc.project_path).to_dict()


def test_semantic_undo_uses_same_saved_revision(editor):
    doc = editor.open("semantic")
    saved = copy.deepcopy(doc.project.to_dict())
    from automation_studio.hierarchical_authoring_compile import BlueprintAuthoringRevision
    assert saved == load_blueprint_v2(doc.project_path).to_dict()
    assert BlueprintAuthoringRevision.capture(doc.project) == doc.authoring_compile.saved_revision
    assert not doc.has_unsaved_semantic_change
    editor.window._begin_edit("Rename node")
    doc.project.nodes[0].title = "Renamed"
    editor.window._mark_dirty()
    assert doc.has_unsaved_semantic_change
    editor.window.undo()
    assert doc.project.nodes[0].title == "Start"
    assert doc.project.to_dict() == saved
    assert not doc.has_unsaved_semantic_change
    assert not doc.dirty


def test_tabs_have_independent_history_and_hidden_canvas_cannot_edit_active_tab(editor):
    first = editor.open("first")
    _move(first)
    first_state = copy.deepcopy(first.project.to_dict())
    second = editor.open("second", replace=False)
    first.canvas.node_moved.emit("start", 900, 900)
    assert first.project.to_dict() == first_state
    assert second.project.nodes[0].position == Position(0, 0)
    assert not second.undo_stack
    _move(second, 80, 60)
    editor.window.undo()
    assert not second.dirty
    assert first.dirty
    assert len(first.undo_stack) == 1
    editor.window.document_workspace.activate_document(first.document_id)
    editor.window.undo()
    assert not first.dirty
    assert first.project.nodes[0].position == Position(0, 0)


def test_inline_child_history_returns_to_saved_content_without_dirtying_parent(editor, monkeypatch):
    child = editor.open("child")
    before = copy.deepcopy(child.project.to_dict())
    editor.window._begin_document_edit(child, "Rename child")
    child.project.nodes[0].title = "Child edit"
    editor.window._mark_dirty()
    parent = editor.open("parent", replace=False)
    parent_before = copy.deepcopy(parent.project.to_dict())
    monkeypatch.setattr(editor.window, "_inline_history_document", lambda: child)
    editor.window.undo()
    assert child.project.to_dict() == before
    assert not child.dirty
    assert not parent.dirty
    assert parent.project.to_dict() == parent_before
    editor.window.redo()
    assert child.dirty
    assert not parent.dirty


def test_unsaved_document_undo_does_not_invent_saved_baseline(editor):
    # Workspace session restore is intentionally persistent across windows; make
    # the subject of this test explicit instead of depending on startup state.
    editor.window.new_blank_project()
    doc = editor.window.active_document
    assert doc.project_path is None
    editor.window._begin_edit("Rename project")
    original_name = doc.project.name
    doc.project.name = "Unsaved edit"
    editor.window._mark_dirty()
    editor.window.undo()
    assert doc.project.name == original_name
    assert doc.dirty
    assert doc.authoring_compile.saved_revision is None


def test_legacy_identity_materialization_is_not_mistaken_for_saved_content(editor):
    doc = editor.open("legacy", formal_identity=False)
    original_bytes = doc.project_path.read_bytes()
    _move(doc)
    editor.window.undo()
    assert doc.dirty
    assert doc.has_unsaved_semantic_change
    assert doc.project_path.read_bytes() == original_bytes
    assert editor.window._save_document(doc)
    assert not doc.dirty
    assert doc.project.to_dict() == load_blueprint_v2(doc.project_path).to_dict()


def test_save_failure_preserves_disk_dirty_and_saved_revision(editor, monkeypatch):
    doc = editor.open("save-failure")
    original_bytes = doc.project_path.read_bytes()
    saved_revision = doc.authoring_compile.saved_revision
    _move(doc)

    def fail_save(*args):
        raise OSError("Storage unavailable")

    monkeypatch.setattr(ui, "save_blueprint_v2", fail_save)
    assert not editor.window._save_document(doc)
    assert doc.dirty
    assert doc.authoring_compile.saved_revision == saved_revision
    assert doc.project_path.read_bytes() == original_bytes
    assert editor.messages


def test_cancel_close_preserves_open_document_and_unsaved_edit(editor):
    doc = editor.open("cancel-close")
    original_bytes = doc.project_path.read_bytes()
    _move(doc)
    assert not editor.window.close_document(doc.document_id)
    assert editor.window.document_manager.get_blueprint(doc.document_id) is doc
    assert doc.dirty
    assert doc.project_path.read_bytes() == original_bytes


def test_save_close_reopen_preserves_formal_positions(editor):
    doc = editor.open("reopen")
    _move(doc)
    assert editor.window._save_document(doc)
    saved = copy.deepcopy(doc.project.to_dict())
    path = doc.project_path
    assert editor.window.close_document(doc.document_id)
    reopened = editor.window.load_project(path, quiet=True)
    assert reopened is not None
    assert reopened.document_id != doc.document_id
    assert reopened.project.to_dict() == saved
    assert not reopened.dirty
    assert not reopened.undo_stack
    assert reopened.canvas._node_items["start"].pos().x() == 140


def test_save_as_cannot_overwrite_another_open_document(editor, monkeypatch):
    first = editor.open("first-open")
    original_bytes = first.project_path.read_bytes()
    second = editor.open("second-open", replace=False)
    _move(second)
    old_path = second.project_path
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(first.project_path), ""))
    assert not editor.window._save_document(second, save_as=True)
    assert second.project_path == old_path
    assert second.dirty
    assert first.project_path.read_bytes() == original_bytes


def test_save_as_cancel_does_not_change_path_or_saved_baseline(editor, monkeypatch):
    doc = editor.open("cancel-save-as")
    old_path = doc.project_path
    original_bytes = old_path.read_bytes()
    saved_revision = doc.authoring_compile.saved_revision
    _move(doc)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    assert not editor.window._save_document(doc, save_as=True)
    assert doc.project_path == old_path
    assert doc.dirty
    assert doc.authoring_compile.saved_revision == saved_revision
    assert old_path.read_bytes() == original_bytes


def test_editor_save_does_not_silently_accept_project_asset_content_change(editor):
    from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
    from automation_studio.koyori_project_context import KoyoriProjectContextError, ROLE_GAMEPLAY_BLUEPRINT, load_project_context_store
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context

    doc = editor.open("project-asset")
    home = KoyoriProjectHomeStore(editor.root / "home")
    project = home.create_project(editor.root / "project", display_name="Project asset owner")
    adopt_gameplay_blueprint(project.manifest_path, doc.project_path)
    context = load_project_context_store(project.manifest_path)
    original_index = context.asset_index_store.path.read_bytes()
    original_context = context.path.read_bytes()
    assert load_koyori_project_workbench_context(project.manifest_path).role(ROLE_GAMEPLAY_BLUEPRINT).status == "RESOLVED"
    _move(doc)
    assert editor.window._save_document(doc)
    assert context.asset_index_store.path.read_bytes() == original_index
    assert context.path.read_bytes() == original_context
    snapshot = load_koyori_project_workbench_context(project.manifest_path)
    assert snapshot.role(ROLE_GAMEPLAY_BLUEPRINT).status == "DRIFTED"
    with pytest.raises(KoyoriProjectContextError, match="SELECTION_UNRESOLVED"):
        snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT)
