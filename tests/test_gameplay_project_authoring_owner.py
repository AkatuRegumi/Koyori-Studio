from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget

from automation_studio import gameplay_trial_workbench as surface
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.project_editing_identity import assign_new_project_editing_identity
from automation_studio.project_observation_layer_stack import (
    inspect_project_observation_layer_stack, upsert_project_meter_observation_layer,
)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def gameplay_window(tmp_path, monkeypatch, request):
    application = QApplication.instance() or QApplication([])
    home = KoyoriProjectHomeStore(tmp_path / "home")
    projects = {}
    for name in ("a", "b"):
        project = home.create_project(tmp_path / name, display_name=name)
        base = Path(project.project_root) / "Observation" / "base.blueprint_v2.json"
        base.parent.mkdir(parents=True)
        document = load_blueprint_v2(ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
        assign_new_project_editing_identity(document)
        save_blueprint_v2(document, base)
        adopt_observation_blueprint(project.manifest_path, base)
        layer = upsert_project_meter_observation_layer(
            project.manifest_path, base_observation_path=base, measurement_key="coverage",
            target_rgb=[32, 32, 32], tolerance=12,
            sample_region={"x": 10, "y": 10, "width": 20, "height": 10},
        )
        projects[name] = SimpleNamespace(project=project, base=base, layer=layer)
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    controller.activate_koyori_project(projects["a"].project.manifest_path)
    requests, mutations, errors = [], [], []
    on_question = [lambda: None]
    answer = [QMessageBox.StandardButton.Yes]

    def request_result(operation, *args, **kwargs):
        requests.append(operation)
        return {}

    def question(*args):
        on_question[0]()
        return answer[0]

    monkeypatch.setattr(controller, "_request_result", request_result)
    monkeypatch.setattr(controller, "practice_permission_profiles", lambda: [
        {"profile_id": "authoring-only-profile", "profile_revision": 1, "allowed_capability_ids": []},
    ])
    for method_name in ("set_gameplay_observation_layer_enabled", "delete_gameplay_observation_layer"):
        original = getattr(controller, method_name)

        def mutation(*args, _name=method_name, _original=original, **kwargs):
            mutations.append((_name, kwargs))
            return _original(*args, **kwargs)

        monkeypatch.setattr(controller, method_name, mutation)
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    # Do not start the default live subscription or timers in this authoring-only test.
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    dialog = surface.open_gameplay_trial_workbench(None, controller)

    def close_window():
        dialog._facts_refresh_lifetime.close()
        dialog._layout_refresh_lifetime.close()
        dialog.close()
        dialog.deleteLater()
        application.processEvents()

    request.addfinalizer(close_window)
    for timer in dialog.findChildren(QTimer):
        timer.stop()
    table = next(item for item in dialog.findChildren(QTableWidget)
                 if item.columnCount() == 4 and item.horizontalHeaderItem(2).text() == "图层")
    assert table.rowCount() == 1
    table.selectRow(0)
    toggle = next(item for item in dialog.findChildren(QPushButton) if item.text() == "禁用")
    delete = next(item for item in dialog.findChildren(QPushButton) if item.text() == "删除…")
    fields = [item for item in dialog.findChildren(QLineEdit)
              if item.text() and Path(item.text()).resolve() == projects["a"].base.resolve()]
    assert fields
    requests.clear()

    def activate(name):
        controller.activate_koyori_project(projects[name].project.manifest_path)

    def files():
        return {path: path.read_bytes() for row in projects.values()
                for path in Path(row.project.project_root).rglob("*") if path.is_file()}

    yield SimpleNamespace(
        dialog=dialog, controller=controller, projects=projects, activate=activate, table=table,
        toggle=toggle, delete=delete, fields=fields, files=files, requests=requests,
        mutations=mutations, errors=errors, on_question=on_question, answer=answer,
    )


@pytest.mark.parametrize("operation", ["toggle", "delete"])
@pytest.mark.parametrize("active", ["b", "cleared"])
def test_layer_commit_after_shell_project_change_rejects_before_mutation(gameplay_window, operation, active):
    env = gameplay_window
    before = env.files()
    draft = env.fields[0].text()
    if active == "b":
        env.activate("b")
    else:
        env.controller.koyori_project_manifest_path = None
    getattr(env, operation).click()
    assert env.mutations == []
    assert env.requests == []
    assert env.files() == before
    assert env.fields[0].text() == draft
    assert any("GAMEPLAY_PROJECT_CONTEXT_CHANGED" in message for _title, message in env.errors)


def test_layer_delete_checks_project_again_after_confirmation(gameplay_window):
    env = gameplay_window
    before = env.files()
    env.on_question[0] = lambda: env.activate("b")
    env.delete.click()
    assert env.mutations == []
    assert env.requests == []
    assert env.files() == before


def test_cancelled_layer_delete_keeps_selection_and_all_saved_facts(gameplay_window):
    env = gameplay_window
    before = env.files()
    env.answer[0] = QMessageBox.StandardButton.No
    env.delete.click()
    assert env.mutations == []
    assert env.requests == []
    assert env.files() == before
    assert env.table.currentRow() == 0


def test_reactivating_owner_allows_existing_formal_layer_commit(gameplay_window):
    env = gameplay_window
    env.activate("b")
    before_b = {path: data for path, data in env.files().items()
                if path.is_relative_to(Path(env.projects["b"].project.project_root))}
    env.activate("a")
    before_base = env.projects["a"].base.read_bytes()
    env.toggle.click()
    assert len(env.mutations) == 1
    stack = inspect_project_observation_layer_stack(
        env.projects["a"].project.manifest_path, base_observation_path=env.projects["a"].base,
    )
    assert stack["layers"][0]["enabled"] is False
    assert env.projects["a"].base.read_bytes() == before_base
    assert all(path.read_bytes() == data for path, data in before_b.items())
    assert not env.errors


def test_stale_layer_revision_cannot_overwrite_newer_authoring(gameplay_window):
    env = gameplay_window
    row = env.projects["a"]
    upsert_project_meter_observation_layer(
        row.project.manifest_path, base_observation_path=row.base, measurement_key="coverage",
        target_rgb=[48, 48, 48], tolerance=18,
        sample_region={"x": 10, "y": 10, "width": 20, "height": 10},
    )
    before = env.files()
    env.toggle.click()
    assert env.files() == before
    assert len(env.errors) == 1
    assert env.requests == ["environment_snapshot"]
    stack = inspect_project_observation_layer_stack(row.project.manifest_path, base_observation_path=row.base)
    assert stack["layers"][0]["layer_revision"] == 2
    assert stack["layers"][0]["enabled"] is True


@pytest.mark.parametrize("operation", ["toggle", "delete"])
def test_active_run_rejects_layer_change_before_saved_mutation(gameplay_window, monkeypatch, operation):
    env = gameplay_window
    before = env.files()
    monkeypatch.setattr(env.controller, "environment_snapshot", lambda: {"active_task": True})
    getattr(env, operation).click()
    assert env.mutations == []
    assert env.files() == before
    assert len(env.errors) == 1
    assert env.table.rowCount() == 1


@pytest.mark.parametrize("button_text", ["制作数值条测量…", "制作图像模板…", "应用按需观察配置"])
def test_observation_authoring_checks_owner_before_resident_or_frozen_frame(gameplay_window, button_text):
    env = gameplay_window
    before = env.files()
    env.activate("b")
    button = next(item for item in env.dialog.findChildren(QPushButton) if item.text() == button_text)
    # Exercise the installed submit boundary even without a frame (no capture in this test).
    button.setEnabled(True)
    button.click()
    assert env.mutations == []
    assert env.requests == []
    assert env.files() == before
    assert any("GAMEPLAY_PROJECT_CONTEXT_CHANGED" in item.text() for item in env.dialog.findChildren(QLabel)) or any(
        "GAMEPLAY_PROJECT_CONTEXT_CHANGED" in message for _title, message in env.errors
    )
