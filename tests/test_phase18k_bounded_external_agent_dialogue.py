from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    EXTERNAL_AGENT_DIALOGUE_HUMAN,
    EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
    ExternalAgentDialogueError,
    ExternalAgentDialogueReplyRequest,
    ExternalAgentDialogueService,
    ExternalAgentDialogueStartRequest,
    strict_external_agent_dialogue_response,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)
from automation_studio.resident_local_control import (
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_START,
    CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]

REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_bounded_external_agent_dialogue",
    "serial": False,
    "parallel_safe": True,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}


def _host() -> BoundedExternalIntegrationHost:
    spec = ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.phase18k.agent",
        adapter_id="adapter.fixture.process",
        worker_argv=(sys.executable, str(ROOT / "integration_workers" / "phase18k_fixture_external_agent_dialogue_worker.py")),
        endpoint_identity="fixture.phase18k.agent",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.agent.dialogue",
                external_name="agent.dialogue",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )
    return BoundedExternalIntegrationHost([spec], project_root=ROOT)


def _start_request(goal: str = "Need one bounded follow-up.") -> ExternalAgentDialogueStartRequest:
    return ExternalAgentDialogueStartRequest(
        request_id="phase18k.test.start",
        provider_id="provider.fixture.phase18k.agent",
        capability_id="external.agent.dialogue",
        goal_text=goal,
        locale="zh-CN",
        context={"scene_generation": 8},
        constraints=("Advisory only.",),
        timeout_ms=3000,
    )


def test_phase18k_strict_response_requires_followup_prompt_only_for_followup() -> None:
    parsed = strict_external_agent_dialogue_response({
        "schema": EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
        "status": EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
        "summary": "need evidence",
        "recommendations": [],
        "suggested_capability_ids": [],
        "evidence_requests": ["fresh scene"],
        "followup_prompt": "Provide fresh scene evidence.",
        "confidence": 0.8,
        "requires_human": False,
    })
    assert parsed["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP
    with pytest.raises(ExternalAgentDialogueError, match="FOLLOWUP_PROMPT_UNEXPECTED"):
        strict_external_agent_dialogue_response({
            **parsed,
            "status": EXTERNAL_AGENT_DIALOGUE_ADVICE,
        })


def test_phase18k_two_explicit_turns_finish_with_advice_and_no_pending_fact() -> None:
    host = _host()
    service = ExternalAgentDialogueService(host)
    first = service.start(_start_request())
    assert first.status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP
    assert first.terminal is False
    assert first.turn_count == 1
    assert first.pending_followup["status"] == "PENDING_FOLLOWUP"
    assert first.to_dict()["automatic_followup"] is False
    assert len(service.pending()) == 1

    second = service.reply(ExternalAgentDialogueReplyRequest(
        dialogue_id=first.dialogue_id,
        reply_request_id="phase18k.test.reply",
        followup_context={"fresh_scene": {"generation": 9}},
        timeout_ms=3000,
    ))
    payload = second.to_dict()
    assert payload["ok"] is True
    assert payload["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
    assert payload["turn_count"] == 2
    assert payload["terminal"] is True
    assert payload["recursive_followup_allowed"] is False
    assert payload["automatic_new_resident_request"] is False
    assert payload["runner_creation"] is False
    assert service.pending() == []
    assert host.active_worker_count() == 0


def test_phase18k_second_followup_request_is_terminalized_without_third_turn() -> None:
    host = _host()
    service = ExternalAgentDialogueService(host)
    first = service.start(_start_request())
    second = service.reply(ExternalAgentDialogueReplyRequest(
        dialogue_id=first.dialogue_id,
        reply_request_id="phase18k.test.reply.third",
        followup_context={"force_third_turn": True},
        timeout_ms=3000,
    ))
    payload = second.to_dict()
    assert payload["ok"] is False
    assert payload["status"] == EXTERNAL_AGENT_DIALOGUE_HUMAN
    assert payload["human_intervention_required"] is True
    assert payload["error_code"] == "EXTERNAL_AGENT_DIALOGUE_FOLLOWUP_BUDGET_EXHAUSTED"
    assert payload["turn_count"] == 2
    assert service.pending() == []
    assert host.active_worker_count() == 0


def test_phase18k_followup_fact_is_single_use_and_cannot_resume_twice() -> None:
    service = ExternalAgentDialogueService(_host())
    first = service.start(_start_request())
    reply = ExternalAgentDialogueReplyRequest(
        dialogue_id=first.dialogue_id,
        reply_request_id="phase18k.test.reply.once",
        followup_context={"evidence": "fresh"},
        timeout_ms=3000,
    )
    service.reply(reply)
    with pytest.raises(ExternalAgentDialogueError, match="NOT_PENDING"):
        service.reply(ExternalAgentDialogueReplyRequest(
            dialogue_id=first.dialogue_id,
            reply_request_id="phase18k.test.reply.twice",
            followup_context={"evidence": "duplicate"},
            timeout_ms=3000,
        ))


def test_phase18k_direct_advice_and_human_paths_remain_one_turn_terminal() -> None:
    service = ExternalAgentDialogueService(_host())
    advice = service.start(_start_request("DIRECT_ADVICE"))
    assert advice.ok is True
    assert advice.status == EXTERNAL_AGENT_DIALOGUE_ADVICE
    assert advice.turn_count == 1
    assert advice.terminal is True

    human = service.start(ExternalAgentDialogueStartRequest(
        request_id="phase18k.test.human",
        provider_id="provider.fixture.phase18k.agent",
        capability_id="external.agent.dialogue",
        goal_text="FORCE_HUMAN",
        locale="zh-CN",
        context={},
        constraints=(),
        timeout_ms=3000,
    ))
    assert human.ok is False
    assert human.status == EXTERNAL_AGENT_DIALOGUE_HUMAN
    assert human.human_intervention_required is True
    assert human.turn_count == 1
    assert service.pending() == []


def test_phase18k_dialogue_core_surfaces_have_no_mcp_imports() -> None:
    for relative in (
        "automation_studio/external_agent_bounded_dialogue.py",
        "automation_studio/resident_local_control.py",
        "automation_studio/resident_product_process.py",
    ):
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        assert not any(name == "mcp" or name.startswith("mcp.") for name in imports), relative


def test_phase18k_resident_control_exposes_explicit_start_reply_and_pending_fact(tmp_path: Path) -> None:
    host = _host()
    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        external_integration_host=host,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path, timeout_s=5.0)
        start = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_START, {
            "request_id": "phase18k.control.start",
            "provider_id": "provider.fixture.phase18k.agent",
            "capability_id": "external.agent.dialogue",
            "goal_text": "Need one bounded follow-up.",
            "locale": "zh-CN",
            "context": {},
            "constraints": ["Advisory only."],
            "timeout_ms": 3000,
        })
        assert start["ok"] is True
        first = start["result"]
        assert first["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP
        assert first["reply_requires_explicit_control"] is True
        assert first["automatic_followup"] is False

        pending = client.request(CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES, {})
        assert pending["ok"] is True
        assert pending["result"]["count"] == 1
        assert pending["result"]["pending_execution_queue"] is False

        reply = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY, {
            "dialogue_id": first["dialogue_id"],
            "reply_request_id": "phase18k.control.reply",
            "followup_context": {"fresh_scene": {"generation": 10}},
            "timeout_ms": 3000,
        })
        assert reply["ok"] is True
        final = reply["result"]
        assert final["ok"] is True
        assert final["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
        assert final["turn_count"] == 2
        assert final["automatic_new_resident_request"] is False
        assert final["runner_creation"] is False

        pending_after = client.request(CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES, {})
        assert pending_after["result"]["count"] == 0
        assert host.active_worker_count() == 0
    finally:
        server.close()
