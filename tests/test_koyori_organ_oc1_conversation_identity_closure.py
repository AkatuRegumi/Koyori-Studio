from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
import threading
import time

from automation_studio.identity_memory_repository import default_identity_memory_root
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.persona_profile import PersonaProfileStore
from automation_studio.resident_conversational_activation import (
    KoyoriConversationActivationService,
    _bootstrap_product_identity,
)
from automation_studio.resident_local_control import (
    CONTROL_KOYORI_CHAT_CANCEL,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.self_knowledge import SelfKnowledgeStore
from automation_studio.typed_advisor_escalation import TYPED_ADVISOR_RESPONSE_SCHEMA
from automation_studio.user_memory import UserMemoryStore


ROOT = Path(__file__).resolve().parents[1]


class _BlockingProxy:
    def __init__(self, gate: threading.Event) -> None:
        self.gate = gate
        self.requests: list[dict] = []

    def invoke_bounded(self, request, timeout_ms):
        self.requests.append(deepcopy(request))
        self.gate.wait(timeout=2.0)
        return (
            ConstrainedGoalModelProviderResult(
                ok=True,
                provider_id=str(request["provider_id"]),
                model_id=str(request["model_id"]),
                request_id=str(request["request_id"]),
                candidate={
                    "schema": request["response_schema"]["schema_id"],
                    "summary": "收到。",
                    "recommendations": [],
                    "suggested_capability_ids": [],
                    "risks": [],
                    "confidence": 0.9,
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
            ),
            1,
            False,
            None,
        )


class _ModelHost:
    def __init__(self, proxy: _BlockingProxy) -> None:
        self.proxy = proxy
        self.cancelled: list[tuple[str, str]] = []

    def resolve(self, provider_id: str, model_id: str):
        return self.proxy

    def cancel_run(self, run_id: str, *, reason: str = "") -> int:
        self.cancelled.append((run_id, reason))
        return 1


class _Host:
    class _Health:
        def to_dict(self):
            return {"state": "IDLE"}

    def health(self):
        return self._Health()


class _Inbox:
    class _Health:
        def to_dict(self):
            return {"processing_request": False}

    def health(self):
        return self._Health()


class _ChatControl:
    def __init__(self) -> None:
        self.cancel_reasons: list[str] = []

    def health(self):
        return {"available": True}

    def cancel_active(self, *, reason: str):
        self.cancel_reasons.append(reason)
        return {
            "cancel_requested": True,
            "cancelled_provider_calls": 1,
            "execution_authority": False,
            "memory_write_authority": False,
        }


def _identity_service(tmp_path: Path, gate: threading.Event):
    identity = tmp_path / "identity"
    persona = PersonaProfileStore(identity)
    self_store = SelfKnowledgeStore(identity)
    user_store = UserMemoryStore(identity)
    _bootstrap_product_identity(
        persona_store=persona,
        self_store=self_store,
        now_ms=1_000,
    )
    host = _ModelHost(_BlockingProxy(gate))
    service = KoyoriConversationActivationService(
        model_host=host,
        provider_id="provider.fake.local",
        model_id="model.fake",
        persona_store=persona,
        self_store=self_store,
        user_store=user_store,
        now_ms=lambda: 10_000,
        monotonic_ms=(lambda counter=iter(range(100_000, 200_000)): next(counter)),
    )
    return service, host


def test_oc1_ca1_cancel_is_bounded_lifecycle_control_not_new_authority(tmp_path: Path) -> None:
    gate = threading.Event()
    service, host = _identity_service(tmp_path, gate)
    results = []
    thread = threading.Thread(
        target=lambda: results.append(service.chat(user_text="先想一下")),
        daemon=True,
    )
    thread.start()

    deadline = time.monotonic() + 2.0
    active_id = ""
    while time.monotonic() < deadline:
        health = service.health()
        active_id = str(health.get("active_cognitive_state_id", "") or "")
        if health.get("active") and active_id:
            break
        time.sleep(0.01)

    assert active_id
    receipt = service.cancel_active(reason="oc1_user_stop")
    assert receipt["cancel_requested"] is True
    assert receipt["cancelled_provider_calls"] == 1
    assert receipt["memory_write_authority"] is False
    assert receipt["execution_authority"] is False
    assert host.cancelled == [(f"cognition:{active_id}", "oc1_user_stop")]

    gate.set()
    thread.join(timeout=3.0)
    assert not thread.is_alive()


def test_oc1_local_control_exposes_typed_identity_chat_cancel_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    chat = _ChatControl()
    server = ResidentLocalControlServer(
        _Host(),
        _Inbox(),
        state_dir=state_dir,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        conversation_activation_service=chat,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
        response = client.request(
            CONTROL_KOYORI_CHAT_CANCEL,
            {"reason": "conversation_stop"},
        )
        assert response["ok"] is True
        assert response["result"]["cancel_requested"] is True
        assert response["result"]["execution_authority"] is False
        assert chat.cancel_reasons == ["conversation_stop"]
    finally:
        server.close()


def test_oc1_normal_conversation_defaults_to_existing_ca1_identity_chat_and_keeps_other_modes_explicit() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    ast.parse(source)

    assert 'current_request = {"generation": 0, "cancel_requested": False, "mode": "koyori_chat", "teaching_ack": ""}' in source
    assert "CONTROL_KOYORI_CHAT" in source
    assert "CONTROL_KOYORI_CHAT_HEALTH" in source
    assert "CONTROL_KOYORI_CHAT_CANCEL" in source
    assert '"user_scope_id": "local_owner"' in source

    # Ordinary chat does not require the visual-consultation model picker.
    assert 'consultation_mode = QCheckBox("看屏幕 / 指定模型", central)' in source
    assert "_set_consultation_widgets_visible(enabled)" in source
    assert "if consultation_mode.isChecked():" in source
    assert "target=identity_chat_worker" in source
    assert "consultation_history: list[dict[str, str]] = []" in source
    assert "consultation_snapshot" in source
    assert 'append_message("consultation", answer)' in source
    assert 'present_koyori_expression(answer, kind=ExpressionKind.REPLY, priority=20, source_refs=("resident.consultation.answer",))' not in source

    # Teaching and visual consultation are presentation modes around the same
    # Koyori identity, not alternate Persona/UserMemory owners.
    assert "if enabled and consultation_mode.isChecked():" in source
    assert "if enabled and teaching_mode.isChecked():" in source
    assert "Koyori 身份上下文已连接" in source
    assert "仍由同一个 Koyori 承接" in source
    assert "不改变 Koyori 身份或长期记忆" in source


def test_oc1_conversation_surface_does_not_import_identity_stores_or_gain_memory_execution_authority() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    for forbidden in (
        "automation_studio.persona_profile",
        "automation_studio.self_knowledge",
        "automation_studio.user_memory",
        "automation_studio.runtime_plan.runner",
        "automation_studio.input_service",
    ):
        assert forbidden not in imported

    assert '"identity_memory_write_authority": False' in source
    assert '"direct_runner_authority": False' in source
    assert '"direct_input_authority": False' in source
    assert "CONTROL_RUN_COMMAND" not in source
    assert "CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL" not in source
