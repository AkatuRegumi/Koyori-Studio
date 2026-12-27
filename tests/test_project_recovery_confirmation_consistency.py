from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil

import pytest

from automation_studio import koyori_project_recovery as recovery
from automation_studio.koyori_project_asset_adoption import adopt_annotation_project
from automation_studio.koyori_project_context import (
    KoyoriProjectContextError, KoyoriProjectContextStore,
    ROLE_TRAINING_DATASET, load_project_context_store,
)
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.training_dataset_project import AnnotationProjectStore


@pytest.fixture
def project_assets(tmp_path):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name="Recovery")
    datasets = []
    for name in ("first", "second"):
        root = tmp_path / name
        AnnotationProjectStore(root).create(
            project_id=f"annotation_project.{name}", display_name=name, classes=("target",),
        )
        adopted = adopt_annotation_project(project.manifest_path, root, replace_selection=True)
        datasets.append((root, adopted.asset_id))
    store = load_project_context_store(project.manifest_path)
    store.set_selection(ROLE_TRAINING_DATASET, datasets[0][1], expected_revision=store.load().context_revision)
    return project, store, datasets


@pytest.mark.parametrize("mutation", ("selection", "index"))
def test_workbench_read_rejects_revision_change_instead_of_mixing_identity_and_path(
    project_assets, monkeypatch, mutation,
):
    project, store, datasets = project_assets
    original = KoyoriProjectContextStore.resolve_selection

    def resolve_with_change(self, role):
        if mutation == "selection":
            self.set_selection(role, datasets[1][1], expected_revision=self.load().context_revision)
        else:
            index = self.asset_index_store.load().index
            self.asset_index_store.add_asset(
                replace(index.assets[0], asset_id="asset.unselected.extra"),
                expected_revision=index.index_revision,
            )
        return original(self, role)

    monkeypatch.setattr(KoyoriProjectContextStore, "resolve_selection", resolve_with_change)
    with pytest.raises(KoyoriProjectContextError, match="WORKBENCH_CONTEXT_CHANGED"):
        load_koyori_project_workbench_context(project.manifest_path, roles=(ROLE_TRAINING_DATASET,))


def test_relink_rejects_context_change_during_verification_before_any_locator_write(
    project_assets, tmp_path, monkeypatch,
):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    before = store.asset_index_store.load().index.to_dict()
    original = recovery.preview_project_asset_relink
    confirmed = original(project.manifest_path, ROLE_TRAINING_DATASET, moved)

    def preview_with_change(*args, **kwargs):
        preview = original(*args, **kwargs)
        store.set_selection(
            ROLE_TRAINING_DATASET, datasets[0][1], expected_revision=store.load().context_revision,
        )
        return preview

    monkeypatch.setattr(recovery, "preview_project_asset_relink", preview_with_change)
    with pytest.raises(recovery.KoyoriProjectRecoveryError, match="RELINK_PREVIEW_CHANGED"):
        recovery.commit_project_asset_relink(
            project.manifest_path, ROLE_TRAINING_DATASET, moved, confirmed_preview=confirmed,
        )
    assert store.asset_index_store.load().index.to_dict() == before


@pytest.mark.parametrize("mutation", ("selection", "selection-away-back", "index", "candidate", "owner"))
def test_confirmed_preview_cannot_be_retargeted(project_assets, tmp_path, mutation):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved)
    manifest = project.manifest_path
    candidate = moved
    if mutation in ("selection", "selection-away-back"):
        store.set_selection(ROLE_TRAINING_DATASET, datasets[1][1], expected_revision=store.load().context_revision)
        if mutation == "selection-away-back":
            store.set_selection(ROLE_TRAINING_DATASET, datasets[0][1], expected_revision=store.load().context_revision)
    elif mutation == "index":
        index = store.asset_index_store.load().index
        store.asset_index_store.add_asset(replace(index.assets[0], asset_id="asset.extra"), expected_revision=index.index_revision)
    elif mutation == "candidate":
        candidate = tmp_path / "other-candidate"
        shutil.copytree(moved, candidate)
    else:
        root = tmp_path / "copied-project"
        shutil.copytree(project.project_root, root)
        manifest = root / Path(project.manifest_path).name
    before = store.asset_index_store.load().index.to_dict()
    with pytest.raises(recovery.KoyoriProjectRecoveryError, match="RELINK_PREVIEW_CHANGED"):
        recovery.commit_project_asset_relink(manifest, ROLE_TRAINING_DATASET, candidate, confirmed_preview=preview)
    assert store.asset_index_store.load().index.to_dict() == before
    if mutation == "owner":
        assert load_project_context_store(manifest).asset_index_store.load().index.to_dict() == before


def test_candidate_identity_changed_after_confirmation_is_rejected(project_assets, tmp_path):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved)
    shutil.move(str(moved), tmp_path / "original-candidate")
    shutil.copytree(datasets[1][0], moved)
    before = store.asset_index_store.load().index.to_dict()
    with pytest.raises(recovery.KoyoriProjectRecoveryError, match="CANDIDATE_NOT_VERIFIED"):
        recovery.commit_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved, confirmed_preview=preview)
    assert store.asset_index_store.load().index.to_dict() == before


def test_missing_candidate_after_confirmation_never_writes_index(project_assets, tmp_path):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved)
    shutil.move(str(moved), tmp_path / "gone-again")
    before = store.asset_index_store.load().index.to_dict()
    with pytest.raises(recovery.KoyoriProjectRecoveryError, match="CANDIDATE_NOT_FOUND"):
        recovery.commit_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved, confirmed_preview=preview)
    assert store.asset_index_store.load().index.to_dict() == before


def test_relink_save_reopen_and_project_move_preserve_selection_and_identity(project_assets, tmp_path):
    project, store, datasets = project_assets
    before_context = store.load().to_dict()
    before_index = store.asset_index_store.load().index
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved)
    committed = recovery.commit_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved, confirmed_preview=preview)
    assert committed.asset_id == datasets[0][1]
    assert committed.index_revision == before_index.index_revision + 1
    assert store.load().to_dict() == before_context
    old_assets = {asset.asset_id: asset.to_dict() for asset in before_index.assets}
    new_assets = {asset.asset_id: asset.to_dict() for asset in store.asset_index_store.load().index.assets}
    old_assets[committed.asset_id]["locator"] = new_assets[committed.asset_id]["locator"]
    assert old_assets == new_assets
    relocated = tmp_path / "relocated-project"
    shutil.move(project.project_root, relocated)
    manifest = relocated / Path(project.manifest_path).name
    reopened = KoyoriProjectHomeStore(tmp_path / "reopened-home").open_project(manifest)
    assert reopened.project_id == project.project_id
    assert load_project_context_store(manifest).load().to_dict() == before_context
    snapshot = load_koyori_project_workbench_context(manifest)
    assert snapshot.role(ROLE_TRAINING_DATASET).asset_id == committed.asset_id
    assert snapshot.optional_resolved_path(ROLE_TRAINING_DATASET) == moved.resolve()


@pytest.mark.parametrize("commit_with_manifest", (False, True))
def test_dataset_manifest_and_root_candidates_reuse_formal_normalization(project_assets, tmp_path, commit_with_manifest):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    candidate_manifest = moved / "annotation_project.json"
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, candidate_manifest)
    serialized = preview.to_dict()
    assert serialized["candidate_path"] == moved.resolve().as_posix()
    assert serialized["context_revision"] == store.load().context_revision
    assert serialized["index_revision"] == store.asset_index_store.load().index.index_revision
    assert serialized["project_id"] == project.project_id
    committed = recovery.commit_project_asset_relink(
        project.manifest_path, ROLE_TRAINING_DATASET,
        candidate_manifest if commit_with_manifest else moved, confirmed_preview=preview,
    )
    assert Path(committed.new_locator) == moved.resolve()


@pytest.mark.parametrize("invalid_preview", ("missing", "unverified"))
def test_commit_requires_verified_confirmation(project_assets, tmp_path, invalid_preview):
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    preview = recovery.preview_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved)
    confirmed = None if invalid_preview == "missing" else replace(preview, can_commit=False)
    before = store.asset_index_store.load().index.to_dict()
    with pytest.raises(recovery.KoyoriProjectRecoveryError, match="CONFIRMED_PREVIEW_REQUIRED"):
        recovery.commit_project_asset_relink(project.manifest_path, ROLE_TRAINING_DATASET, moved, confirmed_preview=confirmed)
    assert store.asset_index_store.load().index.to_dict() == before


@pytest.mark.parametrize("interaction", ("confirm", "cancel", "selection-change", "index-change"))
def test_real_shell_recovery_dialog_commits_only_confirmed_preview(
    project_assets, tmp_path, monkeypatch, interaction,
):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPushButton, QSystemTrayIcon
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager

    app = QApplication.instance() or QApplication([])
    previous_name, previous_version = app.applicationName(), app.applicationVersion()
    previous_quit, previous_style = app.quitOnLastWindowClosed(), app.styleSheet()
    project, store, datasets = project_assets
    moved = tmp_path / "moved-dataset"
    shutil.move(str(datasets[0][0]), moved)
    before_index = store.asset_index_store.load().index.to_dict()
    errors, requests, confirmations, windows = [], [], [], []

    def forbidden_request(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError("Recovery must not contact Resident")

    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", forbidden_request)
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs: str(moved))
    for name in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)

    def confirm(parent, title, message, *args):
        confirmations.append(message)
        if interaction == "selection-change":
            store.set_selection(ROLE_TRAINING_DATASET, datasets[1][1], expected_revision=store.load().context_revision)
        elif interaction == "index-change":
            index = store.asset_index_store.load().index
            store.asset_index_store.add_asset(replace(index.assets[0], asset_id="asset.extra"), expected_revision=index.index_revision)
        return QMessageBox.StandardButton.No if interaction == "cancel" else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)

    def dialog_exec(dialog):
        next(button for button in dialog.findChildren(QPushButton) if button.text().startswith("找到")).click()
        dialog.close()
        return 0

    monkeypatch.setattr(QDialog, "exec", dialog_exec)

    def application_exec(self):
        window = next(widget for widget in app.topLevelWidgets() if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        windows.append(window)
        for timer in window.findChildren(QTimer):
            timer.stop()
        window.open_project_recovery_dialog(ROLE_TRAINING_DATASET)
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(tmp_path / "shell-state"),
        "--koyori-project", str(project.manifest_path), "--no-autostart-resident",
    ])
    try:
        assert shell.run_desktop_shell(args) == 0
        assert len(confirmations) == 1
        assert requests == []
        assert str(datasets[0][0]).replace("\\", "/") in confirmations[0].replace("\\", "/")
        if interaction == "confirm":
            assert errors == []
            assert store.asset_index_store.load().index.index_revision == before_index["index_revision"] + 1
            assert load_koyori_project_workbench_context(project.manifest_path).optional_resolved_path(ROLE_TRAINING_DATASET) == moved.resolve()
        else:
            if interaction != "cancel":
                assert len(errors) == 1 and "RELINK_PREVIEW_CHANGED" in errors[0][1]
            else:
                assert errors == []
            current = store.asset_index_store.load().index.to_dict()
            expected = {asset["asset_id"]: asset for asset in before_index["assets"]}
            assert {asset["asset_id"]: asset for asset in current["assets"] if asset["asset_id"] in expected} == expected
    finally:
        for window in windows:
            window._status_refresh_lifetime.close()
            window.request_real_close()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        app.setApplicationName(previous_name)
        app.setApplicationVersion(previous_version)
        app.setQuitOnLastWindowClosed(previous_quit)
        app.setStyleSheet(previous_style)
