from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QFileDialog, QGroupBox, QLineEdit, QMessageBox, QPushButton
import pytest

from automation_studio import training_models_product_surface as surface
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_asset_adoption import adopt_annotation_project
from automation_studio.koyori_project_context import KoyoriProjectContextStore, ROLE_TRAINING_DATASET
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.training_dataset_project import AnnotationProjectStore


def _dataset(root: Path) -> Path:
    AnnotationProjectStore(root).create(
        project_id=f"annotation_project.{root.name}", display_name=root.name, classes=["target"],
    )
    return root.resolve()


def _button(dialog, text: str):
    return next(widget for widget in dialog.findChildren(QPushButton) if widget.text() == text)


@pytest.fixture
def project_windows(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    home = KoyoriProjectHomeStore(tmp_path / "home")
    projects = {}
    for name in ("a", "b"):
        project = home.create_project(tmp_path / name, display_name=f"Project {name.upper()}")
        dataset = _dataset(Path(project.project_root) / "Assets" / "Datasets" / f"dataset-{name}")
        adopt_annotation_project(project.manifest_path, dataset)
        projects[name] = SimpleNamespace(
            project=project, dataset=dataset,
            context=KoyoriProjectContextStore(load_koyori_project_manifest(project.manifest_path)),
        )
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    launches = []
    errors = []
    dialogs = []

    def launch(module, args=()):
        launches.append((module, tuple(args)))
        return object()

    monkeypatch.setattr(controller, "_launch_module", launch)
    monkeypatch.setattr(controller, "_request_result", lambda *args, **kwargs: pytest.fail("No Resident calls"))
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)

    def activate(name):
        opened = home.open_project(projects[name].project.manifest_path)
        controller.activate_koyori_project(opened.manifest_path)

    def open_window(name):
        activate(name)
        dialog = surface.open_training_models_control_center(None, controller)
        dialogs.append(dialog)
        group = next(group for group in dialog.findChildren(QGroupBox) if group.title() == "数据集与回放项目")
        path = group.findChild(QLineEdit)
        return dialog, path

    yield SimpleNamespace(
        home=home, projects=projects, controller=controller, activate=activate, open=open_window,
        launches=launches, errors=errors, tmp_path=tmp_path,
    )
    for dialog in dialogs:
        dialog.close()
        dialog.deleteLater()
    application.processEvents()


@pytest.mark.parametrize("owner", ["a", "b"])
def test_replay_keeps_window_project_after_home_switch(project_windows, owner):
    env = project_windows
    dialog, path = env.open(owner)
    other = "b" if owner == "a" else "a"
    env.activate(other)
    _button(dialog, "打开回放复查工作台").click()
    assert env.errors == []
    assert path.text() == str(env.projects[owner].dataset)
    assert env.launches == [(
        "automation_studio.ui_qt.replay_review_workbench",
        ("--project", str(env.projects[owner].dataset)),
    )]
    assert env.controller.koyori_project_manifest_path == Path(env.projects[other].project.manifest_path)


def test_replay_resolves_fresh_selection_of_window_owner(project_windows):
    env = project_windows
    dialog, _path = env.open("a")
    replacement = _dataset(Path(env.projects["a"].project.project_root) / "Assets" / "Datasets" / "replacement")
    adopt_annotation_project(env.projects["a"].project.manifest_path, replacement, replace_selection=True)
    env.activate("b")
    _button(dialog, "打开回放复查工作台").click()
    assert env.errors == []
    assert env.launches[-1][1] == ("--project", str(replacement))


def test_replay_missing_selected_dataset_never_launches_other_project(project_windows):
    env = project_windows
    dialog, _path = env.open("a")
    env.activate("b")
    replacement = _dataset(env.tmp_path / "unavailable-dataset")
    adopt_annotation_project(env.projects["a"].project.manifest_path, replacement, replace_selection=True)
    (replacement / "annotation_project.json").unlink()
    _button(dialog, "打开回放复查工作台").click()
    assert env.launches == []
    assert len(env.errors) == 1


@pytest.mark.parametrize("owner", ["a", "b"])
def test_dataset_selection_commits_only_window_project_and_reopens(project_windows, monkeypatch, owner):
    env = project_windows
    dialog, path = env.open(owner)
    other = "b" if owner == "a" else "a"
    env.activate(other)
    other_store = env.projects[other].context
    other_bytes = other_store.path.read_bytes()
    replacement = _dataset(env.tmp_path / f"replacement-{owner}")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(replacement))
    _button(dialog, "选择并设为当前项目训练素材…").click()
    assert env.errors == []
    assert path.text() == str(replacement)
    owner_store = env.projects[owner].context
    assert owner_store.require_resolved_path(ROLE_TRAINING_DATASET) == replacement
    assert other_store.path.read_bytes() == other_bytes
    assert owner_store.load().context_revision == 2
    dialog.close()
    reopened, new_path = env.open(owner)
    assert new_path.text() == str(replacement)
    _button(reopened, "打开回放复查工作台").click()
    assert env.launches[-1][1] == ("--project", str(replacement))


@pytest.mark.parametrize("owner", ["a", "b"])
def test_invalid_dataset_selection_preserves_draft_and_project(project_windows, monkeypatch, owner):
    env = project_windows
    dialog, path = env.open(owner)
    store = env.projects[owner].context
    before = store.path.read_bytes()
    invalid = env.tmp_path / "not-an-annotation-project"
    invalid.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(invalid))
    _button(dialog, "选择并设为当前项目训练素材…").click()
    assert path.text() == str(env.projects[owner].dataset)
    assert store.path.read_bytes() == before
    assert len(env.errors) == 1


@pytest.mark.parametrize("owner", ["a", "b"])
def test_cancelled_dataset_selection_preserves_manual_draft(project_windows, monkeypatch, owner):
    env = project_windows
    dialog, path = env.open(owner)
    manual = str(env.tmp_path / "manual-draft")
    path.setText(manual)
    store = env.projects[owner].context
    before = store.path.read_bytes()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    _button(dialog, "选择并设为当前项目训练素材…").click()
    assert path.text() == manual
    assert store.path.read_bytes() == before
    assert env.errors == []


def test_adoption_failure_preserves_displayed_dataset(project_windows, monkeypatch):
    env = project_windows
    dialog, path = env.open("a")
    replacement = _dataset(env.tmp_path / "replacement")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(replacement))

    def fail_adoption(*args, **kwargs):
        raise ValueError("PROJECT_CONTEXT_REVISION_CONFLICT")

    monkeypatch.setattr(surface, "adopt_annotation_project", fail_adoption)
    _button(dialog, "选择并设为当前项目训练素材…").click()
    assert path.text() == str(env.projects["a"].dataset)
    assert len(env.errors) == 1
    assert "PROJECT_CONTEXT_REVISION_CONFLICT" in env.errors[0][1]


@pytest.mark.parametrize("owner", ["a", "b"])
def test_manual_dataset_draft_stays_explicit_without_changing_selection(project_windows, owner):
    env = project_windows
    dialog, path = env.open(owner)
    manual = _dataset(env.tmp_path / f"manual-{owner}")
    store = env.projects[owner].context
    before = store.path.read_bytes()
    path.setText(str(manual))
    env.activate("b" if owner == "a" else "a")
    _button(dialog, "打开回放复查工作台").click()
    assert env.launches[-1][1] == ("--project", str(manual))
    assert store.path.read_bytes() == before
    assert env.errors == []


def test_two_open_windows_keep_drafts_and_replay_ownership(project_windows, monkeypatch):
    env = project_windows
    dialog_a, path_a = env.open("a")
    dialog_b, path_b = env.open("b")
    manual_b = _dataset(env.tmp_path / "manual-b")
    path_b.setText(str(manual_b))
    replacement_a = _dataset(env.tmp_path / "replacement-a")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(replacement_a))
    _button(dialog_a, "选择并设为当前项目训练素材…").click()
    assert path_a.text() == str(replacement_a)
    assert path_b.text() == str(manual_b)
    assert env.projects["b"].context.require_resolved_path(ROLE_TRAINING_DATASET) == env.projects["b"].dataset
    _button(dialog_a, "打开回放复查工作台").click()
    _button(dialog_b, "打开回放复查工作台").click()
    assert [args for _module, args in env.launches] == [
        ("--project", str(replacement_a)), ("--project", str(manual_b)),
    ]
    assert env.errors == []


def test_replay_window_keeps_project_after_shell_context_cleared(project_windows):
    env = project_windows
    dialog, _path = env.open("a")
    env.controller.clear_koyori_project()
    _button(dialog, "打开回放复查工作台").click()
    assert env.launches[-1][1] == ("--project", str(env.projects["a"].dataset))
    assert env.controller.koyori_project_manifest_path is None
    assert env.errors == []


def test_failed_selection_preserves_manual_draft_and_all_project_files(project_windows, monkeypatch):
    env = project_windows
    dialog, path = env.open("a")
    path.setText("unsaved-manual-draft")
    root = Path(env.projects["a"].project.project_root)
    files = [root / name for name in ("koyori.project.json", "project_context.json", "project_asset_index.json")]
    before = {file: file.read_bytes() for file in files}
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(env.tmp_path / "missing"))
    _button(dialog, "选择并设为当前项目训练素材…").click()
    assert path.text() == "unsaved-manual-draft"
    assert {file: file.read_bytes() for file in files} == before
    assert len(env.errors) == 1
