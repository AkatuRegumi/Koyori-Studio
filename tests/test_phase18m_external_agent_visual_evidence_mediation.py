from __future__ import annotations

import ast
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    ExternalAgentDialogueService,
    ExternalAgentDialogueStartRequest,
)
from automation_studio.external_agent_visual_evidence_mediation import (
    EVIDENCE_VISUAL_CURRENT,
    EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA,
    ExternalAgentVisualEvidenceMediationError,
    ExternalAgentVisualEvidenceMediationRequest,
    ExternalAgentVisualEvidenceMediator,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost,
    ExternalCapabilityPolicyRule,
    ExternalIntegrationWorkerSpec,
)
from automation_studio.resident_local_control import (
    CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE,
    CONTROL_EXTERNAL_AGENT_DIALOGUE_START,
    CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.resident_visual_context import ResidentVisualContextService


ROOT = Path(__file__).resolve().parents[1]
UNSUPPORTED_VISUAL_ID = "external.evidence.file.read_any"

REGRESSION_META = {
    "tiers": ["full"],
    "area": "resident_external_agent_visual_evidence_mediation",
    "serial": False,
    "parallel_safe": True,
    "writes": [],
    "source_chain": False,
    "materializes_shared_artifact": False,
}


class _Detached:
    def __init__(self, payload: bytes, frame_id: int = 1) -> None:
        self.payload = payload
        self.ok = True
        self.reason = "VISUAL_FRAME_OK"
        self.observation_session_id = "obs.phase18m"
        self.frame_manifest = {
            "frame_id": frame_id,
            "backend_id": "fixture_existing_resident_observation",
            "backend_generation": 3,
            "device_generation": 2,
            "window_generation": 1,
            "source_generation": 4,
            "coordinate_space": "screen",
            "capture_region": [0, 0, 12, 8],
            "content_size": [12, 8],
            "pixel_format": "RGB",
            "byte_size": len(payload),
            "frame_age_ms": 2.0,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "reason": self.reason,
            "observation_session_id": self.observation_session_id,
            "frame_manifest": dict(self.frame_manifest),
            "payload_byte_size": len(self.payload),
            "payload_exposed_in_mapping": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
        }


class _VisualHost:
    def __init__(self) -> None:
        self.calls = 0

    def detach_environment_visual_frame(self, *, refresh_observation: bool = True):
        self.calls += 1
        width, height = 12, 8
        # Deterministic RGB pattern; the fixture worker must read the emitted PNG
        # bytes and verify the exact host-provided SHA before returning advice.
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                pixels.extend(((x * 17) % 256, (y * 29) % 256, ((x + y) * 11) % 256))
        return _Detached(bytes(pixels), self.calls)


class _Context:
    def current(self, *, refresh_observation: bool = False):
        return {"sample": {"sample_id": "phase18m.current", "observation": {"fresh": True}}}

    def recent(self, *, limit: int = 6, since_ms: int = 0):
        return {"samples": []}


class _InvalidVisualService:
    def __init__(self, *, reason: str = "VISUAL_CONTEXT_SOURCE_UNAVAILABLE") -> None:
        self.reason = reason
        self.calls = 0

    def materialize_evidence_set(self, *, refresh_observation: bool = True):
        self.calls += 1
        return {
            "ok": False,
            "reason": self.reason,
            "artifacts": [],
            "second_capture_producer": False,
            "framelease_escaped": False,
            "raw_pixel_payload_in_control_response": False,
            "execution_authority": False,
        }


class _ControlHost:
    def health(self):
        return SimpleNamespace(to_dict=lambda: {"state": "IDLE"})


class _ControlInbox:
    def health(self):
        return SimpleNamespace(to_dict=lambda: {})


def _host() -> BoundedExternalIntegrationHost:
    spec = ExternalIntegrationWorkerSpec(
        provider_id="provider.fixture.phase18m.agent",
        adapter_id="adapter.fixture.process",
        worker_argv=(sys.executable, str(ROOT / "integration_workers" / "phase18m_fixture_external_agent_visual_evidence_worker.py")),
        endpoint_identity="fixture.phase18m.agent",
        capability_policy=(
            ExternalCapabilityPolicyRule(
                capability_id="external.agent.dialogue.visual_evidence",
                external_name="agent.dialogue.visual_evidence",
                side_effect_class="OBSERVE",
                allow_invoke=True,
            ),
        ),
        working_directory=str(ROOT),
        termination_grace_ms=80,
    )
    return BoundedExternalIntegrationHost([spec], project_root=ROOT)


def _start(goal: str = "Need the current visual evidence.") -> ExternalAgentDialogueStartRequest:
    return ExternalAgentDialogueStartRequest(
        request_id="phase18m.test.start",
        provider_id="provider.fixture.phase18m.agent",
        capability_id="external.agent.dialogue.visual_evidence",
        goal_text=goal,
        locale="zh-CN",
        context={"runtime_authority_requested": False},
        constraints=("Advisory only.",),
        timeout_ms=3000,
    )


def _visual_service(tmp_path: Path) -> tuple[ResidentVisualContextService, _VisualHost]:
    host = _VisualHost()
    service = ResidentVisualContextService(host, _Context(), state_dir=tmp_path)
    return service, host


def test_phase18m_pending_visual_proposal_is_not_authority() -> None:
    service = ExternalAgentDialogueService(_host())
    first = service.start(_start())
    assert first.status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP
    pending = service.pending_for(first.dialogue_id)
    assert pending["suggested_capability_ids"] == [EVIDENCE_VISUAL_CURRENT, UNSUPPORTED_VISUAL_ID]
    assert pending["runtime_authority"] is False


def test_phase18m_host_materializes_existing_visual_context_and_external_worker_reads_exact_png(tmp_path: Path) -> None:
    dialogue = ExternalAgentDialogueService(_host())
    visual, visual_host = _visual_service(tmp_path)
    mediator = ExternalAgentVisualEvidenceMediator(dialogue, visual)
    try:
        first = dialogue.start(_start())
        result = mediator.mediate(
            ExternalAgentVisualEvidenceMediationRequest(
                dialogue_id=first.dialogue_id,
                reply_request_id="phase18m.test.reply",
                timeout_ms=3000,
            )
        ).to_dict()

        assert result["ok"] is True
        assert result["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
        assert result["admitted_capability_ids"] == [EVIDENCE_VISUAL_CURRENT]
        assert result["rejected_capability_ids"] == [UNSUPPORTED_VISUAL_ID]
        assert result["dialogue_result"]["turn_count"] == 2
        assert "read and verified" in result["dialogue_result"]["advisory"]["summary"]
        bundle = result["evidence_bundle"]
        assert bundle["schema"] == EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA
        assert bundle["item_count"] >= 1
        assert bundle["local_artifact_path_exposed"] is False
        assert bundle["local_adapter_handles_present"] is False
        assert bundle["second_capture_producer"] is False
        assert bundle["framelease_escaped"] is False
        assert all("path" not in item and "local_artifact_handle" not in item for item in bundle["items"])
        assert result["raw_pixel_payload_in_control_response"] is False
        assert result["visual_artifact_path_in_control_response"] is False
        assert result["arbitrary_external_visual_path_accepted"] is False
        assert result["runner_creation"] is False
        assert visual_host.calls == 1
        assert dialogue.pending() == []
    finally:
        visual.close()


def test_phase18m_unsupported_only_visual_proposal_fails_before_pending_is_consumed(tmp_path: Path) -> None:
    dialogue = ExternalAgentDialogueService(_host())
    visual, _ = _visual_service(tmp_path)
    mediator = ExternalAgentVisualEvidenceMediator(dialogue, visual)
    try:
        first = dialogue.start(_start("UNSUPPORTED_ONLY"))
        with pytest.raises(ExternalAgentVisualEvidenceMediationError, match="NO_ADMITTED_CAPABILITY"):
            mediator.mediate(
                ExternalAgentVisualEvidenceMediationRequest(
                    dialogue_id=first.dialogue_id,
                    reply_request_id="phase18m.unsupported.reply",
                    timeout_ms=3000,
                )
            )
        assert dialogue.pending_for(first.dialogue_id)["dialogue_id"] == first.dialogue_id
    finally:
        visual.close()


def test_phase18m_visual_materialization_failure_preserves_pending_turn(tmp_path: Path) -> None:
    dialogue = ExternalAgentDialogueService(_host())
    mediator = ExternalAgentVisualEvidenceMediator(dialogue, _InvalidVisualService())
    first = dialogue.start(_start())
    with pytest.raises(ExternalAgentVisualEvidenceMediationError, match="VISUAL_CONTEXT_UNAVAILABLE"):
        mediator.mediate(
            ExternalAgentVisualEvidenceMediationRequest(
                dialogue_id=first.dialogue_id,
                reply_request_id="phase18m.missing.visual",
                capability_ids=(EVIDENCE_VISUAL_CURRENT,),
                timeout_ms=3000,
            )
        )
    assert dialogue.pending_for(first.dialogue_id)["dialogue_id"] == first.dialogue_id


def test_phase18m_resident_control_requires_explicit_visual_mediation_and_returns_redacted_result(tmp_path: Path) -> None:
    external = _host()
    visual, _ = _visual_service(tmp_path / "visual_state")
    state_dir = tmp_path / "resident"
    server = ResidentLocalControlServer(
        _ControlHost(),  # type: ignore[arg-type]
        _ControlInbox(),  # type: ignore[arg-type]
        state_dir=state_dir,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        visual_context_service=visual,
        external_integration_host=external,
    )
    server.start()
    try:
        client = ResidentLocalControlClient(state_dir, timeout_s=5.0)
        start = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_START, {
            "request_id": "phase18m.control.start",
            "provider_id": "provider.fixture.phase18m.agent",
            "capability_id": "external.agent.dialogue.visual_evidence",
            "goal_text": "Need the current visual evidence.",
            "locale": "zh-CN",
            "context": {},
            "constraints": ["Advisory only."],
            "timeout_ms": 3000,
        })
        assert start["ok"] is True
        first = start["result"]
        assert first["status"] == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP

        mediated = client.request(CONTROL_EXTERNAL_AGENT_DIALOGUE_REPLY_WITH_VISUAL_EVIDENCE, {
            "dialogue_id": first["dialogue_id"],
            "reply_request_id": "phase18m.control.visual",
            "refresh_observation": True,
            "timeout_ms": 3000,
        })
        assert mediated["ok"] is True
        result = mediated["result"]
        assert result["ok"] is True
        assert result["status"] == EXTERNAL_AGENT_DIALOGUE_ADVICE
        assert result["explicit_resident_control_required"] is True
        assert result["visual_artifact_path_in_control_response"] is False
        assert result["raw_pixel_payload_in_control_response"] is False
        assert result["second_capture_producer"] is False
        assert all("path" not in item for item in result["evidence_bundle"]["items"])

        pending = client.request(CONTROL_PENDING_EXTERNAL_AGENT_DIALOGUES, {})
        assert pending["result"]["count"] == 0
        assert external.active_worker_count() == 0
    finally:
        server.close()
        visual.close()


def test_phase18m_core_visual_mediation_has_no_mcp_runner_input_shell_or_subprocess_imports() -> None:
    for relative in (
        "automation_studio/external_agent_visual_evidence_mediation.py",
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
