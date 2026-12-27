"""Product wiring proofs. Scripted semantics are NOT model comprehension evidence."""
from __future__ import annotations

from copy import deepcopy
import inspect
import time

import pytest

from automation_studio.installed_skill_product import match_installed_skill_request
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.resident_conversational_activation import conversation_skill_search_text
from automation_studio.typed_advisor_escalation import (
    CONVERSATION_INTENTS, ConversationIntentCandidate, advisor_response_schema,
    TYPED_ADVISOR_RESPONSE_SCHEMA, TYPED_CONVERSATION_RESPONSE_SCHEMA,
)
from test_ca1_resident_conversational_activation import _service


def semantic(intent="CHAT", action="", blocked=False):
    return {"intent": intent, "action_request": action, "action_blocked_by_context": blocked}


class ScriptedProxy:
    def __init__(self):
        self.requests = []
        self.semantic = semantic()
        self.clarification = False
        self.failure = ""

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        if self.failure == "timeout":
            return None, timeout_ms, True, None
        if self.failure == "exception":
            return None, 1, False, RuntimeError("provider unavailable")
        candidate = {
            "schema": request["response_schema"]["schema_id"],
            "summary": "我在听；当前没有执行。", "recommendations": [],
            "suggested_capability_ids": [], "risks": [], "confidence": 0.9,
            "needs_clarification": self.clarification, "conversation_intent": deepcopy(self.semantic),
        }
        if self.failure == "invalid":
            candidate["conversation_intent"]["execution_authority"] = True
        return ConstrainedGoalModelProviderResult(
            ok=True, provider_id=request["provider_id"], model_id=request["model_id"],
            request_id=request["request_id"], candidate=candidate, candidate_count=1,
            finish_reason="schema_complete", schema_constrained=True,
        ), 1, False, None


CATALOGS = (
    ("巡检设备", "device_inspection", "equipment.status", "能谈谈巡检设备的风险吗？", "请现在替我巡检设备"),
    ("整理相册", "photo_organization", "media.organize", "别人说要整理相册，我还在考虑", "把整理相册这件事开始做吧"),
)


@pytest.mark.parametrize("intent", CONVERSATION_INTENTS)
@pytest.mark.parametrize("catalog", CATALOGS)
def test_one_ca1_call_transmits_typed_semantics_without_authority(tmp_path, intent, catalog):
    proxy = ScriptedProxy()
    proxy.semantic = semantic(intent, catalog[0] if intent == "ACTION_REQUEST" else "")
    service, _, _, user = _service(tmp_path, proxy)
    response = service.chat(user_text=catalog[4] if intent == "ACTION_REQUEST" else catalog[3]).to_dict()
    assert response["ok"] and len(proxy.requests) == 1
    assert response["conversation_intent"] == proxy.semantic
    assert conversation_skill_search_text(response) == (catalog[0] if intent == "ACTION_REQUEST" else "")
    assert response["human_confirmation_required"] and response["semantic_candidate_untrusted"]
    assert not response["execution_authority"] and not response["input_authority"]
    assert user.snapshot(user_scope_id="local_owner").repository_revision == 0


@pytest.mark.parametrize("failure", ["timeout", "exception", "invalid"])
def test_failed_model_never_falls_back_to_name_matching(tmp_path, failure):
    proxy = ScriptedProxy()
    proxy.semantic = semantic("ACTION_REQUEST", "巡检设备")
    proxy.failure = failure
    service, *_ = _service(tmp_path, proxy)
    response = service.chat(user_text="现在巡检设备").to_dict()
    assert not response["ok"] and response["conversation_intent"] is None
    assert conversation_skill_search_text(response) == "" and len(proxy.requests) == 1


def test_context_prohibition_and_clarification_block_retrieval(tmp_path):
    proxy = ScriptedProxy()
    service, *_ = _service(tmp_path, proxy)
    history = [{"role": "user", "content": "今天只讨论，任何设备都别动。"}]
    proxy.semantic = semantic("ACTION_REQUEST", "巡检设备", blocked=True)
    response = service.chat(user_text="那巡检设备呢？", conversation_history=history).to_dict()
    assert not conversation_skill_search_text(response)
    wire = proxy.requests[-1]
    assert wire["privacy"]["conversation_history_included"] is True
    assert "今天只讨论，任何设备都别动。" in str(wire["problem"])
    proxy.semantic = semantic("ACTION_REQUEST", "巡检设备")
    proxy.clarification = True
    assert not conversation_skill_search_text(service.chat(user_text="那个也处理一下？").to_dict())


def test_full_4000_character_turn_and_history_preserve_final_constraints(tmp_path):
    proxy = ScriptedProxy()
    service, *_ = _service(tmp_path, proxy)
    text = "a" * 3990 + "禁止实际操作"
    response = service.chat(user_text=text, conversation_history=[{"role": "user", "content": text}])
    assert response.ok
    beliefs = proxy.requests[-1]["problem"]["cognitive_state"]["beliefs"]
    assert all(len(x["proposition"]) <= 2000 for x in beliefs)
    assert sum("禁止实际操作" in x["proposition"] for x in beliefs) == 2


@pytest.mark.parametrize("value", [
    semantic("CHAT", "巡检设备"), semantic("ACTION_REQUEST"), semantic("invented"),
    semantic("ACTION_REQUEST", "巡检设备", blocked="false"), {**semantic(), "input_authority": True},
])
def test_typed_semantics_fail_closed(value):
    with pytest.raises(ValueError):
        ConversationIntentCandidate.from_dict(value)


def test_real_worker_opt_in_retains_original_advisor_contract():
    from provider_workers import ollama_goal_model_worker as worker
    standard = advisor_response_schema()
    extended = advisor_response_schema(conversation=True)
    assert standard["schema_id"] == TYPED_ADVISOR_RESPONSE_SCHEMA
    assert "conversation_intent" not in standard["required"]
    assert extended["schema_id"] == TYPED_CONVERSATION_RESPONSE_SCHEMA
    schema = worker._candidate_json_schema(extended)
    assert all(part["additionalProperties"] is False
               for part in schema["properties"]["conversation_intent"]["anyOf"])
    assert "ordinary conversation" in worker._system_instructions(extended, schema)
    candidate = {"schema": TYPED_CONVERSATION_RESPONSE_SCHEMA, "summary": "你好",
                 "recommendations": [], "suggested_capability_ids": [], "risks": [],
                 "confidence": 0.9, "needs_clarification": False, "conversation_intent": semantic()}
    assert worker._advisor_response_mismatch(candidate, extended) == ""
    candidate["conversation_intent"] = semantic("CHAT", "执行")
    assert worker._advisor_response_mismatch(candidate, extended) == "conversation_action_request_inconsistent"


def test_ca1_real_provider_worker_transport_with_stub_http_and_existing_host(tmp_path):
    """Exercise actual worker /api/chat packaging and D4 parsing, not real inference."""
    from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
    from automation_studio.resident_conversational_activation import KoyoriConversationActivationService
    from test_ca1_resident_conversational_activation import _stores
    from test_phase18b_live_local_advisor_gate import _fake_server, _spec, _root
    candidate = {"schema": TYPED_CONVERSATION_RESPONSE_SCHEMA, "summary": "先讨论，不执行。",
                 "recommendations": [], "suggested_capability_ids": [], "risks": [],
                 "confidence": 0.9, "needs_clarification": False,
                 "conversation_intent": semantic("DISCUSSION")}
    persona, self_store, user = _stores(tmp_path)
    with _fake_server([candidate]) as (server, base_url):
        spec = _spec(base_url)
        host = BoundedGoalModelProviderHost([spec], project_root=_root())
        service = KoyoriConversationActivationService(
            model_host=host, provider_id=spec.provider_id, model_id=spec.model_id,
            persona_store=persona, self_store=self_store, user_store=user, timeout_ms=5000,
        )
        try:
            response = service.chat(user_text="我们聊聊整理的利弊。",
                                    conversation_history=[{"role": "user", "content": "这次只聊天"}]).to_dict()
            assert response["ok"] and not conversation_skill_search_text(response)
            assert len(server.requests) == 1
            wire = server.requests[0]
            assert wire["format"]["properties"]["schema"]["enum"] == [TYPED_CONVERSATION_RESPONSE_SCHEMA]
            assert "这次只聊天" in str(wire["messages"])
            assert "tools" not in wire
        finally:
            service.close()


@pytest.mark.parametrize("catalog", CATALOGS)
def test_normal_qt_conversation_routing_history_confirmation_and_revocation(tmp_path, monkeypatch, catalog):
    """Actual run_window widgets/closures + CA1; transport and provider alone are stubs."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from automation_studio import resident_conversation_window as ui
    from automation_studio import resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    proxy = ScriptedProxy()
    service, *_ = _service(tmp_path, proxy)
    calls = []
    label, family, tag, discuss, request = catalog
    skill = {"entry_key": "entry." + family, "capability_id": "cap." + family,
             "display_name": label, "description": label, "intent_family": family,
             "semantic_tags": [tag], "currently_reusable_candidate": True,
             "side_effect_policy": "SEND_INPUT", "confirmation": {"entry_key": "entry." + family}}

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, operation, payload=None, **kwargs):
            body = dict(payload or {})
            calls.append((operation, deepcopy(body)))
            if operation == control.CONTROL_KOYORI_CHAT_HEALTH:
                result = {"available": True}
            elif operation == control.CONTROL_KOYORI_CHAT:
                result = service.chat(**body).to_dict()
            elif operation == control.CONTROL_INSTALLED_SKILL_PREVIEW:
                result = {"catalog": {"items": [skill], "count": 1},
                          "match": match_installed_skill_request(body["text"], {"items": [skill]})}
            elif operation == control.CONTROL_INSTALLED_SKILL_INVOKE:
                result = {"submitted": False, "reason": "TEST_TRANSPORT_NO_EXECUTION"}
            elif operation == control.CONTROL_RESIDENT_BRAIN_USER_REPLY:
                result = {"accepted": True}
            else:
                result = {}
            return {"ok": True, "result": result}

    monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
    def no_global_hotkeys(*args, **kwargs):
        raise RuntimeError("offscreen test: no system hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_global_hotkeys)
    confirmations = []
    decision = [QMessageBox.Yes]
    def confirm(*args):
        confirmations.append(args)
        return decision[0]
    monkeypatch.setattr(QMessageBox, "question", confirm)

    def drive(app):
        scope = inspect.currentframe().f_back.f_locals
        def send(text, intent="CHAT", action="", failure="", blocked=False):
            proxy.semantic = semantic(intent, action, blocked)
            proxy.failure = failure
            scope["input_box"].setPlainText(text)
            scope["submit"]()
            wait_idle()
        def wait_idle():
            end = time.monotonic() + 3
            while scope["busy"]["value"] and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.002)
            assert not scope["busy"]["value"]

        send(discuss, "DISCUSSION")
        for text, intent in (
            ("你好，コヨリ", "CHAT"),
            ("今天累得什么都不想做。", "EMOTION"),
            (f"你认为{label}有必要吗？", "QUESTION"),
            (f"假如以后要{label}，我们怎样准备？", "HYPOTHETICAL"),
            (f"有人建议『现在{label}』，你怎么看？", "QUOTATION"),
            (f"先给{label}拟计划，暂时不要操作。", "PROHIBITION"),
            ("今日は遊ばない、雑談だけ。", "CHAT"),
            (f"那{label}呢？", "UNCERTAIN"),
        ):
            send(text, intent)
        assert not any(op == control.CONTROL_INSTALLED_SKILL_PREVIEW for op, _ in calls)
        send(f"既然这样，{label}还可以怎么安排？", "ACTION_REQUEST", label, blocked=True)
        assert not any(op == control.CONTROL_INSTALLED_SKILL_PREVIEW for op, _ in calls)
        send(discuss, "DISCUSSION")
        send(request, "ACTION_REQUEST", label)
        preview = next(body for op, body in calls if op == control.CONTROL_INSTALLED_SKILL_PREVIEW)
        assert preview["text"] == label
        operations = [op for op, _ in calls]
        assert operations.index(control.CONTROL_KOYORI_CHAT) < operations.index(control.CONTROL_INSTALLED_SKILL_PREVIEW)
        assert scope["installed_skill_state"]["pending"] and scope["installed_skill_execute"].isEnabled()
        assert not confirmations and control.CONTROL_INSTALLED_SKILL_INVOKE not in operations
        history = next(body for op, body in reversed(calls) if op == control.CONTROL_KOYORI_CHAT)["conversation_history"]
        assert {"role": "user", "content": discuss} in history
        assert any(x["role"] == "assistant" for x in history)
        send("先缓一缓，我改主意了。", "CANCELLATION")
        assert not scope["installed_skill_state"]["pending"]
        scope["execute_installed_skill"]()
        assert not confirmations
        send(request, "ACTION_REQUEST", label)
        decision[0] = QMessageBox.No
        scope["execute_installed_skill"]()
        assert len(confirmations) == 1 and not scope["installed_skill_state"]["pending"]
        assert not any(op == control.CONTROL_INSTALLED_SKILL_INVOKE for op, _ in calls)
        send(request, "ACTION_REQUEST", label)
        decision[0] = QMessageBox.Yes
        scope["execute_installed_skill"]()
        wait_idle()
        assert len(confirmations) == 2
        invoke = next(body for op, body in calls if op == control.CONTROL_INSTALLED_SKILL_INVOKE)
        assert invoke["expected_entry_key"] == skill["entry_key"]
        assert invoke["run"]["operator_confirmed_real_input"] is True
        assert invoke["run"]["human_takeover_priority"] is True
        send(request, "ACTION_REQUEST", label)
        before = len(proxy.requests)
        scope["continue_installed_skill_as_chat"]()
        assert len(proxy.requests) == before  # natural reply was already obtained
        send(request, "ACTION_REQUEST", label)
        before = len(proxy.requests)
        send("x" * 4001)
        assert len(proxy.requests) == before and not scope["installed_skill_state"]["pending"]
        assert all(len(x["content"]) <= 4000 for x in scope["history"])
        send(request, "ACTION_REQUEST", label)
        send("先别动设备，陪我说说话。", "PROHIBITION", failure="invalid")
        assert not scope["installed_skill_state"]["pending"]
        assert any(x["content"] == "先别动设备，陪我说说话。" for x in scope["history"])
        scope["brain_interaction_state"]["pending_user_query"] = {
            "session_id": "session.exact", "work_id": "work.exact", "event_id": "event.exact"}
        before = len(proxy.requests)
        send(request)
        assert len(proxy.requests) == before
        assert any(op == control.CONTROL_RESIDENT_BRAIN_USER_REPLY for op, _ in calls)
        scope["window"].close()
        return 0

    monkeypatch.setattr(QApplication, "exec", drive)
    assert ui.run_window(ui._parser().parse_args([]), tmp_path / "resident") == 0
