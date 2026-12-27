from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
import threading
import time

import pytest

from automation_studio.identity_memory_repository import default_identity_memory_root
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.persona_profile import DEFAULT_PERSONA_ID, PersonaProfileStore
from automation_studio.resident_conversational_activation import (
    CA1_CONVERSATION_HISTORY_DURABLE,
    CA1_EXECUTION_AUTHORITY,
    CA1_MEMORY_WRITE_FROM_CONVERSATION,
    KoyoriConversationActivationError,
    KoyoriConversationActivationService,
    _bootstrap_product_identity,
    _load_local_model_registry,
)
from automation_studio.resident_local_control import (
    CONTROL_KOYORI_CHAT,
    CONTROL_KOYORI_CHAT_HEALTH,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.self_knowledge import DEFAULT_SELF_ID, SelfKnowledgeStore
from automation_studio.typed_advisor_escalation import TYPED_ADVISOR_RESPONSE_SCHEMA
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID, UserMemoryStore


ROOT = Path(__file__).resolve().parents[1]


class FakeModelProxy:
    def __init__(self, *, answer: str = "晚上好。", block: threading.Event | None = None) -> None:
        self.answer = answer
        self.block = block
        self.requests: list[dict] = []

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        if self.block is not None:
            self.block.wait(timeout=2.0)
        result = ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=str(request["provider_id"]),
            model_id=str(request["model_id"]),
            request_id=str(request["request_id"]),
            candidate={
                "schema": request["response_schema"]["schema_id"],
                "summary": self.answer,
                "recommendations": [],
                "suggested_capability_ids": [],
                "risks": [],
                "confidence": 0.88,
                "needs_clarification": False,
                **({"conversation_intent": {"intent": "CHAT", "action_request": "", "action_blocked_by_context": False}}
                   if "conversation_intent" in request["response_schema"]["required"] else {}),
            },
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=0,
            direct_execution=False,
            side_effect_performed=False,
        )
        return result, 4, False, None


class FakeModelHost:
    def __init__(self, proxy: FakeModelProxy | None) -> None:
        self.proxy = proxy
        self.cancelled: list[tuple[str, str]] = []

    def resolve(self, provider_id: str, model_id: str):
        return self.proxy

    def cancel_run(self, run_id: str, *, reason: str = "") -> int:
        self.cancelled.append((run_id, reason))
        return 1


class FakeHost:
    class _Health:
        def to_dict(self):
            return {"state": "IDLE"}

    def health(self):
        return self._Health()


class FakeInbox:
    class _Health:
        def to_dict(self):
            return {"processing_request": False}

    def health(self):
        return self._Health()


class FakeChatServiceForControl:
    def health(self):
        return {
            "available": True,
            "provider_id": "provider.fake",
            "model_id": "model.fake",
            "conversation_history_durable": False,
            "execution_authority": False,
        }

    def chat(self, *, user_text, conversation_history, user_scope_id):
        class Result:
            def to_dict(self):
                return {
                    "ok": True,
                    "answer": "你好。",
                    "user_scope_id": user_scope_id,
                    "history_count": len(conversation_history),
                    "execution_authority": False,
                }
        return Result()


def _stores(tmp_path: Path):
    root = tmp_path / "identity"
    persona = PersonaProfileStore(root)
    self_store = SelfKnowledgeStore(root)
    user = UserMemoryStore(root)
    _bootstrap_product_identity(
        persona_store=persona,
        self_store=self_store,
        now_ms=1_000,
    )
    return persona, self_store, user


def _service(tmp_path: Path, proxy: FakeModelProxy):
    persona, self_store, user = _stores(tmp_path)
    service = KoyoriConversationActivationService(
        model_host=FakeModelHost(proxy),
        provider_id="provider.fake.local",
        model_id="qwen.fake",
        persona_store=persona,
        self_store=self_store,
        user_store=user,
        now_ms=lambda: 10_000,
        monotonic_ms=(lambda counter=iter(range(100_000, 200_000)): next(counter)),
    )
    return service, persona, self_store, user


def test_ca1_product_seed_materializes_persona_and_self_but_never_user_memory(tmp_path: Path) -> None:
    persona, self_store, user = _stores(tmp_path)
    profile = persona.get(DEFAULT_PERSONA_ID)
    assert profile is not None
    assert profile["display_name"] == "コヨリ"
    assert profile["provenance"]["source_kind"] == "builtin"

    self_snapshot = self_store.snapshot(self_id=DEFAULT_SELF_ID)
    assert {item["fact_id"] for item in self_snapshot.facts} >= {
        "identity.self_id",
        "identity.display_name",
        "identity.role",
    }
    assert all(item["provenance"]["source_kind"] == "product_seed" for item in self_snapshot.facts)

    user_snapshot = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    assert user_snapshot.repository_revision == 0
    assert user_snapshot.facts == ()


def test_ca1_chat_reads_pm1_identity_and_admitted_user_memory_into_fresh_d1_then_one_d2_d4_call(tmp_path: Path) -> None:
    proxy = FakeModelProxy(answer="晚上好～今天想聊点什么？")
    service, persona, self_store, user = _service(tmp_path, proxy)
    snap = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    user.admit_fact(
        user_scope_id=DEFAULT_USER_SCOPE_ID,
        fact_id="preference.reply_language",
        category="preference",
        predicate="reply_language",
        value="zh-CN",
        provenance={
            "source_kind": "explicit_user",
            "source_id": "test.explicit_user",
            "evidence_refs": [],
            "note": "explicit test admission",
        },
        expected_repository_revision=snap.repository_revision,
        expected_fact_revision=0,
        now_ms=2_000,
    )
    before_user = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    before_persona = persona.snapshot()
    before_self = self_store.snapshot(self_id=DEFAULT_SELF_ID)

    response = service.chat(
        user_text="コヨリ，晚上好",
        conversation_history=[
            {"role": "user", "content": "刚刚我们在测试聊天。"},
            {"role": "assistant", "content": "嗯，我在。"},
        ],
    )
    assert response.ok is True
    assert response.answer == "晚上好～今天想聊点什么？"
    assert response.provider_id == "provider.fake.local"
    assert response.model_id == "qwen.fake"
    assert response.admitted_user_fact_count == 1
    assert response.self_fact_count >= 3
    assert response.recent_history_turn_count == 2
    assert response.confidence == pytest.approx(0.88)

    assert len(proxy.requests) == 1
    wire = proxy.requests[0]
    assert wire["problem"]["trigger"] == "D4_REQUEST_MODEL_REASONING"
    assert wire["authority"]["direct_execution"] is False
    assert wire["authority"]["memory_write"] is False
    encoded = str(wire)
    assert "Koyori persona" in encoded
    assert "Admitted user fact preference.reply_language" in encoded
    assert "Recent user turn: 刚刚我们在测试聊天。" in encoded
    assert "Current user message: コヨリ，晚上好" in encoded

    # The chat request itself cannot mutate any PM1 authority.
    after_user = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    after_persona = persona.snapshot()
    after_self = self_store.snapshot(self_id=DEFAULT_SELF_ID)
    assert after_user.repository_revision == before_user.repository_revision
    assert after_user.state_hash == before_user.state_hash
    assert after_persona.repository_revision == before_persona.repository_revision
    assert after_persona.state_hash == before_persona.state_hash
    assert after_self.repository_revision == before_self.repository_revision
    assert after_self.state_hash == before_self.state_hash


def test_ca1_even_explicit_remember_wording_does_not_auto_write_user_memory(tmp_path: Path) -> None:
    proxy = FakeModelProxy(answer="我可以聊这件事，但这一轮不会自动写入长期记忆。")
    service, _persona, _self_store, user = _service(tmp_path, proxy)
    before = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    response = service.chat(user_text="记住：我喜欢短回复")
    after = user.snapshot(user_scope_id=DEFAULT_USER_SCOPE_ID)
    assert response.ok is True
    assert before.repository_revision == after.repository_revision == 0
    assert after.facts == ()
    assert CA1_MEMORY_WRITE_FROM_CONVERSATION is False
    assert CA1_CONVERSATION_HISTORY_DURABLE is False


def test_ca1_recent_history_is_bounded_process_local_and_oldest_turns_are_not_projected(tmp_path: Path) -> None:
    proxy = FakeModelProxy(answer="我只参考最近的几轮。")
    service, _persona, _self_store, _user = _service(tmp_path, proxy)
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"TURN_{i}"}
        for i in range(20)
    ]
    response = service.chat(user_text="继续", conversation_history=history)
    assert response.recent_history_turn_count == 8
    encoded = str(proxy.requests[0])
    assert "TURN_0" not in encoded
    assert "TURN_11" not in encoded
    assert "TURN_12" in encoded
    assert "TURN_19" in encoded


def test_ca1_one_active_conversation_no_hidden_queue(tmp_path: Path) -> None:
    gate = threading.Event()
    proxy = FakeModelProxy(answer="完成", block=gate)
    service, _persona, _self_store, _user = _service(tmp_path, proxy)
    outcome = []
    thread = threading.Thread(target=lambda: outcome.append(service.chat(user_text="first")))
    thread.start()
    deadline = time.monotonic() + 2.0
    while not service.health()["active"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.health()["active"] is True
    with pytest.raises(KoyoriConversationActivationError, match="CA1_CONVERSATION_BUSY"):
        service.chat(user_text="second")
    gate.set()
    thread.join(timeout=3.0)
    assert outcome and outcome[0].ok is True


def test_ca1_missing_model_provider_fails_closed_without_fallback(tmp_path: Path) -> None:
    persona, self_store, user = _stores(tmp_path)
    service = KoyoriConversationActivationService(
        model_host=FakeModelHost(None),
        provider_id="provider.missing",
        model_id="model.missing",
        persona_store=persona,
        self_store=self_store,
        user_store=user,
        now_ms=lambda: 10_000,
        monotonic_ms=(lambda counter=iter(range(200_000, 300_000)): next(counter)),
    )
    response = service.chat(user_text="hello")
    assert response.ok is False
    assert response.reason == "D4_MODEL_PROVIDER_UNAVAILABLE"
    assert response.answer == ""
    assert service.health()["available"] is False


def test_ca1_default_registry_is_exactly_one_loopback_ollama_provider() -> None:
    host, provider_id, model_id, registry_path = _load_local_model_registry(ROOT)
    assert provider_id == "provider.ollama.local"
    assert model_id == "qwen2.5:7b-instruct"
    assert Path(registry_path).name == "phase11c_live_local_qwen_goal_model_provider_registry.json"
    assert host.resolve(provider_id, model_id) is not None


def test_ca1_rejects_nonlocal_registry_before_model_or_user_memory_exposure(tmp_path: Path, monkeypatch) -> None:
    registry = tmp_path / "registry.json"
    registry.write_text(
        '''{
          "schema":"goal_model_provider_registry_v0_1",
          "providers":[{
            "provider_id":"provider.remote",
            "model_id":"remote",
            "worker_argv":["{python}","{project_root}/provider_workers/openai_goal_model_worker.py"],
            "settings":{"api_base_url":"https://example.com"},
            "env_allowlist":[],
            "working_directory":"{project_root}",
            "termination_grace_ms":250,
            "max_output_bytes":1048576
          }]
        }''',
        encoding="utf-8",
    )
    monkeypatch.setenv("AUTOMATION_STUDIO_CA1_MODEL_REGISTRY", str(registry))
    with pytest.raises(KoyoriConversationActivationError, match="CA1_NONLOCAL_MODEL_WORKER_FORBIDDEN"):
        _load_local_model_registry(ROOT)


def test_ca1_local_control_exposes_typed_health_and_chat_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    server = ResidentLocalControlServer(
        FakeHost(),
        FakeInbox(),
        state_dir=state_dir,
        request_process_stop=lambda _r: None,
        started_at_ms=1,
        conversation_activation_service=FakeChatServiceForControl(),
    )
    server.start()
    try:
        client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
        health = client.request(CONTROL_KOYORI_CHAT_HEALTH)
        assert health["ok"] is True
        assert health["result"]["available"] is True
        result = client.request(
            CONTROL_KOYORI_CHAT,
            {
                "user_text": "hello",
                "conversation_history": [{"role": "user", "content": "before"}],
                "user_scope_id": DEFAULT_USER_SCOPE_ID,
            },
        )
        assert result["ok"] is True
        assert result["result"]["answer"] == "你好。"
        assert result["result"]["execution_authority"] is False
    finally:
        server.close()


def test_ca1_source_has_no_runner_runtimeplan_input_shell_or_qt_orchestration_authority() -> None:
    source = (ROOT / "automation_studio" / "resident_conversational_activation.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    lowered = "\n".join(imports).lower()
    assert "runtime_plan.runner" not in lowered
    assert "input_service" not in lowered
    assert "controller" not in lowered
    assert "pyside" not in lowered
    assert "subprocess" not in lowered
    assert CA1_EXECUTION_AUTHORITY is False
    assert "conversation_auto_promotes_to_user_memory\": False" in source


def test_ca1_is_materialized_by_resident_process_and_reached_only_through_typed_control() -> None:
    process_source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    control_source = (ROOT / "automation_studio" / "resident_local_control.py").read_text(encoding="utf-8")
    assert "KoyoriConversationActivationService.create_default" in process_source
    assert "conversation_activation_service=self._conversation_activation_service" in process_source
    assert 'CONTROL_KOYORI_CHAT = "koyori_chat"' in control_source
    assert 'CONTROL_KOYORI_CHAT_HEALTH = "koyori_chat_health"' in control_source
    assert "self._conversation_activation_service.chat(" in control_source


def test_ca1_terminal_cli_is_client_only_and_has_no_memory_model_or_execution_authority() -> None:
    source = (ROOT / "automation_studio" / "koyori_ca1_chat_cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    joined = "\n".join(imports)
    assert "resident_local_control" in joined
    assert "persona_profile" not in joined
    assert "self_knowledge" not in joined
    assert "reasoning_resource_adapters" not in joined
    assert "goal_model_provider_host" not in joined
    assert "runtime_plan" not in joined
    assert "subprocess" not in joined


def test_ca1_exposes_same_host_owned_bounded_d4_adapter_for_product_ra2_without_new_runtime(tmp_path: Path) -> None:
    proxy = FakeModelProxy(answer="bounded advice")
    service, _persona, _self_store, _user = _service(tmp_path, proxy)
    adapter = service.create_reasoning_adapter(timeout_ms=5_000)
    assert adapter.execution_authority is False
    assert adapter.cognitive_state_mutation_authority is False
    assert adapter.automatic_retry is False
    assert adapter.recursive_consultation is False
