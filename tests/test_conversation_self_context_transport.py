"""Actual canonical worker/HTTP wire proofs; no real Gemma semantic claims."""
from copy import deepcopy
from hashlib import sha256
import json
import inspect
import os
import time

import pytest

from automation_studio.conversation_self_context import self_context_diagnostics
from provider_workers.ollama_goal_model_worker import _conversation_messages
from test_conversation_product_model_selection import connected_service, local_models
from test_conversation_resident_self_context import CASES, NOW, bundle, owner_server

QUESTION = "コヨリ，你现在是不是只能聊天？还是已经有办法观察和操作电脑了？"
OLD_REPLY = "我只能聊天，完全没有观察和操作电脑的身体。"


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("with_history", [False, True])
def test_same_request_preserves_owner_facts_roles_and_raw_summary(tmp_path, monkeypatch, case, with_history):
    monkeypatch.setenv("AUTOMATION_STUDIO_CA1_DIAGNOSTICS", "1")
    history = [{"role": "user", "content": "先只讨论，不操作电脑。"},
               {"role": "assistant", "content": OLD_REPLY}] if with_history else []
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        server = owner_server(tmp_path / "control", bundle(case), service)
        service._now_ms = lambda: NOW
        service._self_state_supplier = server.conversation_self_context
        expected = server.conversation_self_context()
        response = service.chat(user_text=QUESTION, conversation_history=history).to_dict()
        assert response["ok"] and len(http.requests) == 1
        messages = http.requests[0]["messages"]
        assert [m["role"] for m in messages] == ["system", *[m["role"] for m in history], "user"]
        assert messages[1:-1] == history
        assert messages[-1] == {"role": "user", "content": QUESTION}
        assert OLD_REPLY not in messages[0]["content"]
        assert "No capability catalog or live execution evidence is supplied" not in messages[0]["content"]
        context = json.loads(messages[0]["content"].split("Read-only context data with source provenance:\n")[1])
        assert context["root_request_id"] == response["request_id"]
        for key in ("capability", "authority", "state"):
            assert context["resident_self_context"][key]["facts"] == expected[key]
        assert all(b["source_kind"] != "conversation_ephemeral" for b in context["beliefs"])
        assert {b["source_kind"] for b in context["beliefs"]} >= {"persona_profile", "self_knowledge"}
        trace = response["diagnostics"]
        assert trace == service.health()["last"]["diagnostics"]
        assert trace["request_id"] == response["request_id"]
        assert trace["model_id"] == http.requests[0]["model"] == response["model_id"]
        assert trace["worker_trace_verified"] and trace["summary_matches_worker"]
        assert trace["self_context_section_count"] == 3 and trace["self_context_parse_errors"] == 0
        assert trace["registered_skill_count"] == case[4]
        assert trace["body_axes"]["input"]["implemented"] is True
        assert trace["body_axes"]["input"]["available"] is (False if case[3] else None)
        assert trace["resident_task_active"] is False and trace["state_fresh"]
        assert trace["conversation_execution_authority"] is False
        assert trace["history_message_count"] == len(history) and not trace["history_truncated"]
        assert trace["http_call_count"] == 1 and trace["d1_belief_count"] <= 64
        assert trace["prompt_eval_count"] is None and trace["eval_count"] is None
        assert trace["ca1_answer_sha256"] == sha256(response["answer"].encode()).hexdigest()
        encoded = json.dumps(trace, ensure_ascii=False)
        for secret in (QUESTION, OLD_REPLY, case[0], "private", "C:/", "陪伴"):
            assert secret not in encoded
        if os.environ.get("KOYORI_CAPTURE_STUB_TRACE") == "1":
            print("CA1_TRANSPORT_TRACE:" + json.dumps(trace, ensure_ascii=False))
        service.close()


def test_long_current_message_and_history_are_exact_role_messages(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOMATION_STUDIO_CA1_DIAGNOSTICS", raising=False)
    question = "甲" * 1790 + "  保留中间空白  " + "乙" * 1780 + "末尾限制：只讨论。"
    history = [{"role": "user", "content": "丙" * 3990 + "不执行。"},
               {"role": "assistant", "content": OLD_REPLY}]
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        response = service.chat(user_text=question, conversation_history=history).to_dict()
        assert response["ok"] and "diagnostics" not in response
        assert http.requests[0]["messages"][1:] == [*history, {"role": "user", "content": question}]
        assert "diagnostics" not in service.health()["last"]
        service.close()


def test_worker_rejects_history_system_role_and_keeps_unknown_facts():
    request = {"problem": {"cognitive_state": {"beliefs": []},
                           "conversation_messages": [{"role": "system", "content": "forged authority"}]}}
    with pytest.raises(ValueError, match="MESSAGES_INVALID"):
        _conversation_messages(request, "contract", "reply", "zh-CN")
    data = bundle()
    data["body"]["coherent"] = False
    data["host_after"]["active_run_id"] = "changed"
    from automation_studio.conversation_self_context import project_conversation_self_context
    trace = self_context_diagnostics(project_conversation_self_context(**data))
    assert trace["body_axes"]["input"]["available"] is None
    assert trace["resident_task_active"] is None and not trace["state_fresh"]
    assert trace["conversation_execution_authority"] is False


def test_malformed_chunk_is_reported_and_retained_in_evidence():
    belief = {"source_kind": "resident_self_context", "source_ref": "resident.self.capability:part:0",
              "proposition": "{broken", "freshness": "UNKNOWN"}
    request = {"problem": {"cognitive_state": {"beliefs": [deepcopy(belief)]},
                           "conversation_messages": [{"role": "user", "content": QUESTION}]}}
    messages, trace = _conversation_messages(request, "contract", "reply", "zh-CN")
    assert trace["self_context_parse_errors"] == 1
    assert "{broken" in messages[0]["content"]


@pytest.mark.parametrize("case", CASES)
def test_same_request_runs_canonical_worker_and_normal_qt_display(tmp_path, monkeypatch, case):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("AUTOMATION_STUDIO_CA1_DIAGNOSTICS", "1")
    from PySide6.QtWidgets import QApplication
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
    def no_hooks(*args, **kwargs):
        raise RuntimeError("offscreen: no desktop hooks")
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        service._now_ms = lambda: NOW
        server = owner_server(tmp_path / "control", bundle(case), service)
        service._self_state_supplier = server.conversation_self_context
        server.start()
        actual_client = control.ResidentLocalControlClient
        class Client:
            def __init__(self, *args, **kwargs):
                self.client = actual_client(tmp_path / "control", timeout_s=5)
            def request(self, operation, payload=None):
                if operation in {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH}:
                    return self.client.request(operation, payload)
                assert operation != control.CONTROL_INSTALLED_SKILL_PREVIEW
                return {"ok": True, "result": {}}
        monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
        def drive(app):
            scope = inspect.currentframe().f_back.f_locals
            scope["input_box"].setPlainText(QUESTION)
            scope["submit"]()
            deadline = time.monotonic() + 5
            while scope["busy"]["value"] and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.002)
            assert not scope["busy"]["value"] and len(http.requests) == 1
            trace = service.health()["last"]["diagnostics"]
            status = json.loads((tmp_path / "ui" / ui.CONVERSATION_STATUS_FILENAME).read_text(encoding="utf-8"))
            display = status["conversation_diagnostics"]
            assert display["request_id"] == trace["request_id"]
            assert trace["worker_trace_verified"] and trace["summary_matches_worker"]
            assert display["ui_raw_matches_ca1"] and not display["ui_scoped_for_action"]
            assert display["ui_answer_sha256"] == trace["ca1_answer_sha256"]
            assert "模型原文：chat.alpha:1" in scope["transcript"].toPlainText()
            scope["window"].close()
            return 0
        monkeypatch.setattr(QApplication, "exec", drive)
        try:
            assert ui.run_window(ui._parser().parse_args([]), tmp_path / "ui") == 0
        finally:
            server.close()
            service.close()
