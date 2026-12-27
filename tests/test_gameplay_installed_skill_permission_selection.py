from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QPushButton, QTableWidget

from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.practice_permission import PracticePermissionRepository, PracticePermissionService
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.koyori_project_context import load_project_context_store, ROLE_OBSERVATION_BLUEPRINT
from tests.test_learned_skill_membership_revocation import installed, revoke_payload
from tests.test_project_semantic_observation_inspection import observation, window
from tests.test_canonical_application_dry_run_input_materialization import dry_requests


@pytest.fixture
def picker(window, installed, monkeypatch, tmp_path):
    _, _, _, library, registry, entry, inbox, host = installed
    permission_path = tmp_path / "permissions.json"
    permission = PracticePermissionService(
        PracticePermissionRepository(permission_path),
        window_target_snapshot_provider=host.window_target_snapshot,
        window_target_reresolve=lambda **kwargs: host.window_target_snapshot(),
    )
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
    server = ResidentLocalControlServer(
        host, inbox, state_dir=tmp_path / "control", request_process_stop=lambda _reason: None,
        started_at_ms=1, learned_capability_registry_repository=registry,
        learned_capability_semantic_index_repository=semantic,
        practice_permission_service=permission,
    )
    previous = window.controller._request_result
    calls = []

    def dispatch(operation, payload=None, **kwargs):
        calls.append((operation, deepcopy(payload)))
        if operation == "window_target_snapshot":
            return host.window_target_snapshot()
        if operation in {"learned_capability_catalog", "practice_permission_profiles", "practice_permission_upsert"}:
            return server._dispatch(operation, payload or {})
        return previous(operation, payload, **kwargs)

    monkeypatch.setattr(window.controller, "_request_result", dispatch)
    return SimpleNamespace(library=library, registry=registry, entry=entry, permission=permission,
                           permission_path=permission_path, calls=calls, inbox=inbox, host=host)


def open_picker(window, monkeypatch, interact):
    monkeypatch.setattr(QDialog, "exec", interact)
    # Existing Advanced entry, including the pre-repair path.
    button = next(b for b in window.dialog.findChildren(QPushButton) if b.text() == "按当前窗口新建练习许可")
    button.click()


def selected_table(dialog):
    table = next(t for t in dialog.findChildren(QTableWidget)
                 if t.columnCount() == 6 and t.horizontalHeaderItem(0).text() == "选择")
    assert table.rowCount() == 1
    assert table.item(0, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
    table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    return table


def test_normal_guide_has_same_installed_skill_permission_entry(window, picker):
    assert window.dialog.findChild(QPushButton, "selectInstalledSkills") is not None


def test_failed_refresh_clears_checked_rows_and_cannot_write_permission(window, picker, monkeypatch):
    entered = []
    remaining_rows = []
    def interact(dialog):
        entered.append(True)
        table = selected_table(dialog)
        monkeypatch.setattr(window.controller, "learned_capability_catalog",
                            lambda **kwargs: (_ for _ in ()).throw(ValueError("catalog offline")))
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "刷新已安装技能").click()
        remaining_rows.append(table.rowCount())
        return QDialog.DialogCode.Accepted

    open_picker(window, monkeypatch, interact)
    assert entered, window.errors
    assert remaining_rows == [0]
    assert window.errors
    assert not any(name == "practice_permission_upsert" for name, _ in picker.calls)
    assert not picker.permission_path.exists()


@pytest.mark.parametrize("accept", [False, True])
def test_normal_selection_explicit_save_persists_only_permission(window, picker, monkeypatch, accept):
    before = picker.library.path.read_bytes()
    execution_count, observation_count = len(picker.inbox.requests), picker.host.observation_count
    visited = []

    def interact(dialog):
        visited.append(dialog.windowTitle())
        buttons = dialog.findChild(QDialogButtonBox)
        assert not buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        selected_table(dialog)
        assert buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
        return QDialog.DialogCode.Accepted if accept else QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    window.dialog.findChild(QPushButton, "selectInstalledSkills").click()
    assert visited == ["练习许可配置 · 选择已安装技能"]
    assert window.errors == []
    writes = [payload for name, payload in picker.calls if name == "practice_permission_upsert"]
    assert len(writes) == int(accept)
    assert picker.library.path.read_bytes() == before
    assert (len(picker.inbox.requests), picker.host.observation_count) == (execution_count, observation_count)
    if accept:
        saved = writes[0]["profile"]
        assert saved["capability_ids"] == [picker.entry.capability_id]
        assert saved["target_profile_id"] == picker.host.window_target_snapshot()["active_profile_id"]
        assert saved["allowed_side_effect_policies"] == ["SEND_INPUT"]
        reopened = PracticePermissionService(PracticePermissionRepository(picker.permission_path),
                                              window_target_snapshot_provider=picker.host.window_target_snapshot,
                                              window_target_reresolve=lambda **kwargs: picker.host.window_target_snapshot())
        assert reopened.get_profile(saved["profile_id"]).capability_ids == (picker.entry.capability_id,)
        assert reopened.get_profile(saved["profile_id"]).profile_revision == 1
        editor = PracticePermissionService(PracticePermissionRepository(picker.permission_path),
            window_target_snapshot_provider=picker.host.window_target_snapshot,
            window_target_reresolve=lambda **kwargs: picker.host.window_target_snapshot())
        editor.set_enabled(saved["profile_id"], enabled=False, expected_profile_revision=1)
        assert not reopened.get_profile(saved["profile_id"]).enabled
    else:
        assert not picker.permission_path.exists()


@pytest.mark.parametrize("change", ["owner", "context", "target", "binding_generation", "window_generation",
                                    "lease", "unbind", "revoked", "revision", "content_hash", "eligibility",
                                    "catalog_unavailable", "catalog_failure", "empty"])
def test_save_rechecks_selected_truth_before_permission_write(window, observation, picker, monkeypatch, change):
    visited = []
    original_catalog = window.controller.learned_capability_catalog
    original_target = picker.host.window_target_snapshot
    before_count = len(picker.inbox.requests), picker.host.observation_count

    def interact(dialog):
        visited.append(True)
        table = selected_table(dialog)
        if change == "owner":
            window.controller.koyori_project_manifest_path = None
        elif change == "context":
            store = load_project_context_store(observation.project.manifest_path)
            state = store.load()
            store.set_selection(ROLE_OBSERVATION_BLUEPRINT, state.selections[ROLE_OBSERVATION_BLUEPRINT],
                                expected_revision=state.context_revision)
        elif change in {"target", "binding_generation", "window_generation", "lease", "unbind"}:
            target = original_target()
            if change == "target":
                target["active_profile_id"] = "window.other"
            elif change == "lease":
                target["runtime_lease"] = {"lease_id": "new.lease"}
            elif change == "unbind":
                target["status"] = "UNBOUND"
            else:
                target[change] += 1
            monkeypatch.setattr(picker.host, "window_target_snapshot", lambda: deepcopy(target))
        elif change == "revoked":
            picker.library.revoke_membership(**revoke_payload(picker.library, picker.entry))
        elif change == "catalog_failure":
            monkeypatch.setattr(window.controller, "learned_capability_catalog",
                                lambda **kwargs: (_ for _ in ()).throw(ValueError("catalog unavailable")))
        elif change == "empty":
            table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        else:
            def altered(**kwargs):
                result = original_catalog(**kwargs)
                if change == "catalog_unavailable":
                    result["available"] = False
                elif change == "eligibility":
                    result["eligibility"]["items"][0]["selectable_for_pp1"] = False
                else:
                    result["matches"][0]["entry"][change] = "changed"
                return result
            monkeypatch.setattr(window.controller, "learned_capability_catalog", altered)
        return QDialog.DialogCode.Accepted

    open_picker(window, monkeypatch, interact)
    assert visited, window.errors
    assert window.errors
    assert not any("AssertionError" in message for _, message in window.errors), window.errors
    assert not any(name == "practice_permission_upsert" for name, _ in picker.calls)
    assert not picker.permission_path.exists()
    assert (len(picker.inbox.requests), picker.host.observation_count) == before_count


def test_reopened_picker_uses_same_durable_library_without_overwriting_old_permission(window, picker, monkeypatch):
    entered = []
    def interact(dialog):
        entered.append(True)
        selected_table(dialog)
        return QDialog.DialogCode.Accepted

    open_picker(window, monkeypatch, interact)
    # A new repository pair loads saved membership; no re-install or re-verification.
    from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryQuery
    reopened_library = LearnedBehaviorLibraryRepository(picker.library.root)
    reopened_registry = LearnedCapabilityRegistryRepository(picker.library.root, library_repository=reopened_library)
    resolved = reopened_registry.query(LearnedCapabilityRegistryQuery.create("reopened")).matches[0].entry
    assert reopened_registry.resolve_blueprint_path(resolved).is_file()
    open_picker(window, monkeypatch, interact)
    assert window.errors == [] and len(entered) == 2
    saved = [payload for name, payload in picker.calls if name == "practice_permission_upsert"]
    assert len(saved) == 2
    assert saved[0]["profile"]["profile_id"] != saved[1]["profile"]["profile_id"]
    assert picker.permission.get_profile(saved[0]["profile"]["profile_id"]).profile_revision == 1


def test_permission_picker_visible_layout_and_cancel_without_effect(window, picker, monkeypatch, tmp_path, request):
    app = QApplication.instance()
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        previous = app.font()
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 9))
            request.addfinalizer(lambda: QFontDatabase.removeApplicationFont(font_id))
            request.addfinalizer(lambda: app.setFont(previous))
    visited = []

    def interact(dialog):
        table = selected_table(dialog)
        dialog.show()
        app.processEvents()
        visited.append(table.viewport().width())
        assert dialog.grab().save(str(tmp_path / "installed_skill_permission_picker.png"))
        return QDialog.DialogCode.Rejected

    open_picker(window, monkeypatch, interact)
    assert window.errors == [] and visited[0] > 500
    assert not picker.permission_path.exists()


def test_reopened_exact_skill_enters_existing_canonical_dry_run(installed, dry_requests):
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService, CanonicalApplicationRunRequest, APPLICATION_MODE_DRY_RUN,
    )
    from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryQuery
    _, _, _, library, _, entry, _, _ = installed
    reopened = LearnedCapabilityRegistryRepository(
        library.root, library_repository=LearnedBehaviorLibraryRepository(library.root),
    )
    selected = reopened.query(LearnedCapabilityRegistryQuery.create("reuse.saved")).matches[0].entry
    assert (selected.capability_id, selected.revision, selected.content_hash) == (
        entry.capability_id, entry.revision, entry.content_hash,
    )
    path = reopened.resolve_blueprint_path(selected)
    saved = path.read_bytes()
    app = CanonicalApplicationRunService()
    outcomes = [app.run(CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_DRY_RUN, max_steps=16, skip_wait=True,
    )) for _ in range(2)]
    assert all(outcome.receipt.ok for outcome in outcomes), [outcome.receipt.error for outcome in outcomes]
    assert all(outcome.unique_runner and outcome.receipt.runner_started for outcome in outcomes)
    assert all(outcome.service_diagnostics["canonical_terminal_cleanup"]["cleanup_complete"] for outcome in outcomes)
    assert len(dry_requests) == 2
    assert len({outcome.run_id for outcome in outcomes}) == 2
    assert app.active_run_ids() == ()
    assert path.read_bytes() == saved
