from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

from automation_studio.external_agent_collaboration import (
    EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
    EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
    EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
    ExternalAgentCollaborationError,
    ExternalAgentCollaborationRequest,
    collaborate_external_agent,
    strict_external_agent_response,
)
from automation_studio.resident_local_control import (
    CONTROL_EXTERNAL_AGENT_HANDOFF,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)


ROOT = Path(__file__).resolve().parents[1]

REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_external_agent_collaboration_contract",
    "serial": False,
    "parallel_safe": True,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}


def _host() -> BoundedExternalIntegrationHost:
    spec = ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.phase18j.agent",
        adapter_id="adapter.fixture.process",
        worker_argv=(sys.executable, str(ROOT / "integration_workers" / "phase18j_fixture_external_agent_worker.py")),
        endpoint_identity="fixture.phase18j.agent",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.agent.collaborate",
                external_name="agent.collaborate",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )
    return BoundedExternalIntegrationHost([spec], project_root=ROOT)


def _request(goal: str) -> ExternalAgentCollaborationRequest:
    return ExternalAgentCollaborationRequest(
        request_id="phase18j.test.collaboration",
        provider_id="provider.fixture.phase18j.agent",
        capability_id="external.agent.collaborate",
        goal_text=goal,
        locale="zh-CN",
        context={"scene_generation": 7, "note": "bounded fixture"},
        constraints=("No direct execution.",),
        timeout_ms=3000,
    )


def test_phase18j_strict_external_agent_response_accepts_typed_advice() -> None:
    result = strict_external_agent_response({
        "schema": EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
        "status": EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
        "summary": "typed advice",
        "recommendations": ["inspect evidence"],
        "suggested_capability_ids": ["core.log"],
        "evidence_requests": ["fresh SceneState"],
        "confidence": 0.8,
        "requires_human": False,
    })
    assert result["status"] == EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE
    assert result["requires_human"] is False


def test_phase18j_strict_external_agent_response_rejects_status_human_mismatch() -> None:
    with pytest.raises(ExternalAgentCollaborationError, match="STATUS_HUMAN_MISMATCH"):
        strict_external_agent_response({
            "schema": EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
            "status": EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
            "summary": "bad",
            "recommendations": [],
            "suggested_capability_ids": [],
            "evidence_requests": [],
            "confidence": 0.5,
            "requires_human": True,
        })


def test_phase18j_protocol_neutral_external_agent_handoff_returns_one_advisory_packet() -> None:
    host = _host()
    result = collaborate_external_agent(host, _request("Please collaborate once."))
    payload = result.to_dict()
    assert payload["ok"] is True
    assert payload["terminal_status"] == EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE
    assert payload["attempt_count"] == 1
    assert payload["advisory"]["schema"] == EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA
    assert payload["automatic_retry"] is False
    assert payload["automatic_new_resident_request"] is False
    assert payload["pending_execution_queue"] is False
    assert payload["runner_creation"] is False
    assert host.active_worker_count() == 0


def test_phase18j_external_agent_human_and_input_required_are_terminal_without_resume() -> None:
    host = _host()
    human = collaborate_external_agent(host, _request("FORCE_HUMAN"))
    assert human.ok is False
    assert human.terminal_status == EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED
    assert human.human_intervention_required is True
    assert human.error_code == "EXTERNAL_AGENT_REQUIRES_HUMAN"

    input_required = collaborate_external_agent(host, _request("NEED_INPUT"))
    payload = input_required.to_dict()
    assert payload["ok"] is False
    assert payload["terminal_status"] == EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED
    assert payload["error_code"] == "EXTERNAL_AGENT_INPUT_REQUIRED"
    assert payload["input_required"]["continuation_state"] == "fixture-state-not-resumed"
    assert payload["automatic_retry"] is False
    assert payload["old_request_resumed"] is False
    assert payload["pending_execution_queue"] is False
    assert host.active_worker_count() == 0


def test_phase18j_collaboration_and_resident_control_have_no_mcp_imports() -> None:
    for relative in (
        "automation_studio/external_agent_collaboration.py",
        "automation_studio/resident_local_control.py",
        "automation_studio/resident_product_process.py",
    ):
        source = (ROOT / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        assert not any(name == "mcp" or name.startswith("mcp.") for name in imports), relative


def test_phase18j_collaboration_request_rejects_oversized_or_extra_payload() -> None:
    with pytest.raises(ExternalAgentCollaborationError, match="ADDITIONAL_FIELD"):
        ExternalAgentCollaborationRequest.from_dict({
            "request_id": "r1",
            "provider_id": "p1",
            "capability_id": "c1",
            "goal_text": "goal",
            "locale": "zh-CN",
            "unexpected": True,
        })


def test_phase18j_resident_local_control_reaches_same_protocol_neutral_host(tmp_path: Path) -> None:
    host = _host()
    server = ResidentLocalControlServer(
        object(),  # external-agent handoff does not touch the application host
        object(),  # nor the Resident request inbox
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        external_integration_host=host,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path, timeout_s=5.0)
        response = client.request(
            CONTROL_EXTERNAL_AGENT_HANDOFF,
            {
                "request_id": "phase18j.control.test",
                "provider_id": "provider.fixture.phase18j.agent",
                "capability_id": "external.agent.collaborate",
                "goal_text": "Collaborate once through Resident control.",
                "locale": "zh-CN",
                "context": {},
                "constraints": ["Advisory only."],
                "timeout_ms": 3000,
            },
        )
        assert response["ok"] is True
        result = response["result"]
        assert result["ok"] is True
        assert result["terminal_status"] == EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE
        assert result["automatic_new_resident_request"] is False
        assert result["runner_creation"] is False
        assert host.active_worker_count() == 0
    finally:
        server.close()
