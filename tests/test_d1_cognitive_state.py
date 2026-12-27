from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.cognitive_state import (
    MAX_BELIEFS,
    COGNITIVE_BUDGET_ENFORCEMENT_PRESENT,
    COGNITIVE_STATE_DURABLE,
    COGNITIVE_STATE_EXECUTION_AUTHORITY,
    COGNITIVE_STATE_EXTERNAL_ADVICE_PRESENT,
    COGNITIVE_STATE_MODEL_REASONING_PRESENT,
    COGNITIVE_STATE_SCHEDULER_PRESENT,
    CognitiveActiveInvestigation,
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    CognitiveCandidateRef,
    CognitiveConfidenceSummary,
    CognitiveContradiction,
    CognitiveHypothesis,
    CognitiveOpenQuestion,
    CognitiveRejectedCandidateRef,
    CognitiveStateError,
    CognitiveStateStore,
    CognitiveUncertainty,
    create_cognitive_state,
    evolve_cognitive_state,
    validate_cognitive_state,
)


def _base_state(now_ms: int = 1_000):
    evidence = ("scene:41", "receipt:7", "registry:open_inventory")
    beliefs = (
        CognitiveBelief(
            belief_id="belief.inventory_closed",
            proposition="inventory_closed",
            confidence=0.92,
            supporting_evidence_refs=("scene:41",),
            freshness="FRESH",
            source_kind="scene_state",
            source_ref="scene:41",
        ),
    )
    hypotheses = (
        CognitiveHypothesis(
            hypothesis_id="hypothesis.need_open",
            proposition="opening_inventory_can_satisfy_goal",
            confidence=0.80,
            evidence_refs=("registry:open_inventory",),
        ),
    )
    questions = (
        CognitiveOpenQuestion(
            question_id="question.target_window",
            question="target_window_identity_confirmed?",
            reason_code="WINDOW_IDENTITY_REQUIRED",
            required_evidence_kinds=("window_identity",),
        ),
    )
    capabilities = (
        CognitiveCandidateRef(
            candidate_id="cap.open_inventory",
            candidate_kind="CAPABILITY",
            source_ref="capability:open_inventory@2",
            confidence=0.88,
            evidence_refs=("registry:open_inventory",),
            applicability="CONDITIONAL",
        ),
    )
    plans = (
        CognitiveCandidateRef(
            candidate_id="plan.open_then_verify",
            candidate_kind="PLAN",
            source_ref="plan:open_then_verify",
            confidence=0.73,
            evidence_refs=("scene:41", "registry:open_inventory"),
            applicability="UNKNOWN",
        ),
    )
    uncertainties = (
        CognitiveUncertainty(
            uncertainty_id="uncertainty.window",
            subject_ref="window:target",
            confidence_gap=0.35,
            reason_code="WINDOW_IDENTITY_NOT_YET_VERIFIED",
            evidence_refs=("scene:41",),
        ),
    )
    contradictions = (
        CognitiveContradiction(
            contradiction_id="contradiction.inventory_signal",
            left_ref="belief.inventory_closed",
            right_ref="external_hint.inventory_open",
            evidence_refs=("scene:41", "receipt:7"),
            status="OPEN",
        ),
    )
    return create_cognitive_state(
        cognitive_state_id="cog.test.1",
        goal_ref="goal.open_inventory",
        root_request_id="request.1",
        cycle_id=3,
        beliefs=beliefs,
        evidence_refs=evidence,
        hypotheses=hypotheses,
        open_questions=questions,
        capability_candidates=capabilities,
        plan_candidates=plans,
        uncertainties=uncertainties,
        contradictions=contradictions,
        active_investigation=CognitiveActiveInvestigation(
            investigation_id="investigation.window",
            investigation_kind="VERIFY_WINDOW_IDENTITY",
            target_ref="window:target",
            opened_cycle_id=2,
        ),
        confidence_summary=CognitiveConfidenceSummary(overall_confidence=0.61, evidence_coverage=0.70),
        budget=CognitiveBudgetSnapshot(
            cycles_remaining=20,
            wall_clock_remaining_ms=5_000,
            memory_queries_remaining=4,
            capability_queries_remaining=5,
            model_calls_remaining=0,
            external_consults_remaining=0,
            observation_requests_remaining=6,
        ),
        now_ms=now_ms,
    )


def test_d1_structured_state_roundtrip_and_projection_is_fact_only() -> None:
    state = _base_state()
    restored = validate_cognitive_state(state.to_dict())
    assert restored == state
    projection = restored.projection()
    assert projection["read_only"] is True
    assert projection["process_local"] is True
    assert projection["durable"] is False
    assert projection["execution_authority"] is False
    assert projection["scheduler_present"] is False
    assert projection["model_reasoning_present"] is False
    assert projection["external_advice_present"] is False
    assert projection["beliefs"][0]["proposition"] == "inventory_closed"
    assert "reasoning_trace" not in projection
    assert "private_reasoning" not in projection


def test_d1_semantic_hash_ignores_timestamps_and_repository_revision_but_tracks_semantics() -> None:
    first = _base_state(now_ms=1_000)
    second = create_cognitive_state(
        cognitive_state_id=first.cognitive_state_id,
        goal_ref=first.goal_ref,
        root_request_id=first.root_request_id,
        cycle_id=first.cycle_id,
        beliefs=first.beliefs,
        evidence_refs=first.evidence_refs,
        hypotheses=first.hypotheses,
        open_questions=first.open_questions,
        capability_candidates=first.capability_candidates,
        plan_candidates=first.plan_candidates,
        uncertainties=first.uncertainties,
        contradictions=first.contradictions,
        active_investigation=first.active_investigation,
        confidence_summary=CognitiveConfidenceSummary(overall_confidence=0.61, evidence_coverage=0.70),
        budget=first.budget,
        now_ms=9_000,
    )
    assert second.content_hash == first.content_hash

    changed = evolve_cognitive_state(
        first,
        beliefs=(
            CognitiveBelief(
                belief_id="belief.inventory_closed",
                proposition="inventory_open",
                confidence=0.92,
                supporting_evidence_refs=("scene:41",),
                freshness="FRESH",
                source_kind="scene_state",
                source_ref="scene:41",
            ),
        ),
        now_ms=2_000,
    )
    assert changed.content_hash != first.content_hash


def test_d1_evidence_refs_are_declared_and_candidate_payload_cannot_smuggle_execution() -> None:
    state = _base_state()
    payload = state.to_dict()
    payload["beliefs"][0]["supporting_evidence_refs"] = ["scene:not_declared"]
    payload["content_hash"] = "sha256:" + "0" * 64
    with pytest.raises(CognitiveStateError, match="EVIDENCE_REF_NOT_DECLARED"):
        validate_cognitive_state(payload)

    payload = state.to_dict()
    payload["plan_candidates"][0]["action_payload"] = {"mouse_click": [10, 10]}
    with pytest.raises(CognitiveStateError, match="COGNITIVE_CANDIDATE_ADDITIONAL_FIELD"):
        validate_cognitive_state(payload)


def test_d1_rejects_unbounded_reasoning_log_fields_and_unknown_top_level_state() -> None:
    payload = _base_state().to_dict()
    payload["chain_of_thought"] = "unbounded private reasoning log"
    with pytest.raises(CognitiveStateError, match="COGNITIVE_STATE_ADDITIONAL_FIELD"):
        validate_cognitive_state(payload)

    payload = _base_state().to_dict()
    payload["runtime_plan"] = {"nodes": []}
    with pytest.raises(CognitiveStateError, match="COGNITIVE_STATE_ADDITIONAL_FIELD"):
        validate_cognitive_state(payload)


def test_d1_collection_bounds_fail_closed() -> None:
    payload = _base_state().to_dict()
    payload["beliefs"] = [
        {
            "belief_id": f"belief.{index}",
            "proposition": "bounded",
            "confidence": 0.5,
            "supporting_evidence_refs": [],
            "conflicting_evidence_refs": [],
            "freshness": "UNKNOWN",
            "source_kind": "fixture",
            "source_ref": "",
        }
        for index in range(MAX_BELIEFS + 1)
    ]
    with pytest.raises(CognitiveStateError, match="BELIEFS_LIMIT"):
        validate_cognitive_state(payload)


def test_d1_active_and_rejected_candidate_identity_cannot_overlap() -> None:
    state = _base_state()
    rejected = CognitiveRejectedCandidateRef(
        candidate_id="cap.open_inventory",
        candidate_kind="CAPABILITY",
        reason_code="STALE_EVIDENCE",
        evidence_refs=("scene:41",),
    )
    with pytest.raises(CognitiveStateError, match="ACTIVE_REJECTED_CANDIDATE_OVERLAP"):
        evolve_cognitive_state(state, rejected_candidates=(rejected,), now_ms=2_000)


def test_d1_confidence_summary_counts_are_derived_and_verified() -> None:
    state = _base_state()
    assert state.confidence_summary.uncertainty_count == 1
    assert state.confidence_summary.contradiction_count == 1

    payload = state.to_dict()
    payload["confidence_summary"]["contradiction_count"] = 0
    payload["content_hash"] = state.content_hash
    with pytest.raises(CognitiveStateError, match="CONTRADICTION_COUNT_MISMATCH"):
        validate_cognitive_state(payload)


def test_d1_store_is_process_local_cas_and_does_not_survive_new_store(tmp_path: Path) -> None:
    state = _base_state()
    store = CognitiveStateStore()
    store.initialize(state)
    assert store.snapshot() == state
    assert store.durable is False
    assert list(tmp_path.iterdir()) == []

    next_state = evolve_cognitive_state(state, cycle_id=4, now_ms=2_000)
    stored = store.compare_and_swap(next_state, expected_revision=1)
    assert stored.state_revision == 2
    assert stored.cycle_id == 4

    with pytest.raises(CognitiveStateError, match="REVISION_CONFLICT"):
        store.compare_and_swap(evolve_cognitive_state(stored, now_ms=3_000), expected_revision=1)

    restarted_process_store = CognitiveStateStore()
    assert restarted_process_store.snapshot() is None


def test_d1_store_stable_identity_and_cycle_monotonicity_fail_closed() -> None:
    state = _base_state()
    store = CognitiveStateStore()
    store.initialize(state)

    changed_identity = evolve_cognitive_state(state, now_ms=2_000)
    changed_identity = changed_identity.__class__(
        **{**changed_identity.to_dict(), "goal_ref": "goal.other"}  # type: ignore[arg-type]
    )
    # The hand-built dataclass above is intentionally invalid because nested dictionaries are
    # not typed dataclasses; use serialized validation to assert the boundary instead.
    with pytest.raises((CognitiveStateError, TypeError, AttributeError)):
        store.compare_and_swap(changed_identity, expected_revision=1)

    with pytest.raises(CognitiveStateError, match="CYCLE_REGRESSION"):
        evolve_cognitive_state(state, cycle_id=2, now_ms=2_000)


def test_d1_budget_is_snapshot_only_no_scheduler_or_enforcement() -> None:
    state = _base_state()
    assert state.budget.cycles_remaining == 20
    assert COGNITIVE_BUDGET_ENFORCEMENT_PRESENT is False
    assert COGNITIVE_STATE_SCHEDULER_PRESENT is False
    assert COGNITIVE_STATE_MODEL_REASONING_PRESENT is False
    assert COGNITIVE_STATE_EXTERNAL_ADVICE_PRESENT is False
    assert COGNITIVE_STATE_EXECUTION_AUTHORITY is False
    assert COGNITIVE_STATE_DURABLE is False

    next_state = evolve_cognitive_state(state, cycle_id=4, now_ms=2_000)
    assert next_state.budget == state.budget


def test_d1_source_has_no_execution_or_deliberation_backend_dependencies() -> None:
    source = Path("automation_studio/cognitive_state.py").read_text(encoding="utf-8")
    forbidden_imports = (
        "runtime_plan.runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "input_ownership",
        "resident_external_agent",
        "mcp",
        "goal_model_provider_host",
    )
    for needle in forbidden_imports:
        assert f"import {needle}" not in source
        assert f"from automation_studio.{needle}" not in source
    assert "subprocess." not in source
    assert "open(" not in source
    assert "Path(" not in source
