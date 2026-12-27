from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import json
import shutil

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QGroupBox, QLineEdit, QMessageBox, QPushButton

from automation_studio import training_models_product_surface as surface
from automation_studio import blueprint_runtime_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_asset_adoption import (
    adopt_approved_model_resource_blueprint, adopt_observation_blueprint, adopt_window_target_profile,
)
from automation_studio.koyori_project_context import ROLE_MODEL_RESOURCE, ROLE_OBSERVATION_BLUEPRINT, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.model_resource_review_product import ModelResourceReviewError, inspect_model_resource_review_context, submit_model_resource_review
from automation_studio.model_resource_observer_profile_binding_product import ModelObserverBindingError
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority, WindowTargetProfile
from automation_studio.vision_model_deployment_product import author_or_reuse_primary_wgc_observation_blueprint
from automation_studio.vision_model_deployment_binding_product import submit_vision_model_bindings
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


ROOT = Path(__file__).resolve().parents[1]


def _model(root, name, class_name, *, multiple=True):
    path = root / "Assets" / "TrainingJobs" / name / "model_resource" / "model.blueprint_v2.json"
    weights = path.parent / "weights.pt"
    weights.parent.mkdir(parents=True)
    # Metadata/authoring acceptance only: never load these deterministic bytes as a model.
    weights.write_bytes(f"authoring-artifact-{name}".encode())
    resources = []
    for slot in (("unselected", "selected") if multiple else ("selected",)):
        resources.append(BlueprintV2Resource(
            id=f"metadata.{slot}", resource_type="model_resource", name=f"{name} {slot}",
            value={
                "schema": "model_resource_metadata_v0_1", "model_resource_id": f"model:{name}:{slot}",
                "model_role": "room_perception", "scope": {}, "approval_status": "draft",
                "approval_source": "", "resource_revision": f"revision-{name}",
                "compatible_observer_types": ["yolo_detect"],
                "artifact_descriptor": {
                    "kind": "yolo_local_artifact_v0_1", "path": "weights.pt",
                    "sha256": sha256(weights.read_bytes()).hexdigest(), "backend_id": "ultralytics",
                    "device": "cpu", "class_map": {"0": 0},
                },
            },
        ))
    save_blueprint_v2(BlueprintV2Project(name=name, entry_node="", resources=resources), path)
    (path.parent.parent / "training_job.json").write_text(json.dumps({
        "job_id": f"job-{name}", "class_names": [class_name], "metrics": {}, "spec": {},
    }), encoding="utf-8")
    model_id = f"model:{name}:selected"
    review = inspect_model_resource_review_context(path, model_resource_id=model_id)
    submit_model_resource_review(
        path, decision="approved", expected_model_resource_id=model_id,
        expected_resource_revision=review["resource_revision"], expected_artifact_sha256=review["artifact_sha256"],
        expected_blueprint_sha256=review["blueprint_sha256"], reason="Explicit authoring fixture review",
    )
    return SimpleNamespace(path=path, weights=weights, model_id=model_id)


@pytest.fixture(params=("visual_target", "menu_alert"))
def projects(request, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    home = KoyoriProjectHomeStore(tmp_path / "home")
    entries = {}
    source = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    original_sha = sha256(source.read_bytes()).hexdigest()
    for name in ("a", "b"):
        project = home.create_project(tmp_path / name, display_name=f"Project {name}")
        root = Path(project.project_root)
        target = root / "examples" / source.name
        target.parent.mkdir(parents=True)
        shutil.copy2(source, target)
        model = _model(root, name, request.param)
        adopt_approved_model_resource_blueprint(project.manifest_path, model.path, model_resource_id=model.model_id)
        authored = author_or_reuse_primary_wgc_observation_blueprint(
            model.path, model_resource_id=model.model_id, project_root=root,
        )
        bound = submit_vision_model_bindings(
            model.path, authored["blueprint_path"], model_resource_id=model.model_id, human_confirmed=True,
        )
        assert bound["ok"] and bound["all_expected_bindings_ready"]
        assert all(bound[key] is False for key in ("runtime_model_admitted", "model_loaded", "capture_started", "runner_started"))
        observation = Path(bound["target_blueprint_path"])
        adopt_observation_blueprint(project.manifest_path, observation)
        repository = WindowTargetProfileRepository(root / "Assets" / "window_profiles.json")
        windows = SimpleNamespace(list_windows=lambda: pytest.fail("No real window enumeration"))
        target_service = ProductWindowTargetAuthority(window_service=windows, repository=repository)
        profile = target_service.register_profile(WindowTargetProfile(
            profile_id=f"window:{name}", display_name=f"Target {name}", title_mode="exact", title_value=f"Target {name}",
        ))
        adopt_window_target_profile(project.manifest_path, profile.to_dict(), repository_path=repository.path)
        entries[name] = SimpleNamespace(project=project, model=model, observation=observation,
                                        store=load_project_context_store(project.manifest_path), repository=repository)
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    launches, errors, dialogs = [], [], []
    monkeypatch.setattr(controller, "_launch_module", lambda module, args=(): launches.append((module, tuple(args))))
    monkeypatch.setattr(controller, "_request_result", lambda *args, **kwargs: pytest.fail("Authoring cannot contact Resident"))
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, title, message: errors.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)

    def open_window(name="a"):
        controller.activate_koyori_project(entries[name].project.manifest_path)
        dialog = surface.open_training_models_control_center(None, controller)
        dialogs.append(dialog)
        return dialog

    yield SimpleNamespace(home=home, entries=entries, controller=controller, open=open_window,
                          launches=launches, errors=errors, class_name=request.param)
    for dialog in dialogs:
        dialog.close()
        dialog.deleteLater()
    app.processEvents()
    assert sha256(source.read_bytes()).hexdigest() == original_sha


def _model_card(dialog):
    group = next(item for item in dialog.findChildren(QGroupBox) if item.title() == "项目默认识别模型")
    return group, next(item for item in group.findChildren(QPushButton)
                       if item.text() == "打开项目模型蓝图")


def _contains_path(fields, path):
    return str(path).replace("\\", "/") in [text.replace("\\", "/") for text in fields]


def test_reopened_model_card_projects_exact_selected_resource_not_resource_count(projects):
    env = projects
    entry = env.entries["a"]
    first = env.open()
    first.close()
    dialog = env.open()
    group, button = _model_card(dialog)
    assert button.isEnabled()
    assert entry.model.model_id in [item.text() for item in group.findChildren(QLineEdit)]
    assert f"model:a:unselected" not in [item.text() for item in dialog.findChildren(QLineEdit)]
    assert len([item for item in load_blueprint_v2(entry.model.path).resources if item.resource_type == "model_resource"]) == 2
    assert env.errors == []


def test_open_model_uses_fresh_window_owner_selection_after_home_switch(projects):
    env = projects
    # Use a single-resource initial file to independently reproduce the stale-path bug.
    entry = env.entries["a"]
    initial = _model(Path(entry.project.project_root), "initial-single", env.class_name, multiple=False)
    adopt_approved_model_resource_blueprint(entry.project.manifest_path, initial.path,
                                           model_resource_id=initial.model_id, replace_selection=True)
    dialog = env.open()
    replacement = _model(Path(entry.project.project_root), "replacement", env.class_name)
    adopt_approved_model_resource_blueprint(entry.project.manifest_path, replacement.path,
                                           model_resource_id=replacement.model_id, replace_selection=True)
    env.controller.activate_koyori_project(env.entries["b"].project.manifest_path)
    _model_card(dialog)[1].click()
    assert env.launches == [("automation_studio.ui_qt.app", ("--project", str(replacement.path.resolve())))]
    assert env.errors == []


@pytest.mark.parametrize("change", ("metadata-missing", "metadata-drift", "revoked", "context-missing", "weights-missing", "weights-drift"))
def test_model_editor_rejects_invalidated_selection_before_launch(projects, change):
    env = projects
    entry = env.entries["a"]
    dialog = env.open()
    assert _model_card(dialog)[1].isEnabled()
    if change == "metadata-missing":
        entry.model.path.unlink()
    elif change == "metadata-drift":
        blueprint = load_blueprint_v2(entry.model.path)
        blueprint.name += " drifted"
        save_blueprint_v2(blueprint, entry.model.path)
    elif change == "revoked":
        blueprint = load_blueprint_v2(entry.model.path)
        next(item for item in blueprint.resources if item.value["model_resource_id"] == entry.model.model_id).value["approval_status"] = "rejected"
        save_blueprint_v2(blueprint, entry.model.path)
    elif change == "context-missing":
        entry.store.path.unlink()
    elif change == "weights-missing":
        entry.model.weights.unlink()
    else:
        entry.model.weights.write_bytes(b"changed-artifact")
    env.controller.activate_koyori_project(env.entries["b"].project.manifest_path)
    _model_card(dialog)[1].click()
    assert env.launches == []
    assert len(env.errors) == 1


@pytest.mark.parametrize("change", ("missing", "drift"))
def test_reopen_missing_model_artifact_never_autofills_binding_or_deployment(projects, change):
    env = projects
    entry = env.entries["a"]
    if change == "missing":
        entry.model.weights.unlink()
    else:
        entry.model.weights.write_bytes(b"changed-artifact")
    dialog = env.open()
    group, button = _model_card(dialog)
    assert not button.isEnabled()
    assert entry.model.model_id not in [field.text() for field in dialog.findChildren(QLineEdit)]
    assert entry.model.model_id not in [field.text() for field in group.findChildren(QLineEdit)]
    assert env.launches == []


def test_model_selection_revision_change_during_inspection_rejects_editor_launch(projects, monkeypatch):
    env = projects
    entry = env.entries["a"]
    dialog = env.open()
    inspect = surface.inspect_model_resource_blueprint

    def changing(path):
        result = inspect(path)
        context = entry.store.load()
        entry.store.set_selection(ROLE_MODEL_RESOURCE, context.selections[ROLE_MODEL_RESOURCE], expected_revision=context.context_revision)
        return result

    monkeypatch.setattr(surface, "inspect_model_resource_blueprint", changing)
    _model_card(dialog)[1].click()
    assert env.launches == []
    assert "SELECTION_CHANGED_DURING_INSPECTION" in env.errors[0][1]


def test_two_windows_reopen_their_own_model_and_saved_observer_binding(projects):
    env = projects
    a, b = env.open("a"), env.open("b")
    before = {name: (entry.model.path.read_bytes(), entry.observation.read_bytes(),
                      entry.store.path.read_bytes(), entry.store.asset_index_store.path.read_bytes())
              for name, entry in env.entries.items()}
    for name, dialog in (("a", a), ("b", b)):
        entry = env.entries[name]
        fields = [field.text() for field in dialog.findChildren(QLineEdit)]
        assert entry.model.model_id in fields
        assert _contains_path(fields, entry.observation)
        _model_card(dialog)[1].click()
        assert env.launches[-1] == ("automation_studio.ui_qt.app", ("--project", str(entry.model.path)))
        document = load_blueprint_v2(entry.store.require_resolved_path(ROLE_OBSERVATION_BLUEPRINT))
        profile = next(item.value for item in document.resources if item.resource_type == "observer_profile")
        assert profile["model_bindings"][0]["model_resource_id"] == entry.model.model_id
        assert profile["observers"][0]["enabled"] is True
    assert env.errors == []
    assert before == {name: (entry.model.path.read_bytes(), entry.observation.read_bytes(),
                            entry.store.path.read_bytes(), entry.store.asset_index_store.path.read_bytes())
                      for name, entry in env.entries.items()}


@pytest.mark.parametrize("change", ("missing", "drift"))
def test_reopen_unavailable_observer_blueprint_does_not_use_other_project(projects, change):
    env = projects
    entry = env.entries["a"]
    if change == "missing":
        entry.observation.unlink()
    else:
        document = load_blueprint_v2(entry.observation)
        document.name += " changed"
        save_blueprint_v2(document, entry.observation)
    dialog = env.open("a")
    values = [field.text() for field in dialog.findChildren(QLineEdit)]
    assert not _contains_path(values, entry.observation)
    assert not _contains_path(values, env.entries["b"].observation)
    assert env.launches == []


def test_window_profile_reopen_restores_descriptor_not_runtime_authority(projects):
    for name, entry in projects.entries.items():
        authority = ProductWindowTargetAuthority(
            repository=WindowTargetProfileRepository(entry.repository.path),
            window_service=SimpleNamespace(list_windows=lambda: pytest.fail("No window resolution")),
        )
        assert authority.get_profile(f"window:{name}").profile_id == f"window:{name}"
        snapshot = authority.snapshot().to_dict()
        assert snapshot["status"] == "UNBOUND"
        assert snapshot["runtime_lease"] == {} and snapshot["active_profile"] == {}
        assert snapshot["active_profile_id"] == ""
        assert snapshot["binding_generation"] == snapshot["window_generation"] == 0
        assert not snapshot["input_authority"] and not snapshot["capture_authority"]


def _move_project(env, tmp_path):
    entry = env.entries["a"]
    original = Path(entry.project.project_root)
    model_relative = entry.model.path.relative_to(original)
    weights_relative = entry.model.weights.relative_to(original)
    observation_relative = entry.observation.relative_to(original)
    destination = tmp_path / "relocated-project"
    shutil.move(str(original), destination)
    entry.project = env.home.open_project(destination / Path(entry.project.manifest_path).name)
    entry.store = load_project_context_store(entry.project.manifest_path)
    entry.model.path = destination / model_relative
    entry.model.weights = destination / weights_relative
    entry.observation = destination / observation_relative
    return entry, original, destination


def test_model_and_observer_relative_dependencies_survive_project_move_and_qt_reopen(projects, tmp_path, monkeypatch):
    entry, original, destination = _move_project(projects, tmp_path)
    before = (entry.model.path.read_bytes(), entry.observation.read_bytes(), entry.model.weights.read_bytes(),
              entry.store.path.read_bytes(), entry.store.asset_index_store.path.read_bytes())
    source = inspect_model_resource_review_context(entry.model.path, model_resource_id=entry.model.model_id)
    imported = inspect_model_resource_review_context(entry.observation, model_resource_id=entry.model.model_id)
    assert source["artifact_sha256"] == imported["artifact_sha256"]
    for context in (source, imported):
        assert not Path(context["artifact_descriptor"]["path"]).is_absolute()
        assert Path(context["artifact_path"]).is_relative_to(destination)
        assert context["approval_status"] == "approved"
    assert not original.exists()
    monkeypatch.setattr(blueprint_runtime_product, "run_minimal_runtime_plan", lambda *args, **kwargs: pytest.fail("Compile only"))
    compiled = blueprint_runtime_product.compile_saved_blueprint_product(entry.observation)
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False
    assert compiled.plan.meta["source_blueprint_path"] == str(entry.observation)
    dialog = projects.open("a")
    assert _model_card(dialog)[1].isEnabled()
    fields = [item.text() for item in dialog.findChildren(QLineEdit)]
    assert _contains_path(fields, entry.model.path) and _contains_path(fields, entry.observation)
    assert entry.model.model_id in fields
    assert before == (entry.model.path.read_bytes(), entry.observation.read_bytes(), entry.model.weights.read_bytes(),
                      entry.store.path.read_bytes(), entry.store.asset_index_store.path.read_bytes())


@pytest.mark.parametrize("change", ("missing", "drift"))
def test_relocated_observation_artifact_is_checked_by_existing_formal_review(projects, tmp_path, change):
    entry, _original, _destination = _move_project(projects, tmp_path)
    context = inspect_model_resource_review_context(entry.observation, model_resource_id=entry.model.model_id)
    artifact = Path(context["artifact_path"])
    before = entry.observation.read_bytes()
    if change == "missing":
        artifact.unlink()
    else:
        artifact.write_bytes(b"corrupted-imported-artifact")
    with pytest.raises(ModelResourceReviewError) as failure:
        inspect_model_resource_review_context(entry.observation, model_resource_id=entry.model.model_id)
    expected = "MODEL_REVIEW_ARTIFACT_NOT_FOUND" if change == "missing" else "MODEL_REVIEW_ARTIFACT_HASH_MISMATCH"
    assert expected in str(failure.value)
    assert entry.observation.read_bytes() == before
    # The source remains approved; a bad imported copy cannot borrow its validity.
    assert inspect_model_resource_review_context(entry.model.path, model_resource_id=entry.model.model_id)["approval_status"] == "approved"
    if change == "missing":
        repaired = submit_vision_model_bindings(
            entry.model.path, entry.observation, model_resource_id=entry.model.model_id, human_confirmed=True,
        )
        assert repaired["ok"] and repaired["all_expected_bindings_ready"]
        assert not repaired["model_loaded"] and not repaired["capture_started"] and not repaired["runner_started"]
        assert inspect_model_resource_review_context(entry.observation, model_resource_id=entry.model.model_id)["artifact_sha256"] == context["artifact_sha256"]
    else:
        with pytest.raises(ModelObserverBindingError, match="MODEL_BIND_ARTIFACT_TARGET_CONFLICT"):
            submit_vision_model_bindings(
                entry.model.path, entry.observation, model_resource_id=entry.model.model_id, human_confirmed=True,
            )
        assert entry.observation.read_bytes() == before
        assert artifact.read_bytes() == b"corrupted-imported-artifact"
