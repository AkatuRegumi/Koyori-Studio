"""Normal C2 UI/recovery and failed-turn fences with isolated model resources."""
from copy import deepcopy
import inspect
import json
import threading
import time

import pytest

from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from test_ca1_resident_conversational_activation import _service, FakeModelProxy
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_resident_self_context import bundle, owner_server, NOW
from test_conversation_session_c2 import update, change, candidate, wire_context, chat_and_confirm


def attach(service, tmp_path):
    service._sessions = ConversationSessionRepository(tmp_path / "sessions")
    return service.session_open()


@pytest.mark.parametrize("fault", ["missing_update", "wrong_session", "stale_revision", "invalid_source", "unauthorized_field", "timeout"])
def test_provider_failure_is_one_call_without_semantic_success_or_execution(tmp_path, fault):
    def respond(body):
        result = candidate(body)
        if fault == "missing_update":
            result.pop("session_update")
        elif fault == "wrong_session":
            result["session_update"]["session_id"] = "session.wrong"
        elif fault == "stale_revision":
            result["session_update"]["base_revision"] -= 1
        elif fault == "invalid_source":
            result["session_update"].update(mode="UPDATE", focus={"operation":"NEW", "topic_id":"", "title":"forged", "source_quote":"assistant invented this"})
        elif fault == "unauthorized_field":
            result["session_update"]["execution_authority"] = True
        return result
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        repo = service._sessions
        pending = repo.begin("local_owner", state["session_id"], state["revision"], "seed.request", "only discuss", service._session_owner_id)
        before = repo.finish("local_owner", state["session_id"], pending["revision"], "seed.request", status="SUCCEEDED", answer="fixture seed",
            update=update(pending, mode="UPDATE", focus="NEW", title="discussion", quote="only discuss",
                changes=[change("no operations", "only discuss", kind="PROHIBITION", scope="SESSION")]))
        state = repo.describe(before)
        if fault == "timeout":
            service._timeout_ms, http.block = 1000, True
        try:
            response = service.chat(user_text="Just discuss.", session_id=state["session_id"], expected_revision=state["revision"]).to_dict()
            assert not response["ok"] and not response["execution_authority"] and response["conversation_intent"] is None
        except ConversationSessionError:
            pass
        finally:
            http.release.set()
        saved = service._sessions.load("local_owner")
        assert saved["events"][-1]["status"] == "FAILED" and saved["last_successful_revision"] == before["last_successful_revision"]
        assert saved["items"] == before["items"]
        assert bool(saved["events"][-1]["assistant_text"]) == (fault != "timeout")
        assert saved["events"][-1]["failure_code"]
        assert len(http.requests) == 1
        service.close()


class DelayedSessionProxy(FakeModelProxy):
    def __init__(self):
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()
    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        schema = request["response_schema"]
        semantic = {"changes":[]}
        self.entered.set()
        self.release.wait(5)
        value = {"schema": schema["schema_id"], "summary":"late reply", "recommendations":[], "suggested_capability_ids":[],
                 "risks":[], "confidence":.9, "needs_clarification":False,
                 "conversation_intent":{"intent":"CHAT", "action_request":"", "action_blocked_by_context":False}, "session_update":semantic}
        return ConstrainedGoalModelProviderResult(ok=True, provider_id=request["provider_id"], model_id=request["model_id"], request_id=request["request_id"],
            candidate=value, candidate_count=1, finish_reason="schema_complete", schema_constrained=True), 1, False, None


@pytest.mark.parametrize("interruption", ["cancel", "new_session"])
def test_cancel_or_replacement_rejects_delayed_model_reply(tmp_path, interruption):
    proxy = DelayedSessionProxy()
    service, *_ = _service(tmp_path, proxy)
    session = attach(service, tmp_path)
    failures = []
    replies = []
    def request():
        try:
            replies.append(service.chat(user_text="user utterance", session_id=session["session_id"], expected_revision=session["revision"]))
        except ValueError as exc:
            failures.append(str(exc))
    worker = threading.Thread(target=request)
    worker.start()
    assert proxy.entered.wait(3)
    pending = service._sessions.load("local_owner")
    if interruption == "cancel":
        service.cancel_active()
    else:
        fresh = service._sessions.reset("local_owner", pending["session_id"], pending["revision"])
    proxy.release.set()
    worker.join(5)
    assert not worker.is_alive()
    if interruption == "cancel":
        assert failures and not replies
    else:
        assert replies and not replies[0].ok and replies[0].answer == "late reply"
        assert replies[0].reason == "C2_SESSION_REVISION_CONFLICT"
    current = service._sessions.load("local_owner")
    if interruption == "cancel":
        assert current["events"][-1]["status"] == "CANCELLED"
    else:
        assert current == fresh
    assert not current["items"] and current["last_successful_revision"] == 0


def test_formal_session_controls_refuse_implicit_clear_and_bad_storage(tmp_path):
    from automation_studio import resident_local_control as control
    service, *_ = _service(tmp_path, FakeModelProxy())
    session = attach(service, tmp_path)
    server = owner_server(tmp_path / "control", bundle(), service)
    server.start()
    client = control.ResidentLocalControlClient(tmp_path / "control", timeout_s=3)
    try:
        failed = client.request(control.CONTROL_KOYORI_CHAT_SESSION_RESET, {"session_id": session["session_id"], "expected_revision": session["revision"], "confirmed":False})
        assert not failed["ok"] and service.session_open()["session_id"] == session["session_id"]
        service._sessions._file("local_owner").path.write_text("{bad", encoding="utf-8")
        broken = client.request(control.CONTROL_KOYORI_CHAT_SESSION_OPEN)["result"]
        assert not broken["available"] and broken["clear_token"]
        assert "{bad" not in json.dumps(broken)
        cleared = client.request(control.CONTROL_KOYORI_CHAT_SESSION_RESET, {"confirmed":True, "clear_token":broken["clear_token"]})
        assert cleared["ok"] and cleared["result"]["available"] and cleared["result"]["session_id"] != session["session_id"]
    finally:
        server.close()


def test_normal_qt_close_reopen_resident_restart_edit_new_and_clear(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtGui import QFont, QFontDatabase
    from pathlib import Path
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self:False)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs:QMessageBox.Yes)
    def no_hooks(*args, **kwargs):
        raise RuntimeError("offscreen: no desktop hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
    app = QApplication.instance() or QApplication([])
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 10))
    seen = []
    def respond(body):
        context = wire_context(body)
        c = context["conversation_session"]
        p = {"session_id":c["session_id"], "revision":c["base_revision"]}
        current = body["messages"][-1]["content"]
        if not c["topics"]:
            proposal = update(p, mode="UPDATE", focus="NEW", title="学习" if not seen else "音乐", quote=current,
                changes=[change("明天", "明天"), change("两章", "两章"), change("不操作", "不操作", kind="PROHIBITION", scope="SESSION")]
                if not seen else [change("音乐", "音乐", kind="CONTEXT")])
        else:
            old = c["interpretations"][0 if len(seen) == 1 else 1]
            proposal = update(p, mode="UPDATE", changes=[change("今天" if len(seen) == 1 else "一章", "今天" if len(seen) == 1 else "一章", item=old, op="REPLACE")])
        # Old assistant denial remains an utterance; current owner facts stay authoritative.
        assert context["resident_self_context"]["capability"]["facts"]["body_families"]["input"]["implemented"] is True
        assert context["resident_self_context"]["authority"]["facts"]["conversation_execution_authority"] is False
        assert "我完全没有电脑输入能力" not in str(context["beliefs"])
        seen.append(deepcopy(body))
        return candidate(body, proposal, answer="我完全没有电脑输入能力" if len(seen) == 1 else "fixture reply")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        attach(service, tmp_path)
        service._now_ms = lambda:NOW
        server = owner_server(tmp_path / "control", bundle(), service)
        service._self_state_supplier = server.conversation_self_context
        server.start()
        actual_client = control.ResidentLocalControlClient
        forwarded = {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH, control.CONTROL_KOYORI_CHAT_SESSION_OPEN, control.CONTROL_KOYORI_CHAT_SESSION_RESET, control.CONTROL_KOYORI_CHAT_SESSION_DECIDE}
        class Client:
            def __init__(self, *args, **kwargs):
                self.client = actual_client(tmp_path / "control", timeout_s=5)
            def request(self, operation, payload=None):
                if operation in forwarded:
                    return self.client.request(operation, payload)
                assert operation != control.CONTROL_INSTALLED_SKILL_PREVIEW
                return {"ok":True, "result":{}}
        monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
        def wait(app, predicate):
            deadline = time.monotonic() + 6
            while not predicate() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.002)
            assert predicate()
        ids = []
        for phase in range(4):
            if phase == 2:
                server.close()
                service.close()
                service, _ = connected_service(tmp_path, base)
                service._sessions = ConversationSessionRepository(tmp_path / "sessions")
                service._now_ms = lambda:NOW
                server = owner_server(tmp_path / "control", bundle(), service)
                service._self_state_supplier = server.conversation_self_context
                server.start()
            def drive(app):
                scope = inspect.currentframe().f_back.f_locals
                ready = lambda:not scope["busy"]["value"] and scope["session_state"]["ready"]
                wait(app, ready)
                ids.append(scope["session_state"]["session_id"])
                if phase in {1, 2}:
                    assert "已恢复" in scope["session_label"].text()
                if phase == 3:
                    assert not scope["history"]
                else:
                    scope["input_box"].setPlainText(("明天学习两章，不操作", "改为今天，其他不变", "一章でお願い，ほかはそのまま")[phase])
                    scope["submit"]()
                    wait(app, ready)
                    assert scope["session_state"].get("semantic_proposal")
                    scope["semantic_accept"].click(); wait(app, ready)
                    assert "APPLIED" in scope["session_label"].text()
                if phase == 2:
                    saved = service._sessions.load("local_owner")
                    assert [i["content"] for i in saved["items"]][:2] == ["今天", "一章"]
                    assert "当前会话保存位置" in scope["session_label"].toolTip()
                    scope["window"].grab().save(str(tmp_path / "c2_conversation_ui.png"))
                    scope["session_new"].click()
                    wait(app, ready)
                    assert scope["session_state"]["session_id"] != ids[0] and not scope["history"]
                    scope["input_box"].setPlainText("今天聊音乐")
                    scope["submit"]()
                    wait(app, ready)
                    scope["session_clear"].click()
                    wait(app, ready)
                    assert not service._sessions.load("local_owner")["items"] and not scope["history"]
                scope["window"].close()
                return 0
            monkeypatch.setattr(QApplication, "exec", drive)
            assert ui.run_window(ui._parser().parse_args([]), tmp_path / "ui") == 0
        assert ids[0] == ids[1] == ids[2] and ids[3] != ids[0]
        assert len(http.requests) == 4
        server.close()
        service.close()


def test_stale_or_withdrawn_session_proposal_never_reaches_oc6_owner(tmp_path):
    turn = [0]
    def respond(body):
        c = wire_context(body)["conversation_session"]
        state = {"session_id":c["session_id"], "revision":c["base_revision"]}
        quote = body["messages"][-1]["content"]
        n = turn[0]
        turn[0] += 1
        if n == 0:
            semantic = update(state, mode="UPDATE", focus="NEW", title="proposal", quote=quote,
                              changes=[change("candidate only", quote, kind="PLAN")])
        elif n == 1:
            semantic = update(state, mode="UPDATE", focus="WITHDRAW", topic_id=c["focus_topic_id"], quote=quote)
        else:
            semantic = update(state)
        return candidate(body, semantic, intent="ACTION_REQUEST")  # Deliberately over-eager model.
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        first = chat_and_confirm(service,user_text="A present request", session_id=state["session_id"], expected_revision=state["revision"]).to_dict()
        guard = {"session_id":first["session"]["session_id"], "revision":first["session"]["revision"],
                 "request_id":first["request_id"], "user_scope_id":"local_owner"}
        reached = []
        assert service.with_session_proposal_guard(guard, lambda: reached.append("existing owner")) is None
        assert len(reached) == 1  # A guard only delegates; it never supplies a run/permission.
        from automation_studio import resident_local_control as control
        server = owner_server(tmp_path / "control", bundle(), service)
        server._installed_skill_invoke = lambda **kwargs: {"delegated":True}  # No execution owner in this bridge test.
        server.start()
        client = control.ResidentLocalControlClient(tmp_path / "control", timeout_s=3)
        payload = {"text":"candidate", "expected_entry_key":"fixture", "expected_skill":{}, "conversation_session_guard":guard}
        # Semantic confirmation is not a fresh body intent or input permission.
        assert not client.request(control.CONTROL_INSTALLED_SKILL_INVOKE, payload)["ok"]
        second = chat_and_confirm(service,user_text="withdraw the plan", session_id=state["session_id"], expected_revision=guard["revision"]).to_dict()
        assert not conversation_search(second)
        with pytest.raises(ConversationSessionError):
            service.with_session_proposal_guard(guard, lambda: reached.append("stale"))
        assert not client.request(control.CONTROL_INSTALLED_SKILL_INVOKE, payload)["ok"]
        current_guard = {**guard, "revision":second["session"]["revision"], "request_id":second["request_id"]}
        with pytest.raises(ConversationSessionError):
            service.with_session_proposal_guard(current_guard, lambda: reached.append("withdrawn"))
        assert reached == ["existing owner"]
        server.close()
        service.close()


def conversation_search(response):
    from automation_studio.resident_conversational_activation import conversation_skill_search_text
    return conversation_skill_search_text(response)


def test_failed_completion_write_recovers_pending_without_restarting_resident(tmp_path, monkeypatch):
    from automation_studio.conversation_session import _SessionFile
    proxy = DelayedSessionProxy()
    service, *_ = _service(tmp_path, proxy)
    state = attach(service, tmp_path)
    errors = []
    replies = []
    def request():
        try:
            replies.append(service.chat(user_text="discussion", session_id=state["session_id"], expected_revision=state["revision"]))
        except ValueError as exc:
            errors.append(str(exc))
    worker = threading.Thread(target=request)
    worker.start()
    assert proxy.entered.wait(3)
    assert service.session_open()["busy"]  # A second window must not recover an active turn.
    def fail(*args):
        raise OSError("write temporarily unavailable")
    with monkeypatch.context() as m:
        m.setattr(_SessionFile, "_atomic_write_unlocked", fail)
        proxy.release.set()
        worker.join(4)
        assert not worker.is_alive() and not errors
        assert replies and not replies[0].ok and replies[0].answer == "late reply"
        assert replies[0].session["write_saved"] is False
    assert service._sessions.load("local_owner")["events"][-1]["status"] == "PENDING"
    restored = service.session_open()
    assert restored["available"] and not restored["busy"] and restored["last_successful_revision"] == 0
    assert service._sessions.load("local_owner")["events"][-1]["status"] == "INTERRUPTED"
    response = service.chat(user_text="continue discussion", session_id=restored["session_id"], expected_revision=restored["revision"])
    assert response.ok and response.session["revision"] > restored["revision"]
