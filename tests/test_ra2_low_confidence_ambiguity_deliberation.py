from __future__ import annotations

import json

import pytest

from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.low_confidence_ambiguity_deliberation import (
    LowConfidenceAmbiguityDeliberationError,
    LowConfidenceAmbiguityDeliberator,
    project_scene_ambiguity,
)
from automation_studio.reasoning_resource_adapters import ReasoningResourceAdvice


def _scene(*, frame: int = 1, fresh: bool = True, confidence: float = 0.90, conflicts=()) -> dict:
    conflict_list = list(conflicts)
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 1000 + frame,
        "fresh": fresh,
        "confidence_summary": {"decision_confidence": confidence},
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame-{frame}",
                "materialization_id": "mat-1",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 10.0 + frame,
            },
            "conflict_summary": {
                "conflict_record_count": len(conflict_list),
                "held_count": len(conflict_list),
                "rejected_count": 0,
                "conflicts": conflict_list,
            },
        },
    }


def _conflict(reason: str = "position_conflict_held") -> dict:
    return {
        "evidence_id": "resolved:target",
        "status": "HELD",
        "reason": reason,
        "source_event_ids": ["event:a", "event:b"],
        # These fields must never be copied into the RA2 projection.
        "path": "C:/secret/frame.png",
        "raw_pixels": "NOT_ALLOWED",
    }


def _budget(*, model=0, obs=1, capability=0, cycles=3, external=0, memory=0) -> DeliberationBudget:
    return DeliberationBudget(
        max_cycles=cycles,
        wall_clock_ms=10_000,
        max_memory_queries=memory,
        max_capability_queries=capability,
        max_model_calls=model,
        max_external_consults=external,
        max_observation_requests=obs,
    )


class _Registry:
    def __init__(self) -> None:
        self.calls = 0

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        assert ensure_current is True
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision="registry:7",
            matches=(),
        )


class _ModelAdapter:
    def __init__(self, *, ok=True, requires_human=False) -> None:
        self.calls = 0
        self.ok = ok
        self.requires_human = requires_human

    def invoke(self, *, admission, state, prompt_text, constraints=None):
        self.calls += 1
        assert admission.operation.operation_kind == "REQUEST_MODEL_REASONING"
        assert admission.operation.expected_state_revision == state.state_revision
        return ReasoningResourceAdvice(
            ok=self.ok,
            source_kind="MODEL",
            result_ref=f"reasoning:fake:{self.calls}",
            operation_id=admission.operation.operation_id,
            cognitive_state_id=state.cognitive_state_id,
            state_revision=state.state_revision,
            cycle_id=admission.operation.cycle_id,
            goal_ref=state.goal_ref,
            request_id=f"request:{self.calls}",
            request_sha256="sha256:" + "a" * 64,
            response_sha256="sha256:" + "b" * 64,
            provider_id="provider.fake",
            model_id="model.fake",
            summary="conflict remains bounded",
            recommendations=("request additional evidence",),
            evidence_requests=("fresh target observation",),
            confidence=0.6,
            requires_human=self.requires_human,
            terminal_status=("HUMAN_REQUIRED" if self.requires_human else ("ADVICE_AVAILABLE" if self.ok else "FAILED")),
            error_code=("" if self.ok and not self.requires_human else "D4_MODEL_REQUIRES_HUMAN"),
        )


def test_ra2_projection_is_reference_only_and_activates_low_confidence_or_conflict() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.42, conflicts=[_conflict()]),
        goal_ref="goal:demo",
        subject_ref="target:demo",
    )
    assert evidence.activation_required is True
    assert evidence.low_confidence is True
    assert evidence.fresh is True
    assert len(evidence.conflict_refs) == 1
    assert evidence.conflict_refs[0].startswith("scene-conflict:sha256:")
    payload = json.dumps(evidence.to_dict(), ensure_ascii=False)
    assert "C:/secret/frame.png" not in payload
    assert "NOT_ALLOWED" not in payload
    assert evidence.raw_pixels_included is False
    assert evidence.execution_authority is False


def test_ra2_no_ambiguity_is_no_action_and_does_not_spend_cycles() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.95), goal_ref="goal:demo", subject_ref="target:demo"
    )
    result = LowConfidenceAmbiguityDeliberator(ambiguity_evidence=evidence, budget=_budget()).run()
    assert result.ok is True
    assert result.terminal_reason == "NO_AMBIGUITY"
    assert result.disposition == "NO_ACTION"
    assert result.operation_sequence == ()
    assert result.execution_authority is False


def test_ra2_stale_scene_requests_one_observation_without_capture_callback() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(fresh=False, confidence=0.95), goal_ref="goal:demo", subject_ref="target:demo"
    )
    result = LowConfidenceAmbiguityDeliberator(ambiguity_evidence=evidence, budget=_budget(obs=1)).run()
    assert result.ok is True
    assert result.disposition == "REQUEST_OBSERVATION"
    assert result.operation_sequence == ("ASSESS_STATE", "REQUEST_OBSERVATION")
    assert result.observation_request_ref.startswith("ra2-observation-request:sha256:")
    assert result.automatic_capture is False
    assert result.input_authority is False


def test_ra2_fresh_low_confidence_queries_registry_once_when_explicitly_available() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.45), goal_ref="goal:demo", subject_ref="target:demo"
    )
    registry = _Registry()
    query = LearnedCapabilityRegistryQuery.create("ra2.query", semantic_terms=("target",), max_results=8)
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(obs=0, capability=1),
        capability_registry=registry,
        capability_query=query,
    ).run()
    assert registry.calls == 1
    assert result.ok is True
    assert result.disposition == "QUERY_CAPABILITY_REGISTRY"
    assert result.registry_result_ref == "capability-registry:ra2.query@registry:7"
    assert result.operation_sequence == ("ASSESS_STATE", "QUERY_CAPABILITY_REGISTRY")
    assert result.runtime_plan_created is False


def test_ra2_fresh_low_confidence_without_query_resource_requests_observation_once() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.45), goal_ref="goal:demo", subject_ref="target:demo"
    )
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(obs=1, capability=0),
    ).run()
    assert result.disposition == "REQUEST_OBSERVATION"
    assert result.operation_sequence.count("REQUEST_OBSERVATION") == 1
    assert result.automatic_retry is False


def test_ra2_fresh_conflict_can_use_exactly_one_d4_model_advice_and_never_external_escalation() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.88, conflicts=[_conflict()]),
        goal_ref="goal:demo",
        subject_ref="target:demo",
    )
    model = _ModelAdapter()
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(model=1, obs=0),
        model_reasoning_adapter=model,
    ).run()
    assert model.calls == 1
    assert result.ok is True
    assert result.disposition == "REQUEST_MODEL_REASONING"
    assert result.reasoning_advice is not None
    assert result.reasoning_advice.result_ref == "reasoning:fake:1"
    assert result.operation_sequence == ("ASSESS_STATE", "REQUEST_MODEL_REASONING")
    assert result.recursive_consultation is False
    assert result.external_advice_used is False


def test_ra2_model_human_required_suspends_without_second_model_or_observation() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.80, conflicts=[_conflict()]),
        goal_ref="goal:demo",
        subject_ref="target:demo",
    )
    model = _ModelAdapter(ok=True, requires_human=True)
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(model=1, obs=1, cycles=3),
        model_reasoning_adapter=model,
    ).run()
    assert model.calls == 1
    assert result.disposition == "SUSPEND_UNRESOLVED"
    assert result.operation_sequence == ("ASSESS_STATE", "REQUEST_MODEL_REASONING", "SUSPEND_UNRESOLVED")
    assert "REQUEST_OBSERVATION" not in result.operation_sequence
    assert result.suspension_ref.startswith("ra2-suspension:sha256:")
    assert result.automatic_retry is False


def test_ra2_conflict_without_model_suspends_instead_of_guessing_or_calling_external() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.90, conflicts=[_conflict("scalar_conflict_held")]),
        goal_ref="goal:demo",
        subject_ref="target:demo",
    )
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(model=0, obs=0, cycles=2),
    ).run()
    assert result.ok is True
    assert result.disposition == "SUSPEND_UNRESOLVED"
    assert result.operation_sequence == ("ASSESS_STATE", "SUSPEND_UNRESOLVED")
    assert result.reasoning_advice is None
    assert result.external_advice_used is False


def test_ra2_budget_caps_forbid_ai_faucet_external_or_memory_query_authority() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.4), goal_ref="goal:demo", subject_ref="target:demo"
    )
    for budget, code in (
        (_budget(model=2), "MODEL_BUDGET_TOO_LARGE"),
        (_budget(external=1), "EXTERNAL_CONSULT_BUDGET_MUST_BE_ZERO"),
        (_budget(memory=1), "MEMORY_QUERY_BUDGET_MUST_BE_ZERO"),
        (_budget(cycles=4), "CYCLE_BUDGET_TOO_LARGE"),
    ):
        with pytest.raises(LowConfidenceAmbiguityDeliberationError, match=code):
            LowConfidenceAmbiguityDeliberator(ambiguity_evidence=evidence, budget=budget)


def test_ra2_observation_quota_exhaustion_suspends_instead_of_retrying() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(fresh=False, confidence=0.95), goal_ref="goal:demo", subject_ref="target:demo"
    )
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(obs=0, cycles=2),
    ).run()
    assert result.ok is True
    assert result.terminal_reason == "SUSPENDED"
    assert result.disposition == "SUSPEND_UNRESOLVED"
    assert result.operation_sequence == ("ASSESS_STATE", "SUSPEND_UNRESOLVED")
    assert result.automatic_retry is False


def test_ra2_cognitive_state_contains_structured_uncertainty_and_contradiction_only() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.5, conflicts=[_conflict()]),
        goal_ref="goal:demo",
        subject_ref="target:demo",
    )
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(model=0, obs=0, cycles=2),
    ).run()
    state = result.final_state
    assert state is not None
    assert len(state.uncertainties) == 1
    assert len(state.contradictions) == 1
    assert state.confidence_summary.uncertainty_count == 1
    assert state.confidence_summary.contradiction_count == 1
    payload = state.to_dict()
    assert "chain_of_thought" not in payload
    assert "private_reasoning" not in payload
    rendered = json.dumps(payload, ensure_ascii=False)
    assert "C:/secret/frame.png" not in rendered


def test_ra2_cancel_is_terminal_once_before_resource_escalation() -> None:
    evidence = project_scene_ambiguity(
        scene_state=_scene(confidence=0.4), goal_ref="goal:demo", subject_ref="target:demo"
    )
    result = LowConfidenceAmbiguityDeliberator(
        ambiguity_evidence=evidence,
        budget=_budget(obs=1),
        cancel_requested=lambda: True,
    ).run()
    assert result.ok is False
    assert result.terminal_reason == "CANCELLED"
    assert result.disposition == "CANCELLED"
    assert result.operation_sequence == ()
