"""Qt -> original WindowTarget/Project owners; isolated data, no real input."""
from copy import deepcopy
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from automation_studio import resident_local_control as control
from automation_studio.koyori_project_asset_adoption import adopt_window_target_profile
from automation_studio.koyori_project_context import ROLE_WINDOW_TARGET, ROLE_GAMEPLAY_BLUEPRINT, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.product_window_target_binding import WindowTargetProfile
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
from test_cend_observation_source_ux import configured_product, service
from tests.test_runtime_resources_dialog import qt, isolated_product_data


def project(controller, tmp_path, name="project"):
    result = KoyoriProjectHomeStore(tmp_path / "home").create_project(tmp_path / name, display_name=name)
    controller.koyori_project_manifest_path = Path(result.manifest_path)
    return result, load_project_context_store(result.manifest_path)


def project_bytes(store):
    return store.path.read_bytes(), store.asset_index_store.path.read_bytes()


@pytest.mark.parametrize("index", [0, 1])
def test_current_resident_window_registers_project_without_rebinding_or_input(tmp_path, monkeypatch, qt, index):
    warnings, confirmations, refreshed = [], [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: confirmations.append(a[2]) or QMessageBox.StandardButton.Yes)
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        home, store = project(controller, tmp_path)
        if index:
            previous = bundle[4].register_profile(WindowTargetProfile(profile_id="previous", display_name="Previous target", title_mode="exact", title_value="other window"))
            adopt_window_target_profile(home.manifest_path, previous.to_dict(), repository_path=controller.window_target_status()["repository"]["path"])
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            dialog.project_changed.connect(lambda: refreshed.append(True))
            button = dialog.findChild(QPushButton, "RegisterResidentWindowToProject")
            assert button.isEnabled()
            target_before = controller.window_target_status()
            environment_before = env.snapshot().to_dict()
            repository = Path(target_before["repository"]["path"])
            repository_before = repository.read_bytes()
            ops.clear()
            button.click()
            assert not warnings
            assert refreshed == [True]
            actual = load_koyori_project_workbench_context(home.manifest_path).role(ROLE_WINDOW_TARGET)
            assert actual.status == "RESOLVED" and actual.exact_identity_verified
            profile = target_before["active_profile"]
            assert dict(actual.stable_identity) == {k: profile[k] for k in ("profile_id", "profile_revision", "content_hash")}
            assert str(repository.resolve()) == str(Path(actual.resolved_path))
            assert "window_target：RESOLVED" in dialog.project_status.toPlainText()
            assert profile["profile_id"] in confirmations[0] and "不重新绑定 Resident" in confirmations[0]
            assert controller.window_target_status() == target_before
            assert env.snapshot().to_dict() == environment_before
            assert repository.read_bytes() == repository_before
            indexed = project_bytes(store)
            button.click()
            assert project_bytes(store) == indexed
            assert refreshed == [True, True]
            dialog.tabs.setCurrentIndex(1)
            dialog.show()
            qt.processEvents()
            assert dialog.grab().save(str(tmp_path / "project-window-registration.png"))
            assert all(op in {control.CONTROL_WINDOW_TARGET_SNAPSHOT, control.CONTROL_ENVIRONMENT_SNAPSHOT,
                control.CONTROL_GAMEPLAY_IO_CATALOG} for op, _ in ops)
            assert not bundle[6] and not bundle[-1].requests
        finally:
            dialog.close()


@pytest.mark.parametrize("case", ["cancel", "unbound", "closed", "no-profile", "revision", "repository", "profile-change", "project-change"])
def test_window_registration_refuses_changed_or_unresolved_identity(tmp_path, monkeypatch, qt, case):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        home, store = project(controller, tmp_path)
        expected = [controller.window_target_status()]
        if case == "unbound": bundle[4].unbind()
        if case == "closed":
            bundle[5].windows.clear()
            bundle[4].resolve_active(reason="isolated target closed")
        original = controller.window_target_status
        if case in {"no-profile", "revision", "repository"}:
            def mismatched():
                value = original()
                if case == "no-profile": value["active_profile"] = {}
                elif case == "revision": value["profile_store_revision"] += 1
                else: value["repository"] = {"path": str(tmp_path / "foreign" / "profiles.json")}
                return value
            monkeypatch.setattr(controller, "window_target_status", mismatched)
        expected[0] = original()
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            before = project_bytes(store)
            def confirm(*a, **kw):
                if case == "profile-change":
                    bundle[4].bind_selected_hwnd(81, profile_id="changed")
                    expected[0] = original()
                elif case == "project-change":
                    project(controller, tmp_path, "other")
                return QMessageBox.StandardButton.No if case == "cancel" else QMessageBox.StandardButton.Yes
            monkeypatch.setattr(QMessageBox, "question", confirm)
            dialog.findChild(QPushButton, "RegisterResidentWindowToProject").click()
            assert bool(warnings) == (case != "cancel")
            assert project_bytes(store) == before
            assert original() == expected[0]
            assert not store.load().selections.get(ROLE_WINDOW_TARGET)
            assert not bundle[6] and not bundle[-1].requests
        finally:
            dialog.close()


@pytest.mark.parametrize("case,message", [("empty", "请先在独立 Blueprint / Resource 页"),
    ("directory", "请选择 Blueprint 文件，而不是目录"), ("missing", "Blueprint 文件不存在"),
    ("role", "角色与 Project 登记角色不一致"), ("format", "PREVIEW_REJECTED")])
def test_blueprint_registration_validates_selection_before_file_owner(tmp_path, monkeypatch, qt, case, message):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        home, store = project(controller, tmp_path)
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            valid = service(tmp_path).author_observation_profile(provider_id="wgc_window")["blueprint_path"]
            path = {"empty": "", "directory": str(tmp_path), "missing": str(tmp_path / "absent.json"), "role": valid}.get(case)
            if case == "format":
                path = str(tmp_path / "unsupported.json")
                Path(path).write_text('{"schema":"annotation_project"}', encoding="utf-8")
            dialog.path.setText(path)
            if case == "role": dialog.project_role.setCurrentIndex(dialog.project_role.findData(ROLE_GAMEPLAY_BLUEPRINT))
            before = project_bytes(store), env.snapshot().to_dict()
            dialog.findChild(QPushButton, "RegisterProjectResource").click()
            assert len(warnings) == 1 and message in warnings[0]
            assert "Permission denied" not in warnings[0]
            assert (project_bytes(store), env.snapshot().to_dict()) == before
        finally:
            dialog.close()


def test_project_optional_and_normal_gameplay_registration(tmp_path, monkeypatch, qt):
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.project_editing_identity import materialize_project_editing_identity
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            assert not dialog.project_window.isEnabled() and not dialog.project_register.isEnabled()
            assert dialog.resident["window_target"]["status"] == "BOUND_RESOLVED"
            home, store = project(controller, tmp_path)
            source = Path(__file__).resolve().parents[1] / "examples/s3_failure_repair/parse_integer.blueprint_v2.json"
            saved = load_blueprint_v2(source)
            materialize_project_editing_identity(saved)
            path = tmp_path / "gameplay.blueprint_v2.json"
            save_blueprint_v2(saved, path)
            dialog.path.setText(str(path))
            for combo in (dialog.role, dialog.project_role): combo.setCurrentIndex(combo.findData(ROLE_GAMEPLAY_BLUEPRINT))
            before = env.snapshot().to_dict()
            dialog.register()
            assert store.resolve_selection(ROLE_GAMEPLAY_BLUEPRINT).resolved_path
            assert env.snapshot().to_dict() == before
        finally:
            dialog.close()
