from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.cognitive_state import CognitiveBudgetSnapshot, create_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryMatch,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.model_free_deliberation import (
    MAX_MODEL_FREE_CANDIDATES,
    MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT,
    MODEL_FREE_DELIBERATION_BACKGROUND_THREAD_PRESENT,
    MODEL_FREE_DELIBERATION_EXECUTION_AUTHORITY,
    MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT,
    MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT,
    MODEL_FREE_OPERATION_SEQUENCE,
    ModelFreeDeliberationError,
    ModelFreeDeliberationLoop,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA


class FakeClock:
    def __init__(self, value: int = 10_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return self.value

    def advance(self, amount: int) -> None:
        self.value += amount


class FakeRegistry:
    def __init__(self, result: LearnedCapabilityRegistryResult, *, on_query=None) -> None:
        self.result = result
        self.calls = 0
        self.on_query = on_query

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        if self.on_query is not None:
            self.on_query()
        assert query.query_id == self.result.query_id
        return self.result


def _entry(capability_id: str, revision: str, *, score_seed: str = "x") -> LearnedCapabilityRegistryEntry:
    return LearnedCapabilityRegistryEntry(
        entry_key=f"{capability_id}@{revision}",
        capability_id=capability_id,
        revision=revision,
        content_hash=f"sha256:{score_seed * 64}"[:71],
        intent_family="demo.intent",
        intent_signature={"goal": "demo"},
        effect_signature={"state": "done"},
        applicability={"scene": "demo"},
        admission_state="approved",
        display_name=capability_id,
        description="model-free fixture",
        semantic_tags=("demo",),
        role_tags=("action",),
        side_effect_policy="OBSERVE",
        input_signatures=(),
        output_signatures=(),
        applicability_terms=(),
        semantic_tokens=("demo",),
        manifest_relative_path=f"manifests/{capability_id}-{revision}.json",
        manifest_sha256="sha256:" + "a" * 64,
        blueprint_relative_path=f"assets/{capability_id}-{revision}.blueprint_v2.json",
        blueprint_sha256="sha256:" + "b" * 64,
        provenance={},
    )


def _result(*pairs: tuple[LearnedCapabilityRegistryEntry, int]) -> LearnedCapabilityRegistryResult:
    return LearnedCapabilityRegistryResult(
        query_id="query.demo",
        registry_revision="registry.rev.1",
        matches=tuple(
            LearnedCapabilityRegistryMatch(entry=entry, score=score, reasons=("intent_family",))
            for entry, score in pairs
        ),
    )


def _strategy_snapshot(*rows: dict) -> dict:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 7,
        "captured_at_ns": 123,
        "performance": [deepcopy(item) for item in rows],
        "episode_count": sum(int(item.get("verified_episode_count", 0)) for item in rows),
        "snapshot_hash": "sha256:" + "c" * 64,
        "snapshot_id": "strategy.snapshot.demo",
    }


def _state(*, with_evidence: bool = True):
    return create_cognitive_state(
        goal_ref="goal:demo",
        root_request_id="request:demo",
        evidence_refs=("scene:current",) if with_evidence else (),
        budget=CognitiveBudgetSnapshot(),
        now_ms=1_000,
    )


def _budget(*, cycles=5, wall=10_000, memory=1, capabilities=1):
    return DeliberationBudget(
        max_cycles=cycles,
        wall_clock_ms=wall,
        max_memory_queries=memory,
        max_capability_queries=capabilities,
        max_model_calls=0,
        max_external_consults=0,
        max_observation_requests=0,
    )


def test_d3_successful_model_free_loop_is_exact_bounded_candidate_only_sequence() -> None:
    first = _entry("cap.open", "1", score_seed="1")
    second = _entry("cap.inspect", "1", score_seed="2")
    registry = FakeRegistry(_result((first, 400), (second, 300)))
    snapshot = _strategy_snapshot(
        {"strategy_id": "cap.open", "reliability": 0.8, "verified_episode_count": 5, "optimization_state": "promoted"}
    )
    original_snapshot = deepcopy(snapshot)
    loop = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo", intent_families=["demo.intent"]),
        strategy_snapshot_provider=lambda: snapshot,
    )
    result = loop.run()

    assert result.ok is True
    assert result.terminal_reason == "COMPLETED"
    assert result.scheduler_status == "FINISHED"
    assert result.operation_sequence == MODEL_FREE_OPERATION_SEQUENCE
    assert tuple(item.operation_kind for item in result.operation_receipts) == MODEL_FREE_OPERATION_SEQUENCE
    assert result.final_state.cycle_id == 5
    assert result.final_state.budget.cycles_remaining == 0
    assert len(result.final_state.capability_candidates) == 1
    assert len(result.final_state.plan_candidates) == 1
    assert len(result.final_state.rejected_candidates) == 1
    assert result.intent_candidate is not None
    assert result.intent_candidate.candidate_only is True
    assert result.intent_candidate.execution_authority is False
    assert result.intent_candidate.runtime_plan_created is False
    assert result.intent_candidate.input_authority is False
    assert result.intent_candidate.model_reasoning_used is False
    assert result.intent_candidate.external_advice_used is False
    assert result.intent_candidate.capability_ref == "capability:cap.open@1"
    assert registry.calls == 1
    assert snapshot == original_snapshot


def test_d3_registry_relevance_is_primary_and_strategy_memory_only_tie_breaks_exact_capability_id() -> None:
    high_registry = _entry("cap.high_registry", "1", score_seed="3")
    memory_favorite = _entry("cap.memory_favorite", "1", score_seed="4")
    result = _result((high_registry, 500), (memory_favorite, 400))
    snapshot = _strategy_snapshot(
        {"strategy_id": "cap.memory_favorite", "reliability": 1.0, "verified_episode_count": 100, "optimization_state": "promoted"}
    )
    outcome = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=FakeRegistry(result),
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: snapshot,
    ).run()
    assert outcome.intent_candidate is not None
    assert outcome.intent_candidate.capability_ref == "capability:cap.high_registry@1"

    tie = _result((high_registry, 500), (memory_favorite, 500))
    outcome2 = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=FakeRegistry(tie),
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: snapshot,
    ).run()
    assert outcome2.intent_candidate is not None
    assert outcome2.intent_candidate.capability_ref == "capability:cap.memory_favorite@1"


def test_d3_no_current_evidence_finishes_insufficient_without_querying_knowledge() -> None:
    registry = FakeRegistry(_result((_entry("cap.open", "1"), 400)))
    result = ModelFreeDeliberationLoop(
        initial_state=_state(with_evidence=False),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    ).run()
    assert result.ok is False
    assert result.terminal_reason == "INSUFFICIENT_EVIDENCE"
    assert result.operation_sequence == ("ASSESS_STATE",)
    assert registry.calls == 0
    assert result.intent_candidate is None


def test_d3_no_capability_candidate_is_legal_no_action_terminal() -> None:
    registry = FakeRegistry(_result())
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    ).run()
    assert result.ok is True
    assert result.terminal_reason == "NO_ACTION"
    assert result.operation_sequence == ("ASSESS_STATE", "QUERY_CAPABILITY_REGISTRY")
    assert result.intent_candidate is None


def test_d3_cycle_budget_exhaustion_stops_without_hidden_retry_or_recursion() -> None:
    registry = FakeRegistry(_result((_entry("cap.open", "1"), 400)))
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(cycles=2),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    ).run()
    assert result.ok is False
    assert result.scheduler_status == "BUDGET_EXHAUSTED"
    assert result.terminal_reason == "DELIBERATION_CYCLE_BUDGET_EXHAUSTED"
    assert result.operation_sequence == ("ASSESS_STATE", "QUERY_CAPABILITY_REGISTRY")
    assert result.intent_candidate is None


def test_d3_wall_clock_timeout_during_read_only_query_is_terminal_once() -> None:
    clock = FakeClock()
    registry = FakeRegistry(
        _result((_entry("cap.open", "1"), 400)),
        on_query=lambda: clock.advance(101),
    )
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(wall=100),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
        monotonic_ms=clock,
    ).run()
    assert result.ok is False
    assert result.scheduler_status == "TIMED_OUT"
    assert result.terminal_reason == "DELIBERATION_WALL_CLOCK_EXHAUSTED"
    assert result.intent_candidate is None
    assert result.operation_receipts[-1].outcome == "TIMED_OUT"


def test_d3_explicit_cancel_between_cycles_stops_before_next_resource_query() -> None:
    calls = {"count": 0}

    def cancel_requested() -> bool:
        calls["count"] += 1
        return calls["count"] >= 3

    registry = FakeRegistry(_result((_entry("cap.open", "1"), 400)))
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
        cancel_requested=cancel_requested,
    ).run()
    assert result.ok is False
    assert result.terminal_reason == "CANCELLED"
    assert result.scheduler_status == "CANCELLED"
    assert result.intent_candidate is None
    assert registry.calls == 0


def test_d3_malformed_strategy_snapshot_fails_closed_as_insufficient_evidence() -> None:
    registry = FakeRegistry(_result((_entry("cap.open", "1"), 400)))
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
        strategy_snapshot_provider=lambda: {"schema": "wrong"},
    ).run()
    assert result.ok is False
    assert result.terminal_reason == "INSUFFICIENT_EVIDENCE"
    assert result.operation_sequence[-1] == "QUERY_STRATEGY_MEMORY"
    assert result.operation_receipts[-1].outcome == "FAILED"
    assert result.intent_candidate is None


def test_d3_candidate_count_is_bounded_and_never_materializes_blueprint() -> None:
    pairs = tuple((_entry(f"cap.{index:03d}", "1", score_seed=str(index % 9 + 1)), 100) for index in range(80))
    registry = FakeRegistry(_result(*pairs))
    result = ModelFreeDeliberationLoop(
        initial_state=_state(),
        budget=_budget(),
        capability_registry=registry,
        capability_query=LearnedCapabilityRegistryQuery.create("query.demo", max_results=128),
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    ).run()
    assert result.ok is True
    assert len(result.final_state.capability_candidates) == 1
    assert len(result.final_state.rejected_candidates) == MAX_MODEL_FREE_CANDIDATES - 1
    assert result.intent_candidate is not None


def test_d3_model_external_budgets_must_be_zero_and_adapters_remain_absent() -> None:
    registry = FakeRegistry(_result((_entry("cap.open", "1"), 400)))
    with pytest.raises(ModelFreeDeliberationError, match="MODEL_FREE_BUDGET"):
        ModelFreeDeliberationLoop(
            initial_state=_state(),
            budget=DeliberationBudget(
                max_cycles=5,
                wall_clock_ms=1_000,
                max_memory_queries=1,
                max_capability_queries=1,
                max_model_calls=1,
                max_external_consults=0,
            ),
            capability_registry=registry,
            capability_query=LearnedCapabilityRegistryQuery.create("query.demo"),
            strategy_snapshot_provider=lambda: _strategy_snapshot(),
        )
    assert MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT is False
    assert MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT is False
    assert MODEL_FREE_DELIBERATION_EXECUTION_AUTHORITY is False
    assert MODEL_FREE_DELIBERATION_BACKGROUND_THREAD_PRESENT is False
    assert MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT is False


def test_d3_module_has_no_runner_input_model_mcp_external_or_qt_imports() -> None:
    path = Path(__file__).resolve().parents[1] / "automation_studio" / "model_free_deliberation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = (
        "runtime_plan",
        "runner",
        "input_ownership",
        "input_service",
        "controller",
        "mcp",
        "external_agent",
        "resident_consultation",
        "ui_qt",
        "subprocess",
    )
    assert not [name for name in imported if any(fragment in name.lower() for fragment in forbidden_fragments)]

