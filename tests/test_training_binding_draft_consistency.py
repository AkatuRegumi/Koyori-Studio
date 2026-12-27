from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QGroupBox, QLineEdit, QMessageBox, QPushButton

from automation_studio import training_models_product_surface as surface
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from test_v4353_tw4_explicit_observer_profile_binding import _approved_model, _target_blueprint


def _button(dialog, text):
    return next(item for item in dialog.findChildren(QPushButton) if item.text() == text)


@pytest.fixture
def binding_window(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    model, model_id, _ = _approved_model(tmp_path)
    target = _target_blueprint(tmp_path)
    errors, submits, questions = [], [], []
    answer = [QMessageBox.StandardButton.Yes]
    on_question = [lambda: None]
    real_submit = surface.submit_model_observer_binding

    def submit(*args, **kwargs):
        submits.append((args, kwargs))
        return real_submit(*args, **kwargs)

    def question(*args):
        questions.append(args)
        on_question[0]()
        return answer[0]

    monkeypatch.setattr(surface, "submit_model_observer_binding", submit)
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    home = KoyoriProjectHomeStore(tmp_path / "home")
    projects = {name: home.create_project(tmp_path / name, display_name=name) for name in ("a", "b")}
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    controller.activate_koyori_project(projects["a"].manifest_path)
    monkeypatch.setattr(controller, "_request_result", lambda *args, **kwargs: pytest.fail("No Resident call"))
    dialog = surface.open_training_models_control_center(None, controller)
    groups = {group.title(): group for group in dialog.findChildren(QGroupBox)}
    source = groups["高级 · 已批准模型来源"].layout()
    dest = groups["目标已保存蓝图与观察器"].layout()
    fields = {
        "model": source.itemAtPosition(0, 1).widget(),
        "model_id": source.itemAtPosition(1, 1).widget(),
        "target": dest.itemAtPosition(0, 1).widget(),
    }
    fields["model"].setText(str(model))
    fields["model_id"].setText(model_id)
    fields["target"].setText(str(target))
    inspect = _button(dialog, "检查可绑定观察器")
    apply = _button(dialog, "绑定到观察配置（人工确认）")
    inspect.click()
    assert errors == []
    assert apply.isEnabled()
    yield SimpleNamespace(
        dialog=dialog, fields=fields, inspect=inspect, apply=apply, model=model, target=target,
        model_id=model_id, submits=submits, errors=errors, questions=questions, answer=answer,
        on_question=on_question, root=tmp_path,
        controller=controller, projects=projects,
    )
    dialog.close()
    dialog.deleteLater()
    application.processEvents()


@pytest.mark.parametrize("field", ["model", "model_id", "target"])
def test_binding_edit_invalidates_checked_identity_without_writing(binding_window, field):
    env = binding_window
    before = env.target.read_bytes(), env.model.read_bytes()
    draft = env.fields[field].text() + "-draft"
    env.fields[field].setText(draft)
    assert not env.apply.isEnabled()
    env.apply.click()
    assert env.submits == []
    assert env.questions == []
    assert (env.target.read_bytes(), env.model.read_bytes()) == before
    assert env.fields[field].text() == draft


def test_binding_recheck_replacement_target_commits_visible_document_only(binding_window):
    env = binding_window
    replacement = _target_blueprint(env.root / "replacement")
    before = env.target.read_bytes()
    env.fields["target"].setText(str(replacement))
    assert not env.apply.isEnabled()
    env.inspect.click()
    assert env.apply.isEnabled()
    env.apply.click()
    assert env.errors == []
    assert len(env.submits) == 1
    assert env.submits[0][0] == (str(env.model), str(replacement))
    assert env.target.read_bytes() == before
    resource = next(item for item in load_blueprint_v2(replacement).resources if item.resource_type == "observer_profile")
    binding = next(item for item in resource.value["model_bindings"] if item["observer_id"] == "enemy_yolo")
    assert binding["model_resource_id"] == env.model_id


def test_cancelled_binding_preserves_draft_and_bytes(binding_window):
    env = binding_window
    before = env.target.read_bytes(), env.model.read_bytes()
    reason = next(item for item in env.dialog.findChildren(QLineEdit) if item.placeholderText() == "可选：绑定理由 / 备注")
    reason.setText("Keep my draft")
    env.answer[0] = QMessageBox.StandardButton.No
    env.apply.click()
    assert env.submits == []
    assert (env.target.read_bytes(), env.model.read_bytes()) == before
    assert reason.text() == "Keep my draft"
    assert env.apply.isEnabled()


def test_backend_revision_conflict_keeps_draft_and_never_overwrites(binding_window):
    env = binding_window
    # Another legitimate editor changes the saved file after inspection.
    env.target.write_bytes(env.target.read_bytes() + b"\n")
    before = env.target.read_bytes(), env.model.read_bytes()
    env.apply.click()
    assert len(env.submits) == 1
    assert len(env.errors) == 1
    assert (env.target.read_bytes(), env.model.read_bytes()) == before
    assert env.fields["target"].text() == str(env.target)


def test_binding_identity_changed_during_confirmation_is_rejected(binding_window):
    env = binding_window
    before = env.target.read_bytes(), env.model.read_bytes()
    env.on_question[0] = lambda: env.fields["target"].setText("changed-during-confirmation.json")
    env.apply.click()
    assert env.submits == []
    assert not env.apply.isEnabled()
    assert (env.target.read_bytes(), env.model.read_bytes()) == before


def test_edit_back_to_same_identity_still_requires_fresh_inspection(binding_window):
    env = binding_window
    original = env.fields["target"].text()
    env.fields["target"].setText("draft.json")
    env.fields["target"].setText(original)
    assert not env.apply.isEnabled()
    env.inspect.click()
    assert env.apply.isEnabled()
    env.apply.click()
    assert env.errors == []
    assert len(env.submits) == 1


@pytest.mark.parametrize("draft_part", ["scope", "activation", "reason"])
def test_changed_binding_options_during_confirmation_require_new_inspection(binding_window, draft_part):
    env = binding_window
    before = env.target.read_bytes(), env.model.read_bytes()
    if draft_part == "scope":
        group = next(group for group in env.dialog.findChildren(QGroupBox)
                     if group.title().startswith("单观察器激活范围"))
        field = group.layout().itemAtPosition(1, 1).widget()
        env.on_question[0] = lambda: field.setText("changed-room")
    elif draft_part == "activation":
        field = next(item for item in env.dialog.findChildren(QCheckBox)
                     if item.text().startswith("按窄化范围"))
        env.on_question[0] = lambda: field.setChecked(not field.isChecked())
    else:
        field = next(item for item in env.dialog.findChildren(QLineEdit)
                     if item.placeholderText() == "可选：绑定理由 / 备注")
        env.on_question[0] = lambda: field.setText("changed-reason")
    env.apply.click()
    assert env.submits == []
    assert not env.apply.isEnabled()
    assert (env.target.read_bytes(), env.model.read_bytes()) == before


def test_cancelled_target_picker_keeps_checked_context(binding_window, monkeypatch):
    env = binding_window
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    _button(env.dialog, "选择目标蓝图…").click()
    assert env.fields["target"].text() == str(env.target)
    assert env.apply.isEnabled()
    env.apply.click()
    assert env.errors == []
    assert len(env.submits) == 1


def test_binding_uses_explicit_window_draft_not_shell_current_project(binding_window):
    env = binding_window
    from pathlib import Path

    before_b = {path: path.read_bytes() for path in Path(env.projects["b"].project_root).rglob("*") if path.is_file()}
    env.controller.activate_koyori_project(env.projects["b"].manifest_path)
    env.apply.click()
    assert env.errors == []
    assert len(env.submits) == 1
    assert env.submits[0][0] == (str(env.model), str(env.target))
    assert all(path.read_bytes() == data for path, data in before_b.items())
