from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.cognitive_state import CognitiveStateStore, create_cognitive_state, evolve_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.low_confidence_ambiguity_deliberation import (
    LowConfidenceAmbiguityDeliberator,
    project_scene_ambiguity,
)
from automation_studio.reasoning_advice_cognitive_integration import (
    ReasoningAdviceCognitiveIntegrationError,
    ReasoningAdviceCognitiveIntegrator,
)
from automation_studio.reasoning_resource_adapters import ReasoningResourceAdvice


ROOT = Path(__file__).resolve().parents[1]


def _scene() -> dict:
    return {
        "frame_id": "frame-advice-2",
        "coordinate_space": "screen",
        "observed_at_ms": 2002,
        "fresh": True,
        "confidence_summary": {"decision_confidence": 0.88},
        "perception": {
            "frame_manifest": {
                "frame_id": "frame-advice-2",
                "materialization_id": "mat-advice-2",
                "source_generation": 2,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 22.0,
            },
            "conflict_summary": {
                "conflict_record_count": 1,
                "held_count": 1,
                "rejected_count": 0,
                "conflicts": [
                    {
                        "evidence_id": "resolved:target",
                        "status": "HELD",
                        "reason": "target_identity_conflict",
                        "source_event_ids": ["event:left", "event:right"],
                    }
                ],
            },
        },
    }


class _AdviceAdapter:
    def __init__(self) -> None:
        self.calls = 0
        self.constraints = ()

    def invoke(self, *, admission, state, prompt_text, constraints=None):
        self.calls += 1
        self.constraints = tuple(constraints or ())
        return ReasoningResourceAdvice(
            ok=True,
            source_kind="MODEL",
            result_ref="reasoning:ra2-integrated:1",
            operation_id=admission.operation.operation_id,
            cognitive_state_id=state.cognitive_state_id,
            state_revision=state.state_revision,
            cycle_id=admission.operation.cycle_id,
            goal_ref=state.goal_ref,
            request_id="request:ra2-integrated:1",
            request_sha256="sha256:" + "a" * 64,
            response_sha256="sha256:" + "b" * 64,
            provider_id="provider.local",
            model_id="qwen.local",
            summary="The current target identity may be ambiguous; verify the indexed alternate capability.",
            recommendations=("Keep the action suspended until evidence is verified.",),
            suggested_capability_ids=("cap.inspect_target",),
            risks=("The target identity could still be stale.",),
            evidence_requests=("obtain one identity-disambiguating observation",),
            confidence=0.73,
            requires_human=False,
        )


def test_ra2_explicitly_integrates_successful_d4_advice_into_d1_as_untrusted_proposals_only() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(),
        goal_ref="goal:inspect-target",
        subject_ref="target:current",
    )
    model = _AdviceAdapter()
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=DeliberationBudget(
            max_cycles=3,
            wall_clock_ms=10_000,
            max_model_calls=1,
            max_observation_requests=0,
        ),
        model_reasoning_adapter=model,
    ).run()

    assert model.calls == 1
    assert model.constraints
    assert result.ok is True
    assert result.disposition == "REQUEST_MODEL_REASONING"
    assert result.reasoning_advice is not None
    assert result.reasoning_advice_integration is not None
    integration = result.reasoning_advice_integration
    assert integration.ok is True
    assert integration.belief_promoted is False
    assert integration.execution_authority is False
    assert integration.arbiter_submission is False

    final_state = result.final_state
    assert final_state is not None
    # Scene truth remains scene truth; D4 output is not promoted into beliefs or confidence.
    assert final_state.beliefs == ()
    assert final_state.confidence_summary.overall_confidence == pytest.approx(0.88)
    assert len(final_state.hypotheses) == 1
    assert final_state.hypotheses[0].proposition.startswith("The current target identity may be ambiguous")
    assert final_state.hypotheses[0].evidence_refs == ("reasoning:ra2-integrated:1",)
    assert any(
        item.source_ref == "advice-capability-id:cap.inspect_target"
        and item.applicability == "UNKNOWN"
        and item.evidence_refs == ("reasoning:ra2-integrated:1",)
        for item in final_state.capability_candidates
    )
    assert any(
        item.reason_code == "D4_ADVICE_EVIDENCE_REQUEST"
        and item.question == "obtain one identity-disambiguating observation"
        for item in final_state.open_questions
    )
    assert "reasoning:ra2-integrated:1" in final_state.evidence_refs
    assert final_state.state_revision == integration.integrated_state_revision
    assert integration.integrated_state_revision == integration.source_state_revision + 1


def test_explicit_integrator_rejects_uncommitted_or_replayed_advice_before_cas() -> None:
    initial = create_cognitive_state(
        goal_ref="goal:replay-guard",
        root_request_id="request:replay-guard",
        evidence_refs=("scene:one",),
        now_ms=100,
    )
    store = CognitiveStateStore()
    store.initialize(initial)
    advice = ReasoningResourceAdvice(
        ok=True,
        source_kind="MODEL",
        result_ref="reasoning:uncommitted",
        operation_id="operation:model",
        cognitive_state_id=initial.cognitive_state_id,
        state_revision=initial.state_revision,
        cycle_id=1,
        goal_ref=initial.goal_ref,
        request_id="request:model",
        request_sha256="sha256:" + "c" * 64,
        response_sha256="sha256:" + "d" * 64,
        summary="untrusted advice",
        confidence=0.5,
    )
    integrator = ReasoningAdviceCognitiveIntegrator(store)
    with pytest.raises(ReasoningAdviceCognitiveIntegrationError, match="STALE_OR_REPLAYED"):
        integrator.integrate(advice, now_ms=101)

    # Simulate the admitted D2 operation committing exactly one newer state revision,
    # but deliberately omit result_ref: the integration must still fail closed.
    committed = evolve_cognitive_state(initial, cycle_id=1, now_ms=101)
    store.compare_and_swap(committed, expected_revision=1)
    with pytest.raises(ReasoningAdviceCognitiveIntegrationError, match="RESULT_REF_NOT_COMMITTED"):
        integrator.integrate(advice, now_ms=102)
    assert store.snapshot().state_revision == 2
    assert store.snapshot().hypotheses == ()


def test_ra2_advice_integration_module_has_no_execution_capture_or_scheduler_imports() -> None:
    path = ROOT / "automation_studio" / "reasoning_advice_cognitive_integration.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    forbidden = {
        "automation_studio.runtime_plan.runner",
        "automation_studio.canonical_application_run_service",
        "automation_studio.input_ownership",
        "automation_studio.input_service",
        "automation_studio.capture_runtime",
        "automation_studio.resident_environment_context",
    }
    assert imported.isdisjoint(forbidden)


def test_product_process_wires_ca1_host_owned_local_d4_adapter_into_ra2_ingress() -> None:
    # This is a narrow architecture/reachability guard, not the only behavior proof.
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "create_reasoning_adapter" in source
    assert "model_reasoning_adapter=ra2_model_reasoning_adapter" in source
    assert "CognitionActivationIngress(" in source
    # Product wiring must still reuse the existing Resident/CA1 model resource rather than
    # inventing a cognition Runner/worker/runtime class.
    assert "CognitiveRuntime" not in source
    assert "AgentRuntime" not in source
