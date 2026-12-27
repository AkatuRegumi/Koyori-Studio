"""C2 first-use blockers: isolated storage/Qt/real worker with HTTP substitutes.

These are transport/product contracts, never real Gemma semantic acceptance.
"""
from copy import deepcopy
import inspect
import time

import pytest

from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError
from automation_studio.resident_conversational_activation import conversation_skill_search_text
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_resident_self_context import bundle, owner_server, NOW
from test_conversation_session_c2 import update, change, candidate, wire_context
from test_conversation_session_product import attach


@pytest.mark.parametrize("scenario", ["学习安排", "周末运动计划"])
def test_eighteen_turn_history_paging_reopen_restart_and_bounded_model(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    def no_hooks(*a, **k):
        raise RuntimeError("isolated Qt: no desktop hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
    app = QApplication.instance() or QApplication([])
    calls = []

    def respond(body):
        c = wire_context(body)["conversation_session"]
        assert any(i["content"] == "不操作电脑" for i in c["interpretations"])
        assert c["budget"]["recent_messages"] <= 8
        assert len(body["messages"]) <= 10
        assert not any("原始第1轮" in m["content"] for m in body["messages"][1:])
        calls.append(body)
        value = candidate(body, answer="只讨论下一步方法和恢复计划。")
        if len(calls) == 1:
            value.pop("session_update")
        elif len(calls) == 3:
            value["session_update"]["unexpected_authority"] = True
        return value

    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        repo = service._sessions
        for n in range(1, 19):
            text = f"{scenario} 原始第{n}轮\n" + "保留换行\n" * 16
            p = repo.begin("local_owner", state["session_id"], state["revision"], f"seed.{n}", text, service._session_owner_id)
            semantic = update(p, mode="UPDATE", focus="NEW", title=scenario, quote=scenario,
                changes=[change("不操作电脑", scenario, kind="PROHIBITION", scope="SESSION")]) if n == 1 else update(p)
            state = repo.finish("local_owner", state["session_id"], p["revision"], f"seed.{n}", status="SUCCEEDED",
                answer=f"原始回复{n}", update=semantic)
        sid = state["session_id"]
        before = repo._file("local_owner").path.read_bytes()
        assert len(repo.history_page(state)["messages"]) == 32
        assert repo.history_page(state)["next_before_sequence"] == 3
        assert repo._file("local_owner").path.read_bytes() == before
        actual_client = control.ResidentLocalControlClient
        for phase in range(3):
            if phase:
                service.close()
                service, _ = connected_service(tmp_path, base)
                service._sessions = ConversationSessionRepository(tmp_path / "sessions")
            service._now_ms = lambda: NOW
            server = owner_server(tmp_path / "control", bundle(), service)
            service._self_state_supplier = server.conversation_self_context
            server.start()
            class Client:
                def __init__(self, *a, **k):
                    self.client = actual_client(tmp_path / "control", timeout_s=5)
                def request(self, operation, payload=None):
                    if operation in {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH,
                                     control.CONTROL_KOYORI_CHAT_SESSION_OPEN, control.CONTROL_KOYORI_CHAT_SESSION_HISTORY}:
                        return self.client.request(operation, payload)
                    return {"ok": True, "result": {}}
            monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
            def drive(app):
                s = inspect.currentframe().f_back.f_locals
                def wait(predicate):
                    deadline = time.monotonic() + 6
                    while not predicate() and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.002)
                    assert predicate()
                ready = lambda: not s["busy"]["value"] and s["session_state"]["ready"]
                wait(ready)
                assert s["session_state"]["session_id"] == sid
                assert f"原始第{3 if phase < 2 else 5}轮" in s["transcript"].toPlainText()
                assert "原始第1轮\n" not in s["transcript"].toPlainText()
                # More than 240 text blocks no longer silently removes page records.
                assert s["transcript"].document().maximumBlockCount() == 0
                s["history_older"].click()
                wait(ready)
                assert "原始第1轮" in s["transcript"].toPlainText()
                assert "原始回复2" in s["transcript"].toPlainText()
                assert not s["history_older"].isEnabled()
                s["history_newer"].click()
                wait(ready)
                assert "原始第18轮" in s["transcript"].toPlainText()
                if phase == 1:
                    s["input_box"].setPlainText("请给出下一步的方法和恢复计划，只讨论。")
                    s["submit"]()
                    wait(ready)
                    assert "模型已回复，但语义更新未保存" in s["session_label"].text()
                    assert s["history_retry"].isEnabled()
                    s["history_older"].click()
                    wait(ready)
                    assert "原始第1轮" in s["transcript"].toPlainText()
                    s["history_latest"].click()
                    wait(ready)
                    s["history_retry"].click()
                    s["submit"]()
                    wait(ready)
                    assert "只讨论下一步方法" in s["transcript"].toPlainText()
                    assert s["history_older"].isEnabled()
                    saved = service._sessions.load("local_owner")
                    assert saved["sequence"] == len(saved["events"]) == 19
                    assert len(saved["events"][-1]["attempts"]) == 1
                    s["input_box"].setPlainText("语义保存失败时也请保留本轮方法。")
                    s["submit"]()
                    wait(ready)
                    assert "模型已回复，但语义更新未保存" in s["session_label"].text()
                    assert "只讨论下一步方法" in s["transcript"].toPlainText()
                    assert "仅本轮回复" in s["transcript"].toPlainText()
                    assert not s["installed_skill_state"]["pending"]
                    assert s["history_retry"].isEnabled()
                elif phase == 2:
                    assert "仅本轮回复" in s["transcript"].toPlainText()
                    assert "C2_FIELDS_INVALID" in s["transcript"].toPlainText()
                s["window"].close()
                return 0
            monkeypatch.setattr(QApplication, "exec", drive)
            try:
                assert ui.run_window(ui._parser().parse_args([]), tmp_path / "ui") == 0
            finally:
                server.close()
        assert len(http.requests) == 3
        service.close()


def test_failed_retry_reuses_one_user_turn_and_fences_newer_state(tmp_path):
    calls = []
    def respond(body):
        calls.append(body)
        value = candidate(body)
        if len(calls) < 3:
            value.pop("session_update")
        return value
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        for n in range(3):
            response = service.chat(user_text="给出恢复方法", session_id=state["session_id"],
                expected_revision=state["revision"], client_turn_id="turn.stable")
            state = service.session_open()
            saved = service._sessions.load("local_owner")
            assert saved["sequence"] == len(saved["events"]) == 1
            assert len(saved["events"][0].get("attempts", [])) == n
            assert response.ok == (n == 2)
        assert len(http.requests) == 3
        with pytest.raises(ConversationSessionError, match="C2_REQUEST_REPLAY"):
            service.chat(user_text="给出恢复方法", session_id=state["session_id"], expected_revision=state["revision"], client_turn_id="turn.stable")
        assert len(http.requests) == 3
        newer = service.chat(user_text="取消旧计划，不要操作", session_id=state["session_id"], expected_revision=state["revision"], client_turn_id="turn.newer")
        before = service._sessions.load("local_owner")
        with pytest.raises(ConversationSessionError, match="C2_RETRY_STALE"):
            service.chat(user_text="取消旧计划，不要操作", session_id=state["session_id"], expected_revision=newer.session["revision"],
                         client_turn_id="turn.newer", retry_request_id=before["events"][0]["request_id"])
        with pytest.raises(ConversationSessionError, match="C2_RETRY_STALE"):
            service.chat(user_text="给出恢复方法", session_id=state["session_id"], expected_revision=newer.session["revision"], client_turn_id="turn.stable")
        assert service._sessions.load("local_owner") == before
        assert len(http.requests) == 4
        service.close()


def test_valid_reply_survives_typed_failure_without_semantic_or_action_effects(tmp_path):
    def respond(body):
        value = candidate(body, answer="可以先列出小步骤，再按时间安排恢复。", intent="ACTION_REQUEST")
        value["session_update"]["unexpected_authority"] = True
        return value
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        response = service.chat(user_text="帮我制定方法", session_id=state["session_id"], expected_revision=state["revision"]).to_dict()
        assert not response["ok"] and response["reply_available"] and not response["session_update_saved"]
        assert response["reason"] == "D4_MODEL_ADVISORY_INVALID" and response["detail"] == "C2_FIELDS_INVALID"
        assert response["conversation_intent"] is None and not conversation_skill_search_text(response)
        saved = service._sessions.load("local_owner")
        assert saved["events"][-1]["assistant_text"] == response["answer"]
        assert saved["events"][-1]["failure_code"] == "C2_FIELDS_INVALID"
        assert not saved["items"] and saved["last_successful_revision"] == 0
        assert service._sessions.project(saved)["recent_messages"] == [{"role":"user", "content":"帮我制定方法"}]
        assert service.session_open()["history_page"]["messages"][-1]["content"] == response["answer"]
        assert len(http.requests) == 1
        service.close()


def test_clarifying_question_with_unchanged_semantics_is_valid(tmp_path):
    with local_models(lambda body: candidate(body, intent="UNCERTAIN", answer="你希望恢复哪项安排？", clarification=True)) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        response = service.chat(user_text="怎么恢复？", session_id=state["session_id"], expected_revision=state["revision"])
        assert response.ok and response.requires_clarification and response.answer
        assert not conversation_skill_search_text(response.to_dict()) and len(http.requests) == 1
        service.close()


def test_legacy_events_read_without_migration_and_capacity_does_not_hide_history(tmp_path, monkeypatch):
    repo = ConversationSessionRepository(tmp_path)
    state = repo.open("owner", owner_id="test")
    pending = repo.begin("owner", state["session_id"], state["revision"], "legacy.request", "旧原文", "test")
    saved = repo.finish("owner", state["session_id"], pending["revision"], "legacy.request", status="FAILED", error_code="D4_MODEL_PROVIDER_TIMEOUT")
    from automation_studio import conversation_session as module
    # Original v0_1 files have neither client IDs nor failure diagnostics.
    saved["events"][-1].pop("client_turn_id")
    saved["events"][-1].pop("failure_code")
    saved["state_hash"] = module.state_hash(saved)
    repo._file("owner")._atomic_write_unlocked(saved)
    original = repo._file("owner").path.read_bytes()
    assert repo.load("owner") == saved
    assert repo._file("owner").path.read_bytes() == original
    monkeypatch.setattr(module, "MAX_CONTEXT_CHARS", 1)
    before = repo._file("owner").path.read_bytes()
    description = repo.describe(saved)
    assert description["available"] and description["context_error"] == "C2_CONTEXT_BUDGET_EXHAUSTED"
    assert description["history_page"]["messages"][0]["content"] == "旧原文"
    assert repo._file("owner").path.read_bytes() == before
    # A failure record must remain writable even when model context cannot fit.
    pending = repo.begin("owner", saved["session_id"], saved["revision"], "retry.request", "旧原文", "test", retry_request_id="legacy.request")
    failed = repo.finish("owner", saved["session_id"], pending["revision"], "retry.request", status="FAILED", error_code="C2_CONTEXT_BUDGET_EXHAUSTED")
    assert failed["sequence"] == 1 and failed["last_successful_revision"] == 0
    assert failed["events"][-1]["failure_code"] == "C2_CONTEXT_BUDGET_EXHAUSTED"


@pytest.mark.parametrize("response,error", [
    ({"done":True,"message":{"content":"{broken"}}, "OLLAMA_RESPONSE_JSON_INVALID"),
    ({"done":True,"done_reason":"length","message":{"content":"{truncated"}}, "OLLAMA_RESPONSE_TRUNCATED"),
    ({"done":True,"message":{"content":""}}, "OLLAMA_RESPONSE_CONTENT_MISSING"),
])
def test_worker_records_distinct_failure_codes_without_private_response(tmp_path, response, error):
    with local_models(response_factory=lambda body:response) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        result = service.chat(user_text="请提供方法", session_id=state["session_id"], expected_revision=state["revision"])
        assert not result.ok and not result.answer and result.reason == error and result.detail == error
        saved = service._sessions.load("local_owner")
        assert saved["events"][-1]["failure_code"] == error
        assert service.health()["last"]["detail_code"] == error
        assert len(http.requests) == 1
        service.close()


def test_reply_survives_semantic_budget_failure_with_prior_constraints_intact(tmp_path, monkeypatch):
    from automation_studio import conversation_session as module
    def respond(body):
        value = candidate(body, answer="先减小步骤，再恢复原定节奏。", intent="ACTION_REQUEST")
        monkeypatch.setattr(module, "MAX_CONTEXT_CHARS", 1)
        return value
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        repo = service._sessions
        p = repo.begin("local_owner", state["session_id"], state["revision"], "seed.request", "只讨论", "owner")
        before = repo.finish("local_owner", state["session_id"], p["revision"], "seed.request", status="SUCCEEDED", answer="收到",
            update=update(p, mode="UPDATE", focus="NEW", title="计划", quote="只讨论",
                changes=[change("禁止操作", "只讨论", kind="PROHIBITION", scope="SESSION")]))
        result = service.chat(user_text="如何恢复安排？", session_id=before["session_id"], expected_revision=before["revision"]).to_dict()
        assert not result["ok"] and result["answer"] and result["reason"] == "C2_CONTEXT_BUDGET_EXHAUSTED"
        assert not result["session_update_saved"] and not conversation_skill_search_text(result)
        after = repo.load("local_owner")
        assert after["items"] == before["items"] and after["last_successful_revision"] == before["last_successful_revision"]
        assert after["events"][-1]["assistant_text"] == result["answer"]
        assert service.session_open()["available"] and service.session_open()["history_page"]["retained_turns"] == 2
        assert len(http.requests) == 1
        service.close()


def test_missing_focus_is_not_reported_as_capacity_exhaustion(tmp_path):
    def respond(body):
        c = wire_context(body)["conversation_session"]
        proposal = update({"session_id":c["session_id"], "revision":c["base_revision"]}, mode="UPDATE",
            changes=[change("计划", "计划", kind="PLAN")])
        return candidate(body, proposal, answer="我们可以先讨论计划。")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        response = service.chat(user_text="讨论计划", session_id=state["session_id"], expected_revision=state["revision"])
        assert not response.ok and response.answer and response.reason == "C2_FOCUS_REQUIRED"
        assert not service._sessions.load("local_owner")["items"]
        assert len(http.requests) == 1
        service.close()
