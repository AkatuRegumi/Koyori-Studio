from __future__ import annotations

"""RA2 low-confidence / ambiguity deliberation activation.

RA2 consumes bounded SceneState uncertainty/conflict facts and activates exactly one
bounded cognition disposition: request a fresh observation, query the learned-capability
registry, ask one already-admitted D4 model reasoning resource, or suspend unresolved.
It never executes Blueprint/RuntimePlan/input work and never performs recursive retries.

The slice deliberately keeps ambiguity separate from action authority:

    SceneState uncertainty/conflict
      -> bounded reference-only ambiguity evidence
      -> fresh process-local CognitiveState
      -> D2 operation admission/budget
      -> one of OBSERVE / QUERY / ASK_MODEL / SUSPEND
      -> reference-only result

No Arbiter submission, Runner, RuntimePlan, Controller, InputOwnership, automatic capture,
automatic model retry, External-Agent escalation, memory write, or background loop exists.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import time
from typing import Any, Callable, Mapping, Protocol, Sequence

from automation_studio.cognitive_state import (
    CognitiveActiveInvestigation,
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    CognitiveConfidenceSummary,
    CognitiveContradiction,
    CognitiveOpenQuestion,
    CognitiveState,
    CognitiveStateStore,
    CognitiveUncertainty,
    create_cognitive_state,
    evolve_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import (
    DeliberationBudget,
    DeliberationOperation,
    DeliberationOperationAdmission,
    DeliberationOperationReceipt,
    DeliberationScheduler,
    create_deliberation_operation,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.model_free_deliberation import CapabilityRegistryReadPort
from automation_studio.reasoning_resource_adapters import ReasoningResourceAdvice
from automation_studio.reasoning_advice_cognitive_integration import (
    ReasoningAdviceCognitiveIntegrationResult,
    ReasoningAdviceCognitiveIntegrator,
)


RA2_SCHEMA = "low_confidence_ambiguity_deliberation_v0_1"
RA2_CONTRACT = (
    "scene_uncertainty_conflict_bounded_observe_query_single_model_or_suspend_"
    "explicit_untrusted_advice_to_d1_proposal_integration_no_belief_promotion_"
    "no_execution_no_recursive_escalation_v0_2"
)
RA2_EVIDENCE_SCHEMA = "scene_ambiguity_evidence_v0_1"
RA2_EVIDENCE_CONTRACT = (
    "bounded_scene_confidence_conflict_reference_projection_no_pixels_no_runtime_v0_1"
)

RA2_EXECUTION_AUTHORITY = False
RA2_RUNTIME_PLAN_AUTHORITY = False
RA2_INPUT_AUTHORITY = False
RA2_ARBITER_SUBMISSION_PRESENT = False
RA2_AUTOMATIC_CAPTURE = False
RA2_AUTOMATIC_RETRY = False
RA2_EXTERNAL_ADVICE_AUTOMATIC = False
RA2_MEMORY_WRITE_AUTHORITY = False
RA2_BACKGROUND_THREAD_PRESENT = False
RA2_DURABLE = False
RA2_EXPLICIT_ADVICE_STATE_INTEGRATION = True
RA2_ADVICE_BELIEF_PROMOTION = False

DEFAULT_CONFIDENCE_THRESHOLD = 0.70
MAX_CONFLICTS = 16
MAX_CONFLICT_SOURCE_REFS = 16
MAX_RA2_CYCLES = 3
MAX_RA2_MODEL_CALLS = 1
MAX_RA2_OBSERVATION_REQUESTS = 1
MAX_RA2_CAPABILITY_QUERIES = 1


class LowConfidenceAmbiguityDeliberationError(ValueError):
    pass


class ModelReasoningReadPort(Protocol):
    def invoke(
        self,
        *,
        admission: DeliberationOperationAdmission,
        state: CognitiveState,
        prompt_text: str,
        constraints: Sequence[str] | None = None,
    ) -> ReasoningResourceAdvice: ...


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or len(text) > 512 or any(ord(ch) < 32 for ch in text):
        raise LowConfidenceAmbiguityDeliberationError(code)
    return text


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_ref(prefix: str, value: Any) -> str:
    return f"{prefix}:sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _confidence(value: Any, *, default: float = 1.0) -> float:
    if value in (None, ""):
        return float(default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LowConfidenceAmbiguityDeliberationError("RA2_DECISION_CONFIDENCE_INVALID")
    result = float(value)
    if not math.isfinite(result) or result < 0.0 or result > 1.0:
        raise LowConfidenceAmbiguityDeliberationError("RA2_DECISION_CONFIDENCE_INVALID")
    return result


def _threshold(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LowConfidenceAmbiguityDeliberationError("RA2_CONFIDENCE_THRESHOLD_INVALID")
    result = float(value)
    if not math.isfinite(result) or result <= 0.0 or result > 1.0:
        raise LowConfidenceAmbiguityDeliberationError("RA2_CONFIDENCE_THRESHOLD_INVALID")
    return result


def _scene_projection(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    scene = dict(scene_state)
    perception = _mapping(scene.get("perception"))
    manifest = _mapping(perception.get("frame_manifest"))
    confidence_summary = _mapping(scene.get("confidence_summary")) or _mapping(perception.get("confidence_summary"))
    conflict_summary = _mapping(perception.get("conflict_summary")) or _mapping(scene.get("conflict_summary"))
    conflicts_raw = conflict_summary.get("conflicts", [])
    conflicts = list(conflicts_raw) if isinstance(conflicts_raw, (list, tuple)) else []
    return {
        "frame_id": _stable_text(scene.get("frame_id") or manifest.get("frame_id")),
        "materialization_id": _stable_text(manifest.get("materialization_id")),
        "source_generation": int(manifest.get("source_generation") or 0),
        "backend_generation": int(manifest.get("backend_generation") or 0),
        "device_generation": int(manifest.get("device_generation") or 0),
        "window_generation": int(manifest.get("window_generation") or 0),
        "coordinate_space": _stable_text(scene.get("coordinate_space") or manifest.get("coordinate_space")),
        "captured_at_monotonic": float(manifest.get("captured_at_monotonic") or 0.0),
        "observed_at_ms": float(scene.get("observed_at_ms") or 0.0),
        "fresh": scene.get("fresh") is True,
        "decision_confidence": confidence_summary.get("decision_confidence"),
        "conflict_count": int(conflict_summary.get("conflict_record_count") or len(conflicts) or 0),
        "held_count": int(conflict_summary.get("held_count") or 0),
        "rejected_count": int(conflict_summary.get("rejected_count") or 0),
    }


def _conflict_projection(raw: Any, *, index: int) -> tuple[dict[str, Any], tuple[str, ...]]:
    data = _mapping(raw)
    reason = _stable_text(data.get("reason") or data.get("resolution_reason") or "conflicting_evidence")
    if len(reason) > 256:
        reason = reason[:256]
    source_ids_raw = data.get("source_event_ids", data.get("evidence_refs", ()))
    source_ids: list[str] = []
    if isinstance(source_ids_raw, (list, tuple)):
        for item in source_ids_raw[:MAX_CONFLICT_SOURCE_REFS]:
            text = _stable_text(item)
            if text and len(text) <= 512 and text not in source_ids:
                source_ids.append(text)
    evidence_id = _stable_text(data.get("evidence_id") or data.get("resolved_evidence_id") or f"conflict-{index}")
    if len(evidence_id) > 512:
        evidence_id = evidence_id[:512]
    projection = {
        "evidence_id": evidence_id,
        "reason": reason,
        "source_event_ids": source_ids,
        "status": _stable_text(data.get("status") or "HELD")[:64],
    }
    refs = tuple(_sha_ref("scene-conflict-source", item) for item in source_ids)
    return projection, refs


@dataclass(frozen=True, slots=True)
class SceneAmbiguityEvidence:
    goal_ref: str
    subject_ref: str
    scene_ref: str
    decision_confidence: float
    confidence_threshold: float
    low_confidence: bool
    fresh: bool
    conflict_refs: tuple[str, ...]
    conflict_reason_codes: tuple[str, ...]
    source_evidence_refs: tuple[str, ...]
    activation_required: bool
    requires_observation: bool
    schema: str = RA2_EVIDENCE_SCHEMA
    contract: str = RA2_EVIDENCE_CONTRACT
    raw_pixels_included: bool = False
    artifact_paths_included: bool = False
    execution_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "goal_ref": self.goal_ref,
            "subject_ref": self.subject_ref,
            "scene_ref": self.scene_ref,
            "decision_confidence": float(self.decision_confidence),
            "confidence_threshold": float(self.confidence_threshold),
            "low_confidence": bool(self.low_confidence),
            "fresh": bool(self.fresh),
            "conflict_refs": list(self.conflict_refs),
            "conflict_reason_codes": list(self.conflict_reason_codes),
            "source_evidence_refs": list(self.source_evidence_refs),
            "activation_required": bool(self.activation_required),
            "requires_observation": bool(self.requires_observation),
            "raw_pixels_included": False,
            "artifact_paths_included": False,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class LowConfidenceAmbiguityDeliberationResult:
    ok: bool
    terminal_reason: str
    disposition: str
    ambiguity_evidence: SceneAmbiguityEvidence
    initial_state_revision: int
    final_state: CognitiveState | None
    scheduler_status: str
    operation_sequence: tuple[str, ...]
    operation_receipts: tuple[DeliberationOperationReceipt, ...]
    observation_request_ref: str = ""
    registry_result_ref: str = ""
    reasoning_advice: ReasoningResourceAdvice | None = None
    reasoning_advice_integration: ReasoningAdviceCognitiveIntegrationResult | None = None
    suspension_ref: str = ""
    schema: str = RA2_SCHEMA
    contract: str = RA2_CONTRACT
    candidate_only: bool = True
    durable: bool = False
    execution_authority: bool = False
    runtime_plan_created: bool = False
    input_authority: bool = False
    arbiter_submission: bool = False
    automatic_capture: bool = False
    automatic_retry: bool = False
    recursive_consultation: bool = False
    external_advice_used: bool = False
    memory_write_authority: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "disposition": self.disposition,
            "ambiguity_evidence": self.ambiguity_evidence.to_dict(),
            "initial_state_revision": int(self.initial_state_revision),
            "final_state": None if self.final_state is None else self.final_state.to_dict(),
            "scheduler_status": self.scheduler_status,
            "operation_sequence": list(self.operation_sequence),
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
            "observation_request_ref": self.observation_request_ref,
            "registry_result_ref": self.registry_result_ref,
            "reasoning_advice": None if self.reasoning_advice is None else self.reasoning_advice.to_dict(),
            "reasoning_advice_integration": (
                None if self.reasoning_advice_integration is None else self.reasoning_advice_integration.to_dict()
            ),
            "suspension_ref": self.suspension_ref,
            "candidate_only": True,
            "durable": False,
            "execution_authority": False,
            "runtime_plan_created": False,
            "input_authority": False,
            "arbiter_submission": False,
            "automatic_capture": False,
            "automatic_retry": False,
            "recursive_consultation": False,
            "external_advice_used": False,
            "memory_write_authority": False,
            "background_thread_present": False,
        }


def project_scene_ambiguity(
    *,
    scene_state: Mapping[str, Any],
    goal_ref: str,
    subject_ref: str,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> SceneAmbiguityEvidence:
    if not isinstance(scene_state, Mapping):
        raise LowConfidenceAmbiguityDeliberationError("RA2_SCENE_STATE_OBJECT_REQUIRED")
    goal = _identifier(goal_ref, code="RA2_GOAL_REF_INVALID")
    subject = _identifier(subject_ref, code="RA2_SUBJECT_REF_INVALID")
    threshold = _threshold(confidence_threshold)
    projection = _scene_projection(scene_state)
    if not (
        projection["frame_id"]
        or projection["materialization_id"]
        or projection["captured_at_monotonic"] > 0
        or projection["observed_at_ms"] > 0
    ):
        raise LowConfidenceAmbiguityDeliberationError("RA2_SCENE_IDENTITY_REQUIRED")

    decision_confidence = _confidence(projection.get("decision_confidence"), default=1.0)
    perception = _mapping(scene_state.get("perception"))
    conflict_summary = _mapping(perception.get("conflict_summary")) or _mapping(scene_state.get("conflict_summary"))
    raw_conflicts = conflict_summary.get("conflicts", [])
    raw_conflicts = list(raw_conflicts) if isinstance(raw_conflicts, (list, tuple)) else []
    if len(raw_conflicts) > MAX_CONFLICTS:
        raise LowConfidenceAmbiguityDeliberationError("RA2_CONFLICT_LIMIT_EXCEEDED")

    conflict_refs: list[str] = []
    source_refs: list[str] = []
    reason_codes: list[str] = []
    bounded_conflict_projections: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_conflicts):
        bounded, sources = _conflict_projection(raw, index=index)
        conflict_ref = _sha_ref("scene-conflict", bounded)
        if conflict_ref not in conflict_refs:
            conflict_refs.append(conflict_ref)
        for source in sources:
            if source not in source_refs:
                source_refs.append(source)
        reason = _stable_text(bounded.get("reason")) or "conflicting_evidence"
        if reason not in reason_codes:
            reason_codes.append(reason)
        bounded_conflict_projections.append(bounded)

    declared_conflict_count = max(
        int(projection.get("conflict_count") or 0),
        int(projection.get("held_count") or 0),
        len(conflict_refs),
    )
    if declared_conflict_count > 0 and not conflict_refs:
        synthetic = {
            "declared_conflict_count": declared_conflict_count,
            "held_count": int(projection.get("held_count") or 0),
            "rejected_count": int(projection.get("rejected_count") or 0),
        }
        conflict_refs.append(_sha_ref("scene-conflict-summary", synthetic))
        reason_codes.append("conflicting_evidence")

    low = decision_confidence < threshold
    fresh = bool(projection["fresh"])
    activation = bool(low or conflict_refs or not fresh)
    requires_observation = bool(not fresh)
    scene_ref = _sha_ref(
        "scene-ambiguity",
        {
            **projection,
            "decision_confidence": decision_confidence,
            "confidence_threshold": threshold,
            "conflicts": bounded_conflict_projections,
        },
    )
    return SceneAmbiguityEvidence(
        goal_ref=goal,
        subject_ref=subject,
        scene_ref=scene_ref,
        decision_confidence=decision_confidence,
        confidence_threshold=threshold,
        low_confidence=low,
        fresh=fresh,
        conflict_refs=tuple(conflict_refs),
        conflict_reason_codes=tuple(reason_codes),
        source_evidence_refs=tuple(source_refs),
        activation_required=activation,
        requires_observation=requires_observation,
    )


def _validate_budget(budget: DeliberationBudget) -> None:
    if not isinstance(budget, DeliberationBudget):
        raise LowConfidenceAmbiguityDeliberationError("RA2_DELIBERATION_BUDGET_REQUIRED")
    if budget.max_cycles > MAX_RA2_CYCLES:
        raise LowConfidenceAmbiguityDeliberationError("RA2_CYCLE_BUDGET_TOO_LARGE")
    if budget.max_model_calls > MAX_RA2_MODEL_CALLS:
        raise LowConfidenceAmbiguityDeliberationError("RA2_MODEL_BUDGET_TOO_LARGE")
    if budget.max_external_consults != 0:
        raise LowConfidenceAmbiguityDeliberationError("RA2_EXTERNAL_CONSULT_BUDGET_MUST_BE_ZERO")
    if budget.max_observation_requests > MAX_RA2_OBSERVATION_REQUESTS:
        raise LowConfidenceAmbiguityDeliberationError("RA2_OBSERVATION_BUDGET_TOO_LARGE")
    if budget.max_capability_queries > MAX_RA2_CAPABILITY_QUERIES:
        raise LowConfidenceAmbiguityDeliberationError("RA2_CAPABILITY_QUERY_BUDGET_TOO_LARGE")
    if budget.max_memory_queries != 0:
        raise LowConfidenceAmbiguityDeliberationError("RA2_MEMORY_QUERY_BUDGET_MUST_BE_ZERO")


class LowConfidenceAmbiguityDeliberator:
    """One-shot bounded RA2 ambiguity escalation selector.

    The deliberator never loops over resources.  It assesses once and chooses exactly one
    resource disposition (observation, registry query, model advice) or suspension.  A
    model response may be followed only by terminal suspension, never by another model,
    external-agent call, observation callback, or execution attempt.
    """

    durable = False
    execution_authority = False
    runtime_plan_authority = False
    input_authority = False
    arbiter_submission = False
    automatic_capture = False
    automatic_retry = False
    recursive_consultation = False
    external_advice_automatic = False
    memory_write_authority = False
    background_thread_present = False

    def __init__(
        self,
        *,
        ambiguity_evidence: SceneAmbiguityEvidence,
        budget: DeliberationBudget,
        capability_registry: CapabilityRegistryReadPort | None = None,
        capability_query: LearnedCapabilityRegistryQuery | None = None,
        model_reasoning_adapter: ModelReasoningReadPort | None = None,
        self_id: str = "koyori.local",
        user_scope_id: str = "local_owner",
        root_request_id: str = "",
        monotonic_ms: Callable[[], int] | None = None,
        cancel_requested: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(ambiguity_evidence, SceneAmbiguityEvidence):
            raise LowConfidenceAmbiguityDeliberationError("RA2_AMBIGUITY_EVIDENCE_REQUIRED")
        _validate_budget(budget)
        if capability_registry is None and capability_query is not None:
            raise LowConfidenceAmbiguityDeliberationError("RA2_CAPABILITY_REGISTRY_REQUIRED")
        if capability_registry is not None and not hasattr(capability_registry, "query"):
            raise LowConfidenceAmbiguityDeliberationError("RA2_CAPABILITY_REGISTRY_REQUIRED")
        if capability_query is not None and not isinstance(capability_query, LearnedCapabilityRegistryQuery):
            raise LowConfidenceAmbiguityDeliberationError("RA2_CAPABILITY_QUERY_INVALID")
        if model_reasoning_adapter is not None and not hasattr(model_reasoning_adapter, "invoke"):
            raise LowConfidenceAmbiguityDeliberationError("RA2_MODEL_REASONING_ADAPTER_INVALID")

        evidence_refs = (ambiguity_evidence.scene_ref,) + ambiguity_evidence.conflict_refs + ambiguity_evidence.source_evidence_refs
        uncertainties: list[CognitiveUncertainty] = []
        contradictions: list[CognitiveContradiction] = []
        beliefs: list[CognitiveBelief] = []
        questions: list[CognitiveOpenQuestion] = []
        if ambiguity_evidence.low_confidence:
            uncertainties.append(
                CognitiveUncertainty(
                    uncertainty_id=_sha_ref("uncertainty", {"subject": ambiguity_evidence.subject_ref, "scene": ambiguity_evidence.scene_ref}),
                    subject_ref=ambiguity_evidence.subject_ref,
                    confidence_gap=max(0.0, ambiguity_evidence.confidence_threshold - ambiguity_evidence.decision_confidence),
                    reason_code="LOW_DECISION_CONFIDENCE",
                    evidence_refs=(ambiguity_evidence.scene_ref,),
                )
            )
            beliefs.append(
                CognitiveBelief(
                    belief_id=_sha_ref("belief", {"subject": ambiguity_evidence.subject_ref, "kind": "scene-confidence"}),
                    proposition="current scene decision confidence is below the RA2 threshold",
                    confidence=1.0,
                    supporting_evidence_refs=(ambiguity_evidence.scene_ref,),
                    freshness="FRESH" if ambiguity_evidence.fresh else "STALE",
                    source_kind="SCENE_STATE",
                    source_ref=ambiguity_evidence.scene_ref,
                )
            )
        for index, conflict_ref in enumerate(ambiguity_evidence.conflict_refs):
            contradictions.append(
                CognitiveContradiction(
                    contradiction_id=_sha_ref("contradiction", {"subject": ambiguity_evidence.subject_ref, "conflict": conflict_ref}),
                    left_ref=f"subject:{ambiguity_evidence.subject_ref}",
                    right_ref=conflict_ref,
                    evidence_refs=(conflict_ref,),
                    status="OPEN",
                )
            )
        if ambiguity_evidence.activation_required:
            questions.append(
                CognitiveOpenQuestion(
                    question_id=_sha_ref("question", {"subject": ambiguity_evidence.subject_ref, "scene": ambiguity_evidence.scene_ref}),
                    question="what bounded evidence is needed to resolve the current ambiguity",
                    reason_code="SCENE_AMBIGUITY_UNRESOLVED",
                    required_evidence_kinds=("FRESH_SCENE_STATE", "CONSISTENT_EVIDENCE"),
                )
            )

        initial_state = create_cognitive_state(
            goal_ref=ambiguity_evidence.goal_ref,
            root_request_id=root_request_id,
            self_id=self_id,
            user_scope_id=user_scope_id,
            evidence_refs=evidence_refs,
            beliefs=beliefs,
            open_questions=questions,
            uncertainties=uncertainties,
            contradictions=contradictions,
            active_investigation=(
                CognitiveActiveInvestigation(
                    investigation_id=_sha_ref("investigation", {"subject": ambiguity_evidence.subject_ref, "scene": ambiguity_evidence.scene_ref}),
                    investigation_kind="SCENE_AMBIGUITY",
                    target_ref=ambiguity_evidence.subject_ref,
                    opened_cycle_id=0,
                    status="ACTIVE",
                )
                if ambiguity_evidence.activation_required
                else None
            ),
            confidence_summary=CognitiveConfidenceSummary(
                overall_confidence=ambiguity_evidence.decision_confidence,
                evidence_coverage=1.0 if ambiguity_evidence.fresh else 0.0,
            ),
            budget=CognitiveBudgetSnapshot(
                cycles_remaining=budget.max_cycles,
                wall_clock_remaining_ms=budget.wall_clock_ms,
                memory_queries_remaining=budget.max_memory_queries,
                capability_queries_remaining=budget.max_capability_queries,
                model_calls_remaining=budget.max_model_calls,
                external_consults_remaining=budget.max_external_consults,
                observation_requests_remaining=budget.max_observation_requests,
            ),
        )
        self._evidence = ambiguity_evidence
        self._budget = budget
        self._initial_state = initial_state
        self._store = CognitiveStateStore()
        self._store.initialize(initial_state)
        self._scheduler = DeliberationScheduler(initial_state=initial_state, budget=budget, monotonic_ms=monotonic_ms)
        self._registry = capability_registry
        self._query = capability_query
        self._model_adapter = model_reasoning_adapter
        self._cancel_requested = cancel_requested or (lambda: False)
        self._operation_sequence: list[str] = []
        self._observation_request_ref = ""
        self._registry_result_ref = ""
        self._advice: ReasoningResourceAdvice | None = None
        self._advice_integration: ReasoningAdviceCognitiveIntegrationResult | None = None
        self._suspension_ref = ""

    def _state(self) -> CognitiveState:
        state = self._store.snapshot()
        if state is None:
            raise LowConfidenceAmbiguityDeliberationError("RA2_COGNITIVE_STATE_MISSING")
        return state

    def _state_time(self) -> int:
        state = self._state()
        return max(state.updated_at_ms, int(time.time() * 1000))

    def _sync_cycle(self, cycle_id: int, *, evidence_refs: Sequence[str] | None = None) -> None:
        state = self._state()
        next_state = evolve_cognitive_state(
            state,
            cycle_id=cycle_id,
            evidence_refs=state.evidence_refs if evidence_refs is None else evidence_refs,
            budget=self._scheduler.budget_snapshot(),
            now_ms=self._state_time(),
        )
        self._store.compare_and_swap(next_state, expected_revision=state.state_revision)

    def _result(self, *, ok: bool, reason: str, disposition: str) -> LowConfidenceAmbiguityDeliberationResult:
        snap = self._scheduler.snapshot()
        return LowConfidenceAmbiguityDeliberationResult(
            ok=bool(ok),
            terminal_reason=_identifier(reason, code="RA2_TERMINAL_REASON_INVALID"),
            disposition=_identifier(disposition, code="RA2_DISPOSITION_INVALID"),
            ambiguity_evidence=self._evidence,
            initial_state_revision=self._initial_state.state_revision,
            final_state=self._state(),
            scheduler_status=snap.status,
            operation_sequence=tuple(self._operation_sequence),
            operation_receipts=snap.receipts,
            observation_request_ref=self._observation_request_ref,
            registry_result_ref=self._registry_result_ref,
            reasoning_advice=self._advice,
            reasoning_advice_integration=self._advice_integration,
            suspension_ref=self._suspension_ref,
        )

    def _cancelled(self) -> LowConfidenceAmbiguityDeliberationResult | None:
        if not bool(self._cancel_requested()):
            return None
        snap = self._scheduler.cancel(reason_code="RA2_AMBIGUITY_DELIBERATION_CANCELLED")
        if snap.receipts and self._state().cycle_id < snap.receipts[-1].cycle_id:
            self._sync_cycle(snap.receipts[-1].cycle_id)
        return self._result(ok=False, reason="CANCELLED", disposition="CANCELLED")

    def _begin(self, kind: str) -> tuple[DeliberationOperation | None, DeliberationOperationAdmission | None, LowConfidenceAmbiguityDeliberationResult | None]:
        cancelled = self._cancelled()
        if cancelled is not None:
            return None, None, cancelled
        state = self._state()
        operation = create_deliberation_operation(
            operation_kind=kind,
            state=state,
            subject_ref=self._evidence.subject_ref,
            evidence_refs=state.evidence_refs,
        )
        admission = self._scheduler.begin_operation(operation, state=state)
        if not admission.admitted:
            return None, None, self._result(ok=False, reason=admission.reason_code, disposition="SUSPENDED")
        self._operation_sequence.append(kind)
        return operation, admission, None

    def _complete(self, operation: DeliberationOperation, *, reason_code: str, result_refs: Sequence[str] = ()) -> LowConfidenceAmbiguityDeliberationResult | None:
        cancelled = self._cancelled()
        if cancelled is not None:
            return cancelled
        snap = self._scheduler.poll()
        if snap.status != "OPEN":
            if self._state().cycle_id < operation.cycle_id:
                self._sync_cycle(operation.cycle_id)
            return self._result(ok=False, reason=snap.terminal_reason or snap.status, disposition="SUSPENDED")
        self._scheduler.complete_operation(
            operation_id=operation.operation_id,
            outcome="SUCCEEDED",
            reason_code=reason_code,
            result_refs=result_refs,
        )
        refs = list(self._state().evidence_refs)
        for ref in result_refs:
            if ref not in refs:
                refs.append(ref)
        self._sync_cycle(operation.cycle_id, evidence_refs=refs)
        return None

    def _suspend(self, *, reason: str) -> LowConfidenceAmbiguityDeliberationResult:
        operation, _, terminal = self._begin("SUSPEND_UNRESOLVED")
        if terminal is not None:
            return terminal
        assert operation is not None
        self._suspension_ref = _sha_ref(
            "ra2-suspension",
            {
                "goal_ref": self._evidence.goal_ref,
                "subject_ref": self._evidence.subject_ref,
                "scene_ref": self._evidence.scene_ref,
                "reason": reason,
            },
        )
        terminal = self._complete(operation, reason_code=reason, result_refs=(self._suspension_ref,))
        if terminal is not None:
            return terminal
        self._scheduler.finish(reason_code="SUSPENDED")
        return self._result(ok=True, reason="SUSPENDED", disposition="SUSPEND_UNRESOLVED")

    def run(self) -> LowConfidenceAmbiguityDeliberationResult:
        if not self._evidence.activation_required:
            self._scheduler.finish(reason_code="NO_ACTION")
            return self._result(ok=True, reason="NO_AMBIGUITY", disposition="NO_ACTION")

        # Cycle 1: formal bounded assessment only.
        operation, _, terminal = self._begin("ASSESS_STATE")
        if terminal is not None:
            return terminal
        assert operation is not None
        terminal = self._complete(
            operation,
            reason_code="SCENE_AMBIGUITY_ASSESSED",
            result_refs=(self._evidence.scene_ref,),
        )
        if terminal is not None:
            return terminal

        # Stale scene -> ask for one fresh observation.  The request is a reference-only
        # cognition proposal: no capture callback is invoked here.
        if self._evidence.requires_observation:
            if self._budget.max_observation_requests <= 0:
                return self._suspend(reason="OBSERVATION_BUDGET_UNAVAILABLE")
            operation, _, terminal = self._begin("REQUEST_OBSERVATION")
            if terminal is not None:
                return terminal
            assert operation is not None
            self._observation_request_ref = _sha_ref(
                "ra2-observation-request",
                {
                    "goal_ref": self._evidence.goal_ref,
                    "subject_ref": self._evidence.subject_ref,
                    "scene_ref": self._evidence.scene_ref,
                    "reason": "STALE_OR_LOW_CONFIDENCE_SCENE",
                },
            )
            terminal = self._complete(
                operation,
                reason_code="FRESH_OBSERVATION_REQUIRED",
                result_refs=(self._observation_request_ref,),
            )
            if terminal is not None:
                return terminal
            self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            return self._result(ok=True, reason="OBSERVATION_REQUIRED", disposition="REQUEST_OBSERVATION")

        # Fresh low-confidence ambiguity without conflicts may perform one metadata-only
        # Registry query when explicitly supplied.  It does not materialize Blueprint or
        # form an execution candidate.
        if (
            self._evidence.low_confidence
            and not self._evidence.conflict_refs
            and self._registry is not None
            and self._query is not None
            and self._budget.max_capability_queries > 0
        ):
            operation, _, terminal = self._begin("QUERY_CAPABILITY_REGISTRY")
            if terminal is not None:
                return terminal
            assert operation is not None
            try:
                registry_result = self._registry.query(self._query, ensure_current=True)
                if not isinstance(registry_result, LearnedCapabilityRegistryResult):
                    raise LowConfidenceAmbiguityDeliberationError("RA2_CAPABILITY_REGISTRY_RESULT_INVALID")
            except Exception:
                self._scheduler.complete_operation(
                    operation_id=operation.operation_id,
                    outcome="FAILED",
                    reason_code="CAPABILITY_REGISTRY_QUERY_FAILED",
                    result_refs=(),
                )
                self._sync_cycle(operation.cycle_id)
                self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
                return self._result(ok=False, reason="INSUFFICIENT_EVIDENCE", disposition="SUSPEND_UNRESOLVED")
            self._registry_result_ref = f"capability-registry:{registry_result.query_id}@{registry_result.registry_revision}"
            terminal = self._complete(
                operation,
                reason_code="CAPABILITY_REGISTRY_QUERY_COMPLETE",
                result_refs=(self._registry_result_ref,),
            )
            if terminal is not None:
                return terminal
            self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            return self._result(ok=True, reason="QUERY_RESULT_AVAILABLE", disposition="QUERY_CAPABILITY_REGISTRY")

        if self._evidence.low_confidence and not self._evidence.conflict_refs:
            if self._budget.max_observation_requests <= 0:
                return self._suspend(reason="LOW_CONFIDENCE_WITHOUT_AVAILABLE_QUERY_OR_OBSERVATION")
            operation, _, terminal = self._begin("REQUEST_OBSERVATION")
            if terminal is not None:
                return terminal
            assert operation is not None
            self._observation_request_ref = _sha_ref(
                "ra2-observation-request",
                {
                    "goal_ref": self._evidence.goal_ref,
                    "subject_ref": self._evidence.subject_ref,
                    "scene_ref": self._evidence.scene_ref,
                    "reason": "LOW_CONFIDENCE_WITHOUT_QUERY_RESOURCE",
                },
            )
            terminal = self._complete(
                operation,
                reason_code="FRESH_OBSERVATION_REQUIRED",
                result_refs=(self._observation_request_ref,),
            )
            if terminal is not None:
                return terminal
            self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
            return self._result(ok=True, reason="OBSERVATION_REQUIRED", disposition="REQUEST_OBSERVATION")

        # Fresh conflicting evidence may ask exactly one D4 model resource if explicitly
        # provided and admitted by D2 budget.  No fallback chain is allowed.
        if (
            self._evidence.conflict_refs
            and self._model_adapter is not None
            and self._budget.max_model_calls > 0
        ):
            operation, admission, terminal = self._begin("REQUEST_MODEL_REASONING")
            if terminal is not None:
                # Model quota unavailable is a bounded suspension, not retry/escalation.
                return terminal
            assert operation is not None and admission is not None
            try:
                advice = self._model_adapter.invoke(
                    admission=admission,
                    state=self._state(),
                    prompt_text=(
                        "Assess the current conflicting SceneState evidence and provide bounded advisory guidance. "
                        "Do not claim execution and do not invent missing evidence."
                    ),
                    constraints=(
                        "One advisory response only.",
                        "Prefer requesting evidence or human clarification over guessing.",
                        "No execution, no tool calls, no recursive consultation.",
                    ),
                )
                if not isinstance(advice, ReasoningResourceAdvice):
                    raise LowConfidenceAmbiguityDeliberationError("RA2_MODEL_ADVICE_RESULT_INVALID")
            except Exception:
                self._scheduler.complete_operation(
                    operation_id=operation.operation_id,
                    outcome="FAILED",
                    reason_code="MODEL_REASONING_FAILED",
                    result_refs=(),
                )
                self._sync_cycle(operation.cycle_id)
                self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
                return self._result(ok=False, reason="MODEL_REASONING_FAILED", disposition="SUSPEND_UNRESOLVED")
            self._advice = advice
            result_refs = (advice.result_ref,) if advice.result_ref else ()
            terminal = self._complete(
                operation,
                reason_code="MODEL_REASONING_COMPLETE" if advice.ok else "MODEL_REASONING_UNRESOLVED",
                result_refs=result_refs,
            )
            if terminal is not None:
                return terminal
            if advice.ok:
                try:
                    # D4 still has no mutation authority.  RA2/Koyori explicitly validates
                    # the completed advice packet and performs one D1 CAS that may add only
                    # untrusted hypothesis / UNKNOWN capability candidate / open-question
                    # proposal facts.  Beliefs and confidence truth are never promoted here.
                    self._advice_integration = ReasoningAdviceCognitiveIntegrator(self._store).integrate(
                        advice,
                        now_ms=self._state_time(),
                    )
                except Exception:
                    return self._suspend(reason="MODEL_ADVICE_INTEGRATION_FAILED")
            if advice.ok and not advice.requires_human:
                self._scheduler.finish(reason_code="INSUFFICIENT_EVIDENCE")
                return self._result(ok=True, reason="MODEL_ADVICE_AVAILABLE", disposition="REQUEST_MODEL_REASONING")
            return self._suspend(reason="MODEL_ADVICE_REQUIRES_SUSPENSION")

        # Conflicts without an explicitly supplied/available model resource suspend.  RA2
        # never auto-escalates to External-Agent/MCP or invents a retry loop.
        return self._suspend(reason="AMBIGUITY_REMAINS_UNRESOLVED")


__all__ = [
    "RA2_SCHEMA",
    "RA2_CONTRACT",
    "RA2_EVIDENCE_SCHEMA",
    "RA2_EVIDENCE_CONTRACT",
    "RA2_EXECUTION_AUTHORITY",
    "RA2_RUNTIME_PLAN_AUTHORITY",
    "RA2_INPUT_AUTHORITY",
    "RA2_ARBITER_SUBMISSION_PRESENT",
    "RA2_AUTOMATIC_CAPTURE",
    "RA2_AUTOMATIC_RETRY",
    "RA2_EXTERNAL_ADVICE_AUTOMATIC",
    "RA2_MEMORY_WRITE_AUTHORITY",
    "RA2_BACKGROUND_THREAD_PRESENT",
    "RA2_EXPLICIT_ADVICE_STATE_INTEGRATION",
    "RA2_ADVICE_BELIEF_PROMOTION",
    "DEFAULT_CONFIDENCE_THRESHOLD",
    "LowConfidenceAmbiguityDeliberationError",
    "ModelReasoningReadPort",
    "SceneAmbiguityEvidence",
    "LowConfidenceAmbiguityDeliberationResult",
    "project_scene_ambiguity",
    "LowConfidenceAmbiguityDeliberator",
]
