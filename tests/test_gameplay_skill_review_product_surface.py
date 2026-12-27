from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton, QTableWidget

from automation_studio.koyori_project_context import (
    ROLE_OBSERVATION_BLUEPRINT,
    load_project_context_store,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository

from tests.test_project_semantic_observation_inspection import observation, window
from tests.test_v4_500_0_verified_gameplay_skill_binding import (
    CAPABILITY_ID,
    _postcondition,
    _services,
)

# The existing service fixture records canonical submissions and postcondition
# evidence; these Qt tests never perform real capture or input.

@pytest.fixture
def review(window, tmp_path, monkeypatch):
    service, body_ref, inbox, host, library, _ = _services(tmp_path / "skill")
    verified = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Verified bounded action",
        goal_intent="defeat_training_target",
        expected_postcondition=_postcondition(),
        operator_confirmed_real_input=True,
    )
    calls = []
    original = window.controller._request_result

    def request_result(operation, payload=None, **kwargs):
        if operation == "gameplay_skill_candidates":
            calls.append((operation, deepcopy(payload)))
            return service.list_candidates(limit=payload["limit"])
        if operation == "gameplay_skill_approve":
            calls.append((operation, deepcopy(payload)))
            return service.approve_and_admit(**payload)
        return original(operation, payload, **kwargs)

    monkeypatch.setattr(window.controller, "_request_result", request_result)
    return service, verified["candidate"], calls, inbox, host, library


def _entry(window):
    button = window.dialog.findChild(QPushButton, "verifiedSkillReview")
    assert button is not None, "Normal Gameplay must expose the existing skill review"
    assert not button.isHidden() and button.isEnabled()
    return button


def _review_widgets(dialog):
    assert dialog.windowTitle() == "审核已验证的试跑技能"
    return (
        dialog.findChild(QTableWidget, "verifiedSkillCandidates"),
        dialog.findChild(QPushButton, "approveVerifiedSkill"),
        dialog.findChild(QPushButton, "refreshVerifiedSkills"),
    )


def test_normal_review_is_readonly_until_explicit_approval(window, review, monkeypatch):
    service, candidate, calls, inbox, host, library = review
    before = {p: p.read_bytes() for p in service.repository_root.rglob("*") if p.is_file()}
    observations = host.observation_count
    requests = len(inbox.requests)

    def inspect(dialog):
        table, approve, _ = _review_widgets(dialog)
        assert table.rowCount() == 1
        assert not approve.isEnabled()
        table.selectRow(0)
        assert approve.isEnabled()
        assert any(table.item(0, i).text() == candidate["target_profile_id"]
                   for i in range(table.columnCount()))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect)
    _entry(window).click()
    assert window.errors == []
    assert [name for name, _ in calls] == ["gameplay_skill_candidates"]
    assert library.load().state["revision"] == 0
    assert before == {p: p.read_bytes() for p in service.repository_root.rglob("*") if p.is_file()}
    assert len(inbox.requests) == requests and host.observation_count == observations


@pytest.mark.parametrize("confirmed", [False, True])
def test_explicit_review_delegates_exact_candidate_to_existing_admission(window, review, monkeypatch, confirmed):
    service, candidate, calls, inbox, host, library = review
    observations, submissions = host.observation_count, len(inbox.requests)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: (
        QMessageBox.StandardButton.Yes if confirmed else QMessageBox.StandardButton.No))

    def interact(dialog):
        table, approve, _ = _review_widgets(dialog)
        table.selectRow(0)
        approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert window.errors == []
    approvals = [payload for name, payload in calls if name == "gameplay_skill_approve"]
    assert len(approvals) == int(confirmed)
    if confirmed:
        assert approvals[0]["candidate_id"] == candidate["candidate_id"]
        assert approvals[0]["expected_candidate_hash"] == candidate["candidate_hash"]
        assert service.candidate(candidate["candidate_id"])["status"] == "ADMITTED"
        assert library.load().state["revision"] == 1
        assert LearnedBehaviorLibraryRepository(library.root).load().state["revision"] == 1
    else:
        assert service.candidate(candidate["candidate_id"])["status"] == "VERIFIED_PENDING_REVIEW"
        assert library.load().state["revision"] == 0
    assert len(inbox.requests) == submissions and host.observation_count == observations


@pytest.mark.parametrize("when", ["before-open", "during-list", "during-confirm"])
def test_project_owner_change_never_approves_from_old_window(window, observation, review, monkeypatch, when):
    service, candidate, calls, _, _, library = review
    other = observation.home.create_project(
        Path(observation.project.project_root).parent / "other", display_name="Other")

    def switch():
        window.controller.activate_koyori_project(other.manifest_path)

    original = window.controller.verified_gameplay_skill_candidates
    if when == "before-open":
        switch()
    elif when == "during-list":
        def changed(**kwargs):
            result = original(**kwargs)
            switch()
            return result
        monkeypatch.setattr(window.controller, "verified_gameplay_skill_candidates", changed)
    else:
        def confirm(*args):
            switch()
            return QMessageBox.StandardButton.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm)

    def interact(dialog):
        table, approve, _ = _review_widgets(dialog)
        if table.rowCount():
            table.selectRow(0)
            approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert any("GAMEPLAY_PROJECT_CONTEXT_CHANGED" in message for _, message in window.errors)
    assert not any(name == "gameplay_skill_approve" for name, _ in calls)
    assert service.candidate(candidate["candidate_id"])["status"] == "VERIFIED_PENDING_REVIEW"
    assert library.load().state["revision"] == 0


def test_failed_refresh_clears_cached_candidate_and_disables_approval(window, review, monkeypatch):
    _, _, calls, _, _, library = review

    def interact(dialog):
        table, approve, refresh = _review_widgets(dialog)
        table.selectRow(0)
        assert approve.isEnabled()
        monkeypatch.setattr(window.controller, "verified_gameplay_skill_candidates",
                            lambda **kw: (_ for _ in ()).throw(ValueError("offline")))
        refresh.click()
        assert table.rowCount() == 0 and not approve.isEnabled()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert any("offline" in message for _, message in window.errors)
    assert not any(name == "gameplay_skill_approve" for name, _ in calls)
    assert library.load().state["revision"] == 0


@pytest.mark.parametrize("state", ["empty", "ADMITTED", "unrecognized", "missing-identity"])
def test_only_exact_pending_candidates_enable_review(window, review, monkeypatch, state):
    _, candidate, calls, _, _, library = review
    item = deepcopy(candidate)
    if state == "missing-identity":
        item["candidate_hash"] = ""
    elif state != "empty":
        item["status"] = state
    monkeypatch.setattr(window.controller, "verified_gameplay_skill_candidates",
                        lambda **kw: {"candidates": [] if state == "empty" else [item]})

    def inspect(dialog):
        table, approve, _ = _review_widgets(dialog)
        if table.rowCount():
            table.selectRow(0)
        assert not approve.isEnabled()
        approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect)
    _entry(window).click()
    assert window.errors == []
    assert not any(name == "gameplay_skill_approve" for name, _ in calls)
    assert library.load().state["revision"] == 0


def test_confirmation_cannot_commit_a_different_candidate(window, review, monkeypatch):
    _, candidate, calls, _, _, library = review

    def confirm(parent, *args):
        table = parent.findChild(QTableWidget, "verifiedSkillCandidates")
        table.clearSelection()
        table.setCurrentCell(-1, -1)
        return QMessageBox.StandardButton.Yes

    def interact(dialog):
        table, approve, _ = _review_widgets(dialog)
        table.selectRow(0)
        approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QMessageBox, "question", confirm)
    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert window.errors
    assert not any(name == "gameplay_skill_approve" for name, _ in calls)
    assert library.load().state["revision"] == 0


def test_blueprint_drift_is_rejected_by_existing_admission_not_repaired_by_ui(window, review, monkeypatch):
    _, candidate, calls, _, _, library = review
    path = Path(candidate["capability_blueprint_path"])
    original = path.read_bytes()

    def confirm(*args):
        path.write_bytes(original + b"\n")
        return QMessageBox.StandardButton.Yes

    def interact(dialog):
        table, approve, _ = _review_widgets(dialog)
        table.selectRow(0)
        approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QMessageBox, "question", confirm)
    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert len([name for name, _ in calls if name == "gameplay_skill_approve"]) == 1
    assert any("CAPABILITY_BLUEPRINT_DRIFT" in message for _, message in window.errors)
    assert library.load().state["revision"] == 0


def test_legacy_body_vocabulary_entry_uses_same_review_surface(window, review, monkeypatch):
    _, _, calls, inbox, host, library = review
    observed, submitted = host.observation_count, len(inbox.requests)
    dialogs = []

    def interact(dialog):
        dialogs.append(dialog.windowTitle())
        if dialog.windowTitle() == "基础动作与蓝图":
            next(button for button in dialog.findChildren(QPushButton)
                 if button.text() == "审核已验证技能…").click()
        else:
            table, _, _ = _review_widgets(dialog)
            assert table.rowCount() == 1
            assert dialog.parent().windowTitle() == dialogs[0]
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    next(button for button in window.dialog.findChildren(QPushButton)
         if button.text() == "管理基础动作与蓝图…").click()
    assert dialogs == ["基础动作与蓝图", "审核已验证的试跑技能"]
    assert window.errors == []
    assert [name for name, _ in calls] == ["gameplay_skill_candidates"]
    assert host.observation_count == observed and len(inbox.requests) == submitted
    assert library.load().state["revision"] == 0


def test_context_revision_change_during_confirmation_requires_new_review(window, observation, review, monkeypatch):
    _, _, calls, _, _, library = review
    store = load_project_context_store(observation.project.manifest_path)

    def confirm(*args):
        state = store.load()
        store.set_selection(
            ROLE_OBSERVATION_BLUEPRINT, state.selections[ROLE_OBSERVATION_BLUEPRINT],
            expected_revision=state.context_revision,
        )
        return QMessageBox.StandardButton.Yes

    def interact(dialog):
        table, approve, _ = _review_widgets(dialog)
        table.selectRow(0)
        approve.click()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QMessageBox, "question", confirm)
    monkeypatch.setattr(QDialog, "exec", interact)
    _entry(window).click()
    assert any("REVIEW_CONTEXT_CHANGED" in message for _, message in window.errors)
    assert not any(name == "gameplay_skill_approve" for name, _ in calls)
    assert library.load().state["revision"] == 0


def test_review_can_reopen_and_normal_entry_fits_narrow_and_wide_windows(window, review, monkeypatch, tmp_path, request):
    _, _, calls, _, _, _ = review

    def inspect(dialog):
        dialog.show()
        QApplication.instance().processEvents()
        table, _, _ = _review_widgets(dialog)
        assert table.rowCount() == 1
        assert table.isVisible() and table.viewport().width() > 200
        assert dialog.grab().save(str(tmp_path / "skill_review.png"))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect)
    app = QApplication.instance()
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        previous = app.font()
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 9))
            request.addfinalizer(lambda: app.setFont(previous))
            request.addfinalizer(lambda: QFontDatabase.removeApplicationFont(font_id))
    for width, height in ((1100, 760), (1540, 940)):
        window.dialog.resize(width, height)
        app.processEvents()
        entry = _entry(window)
        assert entry.isVisible()
        assert entry.width() >= entry.fontMetrics().horizontalAdvance(entry.text()) + 20
        entry.click()
        app.processEvents()
        assert window.dialog.grab().save(str(tmp_path / f"skill_entry_{width}.png"))
    assert window.errors == []
    assert [name for name, _ in calls] == ["gameplay_skill_candidates"] * 2
