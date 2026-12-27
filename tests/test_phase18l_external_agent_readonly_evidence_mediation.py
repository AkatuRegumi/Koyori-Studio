from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    ExternalAgentDialogueService,
    ExternalAgentDialogueStartRequest,
)
from automation_studio.external_agent_readonly_evidence_mediation import (
    EVIDENCE_CONTEXT_CURRENT,
    EVIDENCE_CONTEXT_RECENT,
    EVIDENCE_OBSERVATION_CURRENT,
    EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA,
    ExternalAgentEvidenceMediationError,
    ExternalAgentEvidenceMediationRequest,
    ExternalAgentReadonlyEvidenceMediator,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)
from automation_studio.resident_local_control import (
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_START,
    CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]
UNSUPPORTED_EVIDENCE_ID = "external.evidence.shell_dump"

REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_external_agent_readonly_evidence_mediation",
    "serial": False,
    "parallel_safe": True,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}


class _FakeContextService:
    def __init__(self, *, oversized: bool = False) -> None:
        self.oversized = oversized
        self.current_calls = 0
        self.recent_calls = 0

    def current(self, *, refresh_observation: bool = False):
        self.current_calls += 1
        blob = "x" * 220_000 if self.oversized else "bounded"
        return {
            "schema": "resident_context_ring_v0_1",
            "sample": {
                "sample_id": "resident.context.fixture",
                "sampled_at_ms": 1234,
                "projection": {"state": "IDLE", "blob": blob},
                "environment": {"observation_generation": 7},
                "observation": {
                    "frame_id": "frame.fixture",
                    "generation": 7,
                    "fresh": True,
                },
                "detached_snapshot": True,
            },
            "execution_authority": False,
            "raw_pixel_payload_persisted": False,
        }

    def recent(self, *, limit: int = 4, since_ms: int = 0):
        self.recent_calls += 1
        return {
            "schema": "resident_context_ring_v0_1",
            "samples": [
                {
                    "sample_id": f"resident.context.recent.{idx}",
                    "sampled_at_ms": 1200 + idx,
                    "projection": {"state": "IDLE"},
                    "environment": {"observation_generation": idx},
                    "observation": {"generation": idx},
                    "detached_snapshot": True,
                }
                for idx in range(min(limit, 3))
            ],
            "execution_authority": False,
            "raw_pixel_payload_persisted": False,
        }

    def health(self):
        return {"ok": True, "execution_authority": False}


def _host() -> BoundedExternalIntegrationHost:
    spec = ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.phase18l.agent",
        adapter_id="adapter.fixture.process",
        worker_argv=(sys.executable, str(ROOT / "integration_workers" / "phase18l_fixture_external_agent_evidence_worker.py")),
        endpoint_identity="fixture.phase18l.agent",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.agent.dialogue.evidence",
                external_name="agent.dialogue.evidence",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )
    return BoundedExternalIntegrationHost([spec], project_root=ROOT)


def _start(goal: str = "Need policy-admitted read-only evidence.") -> ExternalAgentDialogueStartRequest:
    return ExternalAgentDialogueStartRequest(
        request_id="phase18l.test.start",
        provider_id="provider.fixture.phase18l.agent",
        capability_id="external.agent.dialogue.evidence",
        goal_text=goal,
        locale="zh-CN",
        context={"scene_generation": 12},
        constraints=("Advisory only.",),
        timeout_ms=3000,
    )


def test_phase18l_pending_fact_preserves_external_evidence_proposals_as_non_authority() -> None:
    service = ExternalAgentDialogueService(_host())
    first = service.start(_start())
    assert first.status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP
    pending = service.pending_for(first.dialogue_id)
    assert pending["suggested_capability_ids"] == [
        EVIDENCE_CONTEXT_CURRENT,
        EVIDENCE_CONTEXT_RECENT,
        EVIDENCE_OBSERVATION_CURRENT,
        UNSUPPORTED_EVIDENCE_ID,
    ]
    assert pending["runtime_authority"] is False
    assert service.pending_for("missing") == {}


def test_phase18l_mediator_admits_only_host_allowlisted_proposals_and_finishes_turn_two() -> None:
    dialogue = ExternalAgentDialogueService(_host())
    context = _FakeContextService()
    mediator = ExternalAgentReadonlyEvidenceMediator(dialogue, context)
    first = dialogue.start(_start())

    result = mediator.mediate(ExternalAgentEvidenceMediationRequest(
        dialogue_id=first.dialogue_id,
        reply_request_id="phase18l.test.reply",
        recent_limit=3,
        timeout_ms=3000,
    )).to_dict()

    assert result["ok"] is True
    assert result["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
    assert result["admitted_capability_ids"] == [
        EVIDENCE_CONTEXT_CURRENT,
        EVIDENCE_CONTEXT_RECENT,
        EVIDENCE_OBSERVATION_CURRENT,
    ]
    assert result["rejected_capability_ids"] == [UNSUPPORTED_EVIDENCE_ID]
    bundle = result["evidence_bundle"]
    assert bundle["schema"] == EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA
    assert bundle["item_count"] == 3
    assert bundle["raw_pixels"] is False
    assert result["external_proposal_is_authority"] is False
    assert result["automatic_new_resident_request"] is False
    assert result["runner_creation"] is False
    assert dialogue.pending() == []
    assert context.current_calls == 1
    assert context.recent_calls == 1


def test_phase18l_explicit_capability_narrowing_cannot_expand_beyond_external_proposal_or_host_allowlist() -> None:
    dialogue = ExternalAgentDialogueService(_host())
    mediator = ExternalAgentReadonlyEvidenceMediator(dialogue, _FakeContextService())
    first = dialogue.start(_start())

    with pytest.raises(ExternalAgentEvidenceMediationError, match="NO_ADMITTED_CAPABILITY"):
        mediator.mediate(ExternalAgentEvidenceMediationRequest(
            dialogue_id=first.dialogue_id,
            reply_request_id="phase18l.test.invalid.expand",
            capability_ids=("resident.evidence.not_proposed",),
            timeout_ms=3000,
        ))
    assert dialogue.pending_for(first.dialogue_id)

    result = mediator.mediate(ExternalAgentEvidenceMediationRequest(
        dialogue_id=first.dialogue_id,
        reply_request_id="phase18l.test.narrow",
        capability_ids=(EVIDENCE_CONTEXT_CURRENT,),
        timeout_ms=3000,
    )).to_dict()
    assert result["admitted_capability_ids"] == [EVIDENCE_CONTEXT_CURRENT]
    # The fixture expects all three evidence kinds, so a human terminal is fine;
    # this assertion is about authority narrowing, not fixture resolution quality.
    assert result["dialogue_result"]["turn_count"] == 2


def test_phase18l_unsupported_only_proposal_is_rejected_before_pending_fact_is_consumed() -> None:
    dialogue = ExternalAgentDialogueService(_host())
    mediator = ExternalAgentReadonlyEvidenceMediator(dialogue, _FakeContextService())
    first = dialogue.start(_start("UNSUPPORTED_ONLY"))
    assert first.status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP

    with pytest.raises(ExternalAgentEvidenceMediationError, match="NO_ADMITTED_CAPABILITY"):
        mediator.mediate(ExternalAgentEvidenceMediationRequest(
            dialogue_id=first.dialogue_id,
            reply_request_id="phase18l.test.unsupported",
            timeout_ms=3000,
        ))
    assert dialogue.pending_for(first.dialogue_id)["dialogue_id"] == first.dialogue_id
    assert _host().active_worker_count() == 0


def test_phase18l_oversized_evidence_fails_before_external_turn_and_preserves_pending() -> None:
    dialogue = ExternalAgentDialogueService(_host())
    mediator = ExternalAgentReadonlyEvidenceMediator(dialogue, _FakeContextService(oversized=True))
    first = dialogue.start(_start())
    with pytest.raises(ExternalAgentEvidenceMediationError, match="BUNDLE_TOO_LARGE"):
        mediator.mediate(ExternalAgentEvidenceMediationRequest(
            dialogue_id=first.dialogue_id,
            reply_request_id="phase18l.test.oversize",
            capability_ids=(EVIDENCE_CONTEXT_CURRENT,),
            timeout_ms=3000,
        ))
    assert dialogue.pending_for(first.dialogue_id)


def test_phase18l_resident_control_can_explicitly_mediate_evidence_without_manual_followup_payload(tmp_path: Path) -> None:
    host = _host()
    context = _FakeContextService()
    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        context_service=context,  # type: ignore[arg-type]
        external_integration_host=host,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path, timeout_s=5.0)
        start = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_START, {
            "request_id": "phase18l.control.start",
            "provider_id": "provider.fixture.phase18l.agent",
            "capability_id": "external.agent.dialogue.evidence",
            "goal_text": "Need policy-admitted read-only evidence.",
            "locale": "zh-CN",
            "context": {},
            "constraints": ["Advisory only."],
            "timeout_ms": 3000,
        })
        assert start["ok"] is True
        first = start["result"]
        assert first["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP

        mediated = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_EVIDENCE, {
            "dialogue_id": first["dialogue_id"],
            "reply_request_id": "phase18l.control.reply",
            "recent_limit": 3,
            "timeout_ms": 3000,
        })
        assert mediated["ok"] is True
        result = mediated["result"]
        assert result["ok"] is True
        assert result["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
        assert result["explicit_resident_control_required"] is True
        assert result["raw_pixel_payload_in_external_evidence"] is False
        assert result["runner_creation"] is False

        pending = client.request(CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES, {})
        assert pending["result"]["count"] == 0
        assert host.active_worker_count() == 0
    finally:
        server.close()


def test_phase18l_core_evidence_surfaces_have_no_mcp_runner_input_or_shell_imports() -> None:
    for relative in (
        "automation_studio/external_agent_readonly_evidence_mediation.py",
        "automation_studio/external_agent_bounded_dialogue.py",
        "automation_studio/resident_local_control.py",
    ):
        tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        forbidden_prefixes = (
            "mcp",
            "automation_studio.runtime_plan.runner",
            "automation_studio.input_service",
            "subprocess",
        )
        assert not any(
            name == prefix or name.startswith(prefix + ".")
            for name in imports
            for prefix in forbidden_prefixes
        ), (relative, sorted(imports))
