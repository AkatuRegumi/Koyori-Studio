"""Offscreen coverage for the Home capability lifecycle entry points."""
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSystemTrayIcon

from automation_studio import koyori_desktop_shell
from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore, preview_new_blueprint
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, save_blueprint_v2,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.learned_behavior_library import (
    LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryQuery, create_default_learned_capability_registry_repository,
)
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.ui_qt.dialogs.home_blueprint_proposals_dialog import HomeBlueprintProposalsDialog
from automation_studio.ui_qt.dialogs.home_capability_library_dialog import HomeCapabilityLibraryDialog
from automation_studio.ui_qt.widgets.blueprint_patch_review import show_blueprint_patch_diff
from automation_studio.ui_qt.widgets.template_preview_strip import TemplatePreviewStrip
from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
from tests.test_blueprint_debug_navigation import app
from tests.test_v4_418_0_ic5_learned_capability_dependency_portability_closure import (
    _add_model_dependency, _direct_admission, _fixture,
)


def test_companion_typed_and_voice_cues_present_exact_approval_card(tmp_path, monkeypatch, app):
    from automation_studio.koyori_companion_service import CompanionAsrResult, CompanionChatResult, KoyoriCompanionService
    from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
    from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
    from tests.test_koyori_companion_ui_qt import _wait

    blueprint, result = _fixture._gt5_verified_blueprint(tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    admission, review = _direct_admission(blueprint, result, library)
    approved = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000).admit(
        admission, review_owner=review,
    )
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(library.root))
    registry = create_default_learned_capability_registry_repository()
    indexed, = registry.synchronize(persist=False)["entries"]
    entry = registry.match_approved_chat_trigger(f"  {indexed['display_name'].upper()}  ")
    assert entry is not None and not registry.path.exists()
    asset = Path(approved["library_blueprint_path"])
    requests, chat, events = [], [], []
    terminal_state = "SUCCEEDED"
    service = KoyoriCompanionService(
        KoyoriCompanionSettings(asr_enabled=True, asr_auto_send=True), base_dir=tmp_path / "companion",
    )
    monkeypatch.setattr(service, "chat", lambda text, **kwargs: chat.append(text) or CompanionChatResult(True, "收到"))
    monkeypatch.setattr(service, "notify_workbench_event", lambda kind, payload: events.append((kind, payload["blueprint_name"])))

    def submit(**request):
        requests.append(request)
        return {"accepted": True, "run_id": f"run_companion_{len(requests)}"}

    def snapshot(*, run_id):
        return {"found": True, "run": {"run_id": run_id, "lifecycle_state": terminal_state, "started_at": "test"}}

    host = KoyoriCompanionHost(service=service, capability_submit=submit, capability_run_snapshot=snapshot)
    host.inbox_timer.stop()
    panel = host.panel
    try:
        panel.chat_input.setText(f"不运行 {entry.display_name}")
        panel.chat_button.click()
        _wait(app, lambda: not panel.chat_busy)
        assert panel.capability_card.isHidden()

        panel.chat_input.setText(entry.display_name)
        panel.chat_button.click()
        _wait(app, lambda: not panel.chat_busy)
        assert not panel.capability_card.isHidden() and entry.revision[:12] in panel.capability_details.text()
        assert chat[-1] == entry.display_name and requests == []
        panel.capability_ignore.click()
        assert panel.capability_card.isHidden() and requests == []

        panel._ptt_source = panel
        panel._asr_ready(CompanionAsrResult(True, entry.display_name))
        _wait(app, lambda: not panel.chat_busy)
        assert not panel.capability_card.isHidden() and chat[-1] == entry.display_name
        monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Cancel)
        panel.capability_live.click()
        assert requests == [] and not panel.capability_card.isHidden()
        panel.capability_trial.click()
        assert panel.capability_card.isHidden()
        assert requests == [{"project_path": asset, "approved_real_input": False}]
        host.poll_inbox()
        assert events == [("run_started", entry.display_name), ("run_completed", entry.display_name)]

        assert panel.submit_chat(entry.display_name, cloud_consent=False)
        _wait(app, lambda: not panel.chat_busy)
        monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Ok)
        panel.capability_live.click()
        assert requests[-1] == {"project_path": asset, "approved_real_input": True}
        terminal_state = "FAILED"
        host.poll_inbox()
        assert events[-2:] == [("run_started", entry.display_name), ("run_failed", entry.display_name)]
        assert "运行失败" in panel.capability_status.text()
    finally:
        host.close()
        panel.close()


@pytest.fixture
def drive_home(app, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda _self: {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *_args: None)
    state_dir = tmp_path / "state"

    def drive(exercise):
        initial = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet(), app.palette()
        trays = set(app.findChildren(QSystemTrayIcon))
        homes = []

        def run(_app):
            home = next(widget for widget in app.topLevelWidgets()
                        if type(widget).__name__ == "ShellWindow" and widget.isVisible())
            homes.append(home)
            home.home_nav_buttons["system"].click()
            exercise(home)
            return 0

        monkeypatch.setattr(QApplication, "exec", run)
        args = koyori_desktop_shell.build_parser().parse_args([
            "--project-root", str(tmp_path), "--state-dir", str(state_dir), "--no-autostart-resident",
        ])
        try:
            assert koyori_desktop_shell.run_desktop_shell(args) == 0
        finally:
            for home in homes:
                home._status_refresh_lifetime.close()
                home.hide()
                home.deleteLater()
            for tray in set(app.findChildren(QSystemTrayIcon)) - trays:
                tray.hide()
                tray.deleteLater()
            app.processEvents()
            app.setApplicationName(initial[0])
            app.setApplicationVersion(initial[1])
            app.setQuitOnLastWindowClosed(initial[2])
            app.setStyleSheet(initial[3])
            app.setPalette(initial[4])

    return state_dir, drive


def _blueprint(name):
    return BlueprintV2Project(name=name, entry_node="start", nodes=[
        BlueprintV2Node("start", "core.start"), BlueprintV2Node("done", "core.log"),
    ], edges=[BlueprintV2Edge("finish", "exec", "start", "success", "done", "exec_in")])


def _enqueue_blueprint(store, target, index):
    relative = f"replay_templates/{index:032x}_001.png"
    project = _blueprint(target.stem)
    project.resources.append(BlueprintV2Resource("template", "template_image", value={"path": relative, "threshold": .95}))
    project.nodes.append(BlueprintV2Node("template", "resource.template_image", params={"resource_id": "template"}))
    png = BytesIO()
    Image.new("RGB", (2, 2), "red").save(png, format="PNG")
    draft = preview_new_blueprint(project.to_dict(), source_path=target)
    evidence = {"step": 1, "action": "click", "verified": index == 1}
    if evidence["verified"]:
        evidence.update(run_id="run_reviewed", frame_id="recorded.frame.1", terminal_input_release_confirmed=True)
    record = store.create_proposal(
        target, [], draft, title=target.stem, reason="等待并识别控件", source="external_agent",
        proposal_kind="new_blueprint", step_evidence=[evidence], template_assets={relative: png.getvalue()},
    )
    return record["proposal_id"], target.parent / relative


def test_home_review_saves_templates_rejects_and_hands_off_patch(tmp_path, monkeypatch, app, drive_home):
    state_dir, drive = drive_home
    store = BlueprintPatchProposalStore(state_dir)
    folder = tmp_path / "examples"
    folder.mkdir()
    saved, refused, occupied, existing = (
        folder / f"{name}.blueprint_v2.json" for name in ("new", "refused", "occupied", "existing")
    )
    saved_id, template = _enqueue_blueprint(store, saved, 1)
    refused_id, refused_template = _enqueue_blueprint(store, refused, 2)
    occupied_id, occupied_template = _enqueue_blueprint(store, occupied, 3)
    occupied.write_bytes(b"existing user data")
    save_blueprint_v2(_blueprint("Existing"), existing)
    original = existing.read_bytes()
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=state_dir)
    base = gateway.koyori_read_blueprint(str(existing))["base_sha256"]
    patch = gateway.koyori_propose_blueprint_patch(str(existing), base, [
        {"op": "update_node_params", "node_id": "done", "params": {"message": "new message"}},
    ], title="编辑已有蓝图")
    gateway.close()
    assert patch["ok"]
    launched, warnings = [], []
    monkeypatch.setattr(KoyoriDesktopShellController, "launch_blueprint_studio", lambda _self, path: launched.append(path))
    monkeypatch.setattr(QMessageBox, "warning", lambda _parent, _title, text: warnings.append(text))

    def review(dialog):
        from PySide6.QtWidgets import QLabel, QToolButton

        def select(title):
            item = next(dialog.proposals.item(i) for i in range(dialog.proposals.count())
                        if title in dialog.proposals.item(i).text())
            dialog.proposals.setCurrentItem(item)

        def open_diff():
            dialog.review_button.click()
            return next(child for child in dialog.findChildren(QDialog) if child.isVisible())

        def button(parent, label):
            return next(btn for btn in parent.findChildren(QPushButton) if btn.text() == label)

        assert dialog.proposals.count() == 4 and not template.parent.exists()
        select("new.blueprint_v2")
        diff = open_diff()
        summary = diff.findChild(QPlainTextEdit).toPlainText()
        assert str(saved) in summary and "等待并识别控件" in summary and "external_agent" in summary
        assert "run_reviewed" in summary and "recorded.frame.1" in summary and "随蓝图保存 1 张模板" in summary
        strip = diff.findChild(TemplatePreviewStrip)
        thumbnail, = strip.findChildren(QToolButton)
        assert strip.isVisible() and "2×2" in thumbnail.text() and not thumbnail.icon().isNull()
        thumbnail.click()
        enlarged = next(child for child in strip.findChildren(QDialog) if child.isVisible())
        image = next(label.pixmap() for label in enlarged.findChildren(QLabel) if not label.pixmap().isNull())
        assert image.width() > 100 and image.toImage().pixelColor(0, 0).red() == 255
        enlarged.close()
        assert not template.exists()

        tampered = store.get_proposal(saved_id)
        data = next(iter(tampered["template_assets"].values()))
        tampered["template_assets"] = {"../escaped.png": data}
        rejected_preview = show_blueprint_patch_diff(dialog, tampered)
        assert rejected_preview.findChild(TemplatePreviewStrip).isHidden()
        assert "NEW_BLUEPRINT_TEMPLATE_PATH_INVALID" in rejected_preview.findChild(QPlainTextEdit).toPlainText()
        rejected_preview.close()
        assert not (folder.parent / "escaped.png").exists()
        button(diff, "确认保存新蓝图").click()
        assert saved.is_file() and template.is_file() and not guard_blueprint_file(saved).issues
        assert store.get_proposal(saved_id)["status"] == "applied" and not launched
        button(dialog.saved_actions, "复制路径").click()
        assert app.clipboard().text() == str(saved)

        select("refused.blueprint_v2")
        diff = open_diff()
        assert "作者提议" in diff.findChild(QPlainTextEdit).toPlainText()
        button(diff, "拒绝").click()
        assert store.get_proposal(refused_id)["status"] == "rejected"
        assert not refused.exists() and not refused_template.exists()

        select("occupied.blueprint_v2")
        diff = open_diff()
        button(diff, "确认保存新蓝图").click()
        assert warnings == ["NEW_BLUEPRINT_TARGET_EXISTS_OR_CHANGED"]
        assert store.get_proposal(occupied_id)["status"] == "pending"
        assert occupied.read_bytes() == b"existing user data" and not occupied_template.exists()
        diff.close()

        select("编辑已有蓝图")
        diff = open_diff()
        assert "new message" in diff.findChild(QPlainTextEdit).toPlainText()
        assert all(btn.text() != "应用到当前画布" for btn in diff.findChildren(QPushButton))
        diff.close()
        dialog.handoff_button.click()
        assert launched == [existing] and existing.read_bytes() == original
        assert store.get_proposal(patch["proposal_id"])["status"] == "pending"
        dialog.reject_button.click()
        assert store.get_proposal(patch["proposal_id"])["status"] == "rejected"

    monkeypatch.setattr(HomeBlueprintProposalsDialog, "exec", review)

    def exercise(home):
        button = home.findChild(QPushButton, "KoyoriHomeBlueprintProposalsButton")
        assert button.isVisible() and "（4）" in button.text()
        button.click()
        assert "（1）" in button.text()

    drive(exercise)


def test_home_capability_library_details_trial_and_exact_revocation(tmp_path, monkeypatch, app, drive_home):
    _, drive = drive_home
    blueprint, result = _fixture._gt5_verified_blueprint(tmp_path)
    _add_model_dependency(blueprint)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    admission, review = _direct_admission(blueprint, result, library)
    admitted = ReviewedLearnedCapabilityAdmissionService(library_repository=library, now_ms=lambda: 2000).admit(
        admission, review_owner=review,
    )
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(library.root))
    registry = create_default_learned_capability_registry_repository()
    query = LearnedCapabilityRegistryQuery.create("home.lifecycle")
    entry = registry.query(query).matches[0].entry
    asset = Path(admitted["library_blueprint_path"])
    content = asset.read_bytes()
    trials = []

    def submit(_self, **request):
        trials.append(request)
        return {"accepted": True, "run_id": "run_ui_trial"}

    def memory(_self, *, include_strategy_memory):
        assert include_strategy_memory is True
        return {"strategy_memory": {"revision": 12, "episode_count": 8}}

    monkeypatch.setattr(KoyoriDesktopShellController, "submit_saved_blueprint", submit)
    monkeypatch.setattr(KoyoriDesktopShellController, "activity_ledger_status", memory)

    def review_library(dialog):
        assert dialog.entries.count() == 1
        dialog.search.setText("does-not-match")
        assert dialog.entries.count() == 0 and not dialog.revoke_button.isEnabled()
        dialog.search.setText(entry.capability_id)
        assert dialog.entries.count() == 1
        assert dialog.detail_tabs.currentIndex() == 0
        assert entry.revision not in dialog.entries.currentItem().text()
        assert dialog.title_label.text() == entry.display_name
        assert "1 个模型文件" in dialog.dependencies_value.text()
        assert dialog.template_preview.isHidden()
        assert "8 次运行经验" in dialog.memory_value.text()
        details = dialog.details.toPlainText()
        for fact in (entry.display_name, entry.revision, "approved / 已启用", "models/probe.pt", "适用条件",
                     "输入接口", "输出接口", admission["run_ref"], '"episode_count": 8', "不可原地修改"):
            assert fact in details

        expected = library.load().state["revision"]
        with pytest.raises(ValueError, match="LEARNED_BEHAVIOR_LIBRARY_UPDATE_STALE_REVIEW"):
            library.update_presentation(
                capability_id=entry.capability_id, learned_capability_revision=entry.revision,
                expected_content_hash=entry.content_hash, expected_library_revision=expected + 99,
                display_name="过期修订", description="不应生效", human_confirmed=True,
            )
        dialog._apply_presentation("我的自定义技能名", "用于日常一键触发测试")
        assert dialog.title_label.text() == "我的自定义技能名"
        assert dialog.description_label.text() == "用于日常一键触发测试"
        assert "我的自定义技能名" in dialog.entries.currentItem().text()
        snap = library.snapshot(validate_assets=True)
        assert snap["ok"] and snap["entries"][0]["integrity_ok"]
        assert snap["entries"][0]["learned_capability_content_hash"] == entry.content_hash
        assert asset.read_bytes() == content
        synced = registry.query(query, ensure_current=False).matches[0].entry
        assert synced.display_name == "我的自定义技能名" and synced.description == "用于日常一键触发测试"
        assert synced.content_hash == entry.content_hash and synced.revision == entry.revision

        expected = library.load().state["revision"]
        dialog.trial_button.click()
        assert trials == [{"project_path": asset, "approved_real_input": False}]
        assert "run_ui_trial" in dialog.status.text()
        assert dialog.live_button.isEnabled()
        confirmed = False

        def confirm(box):
            assert synced.display_name in box.text() and synced.revision[:12] in box.text()
            assert synced.side_effect_policy in box.text() and "适用范围" in box.text()
            assert box.defaultButton() == box.button(QMessageBox.Cancel)
            return QMessageBox.Ok if confirmed else QMessageBox.Cancel

        monkeypatch.setattr(QMessageBox, "exec", confirm)
        dialog.live_button.click()
        assert len(trials) == 1
        confirmed = True
        model = next(asset.parent.rglob("probe.pt"))
        original = model.read_bytes()
        try:
            model.write_bytes(b"changed since review")
            dialog.live_button.click()
            assert len(trials) == 1 and "DEPENDENCY_CLOSURE_INVALID" in dialog.status.text()
        finally:
            model.write_bytes(original)
        dialog.live_button.click()
        assert trials[-1] == {"project_path": asset, "approved_real_input": True}
        assert len(trials) == 2 and "已提交真实输入" in dialog.status.text()
        home = dialog.parent()
        shortcuts = home.pinned_capabilities
        tray = next(tray for tray in app.findChildren(QSystemTrayIcon) if tray.isVisible())
        menu = tray.contextMenu().findChild(QMenu, "KoyoriTrayPinnedCapabilities")
        dialog.pin_button.click()
        assert dialog.pin_button.text() == "取消置顶" and shortcuts.choices.count() == 1
        assert shortcuts.choices.currentData() == (entry.capability_id, entry.revision)
        dialog.pin_button.click()
        assert shortcuts.isHidden()
        dialog.pin_button.click()
        menu.aboutToShow.emit()
        action, = menu.actions()
        assert synced.display_name in action.text()
        confirmed = False
        action.trigger()
        assert len(trials) == 2
        confirmed = True
        shortcuts.findChild(QPushButton).click()
        assert trials[-1] == {"project_path": asset, "approved_real_input": True}
        assert len(trials) == 3 and "run_ui_trial" in shortcuts.status.text()
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Cancel)
        dialog.revoke_button.click()
        assert library.load().state["revision"] == expected
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Yes)
        dialog.revoke_button.click()
        membership, = library.load().state["entries"]
        assert not membership["enabled"] and membership["revocation"]["learned_capability_revision"] == entry.revision
        assert membership["revocation"]["content_hash"] == entry.content_hash
        assert registry.snapshot(ensure_current=False)["source_library_revision"] == expected + 1
        assert registry.query(query, ensure_current=False).matches == ()
        assert "已撤销" in dialog.entries.currentItem().text() and not dialog.trial_button.isEnabled()
        assert not dialog.live_button.isEnabled()
        assert not dialog.pin_button.isEnabled() and shortcuts.isHidden()
        menu.aboutToShow.emit()
        assert not any(action.isEnabled() for action in menu.actions())
        dialog.status_filter.setCurrentIndex(1)
        assert dialog.entries.count() == 0
        dialog.status_filter.setCurrentIndex(2)
        assert dialog.entries.count() == 1
        dialog.status_filter.setCurrentIndex(0)
        assert asset.read_bytes() == content

    monkeypatch.setattr(HomeCapabilityLibraryDialog, "exec", review_library)
    drive(lambda home: home.findChild(QPushButton, "KoyoriHomeCapabilityLibraryButton").click())
