from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget

from tests.test_gameplay_skill_review_product_surface import review, _entry, _review_widgets
from tests.test_project_semantic_observation_inspection import observation, window
from automation_studio.koyori_project_context import load_project_context_store, ROLE_OBSERVATION_BLUEPRINT
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository


@pytest.fixture
def managed(window, review, monkeypatch):
    service, candidate, calls, inbox, host, library = review
    service.approve_and_admit(
        candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
    )
    previous = window.controller._request_result

    def request_result(operation, payload=None, **kwargs):
        if operation == "learned_skill_library_snapshot":
            calls.append((operation, deepcopy(payload)))
            return library.snapshot(validate_assets=True)
        if operation == "learned_skill_library_revoke":
            calls.append((operation, deepcopy(payload)))
            return library.revoke_membership(**payload)
        return previous(operation, payload, **kwargs)

    monkeypatch.setattr(window.controller, "_request_result", request_result)
    return library, calls, inbox, host


def widgets(dialog):
    return (
        dialog.findChild(QTableWidget, "installedSkills"),
        dialog.findChild(QPushButton, "revokeInstalledSkill"),
        dialog.findChild(QPushButton, "refreshInstalledSkills"),
    )


def open_manager(window, monkeypatch, interact):
    def execute(dialog):
        if dialog.windowTitle() == "审核已验证的试跑技能":
            _review_widgets(dialog)
            dialog.findChild(QPushButton, "manageInstalledSkills").click()
        else:
            assert dialog.windowTitle() == "已安装技能"
            interact(dialog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", execute)
    _entry(window).click()


@pytest.mark.parametrize("confirm", [False, True])
def test_normal_ui_revoke_exact_version_only_after_confirmation(window, managed, monkeypatch, confirm):
    library, calls, inbox, host = managed
    before = {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}
    counts = len(inbox.requests), host.observation_count
    monkeypatch.setattr(QMessageBox, "question", lambda *args: (
        QMessageBox.StandardButton.Yes if confirm else QMessageBox.StandardButton.No))

    def interact(dialog):
        table, revoke, _ = widgets(dialog)
        assert table.rowCount() == 1 and not revoke.isEnabled()
        assert table.item(0, 0).text() == "可用"
        assert table.item(0, 1).text() == "Verified bounded action"
        table.selectRow(0)
        assert revoke.isEnabled()
        detail = dialog.findChild(QPlainTextEdit, "installedSkillDetails")
        advanced = dialog.findChild(QCheckBox, "installedSkillAdvanced")
        assert not advanced.isChecked()
        assert "Verified bounded action" in detail.toPlainText()
        assert "capability_id" not in detail.toPlainText()
        advanced.setChecked(True)
        assert "capability_id" in detail.toPlainText()
        advanced.setChecked(False)
        revoke.click()
        if confirm:
            assert table.item(0, 0).text() == "已撤销"
            table.selectRow(0)
            assert not revoke.isEnabled()

    open_manager(window, monkeypatch, interact)
    assert window.errors == []
    assert len([item for item in calls if item[0] == "learned_skill_library_revoke"]) == int(confirm)
    assert library.load().state["revision"] == 1 + int(confirm)
    assert all(p.read_bytes() == value for p, value in before.items() if p != library.path)
    assert (len(inbox.requests), host.observation_count) == counts
    assert LearnedBehaviorLibraryRepository(library.root).snapshot()["entries"][0]["availability"] == (
        "REVOKED" if confirm else "AVAILABLE")


@pytest.mark.parametrize("change", ["selection", "owner", "context", "library"])
def test_changed_confirmation_never_revokes_cached_selection(window, observation, managed, monkeypatch, change):
    library, calls, _, _ = managed
    store = load_project_context_store(observation.project.manifest_path)

    def confirm(dialog, *args):
        if change == "selection":
            table, _, _ = widgets(dialog)
            table.setCurrentCell(-1, -1)
            table.clearSelection()
        elif change == "owner":
            window.controller.koyori_project_manifest_path = None
        elif change == "context":
            state = store.load()
            store.set_selection(ROLE_OBSERVATION_BLUEPRINT, state.selections[ROLE_OBSERVATION_BLUEPRINT],
                                expected_revision=state.context_revision)
        else:
            snapshot = library.snapshot()
            entry = snapshot["entries"][0]
            library.revoke_membership(
                capability_id=entry["capability_id"], learned_capability_revision=entry["learned_capability_revision"],
                expected_content_hash=entry["learned_capability_content_hash"],
                expected_library_revision=snapshot["library_revision"], human_confirmed=True,
            )
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)

    def interact(dialog):
        table, revoke, _ = widgets(dialog)
        table.selectRow(0)
        revoke.click()

    open_manager(window, monkeypatch, interact)
    assert window.errors
    assert library.load().state["revision"] == (2 if change == "library" else 1)
    assert len([item for item in calls if item[0] == "learned_skill_library_revoke"]) == int(change == "library")


def test_failed_library_refresh_discards_actionable_cached_rows(window, managed, monkeypatch):
    library, calls, _, _ = managed

    def interact(dialog):
        table, revoke, refresh = widgets(dialog)
        table.selectRow(0)
        assert revoke.isEnabled()
        monkeypatch.setattr(window.controller, "learned_skill_library_snapshot",
                            lambda **kwargs: (_ for _ in ()).throw(ValueError("library offline")))
        refresh.click()
        assert table.rowCount() == 0 and not revoke.isEnabled()

    open_manager(window, monkeypatch, interact)
    assert any("library offline" in message for _, message in window.errors)
    assert library.load().state["revision"] == 1
    assert not any(name == "learned_skill_library_revoke" for name, _ in calls)


def test_manager_reopen_reads_revoked_truth_and_fits_narrow_window(window, managed, monkeypatch, tmp_path, request):
    library, _, _, _ = managed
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
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)

    def revoke_first(dialog):
        table, revoke, _ = widgets(dialog)
        table.selectRow(0)
        revoke.click()

    open_manager(window, monkeypatch, revoke_first)

    def reopened(dialog):
        dialog.show()
        QApplication.instance().processEvents()
        table, revoke, _ = widgets(dialog)
        assert table.item(0, 0).text() == "已撤销"
        table.selectRow(0)
        assert not revoke.isEnabled()
        assert table.viewport().width() > 200
        assert dialog.grab().save(str(tmp_path / "installed_skill_manager.png"))

    open_manager(window, monkeypatch, reopened)
    assert window.errors == []
    assert library.load().state["revision"] == 2
