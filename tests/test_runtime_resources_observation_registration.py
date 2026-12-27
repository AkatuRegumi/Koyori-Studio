"""Original OCR asset -> ordinary Qt -> real Project stores; no capture/input."""
import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from automation_studio.koyori_project_asset_adoption import (
    preview_project_blueprint_authoring, commit_project_blueprint_authoring,
)
from automation_studio.koyori_project_context import ROLE_OBSERVATION_BLUEPRINT, ROLE_WINDOW_TARGET, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
from test_cend_observation_source_ux import configured_product
from tests.test_runtime_resources_dialog import qt, isolated_product_data

SOURCE = Path(__file__).resolve().parents[1] / "examples/koyori_primary_window_wgc_ocr_observation.blueprint_v2.json"
REGRESSION_META = {"tiers": ("focused", "qt"), "area": "project_observation_registration",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path", "configured_disposable_external_project_root")}


def project_bytes(store):
    return store.path.read_bytes(), store.asset_index_store.path.read_bytes()


@pytest.fixture(params=("external", "cross-drive"))
def registration(request, tmp_path, monkeypatch, qt):
    if request.param == "cross-drive":
        raw = os.environ.get("KOYORI_TEST_EXTERNAL_PROJECT_ROOT", "")
        if not raw:
            pytest.skip("No disposable second-volume Project root configured")
        root = Path(raw) / tmp_path.name
        assert root.drive and root.drive.lower() != SOURCE.drive.lower()
    else:
        root = tmp_path / "project"
    assert not root.exists()
    source_bytes = SOURCE.read_bytes()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        home = KoyoriProjectHomeStore(tmp_path / "home")
        project = home.create_project(root, display_name="External OCR registration")
        controller.koyori_project_manifest_path = Path(project.manifest_path)
        dialog = RuntimeResourcesDialog(None, controller)
        dialog.register_window_target()
        dialog.path.setText(str(SOURCE))
        inspection = dialog.inspect()
        assert inspection["observer_attached"] and "text.primary" in inspection["declared_semantic_scene_paths"]
        assert inspection["provider_id"] == "wgc_window" and inspection["source_kind"] == "window_client"
        before_environment = env.snapshot().to_dict()
        store = load_project_context_store(project.manifest_path)
        try:
            yield home, project, store, dialog, controller, env
            assert env.snapshot().to_dict() == before_environment
            assert SOURCE.read_bytes() == source_bytes
            assert not bundle[6] and not bundle[-1].requests
        finally:
            dialog.close()


def test_real_ocr_preview_commit_index_context_and_reopen(registration):
    home, project, store, dialog, controller, env = registration
    original = project_bytes(store)
    window = store.load().selections[ROLE_WINDOW_TARGET]
    preview = preview_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, SOURCE)
    assert preview.action == "ADD" and preview.candidate.ownership == "external"
    assert preview == preview_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, SOURCE)
    assert project_bytes(store) == original
    result = commit_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, confirmed_preview=preview)
    assert result.asset_added and result.selection_changed
    assert result.index_revision == preview.index_revision + 1
    assert result.context_revision == preview.context_revision + 1
    assert store.load().selections[ROLE_WINDOW_TARGET] == window
    assert sum(a.asset_id == result.asset_id for a in store.asset_index_store.load().index.assets) == 1
    home.open_project(project.manifest_path)
    role = load_koyori_project_workbench_context(project.manifest_path).role(ROLE_OBSERVATION_BLUEPRINT)
    assert role.status == "RESOLVED" and role.exact_identity_verified and role.asset_id == result.asset_id
    assert Path(role.resolved_path) == SOURCE
    registered = project_bytes(store)
    repeat = preview_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, SOURCE)
    assert repeat.action == "KEEP"
    commit_project_blueprint_authoring(project.manifest_path, ROLE_OBSERVATION_BLUEPRINT, confirmed_preview=repeat)
    assert project_bytes(store) == registered


@pytest.mark.parametrize("confirm", (True, False), ids=("confirm", "cancel"))
def test_normal_button_reports_formal_result_or_cancel(registration, monkeypatch, confirm):
    home, project, store, dialog, controller, env = registration
    before = project_bytes(store)
    warnings, changes = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k:
        QMessageBox.StandardButton.Yes if confirm else QMessageBox.StandardButton.No)
    dialog.project_changed.connect(lambda: changes.append(True))
    dialog.tabs.setCurrentIndex(1)
    dialog.findChild(QPushButton, "RegisterProjectResource").click()
    text = dialog.project_status.toPlainText()
    assert not warnings
    if not confirm:
        assert project_bytes(store) == before and not changes
        assert "用户取消" in text and "未登记" in text
        return
    context = load_koyori_project_workbench_context(project.manifest_path)
    role = context.role(ROLE_OBSERVATION_BLUEPRINT)
    assert role.status == "RESOLVED" and changes == [True]
    assert "登记成功（Owner 回读）" in text
    assert str(Path(project.manifest_path)) in text and ROLE_OBSERVATION_BLUEPRINT in text
    assert role.asset_id in text and f"Context Revision：{context.context_revision}" in text
    before = project_bytes(store)
    dialog.findChild(QPushButton, "RegisterProjectResource").click()
    assert project_bytes(store) == before and changes == [True, True]
    home.open_project(project.manifest_path)
    reopened = RuntimeResourcesDialog(None, controller)
    try:
        assert "observation_blueprint：RESOLVED" in reopened.project_status.toPlainText()
    finally:
        reopened.close()


@pytest.mark.parametrize("stage", ("Preview", "Commit"))
def test_failure_phase_and_owner_exception_remain_visible(registration, monkeypatch, stage):
    home, project, store, dialog, controller, env = registration
    warnings, changes = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    dialog.project_changed.connect(lambda: changes.append(True))
    if stage == "Preview":
        dialog.path.setText(str(SOURCE.parent))
        expected = "请选择 Blueprint 文件，而不是目录"
    else:
        def confirm(*a, **k):
            # A real revision change, not a synthetic failed Commit receipt.
            store.set_selection(ROLE_WINDOW_TARGET, store.load().selections[ROLE_WINDOW_TARGET],
                expected_revision=store.load().context_revision)
            return QMessageBox.StandardButton.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm)
        expected = "KOYORI_PROJECT_BLUEPRINT_CONFIRMED_PREVIEW_CHANGED"
    dialog.findChild(QPushButton, "RegisterProjectResource").click()
    text = dialog.project_status.toPlainText()
    assert warnings and stage in warnings[0] and expected in warnings[0]
    assert stage in text and expected in text and not changes
    assert ROLE_OBSERVATION_BLUEPRINT not in store.load().selections
    assert all(a.asset_kind != "saved_blueprint" for a in store.asset_index_store.load().index.assets)


def test_committed_but_drifted_readback_does_not_claim_success(registration, tmp_path, monkeypatch):
    import automation_studio.ui_qt.dialogs.runtime_resources_dialog as ui
    home, project, store, dialog, controller, env = registration
    copy = tmp_path / "isolated-observation.blueprint_v2.json"
    copy.write_bytes(SOURCE.read_bytes())
    dialog.path.setText(str(copy))
    original_commit = ui.commit_project_blueprint_authoring
    def changed_after_commit(*args, **kwargs):
        result = original_commit(*args, **kwargs)
        copy.write_bytes(copy.read_bytes() + b'\n')
        return result
    monkeypatch.setattr(ui, "commit_project_blueprint_authoring", changed_after_commit)
    warnings, changes = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    dialog.project_changed.connect(lambda: changes.append(True))
    dialog.findChild(QPushButton, "RegisterProjectResource").click()
    text = dialog.project_status.toPlainText()
    assert ROLE_OBSERVATION_BLUEPRINT in store.load().selections
    assert warnings and "回读" in warnings[0] and "DRIFTED" in warnings[0]
    assert "已提交" in text and "登记成功（Owner 回读）" not in text
    assert not changes
