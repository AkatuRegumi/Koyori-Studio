from __future__ import annotations

"""D3 model-free bounded deliberation closure.

D3 is the first *actual* Koyori-owned deliberation loop.  It advances D1 CognitiveState
through D2 strongly typed operations using only existing read-only knowledge authorities:
Learned Capability Registry and an immutable Strategy Memory snapshot.  The loop is a
small deterministic state machine, not a generic tool runner: it has no arbitrary handler
registry, no model/MCP adapters, no Blueprint/RuntimePlan creation, no input authority,
and no background recursion.

The successful D3 slice is intentionally narrow:

    ASSESS_STATE
    -> QUERY_CAPABILITY_REGISTRY
    -> QUERY_STRATEGY_MEMORY
    -> FORM_PLAN_CANDIDATE
    -> COMMIT_INTENT_CANDIDATE

The final intent candidate is reference-only.  It may later be submitted to an existing
arbiter/admission surface, but D3 cannot execute it.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import time
from typing import Any, Callable, Mapping, Protocol, Sequence

from automation_studio.cognitive_state import (
    MAX_CAPABILITY_CANDIDATES,
    CognitiveCandidateRef,
    CognitiveRejectedCandidateRef,
    CognitiveState,
    CognitiveStateStore,
    evolve_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationOperationReceipt,
    DeliberationScheduler,
    DeliberationSchedulerError,
    create_deliberation_operation,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryMatch,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA


MODEL_FREE_DELIBERATION_SCHEMA = "model_free_deliberation_result_v0_1"
MODEL_FREE_DELIBERATION_CONTRACT = (
    "bounded_deterministic_registry_strategy_snapshot_candidate_only_no_model_no_execution_v0_1"
)
MODEL_FREE_INTENT_CANDIDATE_SCHEMA = "model_free_deliberation_intent_candidate_ref_v0_1"
MODEL_FREE_INTENT_CANDIDATE_CONTRACT = (
    "reference_only_plan_capability_candidate_no_action_payload_no_execution_authority_v0_1"
)

MODEL_FREE_DELIBERATION_LOOP_PRESENT = True
MODEL_FREE_DELIBERATION_DURABLE = False
MODEL_FREE_DELIBERATION_EXECUTION_AUTHORITY = False
MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT = False
MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT = False
MODEL_FREE_DELIBERATION_BACKGROUND_THREAD_PRESENT = False
MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT = False

MAX_MODEL_FREE_CANDIDATES = min(32, MAX_CAPABILITY_CANDIDATES)
MODEL_FREE_OPERATION_SEQUENCE = (
    "ASSESS_STATE",
    "QUERY_CAPABILITY_REGISTRY",
    "QUERY_STRATEGY_MEMORY",
    "FORM_PLAN_CANDIDATE",
    "COMMIT_INTENT_CANDIDATE",
)


class ModelFreeDeliberationError(ValueError):
    pass


class CapabilityRegistryReadPort(Protocol):
    def query(
        self,
        query: LearnedCapabilityRegistryQuery,
        *,
        ensure_current: bool = True,
    ) -> LearnedCapabilityRegistryResult: ...


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or len(text) > 512 or any(ord(ch) < 32 for ch in text):
        raise ModelFreeDeliberationError(code)
    return text


def _confidence(value: Any, *, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelFreeDeliberationError(code)
    result = float(value)
    if result < 0.0 or result > 1.0:
        raise ModelFreeDeliberationError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_id(prefix: str, payload: Mapping[str, Any]) -> str:
    digest = sha256(_canonical_json(dict(payload)).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}.{digest}"


def _append_unique(values: Sequence[str], *new_values: str) -> tuple[str, ...]:
    result = list(values)
    for item in new_values:
        text = _stable_text(item)
        if text and text not in result:
            result.append(text)
    return tuple(result)


def _strategy_snapshot(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelFreeDeliberationError("D3_STRATEGY_MEMORY_SNAPSHOT_OBJECT_REQUIRED")
    snapshot = deepcopy(dict(value))
    if _stable_text(snapshot.get("schema")) != STRATEGY_MEMORY_SNAPSHOT_SCHEMA:
        raise ModelFreeDeliberationError("D3_STRATEGY_MEMORY_SNAPSHOT_SCHEMA_UNSUPPORTED")
    _identifier(snapshot.get("snapshot_id"), code="D3_STRATEGY_MEMORY_SNAPSHOT_ID_INVALID")
    snapshot_hash = _identifier(snapshot.get("snapshot_hash"), code="D3_STRATEGY_MEMORY_SNAPSHOT_HASH_INVALID")
    if not snapshot_hash.startswith("sha256:"):
        raise ModelFreeDeliberationError("D3_STRATEGY_MEMORY_SNAPSHOT_HASH_INVALID")
    revision = snapshot.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ModelFreeDeliberationError("D3_STRATEGY_MEMORY_SNAPSHOT_REVISION_INVALID")
    performance = snapshot.get("performance", [])
    if not isinstance(performance, list) or any(not isinstance(item, Mapping) for item in performance):
        raise ModelFreeDeliberationError("D3_STRATEGY_MEMORY_PERFORMANCE_INVALID")
    return snapshot


@dataclass(frozen=True, slots=True)
class ModelFreeCapabilityCandidate:
    candidate_ref: CognitiveCandidateRef
    capability_id: str
    revision: str
    content_hash: str
    registry_score: int
    strategy_snapshot_matched: bool
    strategy_reliability: float
    strategy_verified_episode_count: int
    strategy_optimization_state: str

    def ranking_key(self) -> tuple[Any, ...]:
        # Typed Registry retrieval remains primary.  Strategy Memory is a bounded tie-break
        # only when the existing strategy_id exactly matches the logical capability_id.
        state_rank = {"promoted": 0, "neutral": 1, "demoted": 2}.get(
            self.strategy_optimization_state, 1
        )
        return (
            -int(self.registry_score),
            0 if self.strategy_snapshot_matched else 1,
            state_rank,
            -int(self.strategy_verified_episode_count),
            -float(self.strategy_reliability),
            self.capability_id,
            self.revision,
            self.content_hash,
        )


@dataclass(frozen=True, slots=True)
class DeliberationIntentCandidateRef:
    intent_candidate_id: str
    cognitive_state_id: str
    state_revision: int
    cycle_id: int
    goal_ref: str
    plan_candidate_id: str
    capability_candidate_id: str
    capability_ref: str
    evidence_refs: tuple[str, ...]
    confidence: float
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_created: bool = False
    input_authority: bool = False
    model_reasoning_used: bool = False
    external_advice_used: bool = False
    schema: str = MODEL_FREE_INTENT_CANDIDATE_SCHEMA
    contract: str = MODEL_FREE_INTENT_CANDIDATE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "intent_candidate_id": self.intent_candidate_id,
            "cognitive_state_id": self.cognitive_state_id,
            "state_revision": int(self.state_revision),
            "cycle_id": int(self.cycle_id),
            "goal_ref": self.goal_ref,
            "plan_candidate_id": self.plan_candidate_id,
            "capability_candidate_id": self.capability_candidate_id,
            "capability_ref": self.capability_ref,
            "evidence_refs": list(self.evidence_refs),
            "confidence": float(self.confidence),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_created": False,
            "input_authority": False,
            "model_reasoning_used": False,
            "external_advice_used": False,
        }


@dataclass(frozen=True, slots=True)
class ModelFreeDeliberationResult:
    ok: bool
    terminal_reason: str
    initial_state_revision: int
    final_state: CognitiveState
    scheduler_status: str
    operation_receipts: tuple[DeliberationOperationReceipt, ...]
    operation_sequence: tuple[str, ...]
    registry_query_id: str
    registry_revision: str
    strategy_snapshot_id: str
    selected_capability_ref: str
    intent_candidate: DeliberationIntentCandidateRef | None
    schema: str = MODEL_FREE_DELIBERATION_SCHEMA
    contract: str = MODEL_FREE_DELIBERATION_CONTRACT
    process_local: bool = True
    durable: bool = False
    execution_authority: bool = False
    model_reasoning_used: bool = False
    external_advice_used: bool = False
    background_thread_present: bool = False
    arbitrary_handler_registry_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "initial_state_revision": int(self.initial_state_revision),
            "final_state": self.final_state.to_dict(),
            "scheduler_status": self.scheduler_status,
            "operation_receipts": [
                {
                    "operation_id": item.operation_id,
                    "operation_kind": item.operation_kind,
                    "cycle_id": int(item.cycle_id),
                    "outcome": item.outcome,
                    "reason_code": item.reason_code,
                    "result_refs": list(item.result_refs),
                }
                for item in self.operation_receipts
            ],
            "operation_sequence": list(self.operation_sequence),
            "registry_query_id": self.registry_query_id,
            "registry_revision": self.registry_revision,
            "strategy_snapshot_id": self.strategy_snapshot_id,
            "selected_capability_ref": self.selected_capability_ref,
            "intent_candidate": self.intent_candidate.to_dict() if self.intent_candidate else None,
            "process_local": True,
            "durable": False,
            "execution_authority": False,
            "model_reasoning_used": False,
            "external_advice_used": False,
            "background_thread_present": False,
            "arbitrary_handler_registry_present": False,
        }


class ModelFreeDeliberationLoop:
    """Deterministic five-step D3 loop over read-only cognition resources."""

    process_local = True
    durable = False
    execution_authority = False
    model_reasoning_used = False
    external_advice_used = False
    background_thread_present = False
    arbitrary_handler_registry_present = False

    def __init__(
        self,
        *,
        initial_state: CognitiveState,
        budget: DeliberationBudget,
        capability_registry: CapabilityRegistryReadPort,
        capability_query: LearnedCapabilityRegistryQuery,
        strategy_snapshot_provider: Callable[[], Mapping[str, Any]],
        monotonic_ms: Callable[[], int] | None = None,
        cancel_requested: Callable[[], bool] | None = None,
        ensure_registry_current: bool = True,
    ) -> None:
        if not isinstance(initial_state, CognitiveState):
            raise ModelFreeDeliberationError("D3_INITIAL_COGNITIVE_STATE_REQUIRED")
        if not isinstance(budget, DeliberationBudget):
            raise ModelFreeDeliberationError("D3_DELIBERATION_BUDGET_REQUIRED")
        if budget.max_model_calls != 0 or budget.max_external_consults != 0:
            raise ModelFreeDeliberationError("D3_MODEL_FREE_BUDGET_MUST_DISABLE_MODEL_AND_EXTERNAL")
        if not hasattr(capability_registry, "query"):
            raise ModelFreeDeliberationError("D3_CAPABILITY_REGISTRY_READ_PORT_REQUIRED")
        if not isinstance(capability_query, LearnedCapabilityRegistryQuery):
            raise ModelFreeDeliberationError("D3_CAPABILITY_REGISTRY_QUERY_REQUIRED")
        if not callable(strategy_snapshot_provider):
            raise ModelFreeDeliberationError("D3_STRATEGY_SNAPSHOT_PROVIDER_REQUIRED")

        self._initial_state = initial_state
        self._store = CognitiveStateStore()
        self._store.initialize(initial_state)
        self._scheduler = DeliberationScheduler(
            initial_state=initial_state,
            budget=budget,
            monotonic_ms=monotonic_ms,
        )
        self._registry = capability_registry
        self._query = capability_query
        self._strategy_snapshot_provider = strategy_snapshot_provider
        self._cancel_requested = cancel_requested or (lambda: False)
        self._ensure_registry_current = bool(ensure_registry_current)
        self._operation_sequence: list[str] = []
        self._registry_revision = ""
        self._strategy_snapshot_id = ""
        self._capabilities: list[ModelFreeCapabilityCandidate] = []
        self._selected: ModelFreeCapabilityCandidate | None = None
        self._intent_candidate: DeliberationIntentCandidateRef | None = None

    def _state(self) -> CognitiveState:
        state = self._store.snapshot()
        if state is None:
            raise ModelFreeDeliberationError("D3_COGNITIVE_STATE_MISSING")
        return state

    def _state_time(self) -> int:
        state = self._state()
        return max(state.updated_at_ms, int(time.time() * 1000))

    def _cas_state(self, next_state: CognitiveState, *, expected_revision: int) -> CognitiveState:
        return self._store.compare_and_swap(next_state, expected_revision=expected_revision)

    def _sync_cycle(
        self,
        *,
        operation_cycle: int,
        evidence_refs: Sequence[str] | None = None,
        capability_candidates: Sequence[CognitiveCandidateRef] | None = None,
        plan_candidates: Sequence[CognitiveCandidateRef] | None = None,
        rejected_candidates: Sequence[CognitiveRejectedCandidateRef] | None = None,
    ) -> CognitiveState:
        state = self._state()
        next_state = evolve_cognitive_state(
            state,
            cycle_id=operation_cycle,
            evidence_refs=state.evidence_refs if evidence_refs is None else evidence_refs,
            capability_candidates=(
                state.capability_candidates if capability_candidates is None else capability_candidates
            ),
            plan_candidates=state.plan_candidates if plan_candidates is None else plan_candidates,
            rejected_candidates=(
                state.rejected_candidates if rejected_candidates is None else rejected_candidates
            ),
            budget=self._scheduler.budget_snapshot(),
            now_ms=self._state_time(),
        )
        return self._cas_state(next_state, expected_revision=state.state_revision)

    def _terminal_result(self, *, reason: str, ok: bool = False) -> ModelFreeDeliberationResult:
        snapshot = self._scheduler.snapshot()
        return ModelFreeDeliberationResult(
            ok=bool(ok),
            terminal_reason=_identifier(reason, code="D3_TERMINAL_REASON_INVALID"),
            initial_state_revision=self._initial_state.state_revision,
            final_state=self._state(),
            scheduler_status=snapshot.status,
            operation_receipts=snapshot.receipts,
            operation_sequence=tuple(self._operation_sequence),
            registry_query_id=self._query.query_id,
            registry_revision=self._registry_revision,
            strategy_snapshot_id=self._strategy_snapshot_id,
            selected_capability_ref=(self._selected.candidate_ref.source_ref if self._selected else ""),
            intent_candidate=self._intent_candidate,
        )

    def _cancel_if_requested(self) -> ModelFreeDeliberationResult | None:
        if not bool(self._cancel_requested()):
            return None
        snapshot = self._scheduler.cancel(reason_code="D3_MODEL_FREE_DELIBERATION_CANCELLED")
        if snapshot.active_operation is None and snapshot.receipts:
            last = snapshot.receipts[-1]
            if self._state().cycle_id < last.cycle_id:
                self._sync_cycle(operation_cycle=last.cycle_id)
        return self._terminal_result(reason="CANCELLED", ok=False)

    def _begin(self, kind: str, *, evidence_refs: Sequence[str] = ()):
        cancelled = self._cancel_if_requested()
        if cancelled is not None:
            return cancelled, None, None
        state = self._state()
        operation = create_deliberation_operation(
            operation_kind=kind,
            state=state,
            evidence_refs=evidence_refs,
        )
        admission = self._scheduler.begin_operation(operation, state=state)
        if not admission.admitted:
            return self._terminal_result(reason=admission.reason_code, ok=False), None, None
        self._operation_sequence.append(kind)
        return None, operation, admission

    def _finish_operation(
        self,
        operation,
        *,
        reason_code: str,
        result_refs: Sequence[str] = (),
        evidence_refs: Sequence[str] | None = None,
        capability_candidates: Sequence[CognitiveCandidateRef] | None = None,
        plan_candidates: Sequence[CognitiveCandidateRef] | None = None,
        rejected_candidates: Sequence[CognitiveRejectedCandidateRef] | None = None,
    ) -> ModelFreeDeliberationResult | None:
        cancelled = self._cancel_if_requested()
        if cancelled is not None:
            return cancelled
        polled = self._scheduler.poll()
        if polled.status != "OPEN":
            if self._state().cycle_id < operation.cycle_id:
                self._sync_cycle(operation_cycle=operation.cycle_id)
            return self._terminal_result(reason=polled.terminal_reason or polled.status, ok=False)
        self._scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code=reason_code,
            result_refs=result_refs,
        )
        self._sync_cycle(
            operation_cycle=operation.cycle_id,
            evidence_refs=evidence_refs,
            capability_candidates=capability_candidates,
            plan_candidates=plan_candidates,
            rejected_candidates=rejected_candidates,
        )
        return None

    def _resource_failure(self, operation, *, reason_code: str) -> ModelFreeDeliberationResult:
        polled = self._scheduler.poll()
        if polled.status == "OPEN":
            self._scheduler.complete_operation(
                operation_id=operation.operation_id,
                outcome="FAILED",
                reason_code=reason_code,
                result_refs=(),
            )
            self._sync_cycle(operation_cycle=operation.cycle_id)
            self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
        elif self._state().cycle_id < operation.cycle_id:
            self._sync_cycle(operation_cycle=operation.cycle_id)
        return self._terminal_result(reason="INSUFFICIENT_EVIDENCE", ok=False)

    def _build_capabilities(
        self,
        result: LearnedCapabilityRegistryResult,
        strategy_snapshot: Mapping[str, Any] | None = None,
    ) -> list[ModelFreeCapabilityCandidate]:
        matches = list(result.matches[:MAX_MODEL_FREE_CANDIDATES])
        max_score = max([int(item.score) for item in matches], default=0)
        performance_by_strategy: dict[str, Mapping[str, Any]] = {}
        if strategy_snapshot is not None:
            for raw in list(strategy_snapshot.get("performance", []) or []):
                if not isinstance(raw, Mapping):
                    continue
                strategy_id = _stable_text(raw.get("strategy_id"))
                if strategy_id:
                    performance_by_strategy[strategy_id] = raw

        candidates: list[ModelFreeCapabilityCandidate] = []
        for match in matches:
            if not isinstance(match, LearnedCapabilityRegistryMatch):
                raise ModelFreeDeliberationError("D3_REGISTRY_MATCH_TYPE_INVALID")
            entry = match.entry
            source_ref = f"capability:{entry.entry_key}"
            candidate_id = _stable_id(
                "cogcap",
                {
                    "goal_ref": self._initial_state.goal_ref,
                    "entry_key": entry.entry_key,
                    "content_hash": entry.content_hash,
                },
            )
            registry_ref = f"capability-registry:{result.query_id}@{result.registry_revision}"
            confidence = (float(match.score) / float(max_score)) if max_score > 0 else 0.5
            memory = performance_by_strategy.get(entry.capability_id)
            reliability = 0.0
            episodes = 0
            optimization_state = "neutral"
            if memory is not None:
                raw_rel = memory.get("reliability", 0.0)
                reliability = _confidence(raw_rel, code="D3_STRATEGY_RELIABILITY_INVALID")
                raw_count = memory.get("verified_episode_count", 0)
                if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0:
                    raise ModelFreeDeliberationError("D3_STRATEGY_EPISODE_COUNT_INVALID")
                episodes = int(raw_count)
                optimization_state = _stable_text(memory.get("optimization_state")) or "neutral"
                if optimization_state not in {"neutral", "promoted", "demoted"}:
                    optimization_state = "neutral"
            candidate_ref = CognitiveCandidateRef(
                candidate_id=candidate_id,
                candidate_kind="CAPABILITY",
                source_ref=source_ref,
                confidence=max(0.0, min(1.0, confidence)),
                evidence_refs=(registry_ref,),
                applicability="APPLICABLE",
            )
            candidates.append(
                ModelFreeCapabilityCandidate(
                    candidate_ref=candidate_ref,
                    capability_id=entry.capability_id,
                    revision=entry.revision,
                    content_hash=entry.content_hash,
                    registry_score=int(match.score),
                    strategy_snapshot_matched=memory is not None,
                    strategy_reliability=reliability,
                    strategy_verified_episode_count=episodes,
                    strategy_optimization_state=optimization_state,
                )
            )
        return candidates

    def run(self) -> ModelFreeDeliberationResult:
        # 1. ASSESS_STATE
        terminal, operation, _ = self._begin("ASSESS_STATE", evidence_refs=self._state().evidence_refs)
        if terminal is not None:
            return terminal
        assert operation is not None
        assessment_ref = f"cognitive-state:{self._state().content_hash}"
        terminal = self._finish_operation(
            operation,
            reason_code="CURRENT_COGNITIVE_STATE_ASSESSED",
            result_refs=(assessment_ref,),
        )
        if terminal is not None:
            return terminal
        if not self._state().evidence_refs:
            self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            return self._terminal_result(reason="INSUFFICIENT_EVIDENCE", ok=False)

        # 2. QUERY_CAPABILITY_REGISTRY
        terminal, operation, _ = self._begin(
            "QUERY_CAPABILITY_REGISTRY", evidence_refs=self._state().evidence_refs
        )
        if terminal is not None:
            return terminal
        assert operation is not None
        try:
            registry_result = self._registry.query(
                self._query,
                ensure_current=self._ensure_registry_current,
            )
            if not isinstance(registry_result, LearnedCapabilityRegistryResult):
                raise ModelFreeDeliberationError("D3_CAPABILITY_REGISTRY_RESULT_INVALID")
        except Exception:
            return self._resource_failure(operation, reason_code="CAPABILITY_REGISTRY_QUERY_FAILED")
        self._registry_revision = registry_result.registry_revision
        registry_ref = f"capability-registry:{registry_result.query_id}@{registry_result.registry_revision}"
        self._capabilities = self._build_capabilities(registry_result)
        next_evidence = _append_unique(self._state().evidence_refs, registry_ref)
        terminal = self._finish_operation(
            operation,
            reason_code="CAPABILITY_REGISTRY_QUERY_COMPLETE",
            result_refs=(registry_ref,),
            evidence_refs=next_evidence,
            capability_candidates=[item.candidate_ref for item in self._capabilities],
        )
        if terminal is not None:
            return terminal
        if not self._capabilities:
            self._scheduler.finish(reason_code="NO_ACTION")
            return self._terminal_result(reason="NO_ACTION", ok=True)

        # 3. QUERY_STRATEGY_MEMORY (immutable read-only snapshot only)
        terminal, operation, _ = self._begin(
            "QUERY_STRATEGY_MEMORY", evidence_refs=self._state().evidence_refs
        )
        if terminal is not None:
            return terminal
        assert operation is not None
        try:
            strategy_snapshot = _strategy_snapshot(self._strategy_snapshot_provider())
        except Exception:
            return self._resource_failure(operation, reason_code="STRATEGY_MEMORY_SNAPSHOT_QUERY_FAILED")
        self._strategy_snapshot_id = _stable_text(strategy_snapshot.get("snapshot_id"))
        strategy_ref = f"strategy-memory:{self._strategy_snapshot_id}"
        # Rebuild candidate tie-break metadata from the exact already-returned Registry result.
        self._capabilities = self._build_capabilities(registry_result, strategy_snapshot)
        next_evidence = _append_unique(self._state().evidence_refs, strategy_ref)
        terminal = self._finish_operation(
            operation,
            reason_code="STRATEGY_MEMORY_SNAPSHOT_QUERY_COMPLETE",
            result_refs=(strategy_ref,),
            evidence_refs=next_evidence,
            capability_candidates=[item.candidate_ref for item in self._capabilities],
        )
        if terminal is not None:
            return terminal

        # 4. FORM_PLAN_CANDIDATE using deterministic model-free ranking.
        terminal, operation, _ = self._begin(
            "FORM_PLAN_CANDIDATE", evidence_refs=self._state().evidence_refs
        )
        if terminal is not None:
            return terminal
        assert operation is not None
        ordered = sorted(self._capabilities, key=lambda item: item.ranking_key())
        self._selected = ordered[0]
        selected_ref = self._selected.candidate_ref
        plan_id = _stable_id(
            "cogplan",
            {
                "goal_ref": self._state().goal_ref,
                "capability_candidate_id": selected_ref.candidate_id,
                "capability_ref": selected_ref.source_ref,
                "strategy_snapshot_id": self._strategy_snapshot_id,
            },
        )
        plan_ref = CognitiveCandidateRef(
            candidate_id=plan_id,
            candidate_kind="PLAN",
            source_ref=f"plan:model_free:{selected_ref.candidate_id}",
            confidence=selected_ref.confidence,
            evidence_refs=tuple(self._state().evidence_refs),
            applicability="APPLICABLE",
        )
        rejected = tuple(self._state().rejected_candidates) + tuple(
            CognitiveRejectedCandidateRef(
                candidate_id=item.candidate_ref.candidate_id,
                candidate_kind="CAPABILITY",
                reason_code="LOWER_DETERMINISTIC_MODEL_FREE_RANK",
                evidence_refs=tuple(self._state().evidence_refs),
            )
            for item in ordered[1:]
        )
        terminal = self._finish_operation(
            operation,
            reason_code="MODEL_FREE_PLAN_CANDIDATE_FORMED",
            result_refs=(plan_id,),
            capability_candidates=(selected_ref,),
            plan_candidates=(plan_ref,),
            rejected_candidates=rejected,
        )
        if terminal is not None:
            return terminal

        # 5. COMMIT_INTENT_CANDIDATE.  "Commit" means candidate-only cognition output;
        # it does not submit to Arbiter, compiler, RuntimePlan, Runner, Controller or input.
        terminal, operation, _ = self._begin(
            "COMMIT_INTENT_CANDIDATE", evidence_refs=self._state().evidence_refs
        )
        if terminal is not None:
            return terminal
        assert operation is not None
        state = self._state()
        intent_id = _stable_id(
            "cogintent",
            {
                "goal_ref": state.goal_ref,
                "plan_candidate_id": plan_ref.candidate_id,
                "capability_candidate_id": selected_ref.candidate_id,
                "cycle_id": operation.cycle_id,
            },
        )
        self._intent_candidate = DeliberationIntentCandidateRef(
            intent_candidate_id=intent_id,
            cognitive_state_id=state.cognitive_state_id,
            state_revision=state.state_revision + 1,
            cycle_id=operation.cycle_id,
            goal_ref=state.goal_ref,
            plan_candidate_id=plan_ref.candidate_id,
            capability_candidate_id=selected_ref.candidate_id,
            capability_ref=selected_ref.source_ref,
            evidence_refs=tuple(state.evidence_refs),
            confidence=plan_ref.confidence,
        )
        terminal = self._finish_operation(
            operation,
            reason_code="INTENT_CANDIDATE_REFERENCE_COMMITTED",
            result_refs=(intent_id,),
        )
        if terminal is not None:
            return terminal
        self._scheduler.finish(reason_code="COMPLETED")
        return self._terminal_result(reason="COMPLETED", ok=True)


__all__ = [
    "MODEL_FREE_DELIBERATION_SCHEMA",
    "MODEL_FREE_DELIBERATION_CONTRACT",
    "MODEL_FREE_INTENT_CANDIDATE_SCHEMA",
    "MODEL_FREE_INTENT_CANDIDATE_CONTRACT",
    "MODEL_FREE_DELIBERATION_LOOP_PRESENT",
    "MODEL_FREE_DELIBERATION_DURABLE",
    "MODEL_FREE_DELIBERATION_EXECUTION_AUTHORITY",
    "MODEL_FREE_DELIBERATION_MODEL_REASONING_PRESENT",
    "MODEL_FREE_DELIBERATION_EXTERNAL_ADVICE_PRESENT",
    "MODEL_FREE_DELIBERATION_BACKGROUND_THREAD_PRESENT",
    "MODEL_FREE_DELIBERATION_ARBITER_SUBMISSION_PRESENT",
    "MAX_MODEL_FREE_CANDIDATES",
    "MODEL_FREE_OPERATION_SEQUENCE",
    "ModelFreeDeliberationError",
    "CapabilityRegistryReadPort",
    "ModelFreeCapabilityCandidate",
    "DeliberationIntentCandidateRef",
    "ModelFreeDeliberationResult",
    "ModelFreeDeliberationLoop",
]
