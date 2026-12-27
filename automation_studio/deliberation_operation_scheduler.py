from __future__ import annotations

"""D2 bounded DeliberationOperation / Budget / Scheduler foundation.

This module owns only the *cognitive* operation lifecycle and deliberation-budget authority.
It does not execute Blueprints, create RuntimePlans, send input, call models/MCP, query
repositories, or mutate CognitiveState.  Callers may use admitted operation receipts and
budget snapshots to drive a later model-free deliberation loop (D3).

D2 is deliberately cooperative and process-local: one strongly typed operation may be
active at a time, all budgets are bounded, cancellation/deadline are terminal-once, and
operation outputs are reference-only rather than arbitrary executable payloads.
"""

from dataclasses import dataclass, replace
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.cognitive_state import CognitiveBudgetSnapshot, CognitiveState


DELIBERATION_OPERATION_SCHEMA = "deliberation_operation_v0_1"
DELIBERATION_OPERATION_CONTRACT = (
    "strongly_typed_single_operation_candidate_only_no_execution_payload_v0_1"
)
DELIBERATION_SCHEDULER_CONTRACT = (
    "process_local_cooperative_single_active_operation_bounded_budget_terminal_once_no_execution_authority_v0_1"
)

DELIBERATION_DURABLE = False
DELIBERATION_EXECUTION_AUTHORITY = False
DELIBERATION_MODEL_ADAPTER_PRESENT = False
DELIBERATION_EXTERNAL_ADAPTER_PRESENT = False
DELIBERATION_LOOP_PRESENT = False
DELIBERATION_BACKGROUND_THREAD_PRESENT = False

OPERATION_KINDS = frozenset(
    {
        "ASSESS_STATE",
        "QUERY_CAPABILITY_REGISTRY",
        "QUERY_STRATEGY_MEMORY",
        "REQUEST_OBSERVATION",
        "GENERATE_HYPOTHESES",
        "COMPARE_HYPOTHESES",
        "CRITIQUE_PLAN",
        "VERIFY_BELIEF",
        "REQUEST_MODEL_REASONING",
        "REQUEST_EXTERNAL_ADVICE",
        "FORM_PLAN_CANDIDATE",
        "REJECT_CANDIDATE",
        "COMMIT_INTENT_CANDIDATE",
        "SUSPEND_UNRESOLVED",
    }
)

OPERATION_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT"})
SCHEDULER_STATUSES = frozenset({"OPEN", "FINISHED", "CANCELLED", "TIMED_OUT", "BUDGET_EXHAUSTED"})
SCHEDULER_TERMINAL_STATUSES = frozenset({"FINISHED", "CANCELLED", "TIMED_OUT", "BUDGET_EXHAUSTED"})
FINAL_REASON_CODES = frozenset({"COMPLETED", "NO_ACTION", "INSUFFICIENT_EVIDENCE", "SUSPENDED"})

MAX_IDENTIFIER_CHARS = 512
MAX_OPERATION_EVIDENCE_REFS = 32
MAX_OPERATION_RESULT_REFS = 32
MAX_RECEIPTS = 512


class DeliberationSchedulerError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_IDENTIFIER_CHARS or any(ord(ch) < 32 for ch in text):
        raise DeliberationSchedulerError(code)
    return text


def _nonnegative_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DeliberationSchedulerError(code)
    return int(value)


def _positive_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DeliberationSchedulerError(code)
    return int(value)


def _refs(values: Sequence[Any] | None, *, code: str, limit: int) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)):
        raise DeliberationSchedulerError(code)
    if len(values) > limit:
        raise DeliberationSchedulerError(f"{code}_LIMIT")
    result: list[str] = []
    for value in values:
        ref = _identifier(value, code=code)
        if ref not in result:
            result.append(ref)
    return tuple(result)


def _strict_mapping(payload: Any, *, allowed: set[str], code: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise DeliberationSchedulerError(f"{code}_OBJECT_REQUIRED")
    data = dict(payload)
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise DeliberationSchedulerError(f"{code}_ADDITIONAL_FIELD:{','.join(extra)}")
    return data


@dataclass(frozen=True, slots=True)
class DeliberationBudget:
    max_cycles: int
    wall_clock_ms: int
    max_memory_queries: int = 0
    max_capability_queries: int = 0
    max_model_calls: int = 0
    max_external_consults: int = 0
    max_observation_requests: int = 0

    def __post_init__(self) -> None:
        _positive_int(self.max_cycles, code="DELIBERATION_BUDGET_MAX_CYCLES_INVALID")
        _positive_int(self.wall_clock_ms, code="DELIBERATION_BUDGET_WALL_CLOCK_INVALID")
        _nonnegative_int(self.max_memory_queries, code="DELIBERATION_BUDGET_MEMORY_INVALID")
        _nonnegative_int(self.max_capability_queries, code="DELIBERATION_BUDGET_CAPABILITY_INVALID")
        _nonnegative_int(self.max_model_calls, code="DELIBERATION_BUDGET_MODEL_INVALID")
        _nonnegative_int(self.max_external_consults, code="DELIBERATION_BUDGET_EXTERNAL_INVALID")
        _nonnegative_int(self.max_observation_requests, code="DELIBERATION_BUDGET_OBSERVATION_INVALID")


@dataclass(frozen=True, slots=True)
class DeliberationOperation:
    operation_id: str
    operation_kind: str
    cognitive_state_id: str
    goal_ref: str
    expected_state_revision: int
    cycle_id: int
    subject_ref: str = ""
    evidence_refs: tuple[str, ...] = ()
    schema: str = DELIBERATION_OPERATION_SCHEMA
    contract: str = DELIBERATION_OPERATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "operation_id": self.operation_id,
            "operation_kind": self.operation_kind,
            "cognitive_state_id": self.cognitive_state_id,
            "goal_ref": self.goal_ref,
            "expected_state_revision": int(self.expected_state_revision),
            "cycle_id": int(self.cycle_id),
            "subject_ref": self.subject_ref,
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True, slots=True)
class DeliberationOperationAdmission:
    admitted: bool
    operation: DeliberationOperation
    reason_code: str
    budget_before: CognitiveBudgetSnapshot
    budget_after: CognitiveBudgetSnapshot
    scheduler_status: str


@dataclass(frozen=True, slots=True)
class DeliberationOperationReceipt:
    operation_id: str
    operation_kind: str
    cycle_id: int
    outcome: str
    reason_code: str
    result_refs: tuple[str, ...]
    started_monotonic_ms: int
    finished_monotonic_ms: int


@dataclass(frozen=True, slots=True)
class DeliberationSchedulerSnapshot:
    scheduler_id: str
    cognitive_state_id: str
    goal_ref: str
    status: str
    terminal_reason: str
    active_operation: DeliberationOperation | None
    budget: CognitiveBudgetSnapshot
    admitted_cycles: int
    receipts: tuple[DeliberationOperationReceipt, ...]
    process_local: bool = True
    durable: bool = False
    execution_authority: bool = False
    background_thread_present: bool = False
    model_adapter_present: bool = False
    external_adapter_present: bool = False
    deliberation_loop_present: bool = False


def validate_deliberation_operation(payload: Any) -> DeliberationOperation:
    data = _strict_mapping(
        payload,
        allowed={
            "schema",
            "contract",
            "operation_id",
            "operation_kind",
            "cognitive_state_id",
            "goal_ref",
            "expected_state_revision",
            "cycle_id",
            "subject_ref",
            "evidence_refs",
        },
        code="DELIBERATION_OPERATION",
    )
    if _stable_text(data.get("schema")) != DELIBERATION_OPERATION_SCHEMA:
        raise DeliberationSchedulerError("DELIBERATION_OPERATION_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != DELIBERATION_OPERATION_CONTRACT:
        raise DeliberationSchedulerError("DELIBERATION_OPERATION_CONTRACT_UNSUPPORTED")
    kind = _stable_text(data.get("operation_kind"))
    if kind not in OPERATION_KINDS:
        raise DeliberationSchedulerError("DELIBERATION_OPERATION_KIND_INVALID")
    return DeliberationOperation(
        operation_id=_identifier(data.get("operation_id"), code="DELIBERATION_OPERATION_ID_INVALID"),
        operation_kind=kind,
        cognitive_state_id=_identifier(
            data.get("cognitive_state_id"), code="DELIBERATION_OPERATION_STATE_ID_INVALID"
        ),
        goal_ref=_identifier(data.get("goal_ref"), code="DELIBERATION_OPERATION_GOAL_REF_INVALID"),
        expected_state_revision=_positive_int(
            data.get("expected_state_revision"), code="DELIBERATION_OPERATION_STATE_REVISION_INVALID"
        ),
        cycle_id=_positive_int(data.get("cycle_id"), code="DELIBERATION_OPERATION_CYCLE_INVALID"),
        subject_ref=_identifier(
            data.get("subject_ref"), code="DELIBERATION_OPERATION_SUBJECT_REF_INVALID", allow_empty=True
        ),
        evidence_refs=_refs(
            data.get("evidence_refs"),
            code="DELIBERATION_OPERATION_EVIDENCE_REF_INVALID",
            limit=MAX_OPERATION_EVIDENCE_REFS,
        ),
    )


def create_deliberation_operation(
    *,
    operation_kind: str,
    state: CognitiveState,
    subject_ref: str = "",
    evidence_refs: Sequence[str] | None = None,
    operation_id: str | None = None,
) -> DeliberationOperation:
    if not isinstance(state, CognitiveState):
        raise DeliberationSchedulerError("DELIBERATION_OPERATION_COGNITIVE_STATE_REQUIRED")
    operation = DeliberationOperation(
        operation_id=_identifier(
            operation_id or f"delop.{uuid.uuid4().hex}", code="DELIBERATION_OPERATION_ID_INVALID"
        ),
        operation_kind=_stable_text(operation_kind),
        cognitive_state_id=state.cognitive_state_id,
        goal_ref=state.goal_ref,
        expected_state_revision=state.state_revision,
        cycle_id=state.cycle_id + 1,
        subject_ref=_identifier(subject_ref, code="DELIBERATION_OPERATION_SUBJECT_REF_INVALID", allow_empty=True),
        evidence_refs=_refs(
            evidence_refs,
            code="DELIBERATION_OPERATION_EVIDENCE_REF_INVALID",
            limit=MAX_OPERATION_EVIDENCE_REFS,
        ),
    )
    return validate_deliberation_operation(operation.to_dict())


def _quota_kind(operation_kind: str) -> str | None:
    if operation_kind == "QUERY_STRATEGY_MEMORY":
        return "memory_queries"
    if operation_kind == "QUERY_CAPABILITY_REGISTRY":
        return "capability_queries"
    if operation_kind == "REQUEST_MODEL_REASONING":
        return "model_calls"
    if operation_kind == "REQUEST_EXTERNAL_ADVICE":
        return "external_consults"
    if operation_kind == "REQUEST_OBSERVATION":
        return "observation_requests"
    return None


class DeliberationScheduler:
    """Cooperative D2 operation scheduler and budget authority.

    The scheduler never invokes an operation handler.  ``begin_operation`` only admits one
    strongly typed cognitive operation and consumes deliberation budget.  The caller later
    reports a bounded reference-only completion via ``complete_operation``.  This prevents
    D2 from becoming a generic ToolRunner while still providing the lifecycle mechanics D3
    can build on.
    """

    durable = False
    execution_authority = False
    background_thread_present = False
    model_adapter_present = False
    external_adapter_present = False
    deliberation_loop_present = False

    def __init__(
        self,
        *,
        initial_state: CognitiveState,
        budget: DeliberationBudget,
        scheduler_id: str | None = None,
        monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        if not isinstance(initial_state, CognitiveState):
            raise DeliberationSchedulerError("DELIBERATION_SCHEDULER_INITIAL_STATE_REQUIRED")
        if not isinstance(budget, DeliberationBudget):
            raise DeliberationSchedulerError("DELIBERATION_SCHEDULER_BUDGET_REQUIRED")
        self._lock = threading.RLock()
        self._clock = monotonic_ms or (lambda: int(time.monotonic() * 1000))
        self._scheduler_id = _identifier(
            scheduler_id or f"delsched.{uuid.uuid4().hex}", code="DELIBERATION_SCHEDULER_ID_INVALID"
        )
        self._cognitive_state_id = initial_state.cognitive_state_id
        self._goal_ref = initial_state.goal_ref
        self._self_id = initial_state.self_id
        self._user_scope_id = initial_state.user_scope_id
        self._budget_limit = budget
        self._started_ms = int(self._clock())
        self._deadline_ms = self._started_ms + budget.wall_clock_ms
        self._admitted_cycles = 0
        self._used_memory_queries = 0
        self._used_capability_queries = 0
        self._used_model_calls = 0
        self._used_external_consults = 0
        self._used_observation_requests = 0
        self._active: DeliberationOperation | None = None
        self._active_started_ms = 0
        self._receipts: list[DeliberationOperationReceipt] = []
        self._completed_operation_ids: set[str] = set()
        self._status = "OPEN"
        self._terminal_reason = ""

    @property
    def scheduler_id(self) -> str:
        return self._scheduler_id

    def _wall_clock_remaining(self, now_ms: int) -> int:
        return max(0, self._deadline_ms - int(now_ms))

    def _budget_snapshot_at(self, now_ms: int) -> CognitiveBudgetSnapshot:
        return CognitiveBudgetSnapshot(
            cycles_remaining=max(0, self._budget_limit.max_cycles - self._admitted_cycles),
            wall_clock_remaining_ms=self._wall_clock_remaining(now_ms),
            memory_queries_remaining=max(0, self._budget_limit.max_memory_queries - self._used_memory_queries),
            capability_queries_remaining=max(
                0, self._budget_limit.max_capability_queries - self._used_capability_queries
            ),
            model_calls_remaining=max(0, self._budget_limit.max_model_calls - self._used_model_calls),
            external_consults_remaining=max(
                0, self._budget_limit.max_external_consults - self._used_external_consults
            ),
            observation_requests_remaining=max(
                0, self._budget_limit.max_observation_requests - self._used_observation_requests
            ),
        )

    def budget_snapshot(self) -> CognitiveBudgetSnapshot:
        with self._lock:
            now = int(self._clock())
            self._expire_deadline_if_needed(now)
            return self._budget_snapshot_at(now)

    def snapshot(self) -> DeliberationSchedulerSnapshot:
        with self._lock:
            now = int(self._clock())
            self._expire_deadline_if_needed(now)
            return DeliberationSchedulerSnapshot(
                scheduler_id=self._scheduler_id,
                cognitive_state_id=self._cognitive_state_id,
                goal_ref=self._goal_ref,
                status=self._status,
                terminal_reason=self._terminal_reason,
                active_operation=self._active,
                budget=self._budget_snapshot_at(now),
                admitted_cycles=self._admitted_cycles,
                receipts=tuple(self._receipts),
            )

    def _append_receipt(self, receipt: DeliberationOperationReceipt) -> None:
        if receipt.operation_id in self._completed_operation_ids:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_TERMINAL_DUPLICATE")
        self._completed_operation_ids.add(receipt.operation_id)
        self._receipts.append(receipt)
        if len(self._receipts) > MAX_RECEIPTS:
            raise DeliberationSchedulerError("DELIBERATION_RECEIPT_LIMIT_EXCEEDED")

    def _terminate_active(self, *, outcome: str, reason_code: str, now_ms: int) -> None:
        if self._active is None:
            return
        operation = self._active
        self._append_receipt(
            DeliberationOperationReceipt(
                operation_id=operation.operation_id,
                operation_kind=operation.operation_kind,
                cycle_id=operation.cycle_id,
                outcome=outcome,
                reason_code=_identifier(reason_code, code="DELIBERATION_RECEIPT_REASON_INVALID"),
                result_refs=(),
                started_monotonic_ms=self._active_started_ms,
                finished_monotonic_ms=int(now_ms),
            )
        )
        self._active = None
        self._active_started_ms = 0

    def _set_terminal(self, *, status: str, reason_code: str, now_ms: int) -> None:
        if status not in SCHEDULER_TERMINAL_STATUSES:
            raise DeliberationSchedulerError("DELIBERATION_SCHEDULER_TERMINAL_STATUS_INVALID")
        if self._status in SCHEDULER_TERMINAL_STATUSES:
            return
        if status == "CANCELLED":
            self._terminate_active(outcome="CANCELLED", reason_code=reason_code, now_ms=now_ms)
        elif status == "TIMED_OUT":
            self._terminate_active(outcome="TIMED_OUT", reason_code=reason_code, now_ms=now_ms)
        self._status = status
        self._terminal_reason = _identifier(reason_code, code="DELIBERATION_SCHEDULER_TERMINAL_REASON_INVALID")

    def _expire_deadline_if_needed(self, now_ms: int) -> None:
        if self._status == "OPEN" and int(now_ms) >= self._deadline_ms:
            self._set_terminal(status="TIMED_OUT", reason_code="DELIBERATION_WALL_CLOCK_EXHAUSTED", now_ms=now_ms)

    def _validate_state_binding(self, operation: DeliberationOperation, state: CognitiveState) -> None:
        if operation.cognitive_state_id != self._cognitive_state_id or state.cognitive_state_id != self._cognitive_state_id:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_STATE_ID_MISMATCH")
        if operation.goal_ref != self._goal_ref or state.goal_ref != self._goal_ref:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_GOAL_REF_MISMATCH")
        if state.self_id != self._self_id or state.user_scope_id != self._user_scope_id:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_IDENTITY_SCOPE_MISMATCH")
        if operation.expected_state_revision != state.state_revision:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_STATE_REVISION_STALE")
        if operation.cycle_id != state.cycle_id + 1:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_CYCLE_NOT_NEXT")
        declared_evidence = set(state.evidence_refs)
        missing = [ref for ref in operation.evidence_refs if ref not in declared_evidence]
        if missing:
            raise DeliberationSchedulerError(
                f"DELIBERATION_OPERATION_EVIDENCE_NOT_IN_STATE:{','.join(missing)}"
            )

    def _quota_remaining(self, quota_kind: str, snapshot: CognitiveBudgetSnapshot) -> int:
        return {
            "memory_queries": snapshot.memory_queries_remaining,
            "capability_queries": snapshot.capability_queries_remaining,
            "model_calls": snapshot.model_calls_remaining,
            "external_consults": snapshot.external_consults_remaining,
            "observation_requests": snapshot.observation_requests_remaining,
        }[quota_kind]

    def _consume_quota(self, quota_kind: str | None) -> None:
        if quota_kind == "memory_queries":
            self._used_memory_queries += 1
        elif quota_kind == "capability_queries":
            self._used_capability_queries += 1
        elif quota_kind == "model_calls":
            self._used_model_calls += 1
        elif quota_kind == "external_consults":
            self._used_external_consults += 1
        elif quota_kind == "observation_requests":
            self._used_observation_requests += 1

    def begin_operation(
        self,
        operation: DeliberationOperation,
        *,
        state: CognitiveState,
    ) -> DeliberationOperationAdmission:
        validated = validate_deliberation_operation(operation.to_dict())
        if not isinstance(state, CognitiveState):
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_COGNITIVE_STATE_REQUIRED")
        with self._lock:
            now = int(self._clock())
            self._expire_deadline_if_needed(now)
            before = self._budget_snapshot_at(now)
            if self._status != "OPEN":
                return DeliberationOperationAdmission(
                    admitted=False,
                    operation=validated,
                    reason_code=f"SCHEDULER_{self._status}",
                    budget_before=before,
                    budget_after=before,
                    scheduler_status=self._status,
                )
            if self._active is not None:
                return DeliberationOperationAdmission(
                    admitted=False,
                    operation=validated,
                    reason_code="DELIBERATION_OPERATION_ALREADY_ACTIVE",
                    budget_before=before,
                    budget_after=before,
                    scheduler_status=self._status,
                )
            if validated.operation_id in self._completed_operation_ids:
                raise DeliberationSchedulerError("DELIBERATION_OPERATION_ID_REUSED")
            self._validate_state_binding(validated, state)
            if before.cycles_remaining <= 0:
                self._set_terminal(
                    status="BUDGET_EXHAUSTED", reason_code="DELIBERATION_CYCLE_BUDGET_EXHAUSTED", now_ms=now
                )
                terminal = self._budget_snapshot_at(now)
                return DeliberationOperationAdmission(
                    admitted=False,
                    operation=validated,
                    reason_code="DELIBERATION_CYCLE_BUDGET_EXHAUSTED",
                    budget_before=before,
                    budget_after=terminal,
                    scheduler_status=self._status,
                )
            quota_kind = _quota_kind(validated.operation_kind)
            if quota_kind is not None and self._quota_remaining(quota_kind, before) <= 0:
                return DeliberationOperationAdmission(
                    admitted=False,
                    operation=validated,
                    reason_code=f"DELIBERATION_{quota_kind.upper()}_BUDGET_EXHAUSTED",
                    budget_before=before,
                    budget_after=before,
                    scheduler_status=self._status,
                )

            self._admitted_cycles += 1
            self._consume_quota(quota_kind)
            self._active = validated
            self._active_started_ms = now
            after = self._budget_snapshot_at(now)
            return DeliberationOperationAdmission(
                admitted=True,
                operation=validated,
                reason_code="ADMITTED",
                budget_before=before,
                budget_after=after,
                scheduler_status=self._status,
            )

    def complete_operation(
        self,
        *,
        operation_id: str,
        outcome: str,
        reason_code: str,
        result_refs: Sequence[str] | None = None,
    ) -> DeliberationOperationReceipt:
        operation_id = _identifier(operation_id, code="DELIBERATION_OPERATION_ID_INVALID")
        outcome = _stable_text(outcome)
        if outcome not in OPERATION_OUTCOMES:
            raise DeliberationSchedulerError("DELIBERATION_OPERATION_OUTCOME_INVALID")
        reason = _identifier(reason_code, code="DELIBERATION_RECEIPT_REASON_INVALID")
        refs = _refs(result_refs, code="DELIBERATION_OPERATION_RESULT_REF_INVALID", limit=MAX_OPERATION_RESULT_REFS)
        with self._lock:
            now = int(self._clock())
            self._expire_deadline_if_needed(now)
            if operation_id in self._completed_operation_ids:
                raise DeliberationSchedulerError("DELIBERATION_OPERATION_TERMINAL_DUPLICATE")
            if self._active is None or self._active.operation_id != operation_id:
                raise DeliberationSchedulerError("DELIBERATION_OPERATION_NOT_ACTIVE")
            if self._status != "OPEN":
                raise DeliberationSchedulerError(f"DELIBERATION_SCHEDULER_{self._status}")
            operation = self._active
            receipt = DeliberationOperationReceipt(
                operation_id=operation.operation_id,
                operation_kind=operation.operation_kind,
                cycle_id=operation.cycle_id,
                outcome=outcome,
                reason_code=reason,
                result_refs=refs,
                started_monotonic_ms=self._active_started_ms,
                finished_monotonic_ms=now,
            )
            self._append_receipt(receipt)
            self._active = None
            self._active_started_ms = 0
            return receipt

    def cancel(self, *, reason_code: str = "DELIBERATION_CANCELLED") -> DeliberationSchedulerSnapshot:
        with self._lock:
            now = int(self._clock())
            if self._status in SCHEDULER_TERMINAL_STATUSES:
                return self.snapshot()
            self._set_terminal(status="CANCELLED", reason_code=reason_code, now_ms=now)
            return self.snapshot()

    def poll(self) -> DeliberationSchedulerSnapshot:
        return self.snapshot()

    def finish(self, *, reason_code: str) -> DeliberationSchedulerSnapshot:
        reason = _stable_text(reason_code)
        if reason not in FINAL_REASON_CODES:
            raise DeliberationSchedulerError("DELIBERATION_FINAL_REASON_INVALID")
        with self._lock:
            now = int(self._clock())
            self._expire_deadline_if_needed(now)
            if self._status in SCHEDULER_TERMINAL_STATUSES:
                return self.snapshot()
            if self._active is not None:
                raise DeliberationSchedulerError("DELIBERATION_FINISH_WITH_ACTIVE_OPERATION")
            self._set_terminal(status="FINISHED", reason_code=reason, now_ms=now)
            return self.snapshot()


__all__ = [
    "DELIBERATION_OPERATION_SCHEMA",
    "DELIBERATION_OPERATION_CONTRACT",
    "DELIBERATION_SCHEDULER_CONTRACT",
    "DELIBERATION_DURABLE",
    "DELIBERATION_EXECUTION_AUTHORITY",
    "DELIBERATION_MODEL_ADAPTER_PRESENT",
    "DELIBERATION_EXTERNAL_ADAPTER_PRESENT",
    "DELIBERATION_LOOP_PRESENT",
    "DELIBERATION_BACKGROUND_THREAD_PRESENT",
    "OPERATION_KINDS",
    "DeliberationSchedulerError",
    "DeliberationBudget",
    "DeliberationOperation",
    "DeliberationOperationAdmission",
    "DeliberationOperationReceipt",
    "DeliberationSchedulerSnapshot",
    "validate_deliberation_operation",
    "create_deliberation_operation",
    "DeliberationScheduler",
]
