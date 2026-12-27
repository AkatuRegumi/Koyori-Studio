"""Deterministic product contracts; never evidence of real conversation quality."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
from pathlib import Path
import threading
import time

import pytest

from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
from automation_studio.persona_profile import DEFAULT_PERSONA_ID
from automation_studio.resident_conversational_activation import (
    KoyoriConversationActivationService, _bootstrap_product_identity, _legacy_persona_seed,
)
from automation_studio.resident_conversation_window import conversation_run_fact
from automation_studio.self_knowledge import DEFAULT_SELF_ID
from automation_studio.typed_advisor_escalation import TYPED_CONVERSATION_RESPONSE_SCHEMA
from test_ca1_resident_conversational_activation import _stores, _service, FakeModelProxy, FakeHost, FakeInbox
from test_conversation_cognition_model_first import CATALOGS, semantic


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def local_models(candidate_factory=None, response_factory=None):
    """Real bounded Host + canonical worker, isolated Ollama HTTP substitute."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/api/tags":
                self.reply({"models": [{"name": m} for m in self.server.installed]})
            elif self.path == "/api/ps":
                self.reply({"models": [{"name": m} for m in self.server.resident]})
            else:
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                self.reply({"capabilities": ["embedding"] if body["model"] == "embed:1" else ["completion"]})
            elif self.path == "/api/chat":
                self.server.requests.append(body)
                self.server.entered.set()
                if self.server.block:
                    self.server.release.wait(5)
                if self.server.fail:
                    self.send_error(503)
                    return
                candidate = {"schema": TYPED_CONVERSATION_RESPONSE_SCHEMA,
                    "summary": "模型原文：" + body["model"], "recommendations": [],
                    "suggested_capability_ids": [], "risks": [], "confidence": 0.9,
                    "needs_clarification": self.server.clarification, "conversation_intent": deepcopy(self.server.semantic)}
                if candidate_factory is not None:
                    candidate = candidate_factory(body)
                response = {"message": {"content": json.dumps(candidate, ensure_ascii=False)}, "done": True}
                self.reply(response_factory(body) if response_factory is not None else response)
            else:
                self.send_error(404)

        def reply(self, payload):
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.installed = ["chat.alpha:1", "chat.beta:2", "embed:1"]
    server.resident, server.requests = [], []
    server.fail, server.block = False, False
    server.entered, server.release = threading.Event(), threading.Event()
    server.semantic = semantic()
    server.clarification = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.release.set()
        server.shutdown()
        server.server_close()
        thread.join(2)


def connected_service(tmp_path, base):
    persona, self_store, user = _stores(tmp_path)
    spec = GoalModelProviderWorkerSpec.from_dict({
        "provider_id": "provider.ollama.local", "model_id": "chat.alpha:1",
        "worker_argv": ["{python}", "{project_root}/provider_workers/ollama_goal_model_worker.py"],
        "settings": {"api_base_url": base, "http_timeout_ms": 4000, "keep_alive": 0},
    })
    host = BoundedGoalModelProviderHost([spec], project_root=ROOT)
    service = KoyoriConversationActivationService(model_host=host, provider_id=spec.provider_id,
        model_id=spec.model_id, persona_store=persona, self_store=self_store, user_store=user, timeout_ms=5000)
    return service, host


@pytest.mark.parametrize("catalog", CATALOGS)
def test_actual_host_two_installed_resources_switch_calls_preserve_context_and_teaching(tmp_path, catalog):
    with local_models() as (server, base):
        service, host = connected_service(tmp_path, base)
        teaching = service.create_reasoning_adapter()
        assert [m["model_id"] for m in service.model_catalog()["models"]] == ["chat.alpha:1", "chat.beta:2"]
        assert not server.requests  # metadata discovery never invokes/loads
        before = service.chat(user_text=catalog[3])
        history = [{"role": "user", "content": catalog[3]}, {"role": "assistant", "content": before.answer}]
        selected = service.select_model(provider_id="provider.ollama.local", model_id="chat.beta:2", confirmed=True)
        assert selected["selected"] and selected["probe_result_ref"]
        assert teaching.resource_identity()["model_id"] == "chat.alpha:1"
        assert service.create_reasoning_adapter().resource_identity()["model_id"] == "chat.alpha:1"
        assert teaching.resource_identity()["provider_host_instance_ref"] == service.reasoning_resource_identity()["provider_host_instance_ref"]
        server.semantic = semantic("ACTION_REQUEST", catalog[0])
        after = service.chat(user_text=catalog[4], conversation_history=history).to_dict()
        assert after["model_id"] == "chat.beta:2" and after["answer"] == "模型原文：chat.beta:2"
        assert after["recent_history_turn_count"] == 2
        assert catalog[3] in str(server.requests[-1]["messages"])
        assert [req["model"] for req in server.requests] == ["chat.alpha:1", "chat.beta:2", "chat.beta:2"]
        assert not after["execution_evidence_included"] and not after["execution_authority"]
        assert host.active_worker_count() == 0
        service.close()


@pytest.mark.parametrize("failure", ["missing", "embedding", "resident", "provider", "unconfirmed", "load", "timeout", "health"])
def test_unavailable_selection_never_publishes_success(tmp_path, monkeypatch, failure):
    with local_models() as (server, base):
        service, _ = connected_service(tmp_path, base)
        provider, model, confirmed = "provider.ollama.local", "chat.beta:2", True
        if failure == "missing":
            model = "not-installed"
        elif failure == "embedding":
            model = "embed:1"
        elif failure == "resident":
            server.resident = ["chat.alpha:1"]
        elif failure == "provider":
            provider = "unregistered"
        elif failure == "unconfirmed":
            confirmed = "true"
        elif failure == "load":
            server.fail = True
        elif failure == "timeout":
            server.block = True
            service._timeout_ms = 1000
        elif failure == "health":
            from automation_studio import device_health_admission as health
            def reject(**kwargs):
                raise health.DeviceHealthAdmissionError({"reason": "HEALTH_STATE_HOT", "admitted": False})
            monkeypatch.setattr(health, "require_device_health_admission", reject)
        with pytest.raises(Exception):
            service.select_model(provider_id=provider, model_id=model, confirmed=confirmed)
        assert service.health()["model_id"] == "chat.alpha:1"
        assert service.health()["selection_revision"] == 0
        assert not service.health()["model_selection_active"]
        assert len(server.requests) == (1 if failure in {"load", "timeout"} else 0)


@pytest.mark.parametrize("during_selection", [False, True])
def test_busy_resource_pins_identity_and_rejects_crossing_requests(tmp_path, during_selection):
    with local_models() as (server, base):
        service, _ = connected_service(tmp_path, base)
        server.block = True
        outcomes = []
        def run():
            try:
                outcomes.append(service.select_model(provider_id="provider.ollama.local", model_id="chat.beta:2", confirmed=True)
                                if during_selection else service.chat(user_text="hello"))
            except Exception as exc:
                outcomes.append(exc)
        thread = threading.Thread(target=run)
        thread.start()
        assert server.entered.wait(3)
        with pytest.raises(ValueError, match="BUSY"):
            service.select_model(provider_id="provider.ollama.local", model_id="chat.beta:2", confirmed=True)
        if during_selection:
            with pytest.raises(ValueError, match="BUSY"):
                service.chat(user_text="new")
            service.cancel_active()
        server.release.set()
        thread.join(5)
        assert not thread.is_alive()
        if during_selection:
            assert isinstance(outcomes[0], Exception)
        else:
            assert outcomes[0].model_id == "chat.alpha:1"
        assert service.health()["model_id"] == "chat.alpha:1"


@pytest.mark.parametrize("custom", ["none", "field", "provenance", "revision"])
def test_legacy_persona_migrates_only_exact_untouched_builtin(tmp_path, custom):
    from automation_studio.persona_profile import PersonaProfileStore
    from automation_studio.self_knowledge import SelfKnowledgeStore
    persona, self_store = PersonaProfileStore(tmp_path), SelfKnowledgeStore(tmp_path)
    seed = _legacy_persona_seed()
    if custom == "field":
        seed["summary"] += " 用户自定义"
    persona.put_profile(persona_id=DEFAULT_PERSONA_ID, **seed,
        provenance={"source_kind": "manual_admin" if custom == "provenance" else "builtin",
                    "source_id": "ca1.product_seed.v0_1", "evidence_refs": []},
        expected_repository_revision=0, expected_profile_revision=0, now_ms=1000)
    if custom == "revision":
        persona.put_profile(persona_id=DEFAULT_PERSONA_ID, **seed,
            provenance={"source_kind": "builtin", "source_id": "ca1.product_seed.v0_1", "evidence_refs": []},
            expected_repository_revision=1, expected_profile_revision=1, now_ms=2000)
    before = persona.get(DEFAULT_PERSONA_ID)
    self_store.put_fact(self_id=DEFAULT_SELF_ID, fact_id="identity.role", category="identity", predicate="role",
        value="Automation Studio resident assistant", core_identity=True,
        provenance={"source_kind": "product_seed", "source_id": "ca1.product_seed.v0_1", "evidence_refs": []},
        expected_repository_revision=0, expected_fact_revision=0, now_ms=1000)
    _bootstrap_product_identity(persona_store=persona, self_store=self_store, now_ms=3000)
    after = persona.get(DEFAULT_PERSONA_ID)
    if custom == "none":
        assert after["revision"] == 2 and "Automation Studio" not in after["summary"]
        assert len(persona.repository.load()["records"]) == 2
    else:
        assert after == before
    role_history = self_store.history(self_id=DEFAULT_SELF_ID, fact_id="identity.role")
    assert len(role_history) == 2 and role_history[0]["value"] == "Automation Studio resident assistant"
    assert role_history[-1]["value"] == "陪伴用户交流与思考的数字伙伴"
    snapshot = persona.snapshot(), self_store.snapshot()
    _bootstrap_product_identity(persona_store=persona, self_store=self_store, now_ms=4000)
    assert snapshot == (persona.snapshot(), self_store.snapshot())


def test_default_context_identity_is_companion_and_free_reply_is_unchanged(tmp_path):
    proxy = FakeModelProxy(answer="自由生成的表达，不应被模板改写。")
    service, *_ = _service(tmp_path, proxy)
    assert service.chat(user_text="你好").answer == proxy.answer
    beliefs = str(proxy.requests[-1]["problem"]["cognitive_state"]["beliefs"])
    assert "Automation Studio resident assistant" not in beliefs
    assert "evidence_grounded" not in beliefs and "数字伙伴" in beliefs
    prompt = proxy.requests[-1]["root_goal"]["text"]
    assert "BEFORE skill lookup" in prompt and "not a report" in prompt


def test_custom_self_role_and_revocation_are_never_reseeded(tmp_path):
    persona, self_store, _ = _stores(tmp_path)
    snap = self_store.snapshot()
    role = next(f for f in snap.facts if f["fact_id"] == "identity.role")
    self_store.put_fact(self_id=DEFAULT_SELF_ID, fact_id="identity.role", category="identity", predicate="role",
        value="用户亲自定义的角色", core_identity=True,
        provenance={"source_kind": "manual_confirmed", "source_id": "custom", "evidence_refs": []},
        expected_repository_revision=snap.repository_revision, expected_fact_revision=role["revision"], now_ms=2000)
    before = self_store.snapshot()
    _bootstrap_product_identity(persona_store=persona, self_store=self_store, now_ms=3000)
    assert self_store.snapshot() == before
    self_store.revoke_fact(self_id=DEFAULT_SELF_ID, fact_id="identity.role",
        provenance={"source_kind": "manual_confirmed", "source_id": "custom", "evidence_refs": []},
        expected_repository_revision=before.repository_revision, expected_fact_revision=2,
        allow_core_identity_revoke=True, now_ms=4000)
    before = self_store.snapshot()
    _bootstrap_product_identity(persona_store=persona, self_store=self_store, now_ms=5000)
    assert self_store.snapshot() == before


@pytest.mark.parametrize("url", ["http://localhost:123@evil.example", "http://localhost:123/redirect",
                                  "https://127.0.0.1:123", "http://127.0.0.1:123?target=evil"])
def test_model_catalog_cannot_use_unreviewed_endpoint(url):
    from automation_studio.integrations.ollama_model_catalog import normalize_local_ollama_base_url
    with pytest.raises(ValueError):
        normalize_local_ollama_base_url(url)


def test_selection_control_rejects_worker_url_and_unregistered_provider_injection(tmp_path):
    from automation_studio import resident_local_control as control
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        server = control.ResidentLocalControlServer(FakeHost(), FakeInbox(), state_dir=tmp_path / "resident",
            request_process_stop=lambda reason: None, started_at_ms=1, conversation_activation_service=service)
        server.start()
        try:
            client = control.ResidentLocalControlClient(tmp_path / "resident", timeout_s=2)
            for extra in ({"worker_argv": ["cmd.exe"]}, {"api_base_url": "http://evil.example"}):
                response = client.request(control.CONTROL_KOYORI_CHAT_MODEL_SELECT,
                    {"provider_id": "provider.ollama.local", "model_id": "chat.beta:2", "confirmed": True, **extra})
                assert response["ok"] is False
            assert not http.requests and service.health()["selection_revision"] == 0
        finally:
            server.close()


@pytest.mark.parametrize("state", ["CREATED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"])
def test_execution_facts_come_from_canonical_result_only(state):
    from automation_studio.product_run_viewmodel import PRODUCT_RUN_VIEWMODEL_SCHEMA
    raw = {"schema": PRODUCT_RUN_VIEWMODEL_SCHEMA, "run_id": "run.exact", "lifecycle_state": state}
    text = conversation_run_fact(raw, "run.exact")
    assert "已成功结束" not in text
    raw["result_summary"] = [["run_id", "run.exact"], ["ok", True], ["run_finished_at", "2026-10-15"]]
    assert ("已成功结束" in conversation_run_fact(raw, "run.exact")) == (state == "SUCCEEDED")
    assert "已成功结束" not in conversation_run_fact(raw, "run.other")


def no_input_outcome(tmp_path):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    # An isolated start/log graph, with no user assets or body resources.
    path = tmp_path / "no_input.blueprint_v2.json"
    path.write_text(json.dumps({"schema": "blueprint_v2", "schema_version": 1,
        "name": "conversation result proof", "entry_node": "start", "settings": {},
        "nodes": [{"id": "start", "spec": "core.start", "params": {}},
                  {"id": "log", "spec": "core.log", "params": {"message": "no input proof"}}],
        "edges": [{"id": "e1", "kind": "exec", "src_node": "start", "src_port": "success",
                   "dst_node": "log", "dst_port": "exec_in", "enabled": True}],
        "resources": [], "groups": [], "watchers": [], "meta": {}}), encoding="utf-8")
    service = CanonicalApplicationRunService()
    outcome = service.run(CanonicalApplicationRunRequest(project_path=str(path), requested_run_id="conversation.no_input",
                                                       max_steps=5, skip_wait=True))
    return outcome


def test_canonical_no_input_run_result_supports_completion_fact(tmp_path):
    """Actual Application Owner/unique Runner; no desktop input or stub Result."""
    from dataclasses import asdict
    outcome = no_input_outcome(tmp_path)
    assert outcome.result.ok and outcome.unique_runner and not outcome.second_runner
    assert "已成功结束" in conversation_run_fact(asdict(outcome.view_model), "conversation.no_input")


@pytest.mark.parametrize("catalog", CATALOGS)
def test_formal_qt_selector_local_control_host_and_action_facts(tmp_path, monkeypatch, catalog):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from automation_studio import resident_conversation_window as ui, resident_local_control as control
    from automation_studio.ui_qt import global_hotkeys
    from automation_studio.installed_skill_product import match_installed_skill_request
    from dataclasses import asdict
    run_result = asdict(no_input_outcome(tmp_path).view_model)
    from PySide6.QtGui import QFont, QFontDatabase
    app = QApplication.instance() or QApplication([])
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 9))
    label, family, tag, discuss, request = catalog
    skill = {"entry_key": "entry." + family, "capability_id": "cap." + family,
        "display_name": label, "description": label, "intent_family": family, "semantic_tags": [tag],
        "currently_reusable_candidate": True, "side_effect_policy": "SEND_INPUT",
        "confirmation": {"entry_key": "entry." + family}}
    with local_models() as (http, base):
        service, _ = connected_service(tmp_path, base)
        state_dir = tmp_path / "resident"
        server = control.ResidentLocalControlServer(FakeHost(), FakeInbox(), state_dir=state_dir,
            request_process_stop=lambda reason: None, started_at_ms=1, conversation_activation_service=service)
        server.start()
        actual_client = control.ResidentLocalControlClient
        calls = []
        ambiguous = [False]
        class Client:
            def __init__(self, *args, **kwargs):
                self.client = actual_client(*args, **kwargs)

            def request(self, operation, payload=None):
                calls.append((operation, deepcopy(payload)))
                if operation in {control.CONTROL_KOYORI_CHAT, control.CONTROL_KOYORI_CHAT_HEALTH,
                                 control.CONTROL_KOYORI_CHAT_MODEL_CATALOG, control.CONTROL_KOYORI_CHAT_MODEL_SELECT}:
                    return self.client.request(operation, payload)
                if operation == control.CONTROL_INSTALLED_SKILL_PREVIEW:
                    return {"ok": True, "result": {"catalog": {"items": [skill], "count": 1},
                        "match": {"status": "AMBIGUOUS", "candidates": [{"skill": skill}]}
                                 if ambiguous[0] else match_installed_skill_request(payload["text"], {"items": [skill]})}}
                if operation == control.CONTROL_RUN_SNAPSHOT:
                    return {"ok": True, "result": {"found": True, "run": run_result}}
                return {"ok": True, "result": {}}

        monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
        monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
        def no_hooks(*args, **kwargs):
            raise RuntimeError("isolated Qt smoke: no global hooks")
        monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", no_hooks)
        decision = [QMessageBox.Yes]
        monkeypatch.setattr(QMessageBox, "question", lambda *args: decision[0])

        def drive(app):
            scope = inspect.currentframe().f_back.f_locals
            def idle():
                end = time.monotonic() + 8
                while scope["busy"]["value"] and time.monotonic() < end:
                    app.processEvents()
                    time.sleep(.002)
                assert not scope["busy"]["value"]
            def send(text, intent="CHAT", action=""):
                http.semantic = semantic(intent, action)
                scope["input_box"].setPlainText(text)
                scope["submit"]()
                idle()

            scope["request_chat_models"]()
            idle()
            assert scope["chat_model_select"].count() == 2
            send(discuss, "DISCUSSION")
            history = deepcopy(scope["history"])
            scope["chat_model_select"].setCurrentIndex(1)
            scope["switch_chat_model"]()
            idle()
            assert scope["history"] == history
            assert "chat.beta:2" in scope["chat_model_current"].text()
            http.clarification = True
            send(request, "ACTION_REQUEST", label)
            assert not scope["installed_skill_state"]["pending"]
            assert "等待澄清" in scope["execution_fact"].text()
            http.clarification = False
            ambiguous[0] = True
            send(request, "ACTION_REQUEST", label)
            assert "有歧义" in scope["execution_fact"].text()
            assert not scope["installed_skill_state"]["pending"]
            ambiguous[0] = False
            send(request, "ACTION_REQUEST", label)
            assert http.requests[-1]["model"] == "chat.beta:2"
            assert scope["installed_skill_state"]["pending"]
            assert "等待人工确认" in scope["execution_fact"].text()
            assert any("仅理解，尚未执行" in x["content"] for x in scope["history"])
            decision[0] = QMessageBox.No
            scope["execute_installed_skill"]()
            assert not scope["installed_skill_state"]["pending"]
            send("现在做另一个事情", "ACTION_REQUEST", "unknown action")
            assert "没有匹配" in scope["execution_fact"].text()
            assert not scope["installed_skill_state"]["pending"]
            send("先别做了", "CANCELLATION")
            assert "没有提交或执行" in scope["execution_fact"].text()
            http.fail = True
            before = len([x for x in calls if x[0] == control.CONTROL_INSTALLED_SKILL_PREVIEW])
            send(request, "ACTION_REQUEST", label)
            assert "不可用" in scope["execution_fact"].text()
            assert before == len([x for x in calls if x[0] == control.CONTROL_INSTALLED_SKILL_PREVIEW])
            decision[0] = QMessageBox.Yes
            scope["chat_model_select"].setCurrentIndex(0)
            scope["switch_chat_model"]()
            idle()
            assert "chat.beta:2" in scope["chat_model_current"].text()
            assert "生效模型未改变" in scope["status"].text()
            assert not any(op == control.CONTROL_INSTALLED_SKILL_INVOKE for op, _ in calls)
            scope["installed_skill_state"]["submission"] = {"run_id": "conversation.no_input"}
            scope["health_poll"]()
            assert "正式运行已成功结束" in scope["submitted_run_fact"].text()
            # A late completion cannot attach to the newer generation/model.
            count = len(scope["history"])
            scope["completed"]({"generation": scope["current_request"]["generation"] - 1,
                                "ok": True, "response": {"ok": True, "result": {"answer": "stale"}}})
            assert len(scope["history"]) == count
            scope["window"].grab().save(str(tmp_path / (family + "_conversation_ui.png")))
            scope["window"].close()
            return 0
        monkeypatch.setattr(QApplication, "exec", drive)
        try:
            assert ui.run_window(ui._parser().parse_args([]), state_dir) == 0
        finally:
            server.close()
            service.close()
