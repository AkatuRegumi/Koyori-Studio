from dataclasses import replace
from time import time
from types import SimpleNamespace

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu
import pytest

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.learned_capability_composition import (
    _input_gaps, draft_capability_plan, prepare_composed_blueprint, propose_capability_plan,
)
from tests.test_home_blueprint_review_and_capability_library_ui import drive_home
from tests.test_koyori_companion_ui_qt import app, make_host
from tests.test_wave3_learned_capability_composition import reviewed_indicator_pair


def test_exact_plan_preview_home_review_and_scalar_validation(tmp_path, reviewed_indicator_pair, drive_home, monkeypatch):
    pair = reviewed_indicator_pair
    repo = pair.repository
    entries = repo.synchronize(persist=False)["entries"]
    cues = [next(e["display_name"] for e in entries if e["capability_id"] == cid) for cid, rev in pair.identities]
    prompt = f"先{cues[0]}两次等待20毫秒，然后{cues[1]}"
    draft = draft_capability_plan(prompt, repo)
    assert draft["ready"], draft
    assert [(s["capability_id"], s["revision"]) for s in draft["steps"]] == pair.identities
    assert draft["steps"][0]["repeat_count"] == 2 and draft["steps"][0]["wait_ms"] == 20
    mcp = pair.gateway.koyori_draft_capability_plan(prompt)
    assert mcp["ready"] and mcp["steps"][1]["revision"] == pair.identities[1][1]
    missing = draft_capability_plan(prompt + "，然后尚未学习的事", repo)
    assert not missing["ready"] and "capability_id" not in missing["steps"][-1]
    target = tmp_path / "draft.blueprint_v2.json"
    state, drive = drive_home
    store = BlueprintPatchProposalStore(state)
    with pytest.raises(ValueError, match="待补"):
        propose_capability_plan(target, missing, repo, store)
    for params in ({"repeat_count": 11}, {"wait_ms": -1}, {"repeat_count": True}, {"inputs": {"hwnd": 1}}):
        with pytest.raises(ValueError, match="COMPOSED_"):
            prepare_composed_blueprint(target, pair.identities, "", repo, step_parameters=[params, {}])
    assert not store.count_pending()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), ""))

    def preview(home):
        panel = home.companion_host.panel
        try:
            panel.chat_input.setText(prompt + "，然后未知步骤")
            panel.plan_preview.click()
            assert panel.plan_review.isHidden() and "尚未学会" in panel.capability_details.text()
            panel.chat_input.setText(prompt)
            panel.plan_preview.click()
            assert not panel.plan_review.isHidden() and not panel.chat_busy
            assert not store.count_pending() and not target.exists()
            panel.plan_review.click()
            assert store.count_pending() == 1, panel.capability_status.text()
        finally:
            home.companion_host.close()
    drive(preview)
    assert not target.exists()
    record, = store.list_pending()
    assert record["source"] == "home:plan" and not any(s["verified"] for s in record["step_evidence"])
    store.mark_status(record["proposal_id"], "applied")
    project = load_blueprint_v2(target)
    assert len(project.subblueprint_instances) == 3
    assert project.node_map()["step_wait_1"].params["seconds"] == .02
    assert project.node_map()["step_wait_2"].params["seconds"] == .02


def test_scalar_ports_require_declared_type_and_value():
    port = SimpleNamespace(port_id="count", port_type="int", edge_kind="data", multiple=False, required=True)
    manifest = SimpleNamespace(typed_inputs=[port])
    assert _input_gaps(manifest, {}) == ["count"]
    assert not _input_gaps(manifest, {"count": 2})
    for invalid in (False, [], 1.5, 10**9):
        with pytest.raises(ValueError):
            _input_gaps(manifest, {"count": invalid})


def test_late_companion_update_after_tray_disposal(make_host, app):
    from PySide6.QtCore import QEvent

    host = make_host(visible=False)
    menu = QMenu()
    host.attach_tray_menu(menu)
    menu.deleteLater()
    app.sendPostedEvents(menu, QEvent.DeferredDelete)
    host._render_state(host.service.snapshot())


def test_focus_shortcuts_and_verified_reminder_handoff(tmp_path, make_host, app):
    service = KoyoriCompanionService(KoyoriCompanionSettings(
        proactive_checkin_enabled=True, pet_enabled=True, chat_backend="local_openai_http",
    ), base_dir=tmp_path)
    host = make_host(service)
    tray = QMenu()
    host.attach_tray_menu(tray)
    host.panel.focus_mode.click()
    assert service.settings.focus_mode and KoyoriCompanionSettings.load(tmp_path).focus_mode
    service._last_chat_at = 0
    assert not service.proactive_checkin_due() and not service.proactive_checkin().ok
    before = service.snapshot().bubble_text
    for event in ("run_started", "patch_received", "run_completed"):
        service.notify_workbench_event(event, {})
        assert service.snapshot().bubble_text == before
    service.notify_workbench_event("run_failed", {"name": "测试"})
    assert service.snapshot().emotion == "alert" and "测试" in service.snapshot().bubble_text
    service.reminders.add_reminder("喝水", trigger_at_ts=time() - 1)
    assert service.tick_reminders() and "喝水" in service.snapshot().bubble_text
    tray.aboutToShow.emit()
    focus = next(action for action in tray.actions() if "专注陪画" in action.text())
    assert focus.isChecked()
    focus.trigger()
    assert not service.settings.focus_mode and not host.panel.focus_mode.isChecked()
    service.reminders.add_reminder("休息手腕", trigger_at_ts=time() - 1)
    service.reminders.add_reminder("看看远处", trigger_at_ts=time() + 90)
    facts = {"cleanup_complete": True, "terminal_input_release_confirmed": True, "effect_state": "VERIFIED",
             "task_progress": {"target_rounds": 2, "verified_rounds": 2, "completed_rounds": 2,
                               "overall_verdict": "achieved", "stages": []}}
    service.notify_workbench_event("run_completed", facts)
    assert "休息手腕" in service.snapshot().bubble_text and not service.tick_reminders()
    service.notify_workbench_event("run_completed", facts)
    assert "看看远处" in service.snapshot().bubble_text and len(service.reminders.list_reminders()) == 1


def test_partner_review_preserves_manual_sections_and_needs_explicit_merge(tmp_path, make_host, monkeypatch):
    host = make_host()
    store = host.service.partner_memory
    raw = "# 手写\n保留这里\n- 喜欢水彩\n- 喜欢水彩\n- 不喜欢水彩\n## 日常\n- 已过期的草稿\n~~~\n- 喜欢水彩\n~~~\n"
    store.write_text(raw)
    host.panel._refresh_memory_entries()
    drafts = store.review_drafts()
    assert [item[0] for item in drafts] == ["重复", "偏好可能冲突", "可能已过时"]
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    host.panel.review_notes.click()
    assert store.read_text() == raw
    answers = iter([0, 2])
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][next(answers)], True))
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *args: ("喜欢画水彩", True))
    host.panel.review_notes.click()
    assert store.read_text() == raw.replace("- 喜欢水彩\n- 喜欢水彩", "- 喜欢画水彩")
    with pytest.raises(ValueError, match="条目已变化"):
        store.update_entry(drafts[0][2], "旧草稿", merge_from=drafts[0][1])


def test_long_stream_clause_and_new_reply_after_interruption(tmp_path, monkeypatch):
    from automation_studio import koyori_companion_service as service_module
    service = KoyoriCompanionService(KoyoriCompanionSettings(tts_enabled=True), base_dir=tmp_path)
    spoken = []
    def start(expression):
        spoken.append(expression.text)
        return SimpleNamespace(wait=lambda timeout: True, succeeded=lambda: True)
    monkeypatch.setattr(service.speech.provider, "start", start)
    clause = "先检查一下画面上已经完成的这几个步骤和对应的效果验证，"
    def packets(*args, **kwargs):
        yield {"message": {"content": clause}}
        yield {"message": {"content": "接下来看看下一轮。"}, "done": True}
    monkeypatch.setattr(service_module, "stream_local_companion_json", packets)
    try:
        service._stream_ollama_reply("", {}, None)
        from tests.test_koyori_companion_foundation import _until
        _until(lambda: len(spoken) == 2)
        assert spoken == [clause, "接下来看看下一轮。"]
        service.apply_settings(replace(service.settings, tts_sentence_pause_ms=800))
        spoken.clear()
        service._stream_ollama_reply("", {}, None)
        _until(lambda: len(spoken) == 1)
        service.stop_speaking()
        service.express("新的回答。")
        _until(lambda: len(spoken) == 2)
        assert spoken == [clause, "新的回答。"]
    finally:
        service.close()
