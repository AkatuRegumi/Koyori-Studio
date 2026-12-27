from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialogButtonBox, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
)
import pytest

from automation_studio import training_models_product_surface as surface


def test_training_class_editor_refreshes_dataset_and_open_replay(tmp_path, monkeypatch):
    from automation_studio.training_dataset_project import AnnotationProjectStore
    from automation_studio.ui_qt.replay_review_workbench import ReplayReviewWorkbenchWindow

    app = QApplication.instance() or QApplication([])
    store = AnnotationProjectStore(tmp_path / "dataset")
    initial = store.create(project_id="demo", display_name="Demo", classes=["enemy", "loot"])
    window = surface.open_training_models_control_center(None, SimpleNamespace(project_root=tmp_path))
    replay = ReplayReviewWorkbenchWindow(store.root)
    monkeypatch.setattr(replay, "isActiveWindow", lambda: True)
    window.findChild(QLineEdit, "trainingDatasetPath").setText(str(store.root))
    manage = window.findChild(QPushButton, "trainingManageAnnotationClasses")
    clicked = []

    def edit_modal(*, save):
        modal = app.activeModalWidget()
        try:
            table = modal.findChild(QTableWidget, "trainingAnnotationClasses")
            clicked.append(bool(table.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable))
            table.item(0, 1).setText("opponent")
            modal.findChild(QPushButton, "trainingAppendAnnotationClass").click()
            table.closePersistentEditor(table.item(2, 1))
            table.item(2, 1).setText("door")
            buttons = modal.findChild(QDialogButtonBox)
            buttons.button(QDialogButtonBox.StandardButton.Save if save else QDialogButtonBox.StandardButton.Cancel).click()
        finally:
            if modal.isVisible():
                modal.reject()

    try:
        QTimer.singleShot(0, lambda: edit_modal(save=False))
        manage.click()
        assert store.load() == initial
        replay.class_combo.setCurrentIndex(replay.class_combo.findData(0))
        QTimer.singleShot(0, lambda: edit_modal(save=True))
        manage.click()
        assert clicked == [False, False]
        assert [item.name for item in store.load().classes] == ["opponent", "loot", "door"]
        assert any('"opponent"' in item.toPlainText() for item in window.findChildren(QPlainTextEdit))
        QApplication.sendEvent(replay, QEvent(QEvent.Type.ActivationChange))
        assert replay.class_combo.currentData() == 0
        assert replay.class_combo.currentText() == "0: opponent"
        assert replay.class_combo.itemText(replay.class_combo.findData(2)) == "2: door"
    finally:
        replay.close()
        window.close()
        window.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("project_name", ["project-a", "project-b"])
def test_training_window_does_not_reuse_opening_snapshot_after_context_read_failure(
    tmp_path: Path, monkeypatch, project_name: str,
) -> None:
    application = QApplication.instance() or QApplication([])
    root = tmp_path / project_name
    root.mkdir()
    old_model = str(root / "old-model.blueprint_v2.json")
    old_observation = str(root / "old-observation.blueprint_v2.json")
    calls: list[Path] = []
    inspections: list[str] = []

    def defaults(path):
        calls.append(Path(path))
        if len(calls) > 1:
            raise ValueError("PROJECT_CONTEXT_UNAVAILABLE:manifest removed or unreadable")
        return {
            "project_id": project_name, "context_revision": 1,
            "model_resource_configured": True, "model_resource_status": "RESOLVED",
            "model_resource_asset_kind": "saved_blueprint", "model_resource_path": old_model,
            "observation_blueprint_configured": True, "observation_blueprint_status": "RESOLVED",
            "observation_blueprint_path": old_observation,
        }

    def inspect(path):
        inspections.append(str(path))
        return {"model_resources": [{"model_resource_id": "old-model", "approval_status": "approved"}]}

    monkeypatch.setattr(surface, "project_training_models_workbench_defaults", defaults)
    monkeypatch.setattr(surface, "inspect_model_resource_blueprint", inspect)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: pytest.fail(f"Unexpected modal error: {args[2]}"))
    controller = SimpleNamespace(project_root=root, koyori_project_manifest_path=root / "koyori.project.json")
    dialog = surface.open_training_models_control_center(None, controller)
    try:
        assert len(calls) >= 2
        assert inspections == [], "A failed fresh context read must not admit its cached model path"
        assert not [widget for widget in dialog.findChildren(QLineEdit)
                    if widget.text() in {old_model, old_observation}]
        assert any("PROJECT_CONTEXT_UNAVAILABLE" in widget.toPlainText()
                   for widget in dialog.findChildren(QPlainTextEdit))
    finally:
        dialog.close()
        dialog.deleteLater()
        application.processEvents()


@pytest.fixture
def training_windows(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    snapshots = {}
    reads = []
    adoptions = []
    inspections = []
    dialogs = []

    def defaults(path):
        path = Path(path)
        reads.append(path)
        snapshot = snapshots[path]
        if isinstance(snapshot, Exception):
            raise snapshot
        return dict(snapshot)

    def inspect(path):
        inspections.append(str(path))
        return {"model_resources": [{"model_resource_id": Path(path).stem, "approval_status": "approved"}]}

    def adopt(path, target, **kwargs):
        adoptions.append((Path(path), target, kwargs))
        return SimpleNamespace(to_dict=lambda: {"status": "ADOPTED"})

    monkeypatch.setattr(surface, "project_training_models_workbench_defaults", defaults)
    monkeypatch.setattr(surface, "inspect_model_resource_blueprint", inspect)
    monkeypatch.setattr(surface, "inspect_vision_model_admission_plan",
                        lambda target: {"ok": True, "ready_unadmitted_count": 0, "admitted_count": 1})
    monkeypatch.setattr(surface, "adopt_observation_blueprint", adopt)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: pytest.fail(f"Unexpected modal error: {args[2]}"))

    def open_window(name):
        root = tmp_path / name
        root.mkdir()
        manifest = root / "koyori.project.json"
        snapshot = {
            "project_id": name, "context_revision": 1,
            "training_dataset_path": str(root / "dataset"),
            "model_resource_configured": True, "model_resource_status": "RESOLVED",
            "model_resource_asset_kind": "saved_blueprint",
            "model_resource_path": str(root / "model.json"),
            "observation_blueprint_configured": True, "observation_blueprint_status": "RESOLVED",
            "observation_blueprint_path": str(root / "observation.json"),
        }
        snapshots[manifest] = snapshot
        controller = SimpleNamespace(project_root=root, koyori_project_manifest_path=manifest)
        dialog = surface.open_training_models_control_center(None, controller)
        dialogs.append(dialog)
        return manifest, dialog, snapshot

    yield SimpleNamespace(open=open_window, snapshots=snapshots, reads=reads,
                         adoptions=adoptions, inspections=inspections)
    for dialog in dialogs:
        dialog.close()
        dialog.deleteLater()
    application.processEvents()


def _refresh_after_adoption(dialog):
    # Only the admission/adoption boundary is stubbed; exercise the installed Qt callback.
    target = dialog.findChild(QLineEdit, "multi_yolo_target")
    target.setText("explicit-observation.json")
    button = next(button for button in dialog.findChildren(QPushButton)
                  if button.text() == "设为当前项目识别配置")
    button.setEnabled(True)
    button.click()


@pytest.mark.parametrize("project_name", ["project-a", "project-b"])
def test_training_refresh_projects_one_fresh_snapshot_into_all_fields(training_windows, project_name):
    manifest, dialog, original = training_windows.open(project_name)
    assert training_windows.reads == [manifest, manifest]
    old_model = original["model_resource_path"]
    current = dict(original, context_revision=2,
                   model_resource_path=str(manifest.parent / "replacement.json"),
                   observation_blueprint_path=str(manifest.parent / "replacement-observation.json"),
                   training_dataset_path=str(manifest.parent / "replacement-dataset"))
    training_windows.snapshots[manifest] = current
    _refresh_after_adoption(dialog)
    values = [field.text() for field in dialog.findChildren(QLineEdit)]
    assert old_model not in values
    assert values.count(current["model_resource_path"]) == 4
    assert values.count(current["observation_blueprint_path"]) == 4
    assert current["training_dataset_path"] in values
    assert training_windows.reads == [manifest, manifest, manifest]
    assert training_windows.inspections == [old_model, current["model_resource_path"]]
    assert training_windows.adoptions[0][0] == manifest


@pytest.mark.parametrize("next_state", ["read-failure", "unset", "missing", "replacement"])
def test_training_invalidation_clears_autofill_not_manual_drafts(training_windows, next_state):
    manifest, dialog, original = training_windows.open("project")
    paths = [field for field in dialog.findChildren(QLineEdit)
             if field.text() == original["model_resource_path"] and not field.isReadOnly()]
    assert len(paths) == 2
    manual = str(manifest.parent / "manual-draft.json")
    paths[0].setText(manual)
    if next_state == "read-failure":
        training_windows.snapshots[manifest] = ValueError("PROJECT_CONTEXT_UNAVAILABLE")
    elif next_state == "replacement":
        training_windows.snapshots[manifest] = dict(
            original, context_revision=2,
            model_resource_path=str(manifest.parent / "replacement.json"),
            observation_blueprint_path=str(manifest.parent / "replacement-observation.json"),
            training_dataset_path=str(manifest.parent / "replacement-dataset"),
        )
    else:
        training_windows.snapshots[manifest] = {
            "project_id": "project", "context_revision": 2,
            "model_resource_configured": next_state == "missing",
            "model_resource_status": next_state.upper(),
            "observation_blueprint_configured": next_state == "missing",
            "observation_blueprint_status": next_state.upper(),
        }
    _refresh_after_adoption(dialog)
    values = [field.text() for field in dialog.findChildren(QLineEdit)]
    assert manual in values
    assert original["model_resource_path"] not in values
    assert original["observation_blueprint_path"] not in values
    assert original["training_dataset_path"] not in values
    assert next(button for button in dialog.findChildren(QPushButton)
                if button.text() == "打开项目模型蓝图").isEnabled() == (
                    next_state == "replacement"
                )
    # A manually edited model path must never inherit an ID from the replacement model.
    if next_state == "replacement":
        assert "replacement" not in [field.text() for field in paths[0].parentWidget().findChildren(QLineEdit)]
    if next_state == "read-failure":
        assert any("PROJECT_CONTEXT_UNAVAILABLE" in field.toPlainText()
                   for field in dialog.findChildren(QPlainTextEdit))


def test_training_windows_keep_project_identity_when_another_window_refreshes(training_windows):
    manifest_a, dialog_a, original_a = training_windows.open("project-a")
    manifest_b, dialog_b, original_b = training_windows.open("project-b")
    manual_field = next(field for field in dialog_b.findChildren(QLineEdit)
                        if field.text() == original_b["model_resource_path"] and not field.isReadOnly())
    manual_field.setText("project-b-manual.json")
    before_b = [field.text() for field in dialog_b.findChildren(QLineEdit)]
    training_windows.snapshots[manifest_a] = dict(
        original_a, context_revision=2, model_resource_path=str(manifest_a.parent / "replacement-a.json")
    )
    _refresh_after_adoption(dialog_a)
    assert [field.text() for field in dialog_b.findChildren(QLineEdit)] == before_b
    assert training_windows.reads == [manifest_a, manifest_a, manifest_b, manifest_b, manifest_a]
    assert training_windows.adoptions[0][0] == manifest_a
