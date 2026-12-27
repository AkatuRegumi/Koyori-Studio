from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    create_cognitive_state,
    evolve_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DELIBERATION_BACKGROUND_THREAD_PRESENT,
    DELIBERATION_DURABLE,
    DELIBERATION_EXECUTION_AUTHORITY,
    DELIBERATION_EXTERNAL_ADAPTER_PRESENT,
    DELIBERATION_LOOP_PRESENT,
    DELIBERATION_MODEL_ADAPTER_PRESENT,
    DeliberationBudget,
    DeliberationScheduler,
    DeliberationSchedulerError,
    create_deliberation_operation,
    validate_deliberation_operation,
)


class FakeClock:
    def __init__(self, value: int = 1_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return self.value

    def advance(self, delta_ms: int) -> None:
        self.value += delta_ms


def _state(*, cycle_id: int = 0, revision_budget: CognitiveBudgetSnapshot | None = None):
    return create_cognitive_state(
        cognitive_state_id="cog.d2.test",
        goal_ref="goal.solve",
        root_request_id="request.d2",
        cycle_id=cycle_id,
        evidence_refs=("scene:1", "registry:1"),
        beliefs=(
            CognitiveBelief(
                belief_id="belief.scene",
                proposition="scene_known",
                confidence=0.8,
                supporting_evidence_refs=("scene:1",),
                freshness="FRESH",
                source_kind="scene_state",
                source_ref="scene:1",
            ),
        ),
        budget=revision_budget or CognitiveBudgetSnapshot(),
        now_ms=1_000 + cycle_id,
    )


def _scheduler(state, clock, **overrides):
    budget = DeliberationBudget(
        max_cycles=overrides.get("max_cycles", 5),
        wall_clock_ms=overrides.get("wall_clock_ms", 10_000),
        max_memory_queries=overrides.get("max_memory_queries", 2),
        max_capability_queries=overrides.get("max_capability_queries", 2),
        max_model_calls=overrides.get("max_model_calls", 0),
        max_external_consults=overrides.get("max_external_consults", 0),
        max_observation_requests=overrides.get("max_observation_requests", 2),
    )
    return DeliberationScheduler(initial_state=state, budget=budget, monotonic_ms=clock)


def test_d2_strongly_typed_operation_rejects_executable_payload_fields() -> None:
    state = _state()
    operation = create_deliberation_operation(
        operation_kind="ASSESS_STATE", state=state, evidence_refs=("scene:1",)
    )
    restored = validate_deliberation_operation(operation.to_dict())
    assert restored == operation

    payload = operation.to_dict()
    payload["action_payload"] = {"mouse_click": [12, 34]}
    with pytest.raises(DeliberationSchedulerError, match="DELIBERATION_OPERATION_ADDITIONAL_FIELD"):
        validate_deliberation_operation(payload)

    payload = operation.to_dict()
    payload["runtime_plan"] = {"nodes": []}
    with pytest.raises(DeliberationSchedulerError, match="DELIBERATION_OPERATION_ADDITIONAL_FIELD"):
        validate_deliberation_operation(payload)


def test_d2_single_active_operation_and_reference_only_receipt() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock)
    operation = create_deliberation_operation(
        operation_kind="ASSESS_STATE", state=state, evidence_refs=("scene:1",)
    )
    admission = scheduler.begin_operation(operation, state=state)
    assert admission.admitted is True
    assert admission.budget_before.cycles_remaining == 5
    assert admission.budget_after.cycles_remaining == 4

    competing = create_deliberation_operation(operation_kind="VERIFY_BELIEF", state=state)
    refused = scheduler.begin_operation(competing, state=state)
    assert refused.admitted is False
    assert refused.reason_code == "DELIBERATION_OPERATION_ALREADY_ACTIVE"

    receipt = scheduler.complete_operation(
        operation_id=operation.operation_id,
        outcome="SUCCEEDED",
        reason_code="STATE_ASSESSED",
        result_refs=("belief:scene",),
    )
    assert receipt.result_refs == ("belief:scene",)
    assert scheduler.snapshot().active_operation is None

    with pytest.raises(DeliberationSchedulerError, match="TERMINAL_DUPLICATE"):
        scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code="DUPLICATE",
        )


def test_d2_state_revision_cycle_goal_and_evidence_binding_fail_closed() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock)

    stale = create_deliberation_operation(operation_kind="ASSESS_STATE", state=state)
    evolved = evolve_cognitive_state(state, now_ms=2_000)
    with pytest.raises(DeliberationSchedulerError, match="STATE_REVISION_STALE"):
        scheduler.begin_operation(stale, state=evolved)

    bad = create_deliberation_operation(operation_kind="ASSESS_STATE", state=state)
    payload = bad.to_dict()
    payload["evidence_refs"] = ["scene:missing"]
    bad = validate_deliberation_operation(payload)
    with pytest.raises(DeliberationSchedulerError, match="EVIDENCE_NOT_IN_STATE"):
        scheduler.begin_operation(bad, state=state)


def test_d2_quota_budgets_are_kind_specific_and_do_not_grant_execution_budget() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(
        state,
        clock,
        max_cycles=5,
        max_capability_queries=1,
        max_model_calls=0,
        max_external_consults=0,
    )
    query = create_deliberation_operation(
        operation_kind="QUERY_CAPABILITY_REGISTRY", state=state, evidence_refs=("registry:1",)
    )
    admission = scheduler.begin_operation(query, state=state)
    assert admission.admitted is True
    assert admission.budget_after.capability_queries_remaining == 0
    scheduler.complete_operation(
        operation_id=query.operation_id,
        outcome="SUCCEEDED",
        reason_code="REGISTRY_QUERY_COMPLETE",
        result_refs=("capability:open",),
    )

    state2 = evolve_cognitive_state(
        state,
        cycle_id=1,
        budget=scheduler.budget_snapshot(),
        now_ms=2_000,
    )
    second_query = create_deliberation_operation(operation_kind="QUERY_CAPABILITY_REGISTRY", state=state2)
    refused = scheduler.begin_operation(second_query, state=state2)
    assert refused.admitted is False
    assert refused.reason_code == "DELIBERATION_CAPABILITY_QUERIES_BUDGET_EXHAUSTED"
    assert refused.budget_after.cycles_remaining == admission.budget_after.cycles_remaining

    model_call = create_deliberation_operation(operation_kind="REQUEST_MODEL_REASONING", state=state2)
    model_refused = scheduler.begin_operation(model_call, state=state2)
    assert model_refused.admitted is False
    assert model_refused.reason_code == "DELIBERATION_MODEL_CALLS_BUDGET_EXHAUSTED"

    # A model budget counter is not an adapter and never grants side effects.
    assert DELIBERATION_MODEL_ADAPTER_PRESENT is False
    assert DELIBERATION_EXTERNAL_ADAPTER_PRESENT is False
    assert DELIBERATION_EXECUTION_AUTHORITY is False


def test_d2_cycle_budget_terminalizes_without_recursion_or_hidden_retry() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock, max_cycles=1)
    operation = create_deliberation_operation(operation_kind="ASSESS_STATE", state=state)
    assert scheduler.begin_operation(operation, state=state).admitted is True
    scheduler.complete_operation(
        operation_id=operation.operation_id, outcome="SUCCEEDED", reason_code="DONE"
    )

    next_state = evolve_cognitive_state(
        state, cycle_id=1, budget=scheduler.budget_snapshot(), now_ms=2_000
    )
    next_op = create_deliberation_operation(operation_kind="ASSESS_STATE", state=next_state)
    refused = scheduler.begin_operation(next_op, state=next_state)
    assert refused.admitted is False
    assert refused.reason_code == "DELIBERATION_CYCLE_BUDGET_EXHAUSTED"
    assert scheduler.snapshot().status == "BUDGET_EXHAUSTED"


def test_d2_wall_clock_timeout_is_monotonic_terminal_once_and_cancels_active_operation() -> None:
    clock = FakeClock(10_000)
    state = _state()
    scheduler = _scheduler(state, clock, wall_clock_ms=100)
    operation = create_deliberation_operation(operation_kind="REQUEST_OBSERVATION", state=state)
    assert scheduler.begin_operation(operation, state=state).admitted is True

    clock.advance(100)
    snapshot = scheduler.poll()
    assert snapshot.status == "TIMED_OUT"
    assert snapshot.terminal_reason == "DELIBERATION_WALL_CLOCK_EXHAUSTED"
    assert snapshot.active_operation is None
    assert snapshot.receipts[-1].operation_id == operation.operation_id
    assert snapshot.receipts[-1].outcome == "TIMED_OUT"

    again = scheduler.poll()
    assert len(again.receipts) == 1
    with pytest.raises(DeliberationSchedulerError, match="TERMINAL_DUPLICATE"):
        scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code="LATE_COMPLETION",
        )


def test_d2_explicit_cancel_is_terminal_and_does_not_restore_or_execute_anything() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock)
    operation = create_deliberation_operation(operation_kind="GENERATE_HYPOTHESES", state=state)
    assert scheduler.begin_operation(operation, state=state).admitted is True

    snapshot = scheduler.cancel(reason_code="OPERATOR_CANCELLED_DELIBERATION")
    assert snapshot.status == "CANCELLED"
    assert snapshot.active_operation is None
    assert snapshot.receipts[-1].outcome == "CANCELLED"
    assert snapshot.execution_authority is False
    assert snapshot.durable is False
    assert snapshot.background_thread_present is False


def test_d2_finish_accepts_no_action_and_insufficient_evidence_as_legal_cognitive_terminals() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock)
    finished = scheduler.finish(reason_code="NO_ACTION")
    assert finished.status == "FINISHED"
    assert finished.terminal_reason == "NO_ACTION"

    scheduler2 = _scheduler(state, clock)
    finished2 = scheduler2.finish(reason_code="INSUFFICIENT_EVIDENCE")
    assert finished2.status == "FINISHED"
    assert finished2.terminal_reason == "INSUFFICIENT_EVIDENCE"


def test_d2_budget_snapshot_is_d1_compatible_but_scheduler_does_not_mutate_cognitive_state() -> None:
    clock = FakeClock()
    state = _state()
    scheduler = _scheduler(state, clock)
    operation = create_deliberation_operation(operation_kind="QUERY_STRATEGY_MEMORY", state=state)
    admission = scheduler.begin_operation(operation, state=state)
    assert admission.admitted is True
    assert state.cycle_id == 0
    assert state.state_revision == 1
    assert state.budget.cycles_remaining == 0

    updated = evolve_cognitive_state(
        state,
        cycle_id=operation.cycle_id,
        budget=admission.budget_after,
        now_ms=2_000,
    )
    assert updated.cycle_id == 1
    assert updated.budget.cycles_remaining == 4
    assert updated.budget.memory_queries_remaining == 1


def test_d2_operation_family_exists_but_d3_loop_and_d4_adapters_remain_absent() -> None:
    assert DELIBERATION_DURABLE is False
    assert DELIBERATION_EXECUTION_AUTHORITY is False
    assert DELIBERATION_BACKGROUND_THREAD_PRESENT is False
    assert DELIBERATION_LOOP_PRESENT is False
    assert DELIBERATION_MODEL_ADAPTER_PRESENT is False
    assert DELIBERATION_EXTERNAL_ADAPTER_PRESENT is False


def test_d2_module_has_no_runner_input_model_mcp_or_qt_imports() -> None:
    path = Path(__file__).resolve().parents[1] / "automation_studio" / "deliberation_operation_scheduler.py"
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
    )
    assert not [name for name in imported if any(fragment in name.lower() for fragment in forbidden_fragments)]
