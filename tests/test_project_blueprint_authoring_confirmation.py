from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import shutil

import pytest

from automation_studio import blueprint_runtime_product
from automation_studio import koyori_project_asset_adoption as authoring
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_project_context import (
    ROLE_GAMEPLAY_BLUEPRINT, ROLE_OBSERVATION_BLUEPRINT, ROLE_MODEL_RESOURCE,
    KoyoriProjectContextError, load_project_context_store,
)
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.project_editing_identity import materialize_project_editing_identity


@pytest.fixture(params=(
    "layer6q_rendered_pixel_arena.blueprint_v2.json",
    "canonical_keyboard_menu_preissue_preemption.blueprint_v2.json",
), ids=("visual-encounter", "keyboard-menu"))
def asset(request, tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[1] / "examples" / request.param
    before_sha = sha256(source.read_bytes()).hexdigest()
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name="Blueprint owner")
    blueprint = load_blueprint_v2(source)
    materialize_project_editing_identity(blueprint)
    path = Path(project.project_root) / "Blueprints" / "gameplay.blueprint_v2.json"
    save_blueprint_v2(blueprint, path)
    adoption = authoring.adopt_gameplay_blueprint(project.manifest_path, path)
    store = load_project_context_store(project.manifest_path)
    monkeypatch.setattr(blueprint_runtime_product, "run_minimal_runtime_plan", lambda *args, **kwargs: pytest.fail("Compile only"))
    yield project, path, adoption, store
    assert sha256(source.read_bytes()).hexdigest() == before_sha


def _edit(path):
    blueprint = load_blueprint_v2(path)
    blueprint.name += " edited"
    blueprint.nodes[0].position.x += 37
    save_blueprint_v2(blueprint, path)


def test_ordinary_readoption_cannot_report_success_for_changed_content(asset):
    project, path, _adoption, store = asset
    _edit(path)
    before_index = store.asset_index_store.path.read_bytes()
    before_context = store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="CONTENT_CHANGED_USE_CONFIRMATION"):
        authoring.adopt_gameplay_blueprint(project.manifest_path, path, replace_selection=True)
    assert store.asset_index_store.path.read_bytes() == before_index
    assert store.path.read_bytes() == before_context


def test_explicit_acceptance_updates_only_same_blueprint_fingerprint_and_name(asset):
    project, path, adoption, store = asset
    _edit(path)
    old_index = store.asset_index_store.load().index
    old_asset = next(item for item in old_index.assets if item.asset_id == adoption.asset_id)
    old_context = store.path.read_bytes()
    candidate_bytes = path.read_bytes()
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    assert preview.action == "ACCEPT_CONTENT"
    assert preview.previous_asset == old_asset
    assert store.asset_index_store.load().index == old_index
    assert load_koyori_project_workbench_context(project.manifest_path).role(ROLE_GAMEPLAY_BLUEPRINT).status == "DRIFTED"
    result = authoring.commit_project_blueprint_authoring(
        project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview,
    )
    assert result.asset_id == adoption.asset_id
    assert not result.asset_added and not result.selection_changed
    new_index = store.asset_index_store.load().index
    updated = next(item for item in new_index.assets if item.asset_id == adoption.asset_id)
    assert new_index.index_revision == old_index.index_revision + 1
    assert updated == replace(old_asset, fingerprint={"sha256": "sha256:" + sha256(candidate_bytes).hexdigest()}, display_name=load_blueprint_v2(path).name)
    assert new_index.relationships == old_index.relationships
    assert store.path.read_bytes() == old_context
    assert path.read_bytes() == candidate_bytes
    assert load_koyori_project_workbench_context(project.manifest_path).optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) == path.resolve()
    assert blueprint_runtime_product.compile_saved_blueprint_product(path).plan.meta["runtime_plan_handbuilt"] is False


@pytest.mark.parametrize("change", ("file", "identity", "context", "index", "missing", "invalid-graph"))
def test_confirmation_rejects_changed_candidate_or_owner_state_without_commit(asset, tmp_path, change):
    project, path, adoption, store = asset
    _edit(path)
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    if change == "file":
        _edit(path)
    elif change == "identity":
        blueprint = load_blueprint_v2(path)
        blueprint.project_editing_identity = replace(blueprint.project_editing_identity, project_uid="f" * 32)
        save_blueprint_v2(blueprint, path)
    elif change == "context":
        store.set_selection(ROLE_GAMEPLAY_BLUEPRINT, adoption.asset_id, expected_revision=store.load().context_revision)
        store.set_selection(ROLE_GAMEPLAY_BLUEPRINT, adoption.asset_id, expected_revision=store.load().context_revision)
    elif change == "index":
        index = store.asset_index_store.load().index
        store.asset_index_store.add_asset(replace(index.assets[0], asset_id="asset.unrelated"), expected_revision=index.index_revision)
    elif change == "missing":
        path.unlink()
    else:
        blueprint = load_blueprint_v2(path)
        blueprint.entry_node = "missing-node"
        save_blueprint_v2(blueprint, path)
    before_index = store.asset_index_store.path.read_bytes()
    before_context = store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError):
        authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview)
    assert store.asset_index_store.path.read_bytes() == before_index
    assert store.path.read_bytes() == before_context


@pytest.mark.parametrize("wrong", ("no-confirmation", "role", "project"))
def test_preview_is_bound_to_exact_project_and_role(asset, tmp_path, wrong):
    project, path, _adoption, store = asset
    _edit(path)
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    manifest, role = project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT
    if wrong == "role":
        role = ROLE_OBSERVATION_BLUEPRINT
    elif wrong == "project":
        other = KoyoriProjectHomeStore(tmp_path / "home-other").create_project(tmp_path / "other", display_name="Other")
        manifest = other.manifest_path
    else:
        preview = None
    before = store.asset_index_store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="CONFIRMED_PREVIEW"):
        authoring.commit_project_blueprint_authoring(manifest, role, confirmed_preview=preview)
    assert store.asset_index_store.path.read_bytes() == before


def test_new_blueprint_selection_and_content_acceptance_share_formal_index(asset, tmp_path):
    project, path, adoption, store = asset
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, path)
    assert preview.action == "SELECT"
    assert preview.candidate.asset_id == adoption.asset_id
    result = authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, confirmed_preview=preview)
    assert result.selection_changed and not result.asset_added
    assert len(store.asset_index_store.load().index.assets) == 1
    _edit(path)
    updated = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT)
    authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, confirmed_preview=updated)
    snapshot = load_koyori_project_workbench_context(project.manifest_path)
    for role in (ROLE_GAMEPLAY_BLUEPRINT, ROLE_OBSERVATION_BLUEPRINT):
        assert snapshot.optional_resolved_path(role) == path.resolve()


def test_external_relocation_is_not_accepted_as_content_update(asset, tmp_path):
    project, path, _adoption, store = asset
    copy = tmp_path / "relocated.blueprint_v2.json"
    shutil.copy2(path, copy)
    before = store.asset_index_store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="LOCATOR_CHANGED_USE_RELINK"):
        authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, copy)
    assert store.asset_index_store.path.read_bytes() == before


def test_non_blueprint_role_cannot_use_content_acceptance(asset):
    project, path, _adoption, store = asset
    before = store.asset_index_store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="BLUEPRINT_ROLE_REQUIRED"):
        authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_MODEL_RESOURCE, path)
    assert store.asset_index_store.path.read_bytes() == before


def test_new_saved_blueprint_is_explicitly_added_without_replacing_other_asset(asset, tmp_path):
    project, path, _adoption, store = asset
    blueprint = load_blueprint_v2(path)
    blueprint.project_editing_identity = replace(blueprint.project_editing_identity, project_uid="b" * 32)
    other = tmp_path / "new.blueprint_v2.json"
    save_blueprint_v2(blueprint, other)
    original = store.asset_index_store.load().index.assets[0]
    before_context = store.load()
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, other)
    assert preview.action == "ADD"
    assert store.load() == before_context
    assert store.asset_index_store.load().index.assets == (original,)
    result = authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview)
    assert result.asset_added and result.selection_changed
    assert original in store.asset_index_store.load().index.assets
    assert store.require_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) == other.resolve()


def test_external_blueprint_content_acceptance_preserves_external_locator(asset, tmp_path):
    project, path, _adoption, store = asset
    blueprint = load_blueprint_v2(path)
    blueprint.project_editing_identity = replace(blueprint.project_editing_identity, project_uid="c" * 32)
    external = tmp_path / "external.blueprint_v2.json"
    save_blueprint_v2(blueprint, external)
    selected = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, external)
    authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=selected)
    original = next(item for item in store.asset_index_store.load().index.assets if item.asset_id == selected.candidate.asset_id)
    _edit(external)
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    result = authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview)
    updated = next(item for item in store.asset_index_store.load().index.assets if item.asset_id == result.asset_id)
    assert updated.ownership == original.ownership == "external"
    assert updated.locator == original.locator
    assert updated.stable_identity == original.stable_identity
    assert store.require_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) == external.resolve()


@pytest.mark.parametrize("field", ("action", "candidate", "previous_asset"))
def test_altered_confirmation_value_is_rejected(asset, field):
    project, path, _adoption, store = asset
    _edit(path)
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    values = {
        "action": "KEEP",
        "candidate": replace(preview.candidate, display_name="Unconfirmed name"),
        "previous_asset": None,
    }
    forged = replace(preview, **{field: values[field]})
    before = store.asset_index_store.path.read_bytes(), store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="CONFIRMED_PREVIEW_CHANGED"):
        authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=forged)
    assert (store.asset_index_store.path.read_bytes(), store.path.read_bytes()) == before


def test_editor_allows_same_identity_invalid_graph_for_repair_not_content_acceptance(asset):
    project, path, _adoption, store = asset
    blueprint = load_blueprint_v2(path)
    blueprint.entry_node = "no-such-node"
    save_blueprint_v2(blueprint, path)
    assert authoring.resolve_project_blueprint_editor_path(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT) == path.resolve()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="PREVIEW_REJECTED"):
        authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    assert load_koyori_project_workbench_context(project.manifest_path).role(ROLE_GAMEPLAY_BLUEPRINT).status == "DRIFTED"


def test_invalid_new_candidate_does_not_add_asset_or_selection(asset, tmp_path):
    project, path, _adoption, store = asset
    blueprint = load_blueprint_v2(path)
    blueprint.project_editing_identity = replace(blueprint.project_editing_identity, project_uid="d" * 32)
    blueprint.entry_node = "no-such-node"
    new = tmp_path / "invalid-new.blueprint_v2.json"
    save_blueprint_v2(blueprint, new)
    before = store.asset_index_store.path.read_bytes(), store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="PREVIEW_REJECTED"):
        authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, new)
    assert (store.asset_index_store.path.read_bytes(), store.path.read_bytes()) == before


def test_preview_rejects_context_change_during_standard_compile(asset, monkeypatch):
    project, path, adoption, store = asset
    _edit(path)
    original_compile = blueprint_runtime_product.compile_saved_blueprint_product
    before_index = store.asset_index_store.path.read_bytes()

    def compiling(source):
        result = original_compile(source)
        store.set_selection(ROLE_GAMEPLAY_BLUEPRINT, adoption.asset_id, expected_revision=store.load().context_revision)
        return result

    monkeypatch.setattr(blueprint_runtime_product, "compile_saved_blueprint_product", compiling)
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="PREVIEW_CHANGED"):
        authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    assert store.asset_index_store.path.read_bytes() == before_index


def test_content_confirmation_cannot_be_replayed_after_commit(asset):
    project, path, _adoption, store = asset
    _edit(path)
    preview = authoring.preview_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT)
    authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview)
    before = store.asset_index_store.path.read_bytes(), store.path.read_bytes()
    with pytest.raises(authoring.KoyoriProjectAssetAdoptionError, match="CONFIRMED_PREVIEW_CHANGED"):
        authoring.commit_project_blueprint_authoring(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, confirmed_preview=preview)
    assert (store.asset_index_store.path.read_bytes(), store.path.read_bytes()) == before


@pytest.mark.parametrize("interaction", (
    "accept", "cancel", "file-change", "context-change", "index-change", "home-switch",
    "open-editor", "choose-observation", "choose-cancel", "invalid-graph", "role-change",
    "chooser-role-change", "chooser-home-switch",
))
def test_real_home_blueprint_dialog_uses_bound_confirmation_and_existing_studio(
    asset, tmp_path, monkeypatch, interaction,
):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QMessageBox, QPushButton, QSystemTrayIcon
    from automation_studio import koyori_desktop_shell as shell
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager

    app = QApplication.instance() or QApplication([])
    previous_name, previous_version = app.applicationName(), app.applicationVersion()
    previous_quit, previous_style = app.quitOnLastWindowClosed(), app.styleSheet()
    project, path, _adoption, store = asset
    if interaction not in ("choose-observation", "choose-cancel"):
        _edit(path)
    if interaction == "invalid-graph":
        blueprint = load_blueprint_v2(path)
        blueprint.entry_node = "no-such-node"
        save_blueprint_v2(blueprint, path)
    before_index, before_context = store.asset_index_store.path.read_bytes(), store.path.read_bytes()
    before_submit = [before_index, before_context]
    warnings, requests, confirmations, launches, windows = [], [], [], [], []
    dialog_ref = []

    def forbidden_request(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError("Authoring must not contact Resident")

    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", forbidden_request)
    monkeypatch.setattr(KoyoriDesktopShellController, "_launch_module", lambda self, module, args=(): launches.append((module, tuple(args))))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda self: {})
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    def choose_file(*args, **kwargs):
        if interaction == "chooser-role-change":
            selector = dialog_ref[0].findChild(QComboBox)
            selector.setCurrentIndex(selector.findData(ROLE_GAMEPLAY_BLUEPRINT))
        elif interaction == "chooser-home-switch":
            other = KoyoriProjectHomeStore(tmp_path / "shell-state").create_project(
                tmp_path / "chooser-other-project", display_name="Other owner",
            )
            windows[0]._activate_home_project(other)
        return ("" if interaction == "choose-cancel" else str(path), "")

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose_file)
    for name in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda parent, title, message: warnings.append((title, message)))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)

    def confirm(parent, title, message, *args):
        confirmations.append(message)
        if interaction == "file-change":
            _edit(path)
        elif interaction == "context-change":
            current = store.load()
            store.set_selection(ROLE_GAMEPLAY_BLUEPRINT, current.selections[ROLE_GAMEPLAY_BLUEPRINT], expected_revision=current.context_revision)
        elif interaction == "index-change":
            index = store.asset_index_store.load().index
            store.asset_index_store.add_asset(replace(index.assets[0], asset_id="asset.unrelated"), expected_revision=index.index_revision)
        elif interaction == "home-switch":
            home = KoyoriProjectHomeStore(tmp_path / "shell-state")
            other = home.create_project(tmp_path / "other-home-project", display_name="Other owner")
            windows[0]._activate_home_project(other)
        elif interaction == "role-change":
            selector = dialog_ref[0].findChild(QComboBox)
            selector.setCurrentIndex(selector.findData(ROLE_OBSERVATION_BLUEPRINT))
        before_submit[:] = [store.asset_index_store.path.read_bytes(), store.path.read_bytes()]
        return QMessageBox.StandardButton.No if interaction == "cancel" else QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)

    def dialog_exec(dialog):
        assert dialog.windowTitle() == "コヨリ · 项目蓝图"
        dialog_ref.append(dialog)
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        if interaction == "open-editor":
            assert buttons["打开编辑器"].isEnabled()
            buttons["打开编辑器"].click()
        elif interaction in ("choose-observation", "choose-cancel", "chooser-role-change", "chooser-home-switch"):
            selector = dialog.findChild(QComboBox)
            selector.setCurrentIndex(selector.findData(ROLE_OBSERVATION_BLUEPRINT))
            assert not buttons["打开编辑器"].isEnabled()
            buttons["选择已保存蓝图…"].click()
        else:
            assert buttons["接受已保存修改…"].isEnabled()
            buttons["接受已保存修改…"].click()
        dialog.close()
        return 0

    monkeypatch.setattr(QDialog, "exec", dialog_exec)

    def application_exec(self):
        window = next(widget for widget in app.topLevelWidgets() if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        windows.append(window)
        for timer in window.findChildren(QTimer):
            timer.stop()
        assert window.project_home_blueprint_button.isEnabled()
        window.project_home_blueprint_button.click()
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(tmp_path / "shell-state"),
        "--koyori-project", str(project.manifest_path), "--no-autostart-resident",
    ])
    try:
        assert shell.run_desktop_shell(args) == 0
        assert requests == []
        if interaction == "accept":
            assert warnings == [] and len(confirmations) == 1
            assert store.require_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) == path.resolve()
            assert store.path.read_bytes() == before_context
        elif interaction == "choose-observation":
            assert warnings == [] and len(confirmations) == 1
            assert store.require_resolved_path(ROLE_OBSERVATION_BLUEPRINT) == path.resolve()
            assert store.asset_index_store.path.read_bytes() == before_index
        else:
            assert store.asset_index_store.path.read_bytes() == before_submit[0]
            assert store.path.read_bytes() == before_submit[1]
            if interaction in ("cancel", "open-editor", "choose-cancel"):
                assert warnings == []
            else:
                assert len(warnings) == 1
        if interaction == "open-editor":
            assert launches == [("automation_studio.ui_qt.app", ("--project", str(path.resolve())))]
        else:
            assert launches == []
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
