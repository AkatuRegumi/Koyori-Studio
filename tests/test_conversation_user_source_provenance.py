"""Owner source identity through normal D1/D4/Worker/IPC/Qt; no real Gemma claims."""
from test_conversation_session_c2 import chat_and_confirm
from copy import deepcopy
import inspect
import json
import threading
import time

import pytest

from automation_studio.conversation_session import ConversationSessionRepository, ConversationSessionError, turn_source_ref, SESSION_RESPONSE_SCHEMA
from automation_studio.resident_conversational_activation import conversation_skill_search_text
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_resident_self_context import bundle, owner_server, NOW
from test_conversation_session_c2 import candidate, update, change, wire_context, semantic_action_properties, cognitive_session_context
from test_conversation_session_product import attach
from test_ca1_resident_conversational_activation import _service, FakeModelProxy
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult


def proposal(c, *, mode="UNCHANGED", focus="KEEP", topic_id="", title="", changes=()):
    return {"session_id":c["session_id"], "base_revision":c["base_revision"], "mode":mode,
        "focus":{"operation":focus, "topic_id":topic_id, "title":title,
                 "source_ref":"" if focus == "KEEP" else c["current_turn"]["user_source_ref"]}, "changes":list(changes)}


def item(c, content, *, old=None, kind="CONSTRAINT", scope="TOPIC", operation="ADD", assistant=False):
    return {"operation":operation, "item_id":old["item_id"] if old else "", "expected_version":old["version"] if old else 0,
        "kind":old["kind"] if old else kind, "scope":old["scope"] if old else scope, "content":content,
        "status":"TENTATIVE" if assistant else "MODEL_INTERPRETED",
        "source_ref":c["current_turn"]["assistant_source_ref" if assistant else "user_source_ref"]}


CASES = [
    ("阅读安排", "我想明天读三节，先聊，不操作电脑。", "明天", "三节", "改为今晚读一节，其余不动。", "今晚", "一节",
     "先听讲解", "先做练习", "第二种更适合我，就按它安排。", "取消这个阅读安排。"),
    ("週末の運動", "土曜は四キロ歩く予定です。今は相談だけ、端末は操作しないで。", "土曜", "四キロ", "日曜の二キロにしよう。他はそのまま。", "日曜", "二キロ",
     "川沿いを歩く", "公園を歩く", "二つ目の公園の案を選びます。", "この散歩の計画を取り消します。"),
]


def assert_wire(body):
    c = wire_context(body)["conversation_session"]
    semantic_action_properties(body)
    assert body["messages"][-1]["role"] == "user"
    assert len(c["recent_message_sources"]) == c["budget"]["recent_messages"] <= 8
    assert c["current_turn"]["request_id"] == wire_context(body)["root_request_id"]
    return c


@pytest.mark.parametrize("case", CASES)
def test_owner_sources_create_modify_ask_adopt_withdraw_restart_and_switch(tmp_path, case):
    title, first, old_time, old_count, edit, new_time, new_count, option1, option2, adoption, withdrawal = case
    calls = []
    def respond(body):
        if body["format"]["properties"]["schema"]["enum"][0] != SESSION_RESPONSE_SCHEMA:
            return candidate(body)
        c = assert_wire(body)
        n = len(calls)
        calls.append(deepcopy(c))
        intent = "DISCUSSION"
        if n == 0:
            p = proposal(c, mode="UPDATE", focus="NEW", title=title, changes=[item(c, title, kind="PLAN"),
                item(c, old_time), item(c, old_count), item(c, "discussion only", kind="PROHIBITION", scope="SESSION")])
        elif n == 1:
            p = proposal(c, mode="UPDATE", changes=[item(c, new_time, old=next(i for i in c["interpretations"] if i["content"] == old_time), operation="REPLACE"),
                item(c, new_count, old=next(i for i in c["interpretations"] if i["content"] == old_count), operation="REPLACE")])
        elif n == 3:
            p = proposal(c, mode="UPDATE", changes=[item(c, option1, kind="CONTEXT", assistant=True), item(c, option2, kind="CONTEXT", assistant=True)])
        elif n == 4:
            p = proposal(c, mode="UPDATE", changes=[item(c, option2, kind="PLAN")])
        elif n == 17:
            p = proposal(c, mode="UPDATE", focus="WITHDRAW", topic_id=c["focus_topic_id"])
            intent = "ACTION_REQUEST"  # An over-eager candidate still cannot defeat withdrawal.
        else:
            p = proposal(c)
        return candidate(body, p, answer=f"1. {option1}\n2. {option2}" if n == 3 else "fixture natural reply", intent=intent)
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        sid = state["session_id"]
        refs = []
        texts = [first, edit, "现在决定了什么？这只是询问。", "请给两个可选的方法。", adoption,
                 *[f"无关闲聊 {n}" for n in range(5, 17)], withdrawal, "现在还有待执行的计划吗？"]
        for n, text in enumerate(texts):
            if n == 10:
                before = service._sessions.load("local_owner")
                assert service.select_model(provider_id="provider.ollama.local", model_id="chat.beta:2", confirmed=True)["selected"]
                assert service._sessions.load("local_owner") == before
            if n == 16:
                before = service._sessions.load("local_owner")
                service.close()
                service, _ = connected_service(tmp_path, base)
                service._sessions = ConversationSessionRepository(tmp_path / "sessions")
                assert service.session_open()["session_id"] == sid
                assert service._sessions.load("local_owner") == before
            result = chat_and_confirm(service, user_text=text, session_id=sid, expected_revision=state["revision"]).to_dict()
            assert result["ok"] and not result["execution_authority"] and not result["input_authority"]
            saved = service._sessions.load("local_owner")
            e = saved["events"][-1]
            ref = turn_source_ref(saved, e, "user")
            refs.append(ref)
            receipt = result["session"]["semantic_state"]["last_receipt"]
            assert receipt["user_source_ref"] == ref and receipt["request_id"] == result["request_id"]
            assert receipt["base_revision"] == calls[n]["base_revision"] + (1 if "semantic_decision" in e else 0)
            assert receipt["committed_revision"] == saved["revision"]
            active = [i for i in saved["items"] if i["status"] != "WITHDRAWN"]
            if n == 0:
                assert len(active) == 4 and result["semantic_update_applied"]
                assert {i["source_turn_id"] for i in active} == {ref}
            if n >= 1 and n < 17:
                assert new_time in [i["content"] for i in active] and new_count in [i["content"] for i in active]
                assert old_time not in [i["content"] for i in active] and old_count not in [i["content"] for i in active]
                assert any(i["kind"] == "PROHIBITION" and i["source_turn_id"] == refs[0] for i in active)
            if n == 2:
                assert len(active) == 4 and not result["semantic_update_applied"] and receipt["status"] == "UNCHANGED"
            if n == 3:
                assert all(i["kind"] == "CONTEXT" and i["status"] == "TENTATIVE" for i in active if i["source_role"] == "assistant")
            if n >= 4 and n < 17:
                adopted = next(i for i in active if i["kind"] == "PLAN" and i["content"] == option2)
                assert adopted["source_turn_id"] == refs[4] and adopted["source_role"] == "user"
            if n >= 17:
                assert [i["kind"] for i in active] == ["PROHIBITION"]
                assert not conversation_skill_search_text(result)
                assert not any(i["kind"] == "PLAN" for i in service._sessions.project(saved)["context"]["interpretations"])
            state = result["session"]
        assert len(calls) == 19 and len(set(refs)) == 19
        assert len(http.requests) == 20  # One explicit model-selection probe, no hidden repair loop.
        service.close()


@pytest.mark.parametrize("fault,code,stage", [
    ("legacy_assistant", "C2_ASSISTANT_CONTEXT_CANNOT_BECOME_USER_CONSTRAINT", "SOURCE"),
    ("legacy_quote", "C2_USER_SOURCE_NOT_FOUND", "SOURCE"),
])
def test_old_errors_reproduce_then_owner_reference_commits_same_user_turn(tmp_path, monkeypatch, fault, code, stage):
    monkeypatch.setenv("AUTOMATION_STUDIO_CA1_DIAGNOSTICS", "1")
    refs = []
    user = "新安排：周末步行四公里，先讨论。"
    answer = "周末进行四公里步行，可以先拉伸。"
    def respond(body):
        c = assert_wire(body)
        refs.append(deepcopy(c["current_turn"]))
        if len(refs) == 1:
            old = change("周末进行四公里步行", "周末" if fault == "legacy_assistant" else "周末进行四公里步行",
                         kind="PLAN", source_role="assistant" if fault == "legacy_assistant" else "user")
            p = update({"session_id":c["session_id"], "revision":c["base_revision"]}, mode="UPDATE", focus="NEW", title="步行", quote="新安排", changes=[old])
        else:
            p = proposal(c, mode="UPDATE", focus="NEW", title="步行", changes=[item(c, "周末进行四公里步行", kind="PLAN")])
        return candidate(body, p, answer=answer)
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        failed = chat_and_confirm(service, user_text=user, session_id=state["session_id"], expected_revision=state["revision"], client_turn_id="turn.retry").to_dict()
        assert not failed["ok"] and failed["detail"] == code and failed["failure_stage"] == stage
        prior = service._sessions.load("local_owner")
        assert not prior["items"] and prior["events"][-1]["assistant_text"] == answer
        service.close()
        service, _ = connected_service(tmp_path, base)
        service._sessions = ConversationSessionRepository(tmp_path / "sessions")
        restored = service.session_open()
        assert restored["retry_turn"]["request_id"] == failed["request_id"]
        good = chat_and_confirm(service, user_text=user, session_id=restored["session_id"], expected_revision=restored["revision"],
            client_turn_id=restored["retry_turn"]["client_turn_id"], retry_request_id=failed["request_id"]).to_dict()
        assert good["ok"] and good["semantic_update_applied"]
        assert refs[0]["user_source_ref"] == refs[1]["user_source_ref"]
        assert refs[0]["assistant_source_ref"] != refs[1]["assistant_source_ref"]
        saved = service._sessions.load("local_owner")
        assert saved["sequence"] == len(saved["events"]) == 1
        assert saved["items"][0]["source_turn_id"] == refs[0]["user_source_ref"]
        assert saved["items"][0]["source_role"] == "user"
        page = service.session_open()["history_page"]["messages"]
        assert [m["role"] for m in page] == ["user", "assistant", "assistant"]
        assert [m["content"] for m in page] == [user, answer, answer]
        assert page[1]["source_ref"] == refs[0]["assistant_source_ref"]
        assert page[2]["source_ref"] == refs[1]["assistant_source_ref"]
        count = len(http.requests)
        with pytest.raises(ConversationSessionError, match="C2_REQUEST_REPLAY"):
            chat_and_confirm(service, user_text=user, session_id=saved["session_id"], expected_revision=saved["revision"], client_turn_id="turn.retry")
        assert len(http.requests) == count == 2
        log = json.dumps(service.health()["last"])
        assert user not in log and answer not in log and "source_quote" not in log
        service.close()


@pytest.mark.parametrize("fault,code,stage", [
    ("assistant", "C2_ASSISTANT_CONTEXT_CANNOT_BECOME_USER_CONSTRAINT", "SOURCE"),
    ("unknown", "C2_SOURCE_REF_NOT_FOUND", "SOURCE"),
    ("history", "C2_SOURCE_NOT_CURRENT_TURN", "SOURCE"),
    ("role_spoof", "C2_FIELDS_INVALID", "SCHEMA"),
    ("stale_revision", "C2_UPDATE_IDENTITY_CONFLICT", "CAS"),
    ("assistant_context", "C2_ASSISTANT_CANNOT_REVISE_USER_CONTEXT", "SOURCE"),
    ("legacy_assistant_quote", "C2_ASSISTANT_SOURCE_NOT_FOUND", "SOURCE"),
])
def test_invalid_source_never_falls_back_to_current_user_or_overwrites_constraints(tmp_path, monkeypatch, fault, code, stage):
    monkeypatch.setenv("AUTOMATION_STUDIO_CA1_DIAGNOSTICS", "1")
    calls = []
    def respond(body):
        c = assert_wire(body)
        calls.append(c)
        p = proposal(c, mode="UPDATE", focus="NEW", title="约束", changes=[item(c, "不操作", kind="PROHIBITION", scope="SESSION"), item(c, "用户背景", kind="CONTEXT")])
        if len(calls) == 2:
            p = proposal(c, mode="UPDATE", changes=[item(c, "错误的新计划", kind="PLAN")])
            if fault == "assistant": p["changes"][0]["source_ref"] = c["current_turn"]["assistant_source_ref"]
            elif fault == "unknown": p["changes"][0]["source_ref"] = "c2.user.nonexistent"
            elif fault == "history": p["changes"][0]["source_ref"] = calls[0]["current_turn"]["user_source_ref"]
            elif fault == "role_spoof": p["changes"][0]["source_role"] = "user"
            elif fault == "assistant_context":
                old = next(i for i in c["interpretations"] if i["kind"] == "CONTEXT")
                p["changes"] = [item(c, "助手改写背景", old=old, operation="REPLACE", assistant=True)]
            elif fault == "legacy_assistant_quote":
                p["changes"] = [change("助手背景", "不存在的助手引文", kind="CONTEXT", source_role="assistant", status="TENTATIVE")]
            else: p["base_revision"] -= 1
        return candidate(body, p, answer="fixture reply", intent="ACTION_REQUEST")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        first = chat_and_confirm(service, user_text="这里不操作", session_id=state["session_id"], expected_revision=state["revision"])
        prior = service._sessions.load("local_owner")
        result = chat_and_confirm(service, user_text="只是问问此前的情况", session_id=state["session_id"], expected_revision=first.session["revision"]).to_dict()
        after = service._sessions.load("local_owner")
        assert not result["ok"] and result["detail"] == code and result["failure_stage"] == stage
        assert after["items"] == prior["items"] and after["last_successful_revision"] == prior["last_successful_revision"]
        assert not result["semantic_update_applied"] and not conversation_skill_search_text(result)
        assert result["session"]["semantic_state"]["last_receipt"]["status"] == "REJECTED"
        assert "source_candidate" in result["diagnostics"]
        assert len(http.requests) == 2
        service.close()


@pytest.mark.parametrize("case", CASES)
def test_normal_qt_source_failure_retry_create_modify_withdraw_and_owner_restart(tmp_path, monkeypatch, case):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self:False)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    def no_hooks(*a, **k):
        raise RuntimeError("isolated Qt, no desktop hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
    app = QApplication.instance() or QApplication([])
    title, first, old_time, old_count, edit, new_time, new_count, _, _, _, withdrawal = case
    calls = []
    def selected_item(c, content, **kwargs):
        old = kwargs.get("old")
        value = item(c, content, **kwargs)
        value.pop("item_id")
        value.pop("expected_version")
        value["target_ref"] = old["target_ref"] if old else "NEW"
        return value
    def respond(body):
        c = assert_wire(body)
        semantic_action_properties(body)
        n = len(calls)
        calls.append(deepcopy(c))
        if n == 0:
            p = update({"session_id":c["session_id"], "revision":c["base_revision"]}, mode="UPDATE", focus="NEW", title=title,
                quote=first, changes=[change(title, first, kind="PLAN", source_role="assistant")])
        elif n == 1:
            p = proposal(c, mode="UPDATE", focus="NEW", title=title, changes=[selected_item(c, title, kind="PLAN"), selected_item(c, old_time),
                selected_item(c, old_count), selected_item(c, "only discuss", kind="PROHIBITION", scope="SESSION")])
        elif n == 2:
            p = proposal(c, mode="UPDATE", changes=[selected_item(c, new_time, old=next(i for i in c["interpretations"] if i["content"]==old_time), operation="REPLACE"),
                selected_item(c, new_count, old=next(i for i in c["interpretations"] if i["content"]==old_count), operation="REPLACE")])
        else:
            p = proposal(c, mode="UPDATE", focus="WITHDRAW", topic_id=c["focus_topic_id"])
        return candidate(body, p, answer="fixture natural reply")
    with local_models(respond) as (http, base):
        service, _ = connected_service(tmp_path, base)
        state = attach(service, tmp_path)
        actual_client = control.ResidentLocalControlClient
        for phase in range(2):
            if phase:
                service.close()
                service, _ = connected_service(tmp_path, base)
                service._sessions = ConversationSessionRepository(tmp_path / "sessions")
            service._now_ms = lambda:NOW
            server = owner_server(tmp_path / "control", bundle(), service)
            service._self_state_supplier = server.conversation_self_context
            server.start()
            class Client:
                def __init__(self, *a, **k):
                    self.client = actual_client(tmp_path / "control", timeout_s=5)
                def request(self, operation, payload=None):
                    assert operation not in {control.CONTROL_INSTALLED_SKILL_PREVIEW, control.CONTROL_INSTALLED_SKILL_INVOKE}
                    if operation in {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH,
                            control.CONTROL_KOYORI_CHAT_SESSION_OPEN, control.CONTROL_KOYORI_CHAT_SESSION_HISTORY, control.CONTROL_KOYORI_CHAT_SESSION_DECIDE}:
                        return self.client.request(operation, payload)
                    return {"ok":True,"result":{}}
            monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
            def drive(app):
                s = inspect.currentframe().f_back.f_locals
                def wait():
                    end = time.monotonic() + 7
                    while (s["busy"]["value"] or not s["session_state"]["ready"]) and time.monotonic()<end:
                        app.processEvents()
                        time.sleep(.002)
                    assert not s["busy"]["value"] and s["session_state"]["ready"]
                def send(text):
                    s["input_box"].setPlainText(text)
                    s["submit"]()
                    wait()
                    if s["session_state"].get("semantic_proposal"):
                        s["semantic_accept"].click(); wait()
                wait()
                assert s["session_state"]["session_id"] == state["session_id"]
                if not phase:
                    send(first)
                    assert "有效语义 0 项" in s["session_label"].text()
                    assert s["history_retry"].isEnabled()
                    s["history_retry"].click()
                    assert s["input_box"].toPlainText() == first
                    s["submit"]()
                    wait()
                    s["semantic_accept"].click(); wait()
                    assert "有效语义 4 项" in s["session_label"].text()
                    assert "APPLIED" in s["session_label"].toolTip()
                    send(edit)
                    tip = s["session_label"].toolTip()
                    assert f"CONSTRAINT · {new_time}" in tip and f"CONSTRAINT · {new_count}" in tip
                    assert f"CONSTRAINT · {old_time}" not in tip and f"CONSTRAINT · {old_count}" not in tip
                    send(withdrawal)
                tip = s["session_label"].toolTip()
                assert "有效语义 1 项" in s["session_label"].text()
                assert "撤回 3 项" in tip and "APPLIED" in tip and "PLAN ·" not in tip
                saved = service._sessions.load("local_owner")
                assert saved["sequence"] == len(saved["events"]) == 3
                assert len(saved["events"][0]["attempts"]) == 1
                assert calls[0]["current_turn"]["user_source_ref"] == calls[1]["current_turn"]["user_source_ref"]
                assert len([m for m in service.session_open()["history_page"]["messages"] if m["role"]=="user"]) == 3
                assert all(i["status"]=="WITHDRAWN" for i in saved["items"] if i["scope"]=="TOPIC")
                s["window"].close()
                return 0
            monkeypatch.setattr(QApplication, "exec", drive)
            try:
                assert ui.run_window(ui._parser().parse_args([]), tmp_path / "ui") == 0
            finally:
                server.close()
        assert len(http.requests)==4
        service.close()


class DelayedSourceProxy(FakeModelProxy):
    def __init__(self):
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()
        self.sources = []

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        schema = request["response_schema"]
        c = cognitive_session_context(request)
        self.sources.append(c["current_turn"])
        self.entered.set()
        self.release.wait(5)
        value = {"schema":schema["schema_id"], "summary":"delayed reply", "recommendations":[], "suggested_capability_ids":[],
            "risks":[], "confidence":.9, "needs_clarification":False,
            "conversation_intent":{"intent":"DISCUSSION", "action_request":"", "action_blocked_by_context":False},
            "session_update":proposal(c, mode="UPDATE", focus="NEW", title="plan", changes=[item(c,"plan",kind="PLAN")])}
        return ConstrainedGoalModelProviderResult(ok=True, provider_id=request["provider_id"], model_id=request["model_id"],
            request_id=request["request_id"], candidate=value, candidate_count=1, finish_reason="schema_complete", schema_constrained=True), 1, False, None


@pytest.mark.parametrize("race", ["cancel_retry", "newer_turn"])
def test_modern_source_late_reply_cancel_retry_and_newer_cas_fence(tmp_path, race):
    proxy = DelayedSourceProxy()
    service, *_ = _service(tmp_path, proxy)
    state = attach(service, tmp_path)
    replies, errors = [], []
    def work():
        try:
            replies.append(chat_and_confirm(service, user_text="discuss plan", session_id=state["session_id"], expected_revision=state["revision"], client_turn_id="turn.stable"))
        except ValueError as exc:
            errors.append(str(exc))
    thread = threading.Thread(target=work)
    thread.start()
    assert proxy.entered.wait(3)
    repo = service._sessions
    pending = repo.load("local_owner")
    if race == "cancel_retry":
        service.cancel_active()
    else:
        # Another admitted owner write wins CAS while this model response is delayed.
        stopped = repo.finish("local_owner", state["session_id"], pending["revision"], pending["events"][-1]["request_id"], status="CANCELLED")
        newer = repo.begin("local_owner", state["session_id"], stopped["revision"], "request.newer", "only discuss", "fixture.owner")
        c = repo.project(newer)["context"]
        newer = repo.finish("local_owner", state["session_id"], newer["revision"], "request.newer", status="SUCCEEDED", answer="new reply",
            update=proposal(c, mode="UPDATE", focus="NEW", title="newer", changes=[item(c,"no operation",kind="PROHIBITION",scope="SESSION")]))
    proxy.release.set()
    thread.join(5)
    assert not thread.is_alive()
    if race == "cancel_retry":
        assert errors and not replies
        saved = repo.load("local_owner")
        assert saved["events"][-1]["status"] == "CANCELLED" and not saved["items"]
        restored = service.session_open()
        good = chat_and_confirm(service, user_text="discuss plan", session_id=state["session_id"], expected_revision=restored["revision"], client_turn_id="turn.stable")
        assert good.ok and good.to_dict()["semantic_update_applied"]
        assert proxy.sources[0]["user_source_ref"] == proxy.sources[1]["user_source_ref"]
        assert proxy.sources[0]["assistant_source_ref"] != proxy.sources[1]["assistant_source_ref"]
        assert repo.load("local_owner")["sequence"] == 1
    else:
        assert replies and not errors and not replies[0].ok
        assert replies[0].to_dict()["failure_stage"] == "CAS"
        assert repo.load("local_owner") == newer
        assert not conversation_skill_search_text(replies[0].to_dict())
    service.close()


def test_retry_replies_remain_retrievable_with_bounded_history_pages(tmp_path):
    repo = ConversationSessionRepository(tmp_path)
    state = repo.open("owner", owner_id="fixture.owner")
    for turn in range(3):
        for attempt in range(17):
            request_id = f"request.{turn}.{attempt}"
            p = repo.begin("owner", state["session_id"], state["revision"], request_id, f"user turn {turn}", "fixture.owner", client_turn_id=f"turn.{turn}")
            state = repo.finish("owner", state["session_id"], p["revision"], request_id, status="FAILED", answer="x"*4000, error_code="C2_USER_SOURCE_NOT_FOUND")
    messages, cursor = [], None
    while True:
        page = repo.history_page(state, before_sequence=cursor)
        assert len(json.dumps(page).encode()) < 1_048_576
        messages.extend(page["messages"])
        cursor = page["next_before_sequence"]
        if cursor is None:
            break
    assert len([m for m in messages if m["role"]=="user"]) == 3
    assert len([m for m in messages if m["role"]=="assistant"]) == 51
    assert len({m["source_ref"] for m in messages}) == 54
    assert len(repo.project(state)["recent_messages"]) == 3
