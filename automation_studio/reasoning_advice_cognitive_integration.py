from __future__ import annotations

"""Explicit D4 reasoning-advice -> D1 CognitiveState integration.

A D4 reasoning resource deliberately has no CognitiveState mutation authority.  This
module is the narrow *Koyori-owned* boundary that may explicitly consider one already
completed, untrusted advice packet and project only bounded proposal facts into D1.

The projection is intentionally weaker than belief/truth promotion:

* advice summary -> one CognitiveHypothesis;
* suggested capability IDs -> UNKNOWN CognitiveCandidateRef entries;
* evidence requests -> CognitiveOpenQuestion entries.

Recommendations/risks remain inside the immutable advice packet and are not promoted to
state truth.  The advice result_ref must already have been committed by the admitted D2
operation, and the final state update is one process-local D1 compare-and-swap.

This module owns no RuntimePlan, Runner, Controller, Arbiter, Capture, input, shell,
memory-write, retry, scheduler, or background authority.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
import time
from typing import Any

from automation_studio.cognitive_state import (
    CognitiveCandidateRef,
    CognitiveHypothesis,
    CognitiveOpenQuestion,
    CognitiveState,
    CognitiveStateStore,
    evolve_cognitive_state,
)
from automation_studio.reasoning_resource_adapters import ReasoningResourceAdvice


REASONING_ADVICE_COGNITIVE_INTEGRATION_SCHEMA = "reasoning_advice_cognitive_integration_v0_1"
REASONING_ADVICE_COGNITIVE_INTEGRATION_CONTRACT = (
    "explicit_validated_untrusted_d4_advice_to_d1_hypothesis_unknown_capability_candidate_"
    "and_open_question_single_cas_no_belief_or_truth_promotion_no_execution_authority_v0_1"
)

REASONING_ADVICE_INTEGRATION_EXECUTION_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_RUNTIME_PLAN_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_RUNNER_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_CONTROLLER_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_INPUT_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_CAPTURE_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_ARBITER_SUBMISSION = False
REASONING_ADVICE_INTEGRATION_BELIEF_PROMOTION = False
REASONING_ADVICE_INTEGRATION_MEMORY_WRITE_AUTHORITY = False
REASONING_ADVICE_INTEGRATION_SCHEDULER_PRESENT = False
REASONING_ADVICE_INTEGRATION_AUTOMATIC_RETRY = False
REASONING_ADVICE_INTEGRATION_BACKGROUND_THREAD_PRESENT = False

MAX_ADVICE_CAPABILITY_CANDIDATES = 8
MAX_ADVICE_OPEN_QUESTIONS = 8
MAX_ADVICE_TEXT_CHARS = 8_000


class ReasoningAdviceCognitiveIntegrationError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _bounded_text(value: Any, *, code: str, limit: int = MAX_ADVICE_TEXT_CHARS) -> str:
    text = _stable_text(value)
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise ReasoningAdviceCognitiveIntegrationError(code)
    return text


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_id(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class ReasoningAdviceCognitiveIntegrationResult:
    ok: bool
    reason: str
    advice_result_ref: str
    cognitive_state_id: str
    source_state_revision: int
    integrated_state_revision: int
    cycle_id: int
    hypothesis_ids: tuple[str, ...] = ()
    capability_candidate_ids: tuple[str, ...] = ()
    open_question_ids: tuple[str, ...] = ()
    schema: str = REASONING_ADVICE_COGNITIVE_INTEGRATION_SCHEMA
    contract: str = REASONING_ADVICE_COGNITIVE_INTEGRATION_CONTRACT
    advice_untrusted: bool = True
    belief_promoted: bool = False
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    controller_authority: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    arbiter_submission: bool = False
    memory_write_authority: bool = False
    scheduler_present: bool = False
    automatic_retry: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "reason": self.reason,
            "advice_result_ref": self.advice_result_ref,
            "cognitive_state_id": self.cognitive_state_id,
            "source_state_revision": int(self.source_state_revision),
            "integrated_state_revision": int(self.integrated_state_revision),
            "cycle_id": int(self.cycle_id),
            "hypothesis_ids": list(self.hypothesis_ids),
            "capability_candidate_ids": list(self.capability_candidate_ids),
            "open_question_ids": list(self.open_question_ids),
            "advice_untrusted": True,
            "belief_promoted": False,
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "arbiter_submission": False,
            "memory_write_authority": False,
            "scheduler_present": False,
            "automatic_retry": False,
            "background_thread_present": False,
        }


class ReasoningAdviceCognitiveIntegrator:
    """Validate one completed D4 packet and explicitly CAS proposal facts into D1."""

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    arbiter_submission = False
    belief_promotion = False
    memory_write_authority = False
    scheduler_present = False
    automatic_retry = False
    background_thread_present = False

    def __init__(self, store: CognitiveStateStore) -> None:
        if not isinstance(store, CognitiveStateStore):
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_D1_STORE_REQUIRED")
        self._store = store

    @staticmethod
    def _validate_advice(advice: ReasoningResourceAdvice, state: CognitiveState) -> None:
        if not isinstance(advice, ReasoningResourceAdvice):
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_D4_ADVICE_REQUIRED")
        if not advice.ok:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_SUCCESSFUL_ADVICE_REQUIRED")
        if advice.untrusted is not True or advice.candidate_only is not True:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_UNTRUSTED_CANDIDATE_REQUIRED")
        forbidden_authority = (
            advice.execution_authority,
            advice.cognitive_state_mutation_authority,
            advice.arbiter_submission,
            advice.runtime_plan_created,
            advice.input_authority,
            advice.shell_authority,
            advice.memory_write_authority,
            advice.automatic_retry,
            advice.recursive_consultation,
        )
        if any(bool(item) for item in forbidden_authority):
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_AUTHORITY_VIOLATION")
        if advice.cognitive_state_id != state.cognitive_state_id:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_STATE_ID_MISMATCH")
        if advice.goal_ref != state.goal_ref:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_GOAL_REF_MISMATCH")
        # RA2 first completes the admitted D2 operation and commits result_ref as evidence.
        # Therefore the immediately integrable D1 state is exactly one revision newer than
        # the state on which D4 reasoned, while remaining in the same cognitive cycle.
        if state.state_revision != advice.state_revision + 1:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_STALE_OR_REPLAYED_ADVICE")
        if state.cycle_id != advice.cycle_id:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_CYCLE_MISMATCH")
        if not advice.result_ref or advice.result_ref not in set(state.evidence_refs):
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_RESULT_REF_NOT_COMMITTED")

    def integrate(
        self,
        advice: ReasoningResourceAdvice,
        *,
        now_ms: int | None = None,
    ) -> ReasoningAdviceCognitiveIntegrationResult:
        state = self._store.snapshot()
        if state is None:
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_D1_STATE_MISSING")
        self._validate_advice(advice, state)

        hypothesis_id = _stable_id(
            "coghyp.advice",
            {
                "state": state.cognitive_state_id,
                "advice": advice.result_ref,
                "summary": advice.summary,
            },
        )
        if any(item.hypothesis_id == hypothesis_id for item in state.hypotheses):
            raise ReasoningAdviceCognitiveIntegrationError("ADVICE_INTEGRATION_ALREADY_APPLIED")

        hypothesis = CognitiveHypothesis(
            hypothesis_id=hypothesis_id,
            proposition=_bounded_text(advice.summary, code="ADVICE_INTEGRATION_SUMMARY_INVALID"),
            confidence=max(0.0, min(1.0, float(advice.confidence))),
            evidence_refs=(advice.result_ref,),
        )

        capability_candidates = list(state.capability_candidates)
        added_candidate_ids: list[str] = []
        existing_candidate_sources = {item.source_ref for item in capability_candidates}
        for capability_id in tuple(advice.suggested_capability_ids)[:MAX_ADVICE_CAPABILITY_CANDIDATES]:
            cap = _bounded_text(capability_id, code="ADVICE_INTEGRATION_CAPABILITY_ID_INVALID", limit=512)
            source_ref = f"advice-capability-id:{cap}"
            if source_ref in existing_candidate_sources:
                continue
            candidate_id = _stable_id(
                "cogcap.advice",
                {"state": state.cognitive_state_id, "advice": advice.result_ref, "capability": cap},
            )
            capability_candidates.append(
                CognitiveCandidateRef(
                    candidate_id=candidate_id,
                    candidate_kind="CAPABILITY",
                    source_ref=source_ref,
                    confidence=max(0.0, min(1.0, float(advice.confidence))),
                    evidence_refs=(advice.result_ref,),
                    # A model suggestion is never equivalent to Registry applicability.
                    applicability="UNKNOWN",
                )
            )
            existing_candidate_sources.add(source_ref)
            added_candidate_ids.append(candidate_id)

        open_questions = list(state.open_questions)
        added_question_ids: list[str] = []
        existing_question_text = {item.question for item in open_questions}
        for request in tuple(advice.evidence_requests)[:MAX_ADVICE_OPEN_QUESTIONS]:
            question = _bounded_text(request, code="ADVICE_INTEGRATION_EVIDENCE_REQUEST_INVALID")
            if question in existing_question_text:
                continue
            question_id = _stable_id(
                "cogq.advice",
                {"state": state.cognitive_state_id, "advice": advice.result_ref, "question": question},
            )
            open_questions.append(
                CognitiveOpenQuestion(
                    question_id=question_id,
                    question=question,
                    reason_code="D4_ADVICE_EVIDENCE_REQUEST",
                    required_evidence_kinds=("ADVISORY_REQUESTED_EVIDENCE",),
                )
            )
            existing_question_text.add(question)
            added_question_ids.append(question_id)

        timestamp = max(state.updated_at_ms, int(now_ms if now_ms is not None else time.time() * 1000))
        next_state = evolve_cognitive_state(
            state,
            # Advice is integrated as part of the already-completed model-reasoning cycle.
            cycle_id=state.cycle_id,
            hypotheses=tuple(state.hypotheses) + (hypothesis,),
            open_questions=tuple(open_questions),
            capability_candidates=tuple(capability_candidates),
            # Beliefs, uncertainties, contradictions, confidence and active investigation
            # are deliberately left unchanged: advice is evidence/proposal, not truth.
            now_ms=timestamp,
        )
        committed = self._store.compare_and_swap(next_state, expected_revision=state.state_revision)
        return ReasoningAdviceCognitiveIntegrationResult(
            ok=True,
            reason="ADVICE_INTEGRATED_AS_UNTRUSTED_PROPOSALS",
            advice_result_ref=advice.result_ref,
            cognitive_state_id=committed.cognitive_state_id,
            source_state_revision=state.state_revision,
            integrated_state_revision=committed.state_revision,
            cycle_id=committed.cycle_id,
            hypothesis_ids=(hypothesis_id,),
            capability_candidate_ids=tuple(added_candidate_ids),
            open_question_ids=tuple(added_question_ids),
        )


__all__ = [
    "REASONING_ADVICE_COGNITIVE_INTEGRATION_SCHEMA",
    "REASONING_ADVICE_COGNITIVE_INTEGRATION_CONTRACT",
    "REASONING_ADVICE_INTEGRATION_EXECUTION_AUTHORITY",
    "REASONING_ADVICE_INTEGRATION_BELIEF_PROMOTION",
    "ReasoningAdviceCognitiveIntegrationError",
    "ReasoningAdviceCognitiveIntegrationResult",
    "ReasoningAdviceCognitiveIntegrator",
]
