from __future__ import annotations

"""D1 structured, process-local CognitiveState authority.

CognitiveState is the bounded structured fact surface for Koyori's *current* cognition:
what goal is in focus, which beliefs/evidence/hypotheses/questions/candidates are present,
what remains uncertain or contradictory, and the current read-only budget counters.

D1 deliberately does **not** implement a deliberation scheduler, model calls, external-agent
calls, execution, RuntimePlan creation, input, or restart persistence.  CC1 remains the only
restart-safe unfinished-work authority; a fresh process starts with no CognitiveState unless
new read-only context is explicitly reconstructed into a fresh state.
"""

from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import math
import threading
import time
import uuid
from typing import Any, Iterable, Mapping, Sequence

from automation_studio.self_knowledge import DEFAULT_SELF_ID
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID


COGNITIVE_STATE_SCHEMA = "cognitive_state_v0_1"
COGNITIVE_STATE_CONTRACT = (
    "structured_bounded_process_local_cognition_snapshot_no_chain_of_thought_no_execution_authority_v0_1"
)

COGNITIVE_STATE_DURABLE = False
COGNITIVE_STATE_EXECUTION_AUTHORITY = False
COGNITIVE_STATE_SCHEDULER_PRESENT = False
COGNITIVE_STATE_MODEL_REASONING_PRESENT = False
COGNITIVE_STATE_EXTERNAL_ADVICE_PRESENT = False
COGNITIVE_BUDGET_ENFORCEMENT_PRESENT = False

FRESHNESS_VALUES = frozenset({"FRESH", "STALE", "UNKNOWN"})
CANDIDATE_KINDS = frozenset({"CAPABILITY", "PLAN"})
APPLICABILITY_VALUES = frozenset({"UNKNOWN", "APPLICABLE", "CONDITIONAL"})
CONTRADICTION_STATUSES = frozenset({"OPEN", "RESOLVED"})
INVESTIGATION_STATUSES = frozenset({"ACTIVE", "PAUSED"})

MAX_TEXT_CHARS = 2_000
MAX_IDENTIFIER_CHARS = 512
MAX_EVIDENCE_REFS = 128
MAX_BELIEFS = 64
MAX_HYPOTHESES = 32
MAX_OPEN_QUESTIONS = 32
MAX_CAPABILITY_CANDIDATES = 64
MAX_PLAN_CANDIDATES = 64
MAX_REJECTED_CANDIDATES = 64
MAX_UNCERTAINTIES = 32
MAX_CONTRADICTIONS = 32
MAX_ITEM_EVIDENCE_REFS = 16
MAX_REQUIRED_EVIDENCE_KINDS = 16


class CognitiveStateError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _validate_identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_IDENTIFIER_CHARS or any(ord(ch) < 32 for ch in text):
        raise CognitiveStateError(code)
    return text


def _validate_text(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_TEXT_CHARS or any(ord(ch) < 9 for ch in text):
        raise CognitiveStateError(code)
    return text


def _validate_confidence(value: Any, *, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CognitiveStateError(code)
    result = float(value)
    if result < 0.0 or result > 1.0:
        raise CognitiveStateError(code)
    return result


def _validate_nonnegative_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise CognitiveStateError(code)
    return int(value)


def _validate_positive_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CognitiveStateError(code)
    return int(value)


def _normalize_refs(values: Any, *, code: str, limit: int) -> tuple[str, ...]:
    if values is None:
        return ()
    if not isinstance(values, (list, tuple)):
        raise CognitiveStateError(code)
    if len(values) > limit:
        raise CognitiveStateError(f"{code}_LIMIT")
    result: list[str] = []
    for item in values:
        text = _validate_identifier(item, code=code)
        if text not in result:
            result.append(text)
    return tuple(result)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _semantic_content_hash(payload: Mapping[str, Any]) -> str:
    semantic = {
        key: value
        for key, value in payload.items()
        if key not in {"state_revision", "created_at_ms", "updated_at_ms", "content_hash"}
    }
    return "sha256:" + sha256(_canonical_json(semantic).encode("utf-8")).hexdigest()


def _strict_mapping(payload: Any, *, allowed: set[str], code: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise CognitiveStateError(f"{code}_OBJECT_REQUIRED")
    data = dict(payload)
    extra = sorted(str(key) for key in set(data) - allowed)
    if extra:
        raise CognitiveStateError(f"{code}_ADDITIONAL_FIELD:{','.join(extra)}")
    return data


@dataclass(frozen=True, slots=True)
class CognitiveBelief:
    belief_id: str
    proposition: str
    confidence: float
    supporting_evidence_refs: tuple[str, ...] = ()
    conflicting_evidence_refs: tuple[str, ...] = ()
    freshness: str = "UNKNOWN"
    source_kind: str = "unknown"
    source_ref: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "belief_id": self.belief_id,
            "proposition": self.proposition,
            "confidence": float(self.confidence),
            "supporting_evidence_refs": list(self.supporting_evidence_refs),
            "conflicting_evidence_refs": list(self.conflicting_evidence_refs),
            "freshness": self.freshness,
            "source_kind": self.source_kind,
            "source_ref": self.source_ref,
        }


@dataclass(frozen=True, slots=True)
class CognitiveHypothesis:
    hypothesis_id: str
    proposition: str
    confidence: float
    evidence_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "proposition": self.proposition,
            "confidence": float(self.confidence),
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True, slots=True)
class CognitiveOpenQuestion:
    question_id: str
    question: str
    reason_code: str
    required_evidence_kinds: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question": self.question,
            "reason_code": self.reason_code,
            "required_evidence_kinds": list(self.required_evidence_kinds),
        }


@dataclass(frozen=True, slots=True)
class CognitiveCandidateRef:
    candidate_id: str
    candidate_kind: str
    source_ref: str
    confidence: float
    evidence_refs: tuple[str, ...] = ()
    applicability: str = "UNKNOWN"

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "candidate_kind": self.candidate_kind,
            "source_ref": self.source_ref,
            "confidence": float(self.confidence),
            "evidence_refs": list(self.evidence_refs),
            "applicability": self.applicability,
        }


@dataclass(frozen=True, slots=True)
class CognitiveRejectedCandidateRef:
    candidate_id: str
    candidate_kind: str
    reason_code: str
    evidence_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "candidate_kind": self.candidate_kind,
            "reason_code": self.reason_code,
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True, slots=True)
class CognitiveUncertainty:
    uncertainty_id: str
    subject_ref: str
    confidence_gap: float
    reason_code: str
    evidence_refs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "uncertainty_id": self.uncertainty_id,
            "subject_ref": self.subject_ref,
            "confidence_gap": float(self.confidence_gap),
            "reason_code": self.reason_code,
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True, slots=True)
class CognitiveContradiction:
    contradiction_id: str
    left_ref: str
    right_ref: str
    evidence_refs: tuple[str, ...] = ()
    status: str = "OPEN"

    def to_dict(self) -> dict[str, Any]:
        return {
            "contradiction_id": self.contradiction_id,
            "left_ref": self.left_ref,
            "right_ref": self.right_ref,
            "evidence_refs": list(self.evidence_refs),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class CognitiveActiveInvestigation:
    investigation_id: str
    investigation_kind: str
    target_ref: str
    opened_cycle_id: int
    status: str = "ACTIVE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "investigation_id": self.investigation_id,
            "investigation_kind": self.investigation_kind,
            "target_ref": self.target_ref,
            "opened_cycle_id": int(self.opened_cycle_id),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class CognitiveConfidenceSummary:
    overall_confidence: float = 0.0
    evidence_coverage: float = 0.0
    uncertainty_count: int = 0
    contradiction_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_confidence": float(self.overall_confidence),
            "evidence_coverage": float(self.evidence_coverage),
            "uncertainty_count": int(self.uncertainty_count),
            "contradiction_count": int(self.contradiction_count),
        }


@dataclass(frozen=True, slots=True)
class CognitiveBudgetSnapshot:
    cycles_remaining: int = 0
    wall_clock_remaining_ms: int = 0
    memory_queries_remaining: int = 0
    capability_queries_remaining: int = 0
    model_calls_remaining: int = 0
    external_consults_remaining: int = 0
    observation_requests_remaining: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycles_remaining": int(self.cycles_remaining),
            "wall_clock_remaining_ms": int(self.wall_clock_remaining_ms),
            "memory_queries_remaining": int(self.memory_queries_remaining),
            "capability_queries_remaining": int(self.capability_queries_remaining),
            "model_calls_remaining": int(self.model_calls_remaining),
            "external_consults_remaining": int(self.external_consults_remaining),
            "observation_requests_remaining": int(self.observation_requests_remaining),
        }


@dataclass(frozen=True, slots=True)
class CognitiveState:
    cognitive_state_id: str
    self_id: str
    user_scope_id: str
    goal_ref: str
    root_request_id: str
    state_revision: int
    cycle_id: int
    beliefs: tuple[CognitiveBelief, ...]
    evidence_refs: tuple[str, ...]
    hypotheses: tuple[CognitiveHypothesis, ...]
    open_questions: tuple[CognitiveOpenQuestion, ...]
    capability_candidates: tuple[CognitiveCandidateRef, ...]
    plan_candidates: tuple[CognitiveCandidateRef, ...]
    rejected_candidates: tuple[CognitiveRejectedCandidateRef, ...]
    uncertainties: tuple[CognitiveUncertainty, ...]
    contradictions: tuple[CognitiveContradiction, ...]
    active_investigation: CognitiveActiveInvestigation | None
    confidence_summary: CognitiveConfidenceSummary
    budget: CognitiveBudgetSnapshot
    created_at_ms: int
    updated_at_ms: int
    content_hash: str
    schema: str = COGNITIVE_STATE_SCHEMA
    contract: str = COGNITIVE_STATE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "cognitive_state_id": self.cognitive_state_id,
            "self_id": self.self_id,
            "user_scope_id": self.user_scope_id,
            "goal_ref": self.goal_ref,
            "root_request_id": self.root_request_id,
            "state_revision": int(self.state_revision),
            "cycle_id": int(self.cycle_id),
            "beliefs": [item.to_dict() for item in self.beliefs],
            "evidence_refs": list(self.evidence_refs),
            "hypotheses": [item.to_dict() for item in self.hypotheses],
            "open_questions": [item.to_dict() for item in self.open_questions],
            "capability_candidates": [item.to_dict() for item in self.capability_candidates],
            "plan_candidates": [item.to_dict() for item in self.plan_candidates],
            "rejected_candidates": [item.to_dict() for item in self.rejected_candidates],
            "uncertainties": [item.to_dict() for item in self.uncertainties],
            "contradictions": [item.to_dict() for item in self.contradictions],
            "active_investigation": (
                self.active_investigation.to_dict() if self.active_investigation is not None else None
            ),
            "confidence_summary": self.confidence_summary.to_dict(),
            "budget": self.budget.to_dict(),
            "created_at_ms": int(self.created_at_ms),
            "updated_at_ms": int(self.updated_at_ms),
            "content_hash": self.content_hash,
        }

    def projection(self) -> dict[str, Any]:
        """Return a structured read-only projection suitable for future UI translation.

        The projection contains only formal CognitiveState facts.  It intentionally does
        not synthesize prose or expose any private chain-of-thought/log surface.
        """
        payload = self.to_dict()
        payload.update(
            {
                "read_only": True,
                "process_local": True,
                "durable": False,
                "execution_authority": False,
                "scheduler_present": False,
                "model_reasoning_present": False,
                "external_advice_present": False,
            }
        )
        return payload


def _belief_from_dict(payload: Any) -> CognitiveBelief:
    data = _strict_mapping(
        payload,
        allowed={
            "belief_id", "proposition", "confidence", "supporting_evidence_refs",
            "conflicting_evidence_refs", "freshness", "source_kind", "source_ref",
        },
        code="COGNITIVE_BELIEF",
    )
    freshness = _stable_text(data.get("freshness"))
    if freshness not in FRESHNESS_VALUES:
        raise CognitiveStateError("COGNITIVE_BELIEF_FRESHNESS_INVALID")
    return CognitiveBelief(
        belief_id=_validate_identifier(data.get("belief_id"), code="COGNITIVE_BELIEF_ID_INVALID"),
        proposition=_validate_text(data.get("proposition"), code="COGNITIVE_BELIEF_PROPOSITION_INVALID"),
        confidence=_validate_confidence(data.get("confidence"), code="COGNITIVE_BELIEF_CONFIDENCE_INVALID"),
        supporting_evidence_refs=_normalize_refs(
            data.get("supporting_evidence_refs"), code="COGNITIVE_BELIEF_SUPPORT_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
        conflicting_evidence_refs=_normalize_refs(
            data.get("conflicting_evidence_refs"), code="COGNITIVE_BELIEF_CONFLICT_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
        freshness=freshness,
        source_kind=_validate_identifier(data.get("source_kind"), code="COGNITIVE_BELIEF_SOURCE_KIND_INVALID"),
        source_ref=_validate_identifier(data.get("source_ref"), code="COGNITIVE_BELIEF_SOURCE_REF_INVALID", allow_empty=True),
    )


def _hypothesis_from_dict(payload: Any) -> CognitiveHypothesis:
    data = _strict_mapping(
        payload,
        allowed={"hypothesis_id", "proposition", "confidence", "evidence_refs"},
        code="COGNITIVE_HYPOTHESIS",
    )
    return CognitiveHypothesis(
        hypothesis_id=_validate_identifier(data.get("hypothesis_id"), code="COGNITIVE_HYPOTHESIS_ID_INVALID"),
        proposition=_validate_text(data.get("proposition"), code="COGNITIVE_HYPOTHESIS_PROPOSITION_INVALID"),
        confidence=_validate_confidence(data.get("confidence"), code="COGNITIVE_HYPOTHESIS_CONFIDENCE_INVALID"),
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_HYPOTHESIS_EVIDENCE_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
    )


def _question_from_dict(payload: Any) -> CognitiveOpenQuestion:
    data = _strict_mapping(
        payload,
        allowed={"question_id", "question", "reason_code", "required_evidence_kinds"},
        code="COGNITIVE_OPEN_QUESTION",
    )
    return CognitiveOpenQuestion(
        question_id=_validate_identifier(data.get("question_id"), code="COGNITIVE_OPEN_QUESTION_ID_INVALID"),
        question=_validate_text(data.get("question"), code="COGNITIVE_OPEN_QUESTION_TEXT_INVALID"),
        reason_code=_validate_identifier(data.get("reason_code"), code="COGNITIVE_OPEN_QUESTION_REASON_INVALID"),
        required_evidence_kinds=_normalize_refs(
            data.get("required_evidence_kinds"),
            code="COGNITIVE_OPEN_QUESTION_EVIDENCE_KIND_INVALID",
            limit=MAX_REQUIRED_EVIDENCE_KINDS,
        ),
    )


def _candidate_from_dict(payload: Any, *, expected_kind: str | None = None) -> CognitiveCandidateRef:
    data = _strict_mapping(
        payload,
        allowed={"candidate_id", "candidate_kind", "source_ref", "confidence", "evidence_refs", "applicability"},
        code="COGNITIVE_CANDIDATE",
    )
    kind = _stable_text(data.get("candidate_kind"))
    if kind not in CANDIDATE_KINDS or (expected_kind is not None and kind != expected_kind):
        raise CognitiveStateError("COGNITIVE_CANDIDATE_KIND_INVALID")
    applicability = _stable_text(data.get("applicability"))
    if applicability not in APPLICABILITY_VALUES:
        raise CognitiveStateError("COGNITIVE_CANDIDATE_APPLICABILITY_INVALID")
    return CognitiveCandidateRef(
        candidate_id=_validate_identifier(data.get("candidate_id"), code="COGNITIVE_CANDIDATE_ID_INVALID"),
        candidate_kind=kind,
        source_ref=_validate_identifier(data.get("source_ref"), code="COGNITIVE_CANDIDATE_SOURCE_REF_INVALID"),
        confidence=_validate_confidence(data.get("confidence"), code="COGNITIVE_CANDIDATE_CONFIDENCE_INVALID"),
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_CANDIDATE_EVIDENCE_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
        applicability=applicability,
    )


def _rejected_candidate_from_dict(payload: Any) -> CognitiveRejectedCandidateRef:
    data = _strict_mapping(
        payload,
        allowed={"candidate_id", "candidate_kind", "reason_code", "evidence_refs"},
        code="COGNITIVE_REJECTED_CANDIDATE",
    )
    kind = _stable_text(data.get("candidate_kind"))
    if kind not in CANDIDATE_KINDS:
        raise CognitiveStateError("COGNITIVE_REJECTED_CANDIDATE_KIND_INVALID")
    return CognitiveRejectedCandidateRef(
        candidate_id=_validate_identifier(data.get("candidate_id"), code="COGNITIVE_REJECTED_CANDIDATE_ID_INVALID"),
        candidate_kind=kind,
        reason_code=_validate_identifier(data.get("reason_code"), code="COGNITIVE_REJECTED_CANDIDATE_REASON_INVALID"),
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_REJECTED_CANDIDATE_EVIDENCE_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
    )


def _uncertainty_from_dict(payload: Any) -> CognitiveUncertainty:
    data = _strict_mapping(
        payload,
        allowed={"uncertainty_id", "subject_ref", "confidence_gap", "reason_code", "evidence_refs"},
        code="COGNITIVE_UNCERTAINTY",
    )
    return CognitiveUncertainty(
        uncertainty_id=_validate_identifier(data.get("uncertainty_id"), code="COGNITIVE_UNCERTAINTY_ID_INVALID"),
        subject_ref=_validate_identifier(data.get("subject_ref"), code="COGNITIVE_UNCERTAINTY_SUBJECT_REF_INVALID"),
        confidence_gap=_validate_confidence(data.get("confidence_gap"), code="COGNITIVE_UNCERTAINTY_GAP_INVALID"),
        reason_code=_validate_identifier(data.get("reason_code"), code="COGNITIVE_UNCERTAINTY_REASON_INVALID"),
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_UNCERTAINTY_EVIDENCE_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
    )


def _contradiction_from_dict(payload: Any) -> CognitiveContradiction:
    data = _strict_mapping(
        payload,
        allowed={"contradiction_id", "left_ref", "right_ref", "evidence_refs", "status"},
        code="COGNITIVE_CONTRADICTION",
    )
    status = _stable_text(data.get("status"))
    if status not in CONTRADICTION_STATUSES:
        raise CognitiveStateError("COGNITIVE_CONTRADICTION_STATUS_INVALID")
    left = _validate_identifier(data.get("left_ref"), code="COGNITIVE_CONTRADICTION_LEFT_REF_INVALID")
    right = _validate_identifier(data.get("right_ref"), code="COGNITIVE_CONTRADICTION_RIGHT_REF_INVALID")
    if left == right:
        raise CognitiveStateError("COGNITIVE_CONTRADICTION_SAME_REF")
    return CognitiveContradiction(
        contradiction_id=_validate_identifier(data.get("contradiction_id"), code="COGNITIVE_CONTRADICTION_ID_INVALID"),
        left_ref=left,
        right_ref=right,
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_CONTRADICTION_EVIDENCE_REF_INVALID", limit=MAX_ITEM_EVIDENCE_REFS
        ),
        status=status,
    )


def _investigation_from_dict(payload: Any) -> CognitiveActiveInvestigation | None:
    if payload is None:
        return None
    data = _strict_mapping(
        payload,
        allowed={"investigation_id", "investigation_kind", "target_ref", "opened_cycle_id", "status"},
        code="COGNITIVE_INVESTIGATION",
    )
    status = _stable_text(data.get("status"))
    if status not in INVESTIGATION_STATUSES:
        raise CognitiveStateError("COGNITIVE_INVESTIGATION_STATUS_INVALID")
    return CognitiveActiveInvestigation(
        investigation_id=_validate_identifier(data.get("investigation_id"), code="COGNITIVE_INVESTIGATION_ID_INVALID"),
        investigation_kind=_validate_identifier(data.get("investigation_kind"), code="COGNITIVE_INVESTIGATION_KIND_INVALID"),
        target_ref=_validate_identifier(data.get("target_ref"), code="COGNITIVE_INVESTIGATION_TARGET_REF_INVALID"),
        opened_cycle_id=_validate_nonnegative_int(data.get("opened_cycle_id"), code="COGNITIVE_INVESTIGATION_CYCLE_INVALID"),
        status=status,
    )


def _summary_from_dict(payload: Any) -> CognitiveConfidenceSummary:
    data = _strict_mapping(
        payload,
        allowed={"overall_confidence", "evidence_coverage", "uncertainty_count", "contradiction_count"},
        code="COGNITIVE_CONFIDENCE_SUMMARY",
    )
    return CognitiveConfidenceSummary(
        overall_confidence=_validate_confidence(data.get("overall_confidence"), code="COGNITIVE_OVERALL_CONFIDENCE_INVALID"),
        evidence_coverage=_validate_confidence(data.get("evidence_coverage"), code="COGNITIVE_EVIDENCE_COVERAGE_INVALID"),
        uncertainty_count=_validate_nonnegative_int(data.get("uncertainty_count"), code="COGNITIVE_UNCERTAINTY_COUNT_INVALID"),
        contradiction_count=_validate_nonnegative_int(data.get("contradiction_count"), code="COGNITIVE_CONTRADICTION_COUNT_INVALID"),
    )


def _budget_from_dict(payload: Any) -> CognitiveBudgetSnapshot:
    data = _strict_mapping(
        payload,
        allowed={
            "cycles_remaining", "wall_clock_remaining_ms", "memory_queries_remaining",
            "capability_queries_remaining", "model_calls_remaining", "external_consults_remaining",
            "observation_requests_remaining",
        },
        code="COGNITIVE_BUDGET",
    )
    return CognitiveBudgetSnapshot(
        cycles_remaining=_validate_nonnegative_int(data.get("cycles_remaining"), code="COGNITIVE_BUDGET_CYCLES_INVALID"),
        wall_clock_remaining_ms=_validate_nonnegative_int(
            data.get("wall_clock_remaining_ms"), code="COGNITIVE_BUDGET_WALL_CLOCK_INVALID"
        ),
        memory_queries_remaining=_validate_nonnegative_int(
            data.get("memory_queries_remaining"), code="COGNITIVE_BUDGET_MEMORY_QUERIES_INVALID"
        ),
        capability_queries_remaining=_validate_nonnegative_int(
            data.get("capability_queries_remaining"), code="COGNITIVE_BUDGET_CAPABILITY_QUERIES_INVALID"
        ),
        model_calls_remaining=_validate_nonnegative_int(
            data.get("model_calls_remaining"), code="COGNITIVE_BUDGET_MODEL_CALLS_INVALID"
        ),
        external_consults_remaining=_validate_nonnegative_int(
            data.get("external_consults_remaining"), code="COGNITIVE_BUDGET_EXTERNAL_CONSULTS_INVALID"
        ),
        observation_requests_remaining=_validate_nonnegative_int(
            data.get("observation_requests_remaining"), code="COGNITIVE_BUDGET_OBSERVATIONS_INVALID"
        ),
    )


def _validate_unique_ids(items: Sequence[Any], attr: str, *, code: str) -> None:
    values = [getattr(item, attr) for item in items]
    if len(values) != len(set(values)):
        raise CognitiveStateError(code)


def _validate_evidence_membership(state: CognitiveState) -> None:
    known = set(state.evidence_refs)
    referenced: list[tuple[str, tuple[str, ...]]] = []
    for item in state.beliefs:
        referenced.append((item.belief_id, item.supporting_evidence_refs))
        referenced.append((item.belief_id, item.conflicting_evidence_refs))
    for item in state.hypotheses:
        referenced.append((item.hypothesis_id, item.evidence_refs))
    for item in state.capability_candidates:
        referenced.append((item.candidate_id, item.evidence_refs))
    for item in state.plan_candidates:
        referenced.append((item.candidate_id, item.evidence_refs))
    for item in state.rejected_candidates:
        referenced.append((item.candidate_id, item.evidence_refs))
    for item in state.uncertainties:
        referenced.append((item.uncertainty_id, item.evidence_refs))
    for item in state.contradictions:
        referenced.append((item.contradiction_id, item.evidence_refs))
    for owner, refs in referenced:
        missing = [ref for ref in refs if ref not in known]
        if missing:
            raise CognitiveStateError(f"COGNITIVE_EVIDENCE_REF_NOT_DECLARED:{owner}:{','.join(missing)}")


def validate_cognitive_state(payload: Any) -> CognitiveState:
    data = _strict_mapping(
        payload,
        allowed={
            "schema", "contract", "cognitive_state_id", "self_id", "user_scope_id", "goal_ref",
            "root_request_id", "state_revision", "cycle_id", "beliefs", "evidence_refs", "hypotheses",
            "open_questions", "capability_candidates", "plan_candidates", "rejected_candidates",
            "uncertainties", "contradictions", "active_investigation", "confidence_summary", "budget",
            "created_at_ms", "updated_at_ms", "content_hash",
        },
        code="COGNITIVE_STATE",
    )
    if _stable_text(data.get("schema")) != COGNITIVE_STATE_SCHEMA:
        raise CognitiveStateError("COGNITIVE_STATE_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != COGNITIVE_STATE_CONTRACT:
        raise CognitiveStateError("COGNITIVE_STATE_CONTRACT_UNSUPPORTED")

    collections = {
        "beliefs": (MAX_BELIEFS, _belief_from_dict),
        "hypotheses": (MAX_HYPOTHESES, _hypothesis_from_dict),
        "open_questions": (MAX_OPEN_QUESTIONS, _question_from_dict),
        "capability_candidates": (MAX_CAPABILITY_CANDIDATES, lambda value: _candidate_from_dict(value, expected_kind="CAPABILITY")),
        "plan_candidates": (MAX_PLAN_CANDIDATES, lambda value: _candidate_from_dict(value, expected_kind="PLAN")),
        "rejected_candidates": (MAX_REJECTED_CANDIDATES, _rejected_candidate_from_dict),
        "uncertainties": (MAX_UNCERTAINTIES, _uncertainty_from_dict),
        "contradictions": (MAX_CONTRADICTIONS, _contradiction_from_dict),
    }
    parsed: dict[str, tuple[Any, ...]] = {}
    for key, (limit, parser) in collections.items():
        raw = data.get(key)
        if not isinstance(raw, list):
            raise CognitiveStateError(f"COGNITIVE_STATE_{key.upper()}_LIST_REQUIRED")
        if len(raw) > limit:
            raise CognitiveStateError(f"COGNITIVE_STATE_{key.upper()}_LIMIT")
        parsed[key] = tuple(parser(item) for item in raw)

    state = CognitiveState(
        cognitive_state_id=_validate_identifier(data.get("cognitive_state_id"), code="COGNITIVE_STATE_ID_INVALID"),
        self_id=_validate_identifier(data.get("self_id"), code="COGNITIVE_STATE_SELF_ID_INVALID"),
        user_scope_id=_validate_identifier(data.get("user_scope_id"), code="COGNITIVE_STATE_USER_SCOPE_ID_INVALID"),
        goal_ref=_validate_identifier(data.get("goal_ref"), code="COGNITIVE_STATE_GOAL_REF_INVALID"),
        root_request_id=_validate_identifier(data.get("root_request_id"), code="COGNITIVE_STATE_ROOT_REQUEST_ID_INVALID", allow_empty=True),
        state_revision=_validate_positive_int(data.get("state_revision"), code="COGNITIVE_STATE_REVISION_INVALID"),
        cycle_id=_validate_nonnegative_int(data.get("cycle_id"), code="COGNITIVE_STATE_CYCLE_ID_INVALID"),
        beliefs=parsed["beliefs"],
        evidence_refs=_normalize_refs(
            data.get("evidence_refs"), code="COGNITIVE_STATE_EVIDENCE_REF_INVALID", limit=MAX_EVIDENCE_REFS
        ),
        hypotheses=parsed["hypotheses"],
        open_questions=parsed["open_questions"],
        capability_candidates=parsed["capability_candidates"],
        plan_candidates=parsed["plan_candidates"],
        rejected_candidates=parsed["rejected_candidates"],
        uncertainties=parsed["uncertainties"],
        contradictions=parsed["contradictions"],
        active_investigation=_investigation_from_dict(data.get("active_investigation")),
        confidence_summary=_summary_from_dict(data.get("confidence_summary")),
        budget=_budget_from_dict(data.get("budget")),
        created_at_ms=_validate_positive_int(data.get("created_at_ms"), code="COGNITIVE_STATE_CREATED_AT_INVALID"),
        updated_at_ms=_validate_positive_int(data.get("updated_at_ms"), code="COGNITIVE_STATE_UPDATED_AT_INVALID"),
        content_hash=_stable_text(data.get("content_hash")).lower(),
    )
    if state.updated_at_ms < state.created_at_ms:
        raise CognitiveStateError("COGNITIVE_STATE_TIME_ORDER_INVALID")
    if state.active_investigation is not None and state.active_investigation.opened_cycle_id > state.cycle_id:
        raise CognitiveStateError("COGNITIVE_INVESTIGATION_FUTURE_CYCLE")

    _validate_unique_ids(state.beliefs, "belief_id", code="COGNITIVE_STATE_DUPLICATE_BELIEF_ID")
    _validate_unique_ids(state.hypotheses, "hypothesis_id", code="COGNITIVE_STATE_DUPLICATE_HYPOTHESIS_ID")
    _validate_unique_ids(state.open_questions, "question_id", code="COGNITIVE_STATE_DUPLICATE_QUESTION_ID")
    _validate_unique_ids(state.uncertainties, "uncertainty_id", code="COGNITIVE_STATE_DUPLICATE_UNCERTAINTY_ID")
    _validate_unique_ids(state.contradictions, "contradiction_id", code="COGNITIVE_STATE_DUPLICATE_CONTRADICTION_ID")

    active_candidates = {
        (item.candidate_kind, item.candidate_id)
        for item in (*state.capability_candidates, *state.plan_candidates)
    }
    if len(active_candidates) != len(state.capability_candidates) + len(state.plan_candidates):
        raise CognitiveStateError("COGNITIVE_STATE_DUPLICATE_ACTIVE_CANDIDATE")
    rejected_candidates = {(item.candidate_kind, item.candidate_id) for item in state.rejected_candidates}
    if len(rejected_candidates) != len(state.rejected_candidates):
        raise CognitiveStateError("COGNITIVE_STATE_DUPLICATE_REJECTED_CANDIDATE")
    overlap = active_candidates & rejected_candidates
    if overlap:
        raise CognitiveStateError("COGNITIVE_STATE_ACTIVE_REJECTED_CANDIDATE_OVERLAP")

    _validate_evidence_membership(state)

    if state.confidence_summary.uncertainty_count != len(state.uncertainties):
        raise CognitiveStateError("COGNITIVE_CONFIDENCE_UNCERTAINTY_COUNT_MISMATCH")
    open_contradictions = sum(1 for item in state.contradictions if item.status == "OPEN")
    if state.confidence_summary.contradiction_count != open_contradictions:
        raise CognitiveStateError("COGNITIVE_CONFIDENCE_CONTRADICTION_COUNT_MISMATCH")

    expected_hash = _semantic_content_hash({**state.to_dict(), "content_hash": ""})
    if state.content_hash != expected_hash:
        raise CognitiveStateError("COGNITIVE_STATE_CONTENT_HASH_MISMATCH")
    return state


def _normalize_typed_items(values: Iterable[Any] | None, expected_type: type, *, code: str) -> tuple[Any, ...]:
    if values is None:
        return ()
    result = tuple(values)
    if any(not isinstance(item, expected_type) for item in result):
        raise CognitiveStateError(code)
    return result


def _normalized_summary(
    summary: CognitiveConfidenceSummary | None,
    *,
    uncertainties: Sequence[CognitiveUncertainty],
    contradictions: Sequence[CognitiveContradiction],
) -> CognitiveConfidenceSummary:
    base = summary or CognitiveConfidenceSummary()
    if not isinstance(base, CognitiveConfidenceSummary):
        raise CognitiveStateError("COGNITIVE_CONFIDENCE_SUMMARY_TYPE_INVALID")
    return CognitiveConfidenceSummary(
        overall_confidence=_validate_confidence(base.overall_confidence, code="COGNITIVE_OVERALL_CONFIDENCE_INVALID"),
        evidence_coverage=_validate_confidence(base.evidence_coverage, code="COGNITIVE_EVIDENCE_COVERAGE_INVALID"),
        uncertainty_count=len(uncertainties),
        contradiction_count=sum(1 for item in contradictions if item.status == "OPEN"),
    )


def _normalize_budget(value: CognitiveBudgetSnapshot | None) -> CognitiveBudgetSnapshot:
    budget = value or CognitiveBudgetSnapshot()
    if not isinstance(budget, CognitiveBudgetSnapshot):
        raise CognitiveStateError("COGNITIVE_BUDGET_TYPE_INVALID")
    return _budget_from_dict(budget.to_dict())


def create_cognitive_state(
    *,
    goal_ref: str,
    root_request_id: str = "",
    self_id: str = DEFAULT_SELF_ID,
    user_scope_id: str = DEFAULT_USER_SCOPE_ID,
    cognitive_state_id: str | None = None,
    cycle_id: int = 0,
    beliefs: Iterable[CognitiveBelief] | None = None,
    evidence_refs: Iterable[str] | None = None,
    hypotheses: Iterable[CognitiveHypothesis] | None = None,
    open_questions: Iterable[CognitiveOpenQuestion] | None = None,
    capability_candidates: Iterable[CognitiveCandidateRef] | None = None,
    plan_candidates: Iterable[CognitiveCandidateRef] | None = None,
    rejected_candidates: Iterable[CognitiveRejectedCandidateRef] | None = None,
    uncertainties: Iterable[CognitiveUncertainty] | None = None,
    contradictions: Iterable[CognitiveContradiction] | None = None,
    active_investigation: CognitiveActiveInvestigation | None = None,
    confidence_summary: CognitiveConfidenceSummary | None = None,
    budget: CognitiveBudgetSnapshot | None = None,
    now_ms: int | None = None,
) -> CognitiveState:
    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    _validate_positive_int(timestamp, code="COGNITIVE_STATE_CREATED_AT_INVALID")
    beliefs_t = _normalize_typed_items(beliefs, CognitiveBelief, code="COGNITIVE_BELIEF_TYPE_INVALID")
    hypotheses_t = _normalize_typed_items(hypotheses, CognitiveHypothesis, code="COGNITIVE_HYPOTHESIS_TYPE_INVALID")
    questions_t = _normalize_typed_items(open_questions, CognitiveOpenQuestion, code="COGNITIVE_OPEN_QUESTION_TYPE_INVALID")
    capability_t = _normalize_typed_items(
        capability_candidates, CognitiveCandidateRef, code="COGNITIVE_CAPABILITY_CANDIDATE_TYPE_INVALID"
    )
    plan_t = _normalize_typed_items(plan_candidates, CognitiveCandidateRef, code="COGNITIVE_PLAN_CANDIDATE_TYPE_INVALID")
    rejected_t = _normalize_typed_items(
        rejected_candidates, CognitiveRejectedCandidateRef, code="COGNITIVE_REJECTED_CANDIDATE_TYPE_INVALID"
    )
    uncertainties_t = _normalize_typed_items(uncertainties, CognitiveUncertainty, code="COGNITIVE_UNCERTAINTY_TYPE_INVALID")
    contradictions_t = _normalize_typed_items(
        contradictions, CognitiveContradiction, code="COGNITIVE_CONTRADICTION_TYPE_INVALID"
    )
    if any(item.candidate_kind != "CAPABILITY" for item in capability_t):
        raise CognitiveStateError("COGNITIVE_CAPABILITY_CANDIDATE_KIND_INVALID")
    if any(item.candidate_kind != "PLAN" for item in plan_t):
        raise CognitiveStateError("COGNITIVE_PLAN_CANDIDATE_KIND_INVALID")
    if active_investigation is not None and not isinstance(active_investigation, CognitiveActiveInvestigation):
        raise CognitiveStateError("COGNITIVE_INVESTIGATION_TYPE_INVALID")

    state = CognitiveState(
        cognitive_state_id=_validate_identifier(
            cognitive_state_id or f"cog.{uuid.uuid4().hex}", code="COGNITIVE_STATE_ID_INVALID"
        ),
        self_id=_validate_identifier(self_id, code="COGNITIVE_STATE_SELF_ID_INVALID"),
        user_scope_id=_validate_identifier(user_scope_id, code="COGNITIVE_STATE_USER_SCOPE_ID_INVALID"),
        goal_ref=_validate_identifier(goal_ref, code="COGNITIVE_STATE_GOAL_REF_INVALID"),
        root_request_id=_validate_identifier(
            root_request_id, code="COGNITIVE_STATE_ROOT_REQUEST_ID_INVALID", allow_empty=True
        ),
        state_revision=1,
        cycle_id=_validate_nonnegative_int(cycle_id, code="COGNITIVE_STATE_CYCLE_ID_INVALID"),
        beliefs=beliefs_t,
        evidence_refs=_normalize_refs(
            list(evidence_refs or ()), code="COGNITIVE_STATE_EVIDENCE_REF_INVALID", limit=MAX_EVIDENCE_REFS
        ),
        hypotheses=hypotheses_t,
        open_questions=questions_t,
        capability_candidates=capability_t,
        plan_candidates=plan_t,
        rejected_candidates=rejected_t,
        uncertainties=uncertainties_t,
        contradictions=contradictions_t,
        active_investigation=active_investigation,
        confidence_summary=_normalized_summary(
            confidence_summary, uncertainties=uncertainties_t, contradictions=contradictions_t
        ),
        budget=_normalize_budget(budget),
        created_at_ms=timestamp,
        updated_at_ms=timestamp,
        content_hash="",
    )
    state = replace(state, content_hash=_semantic_content_hash({**state.to_dict(), "content_hash": ""}))
    return validate_cognitive_state(state.to_dict())


def evolve_cognitive_state(
    current: CognitiveState,
    *,
    cycle_id: int | None = None,
    beliefs: Iterable[CognitiveBelief] | None = None,
    evidence_refs: Iterable[str] | None = None,
    hypotheses: Iterable[CognitiveHypothesis] | None = None,
    open_questions: Iterable[CognitiveOpenQuestion] | None = None,
    capability_candidates: Iterable[CognitiveCandidateRef] | None = None,
    plan_candidates: Iterable[CognitiveCandidateRef] | None = None,
    rejected_candidates: Iterable[CognitiveRejectedCandidateRef] | None = None,
    uncertainties: Iterable[CognitiveUncertainty] | None = None,
    contradictions: Iterable[CognitiveContradiction] | None = None,
    active_investigation: CognitiveActiveInvestigation | None | object = ...,
    confidence_summary: CognitiveConfidenceSummary | None = None,
    budget: CognitiveBudgetSnapshot | None = None,
    now_ms: int | None = None,
) -> CognitiveState:
    if not isinstance(current, CognitiveState):
        raise CognitiveStateError("COGNITIVE_STATE_CURRENT_TYPE_INVALID")
    timestamp = int(now_ms if now_ms is not None else time.time() * 1000)
    if timestamp < current.updated_at_ms:
        raise CognitiveStateError("COGNITIVE_STATE_TIME_REGRESSION")
    next_cycle = current.cycle_id if cycle_id is None else _validate_nonnegative_int(
        cycle_id, code="COGNITIVE_STATE_CYCLE_ID_INVALID"
    )
    if next_cycle < current.cycle_id:
        raise CognitiveStateError("COGNITIVE_STATE_CYCLE_REGRESSION")

    beliefs_t = current.beliefs if beliefs is None else _normalize_typed_items(
        beliefs, CognitiveBelief, code="COGNITIVE_BELIEF_TYPE_INVALID"
    )
    evidence_t = current.evidence_refs if evidence_refs is None else _normalize_refs(
        list(evidence_refs), code="COGNITIVE_STATE_EVIDENCE_REF_INVALID", limit=MAX_EVIDENCE_REFS
    )
    hypotheses_t = current.hypotheses if hypotheses is None else _normalize_typed_items(
        hypotheses, CognitiveHypothesis, code="COGNITIVE_HYPOTHESIS_TYPE_INVALID"
    )
    questions_t = current.open_questions if open_questions is None else _normalize_typed_items(
        open_questions, CognitiveOpenQuestion, code="COGNITIVE_OPEN_QUESTION_TYPE_INVALID"
    )
    capability_t = current.capability_candidates if capability_candidates is None else _normalize_typed_items(
        capability_candidates, CognitiveCandidateRef, code="COGNITIVE_CAPABILITY_CANDIDATE_TYPE_INVALID"
    )
    plan_t = current.plan_candidates if plan_candidates is None else _normalize_typed_items(
        plan_candidates, CognitiveCandidateRef, code="COGNITIVE_PLAN_CANDIDATE_TYPE_INVALID"
    )
    rejected_t = current.rejected_candidates if rejected_candidates is None else _normalize_typed_items(
        rejected_candidates, CognitiveRejectedCandidateRef, code="COGNITIVE_REJECTED_CANDIDATE_TYPE_INVALID"
    )
    uncertainties_t = current.uncertainties if uncertainties is None else _normalize_typed_items(
        uncertainties, CognitiveUncertainty, code="COGNITIVE_UNCERTAINTY_TYPE_INVALID"
    )
    contradictions_t = current.contradictions if contradictions is None else _normalize_typed_items(
        contradictions, CognitiveContradiction, code="COGNITIVE_CONTRADICTION_TYPE_INVALID"
    )
    investigation = current.active_investigation if active_investigation is ... else active_investigation
    if investigation is not None and not isinstance(investigation, CognitiveActiveInvestigation):
        raise CognitiveStateError("COGNITIVE_INVESTIGATION_TYPE_INVALID")

    summary_base = confidence_summary or current.confidence_summary
    next_state = replace(
        current,
        state_revision=current.state_revision + 1,
        cycle_id=next_cycle,
        beliefs=beliefs_t,
        evidence_refs=evidence_t,
        hypotheses=hypotheses_t,
        open_questions=questions_t,
        capability_candidates=capability_t,
        plan_candidates=plan_t,
        rejected_candidates=rejected_t,
        uncertainties=uncertainties_t,
        contradictions=contradictions_t,
        active_investigation=investigation,
        confidence_summary=_normalized_summary(
            summary_base, uncertainties=uncertainties_t, contradictions=contradictions_t
        ),
        budget=current.budget if budget is None else _normalize_budget(budget),
        updated_at_ms=timestamp,
        content_hash="",
    )
    next_state = replace(
        next_state, content_hash=_semantic_content_hash({**next_state.to_dict(), "content_hash": ""})
    )
    return validate_cognitive_state(next_state.to_dict())


class CognitiveStateStore:
    """Process-local CAS container for one current CognitiveState.

    This store intentionally performs no I/O.  It is not restart-safe and it does not
    execute or schedule cognitive operations.  D2 may later use this mechanical snapshot
    boundary while retaining its own budget/scheduler authority.
    """

    durable = False
    execution_authority = False
    scheduler_present = False

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state: CognitiveState | None = None

    def snapshot(self) -> CognitiveState | None:
        with self._lock:
            return self._state

    def initialize(self, state: CognitiveState) -> CognitiveState:
        validated = validate_cognitive_state(state.to_dict())
        if validated.state_revision != 1:
            raise CognitiveStateError("COGNITIVE_STATE_INITIAL_REVISION_MUST_BE_ONE")
        with self._lock:
            if self._state is not None:
                raise CognitiveStateError("COGNITIVE_STATE_ALREADY_INITIALIZED")
            self._state = validated
            return validated

    def compare_and_swap(self, next_state: CognitiveState, *, expected_revision: int) -> CognitiveState:
        validated = validate_cognitive_state(next_state.to_dict())
        with self._lock:
            current = self._state
            if current is None:
                raise CognitiveStateError("COGNITIVE_STATE_NOT_INITIALIZED")
            if current.state_revision != expected_revision:
                raise CognitiveStateError("COGNITIVE_STATE_REVISION_CONFLICT")
            if validated.state_revision != current.state_revision + 1:
                raise CognitiveStateError("COGNITIVE_STATE_NEXT_REVISION_INVALID")
            stable_identity = (
                "cognitive_state_id", "self_id", "user_scope_id", "goal_ref", "root_request_id", "created_at_ms"
            )
            for field_name in stable_identity:
                if getattr(validated, field_name) != getattr(current, field_name):
                    raise CognitiveStateError(f"COGNITIVE_STATE_STABLE_IDENTITY_CHANGED:{field_name}")
            if validated.cycle_id < current.cycle_id:
                raise CognitiveStateError("COGNITIVE_STATE_CYCLE_REGRESSION")
            self._state = validated
            return validated

    def clear(self, *, expected_revision: int) -> None:
        with self._lock:
            if self._state is None:
                return
            if self._state.state_revision != expected_revision:
                raise CognitiveStateError("COGNITIVE_STATE_REVISION_CONFLICT")
            self._state = None


_FACT_MISSING = object()


def _read_dotted_scene_path(scene_state: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    """Read a dotted scene path without mutating scene_state; None means unobserved."""
    current: Any = scene_state
    for part in str(path or "").split("."):
        if not part or not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    if current is None:
        return False, None
    return True, current


def _shannon_entropy_bits(probabilities: Sequence[float]) -> float:
    entropy = 0.0
    for prob in probabilities:
        if prob > 0.0:
            entropy -= prob * math.log2(prob)
    return max(0.0, entropy)


@dataclass(frozen=True, slots=True)
class WorldHypothesisSpec:
    """Declarative candidate world branch for bounded belief updating and pruning.

    Purely advisory cognition metadata: never grants execution authority and never
    masquerades inferred expectations as observed SceneState facts.
    """

    hypothesis_id: str
    proposition: str
    prior_probability: float
    expected_facts: Mapping[str, Any]
    inferred_facts: Mapping[str, Any] = field(default_factory=dict)
    time_window_ms: tuple[int, int] | None = None
    stale_decay: float = 0.25
    recommended_goal_predicate: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ScoutQuestionSpec:
    """Declarative information-gathering action that can reveal currently unobserved paths."""

    question_id: str
    question: str
    scene_paths: tuple[str, ...]
    scout_goal_predicate: Mapping[str, Any]
    cost: float = 1.0


@dataclass(frozen=True, slots=True)
class BeliefUpdateResult:
    """Read-only belief update, hypothesis elimination, and active scouting recommendation."""

    cognitive_state: CognitiveState
    posteriors: Mapping[str, float]
    eliminated_ids: tuple[str, ...]
    leading_hypothesis_id: str
    leading_confidence: float
    entropy_bits: float
    recommended_action_kind: str
    recommended_question_id: str
    recommended_goal_predicate: Mapping[str, Any] | None
    information_gains: Mapping[str, float]
    observed_facts: Mapping[str, Any]
    inferred_facts: Mapping[str, tuple[Any, float]]
    execution_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "cognitive_state": self.cognitive_state.to_dict(),
            "posteriors": {k: float(v) for k, v in self.posteriors.items()},
            "eliminated_ids": list(self.eliminated_ids),
            "leading_hypothesis_id": self.leading_hypothesis_id,
            "leading_confidence": float(self.leading_confidence),
            "entropy_bits": float(self.entropy_bits),
            "recommended_action_kind": self.recommended_action_kind,
            "recommended_question_id": self.recommended_question_id,
            "recommended_goal_predicate": (
                deepcopy(dict(self.recommended_goal_predicate))
                if isinstance(self.recommended_goal_predicate, Mapping)
                else None
            ),
            "information_gains": {k: float(v) for k, v in self.information_gains.items()},
            "observed_facts": deepcopy(dict(self.observed_facts)),
            "inferred_facts": {
                k: {"value": deepcopy(val), "confidence": float(conf), "source_kind": "inferred"}
                for k, (val, conf) in self.inferred_facts.items()
            },
            "execution_authority": False,
        }


def update_belief_state(
    current: CognitiveState,
    *,
    scene_state: Mapping[str, Any],
    hypotheses: Sequence[WorldHypothesisSpec],
    scout_questions: Sequence[ScoutQuestionSpec] = (),
    elapsed_ms: int | None = None,
    commit_threshold: float = 0.85,
    inference_threshold: float = 0.60,
    hedge_goal_predicate: Mapping[str, Any] | None = None,
    now_ms: int | None = None,
    scene_ref: str = "",
) -> BeliefUpdateResult:
    """Update CognitiveState beliefs, prune contradicted hypotheses, and rank active scouts.

    Strict fact hygiene:
    - Requires fresh SceneState (scene_state['fresh'] is True); fails closed otherwise.
    - Observed facts are recorded with source_kind='scene_state' and freshness='FRESH'.
    - Predicted/inferred facts are recorded ONLY with source_kind='inferred' and
      freshness='UNKNOWN', never injected into scene_state or treated as observed truth.
    - Never executes actions, calls models, mutates capabilities, or writes StrategyMemory.
    """

    if not isinstance(current, CognitiveState):
        raise CognitiveStateError("COGNITIVE_STATE_CURRENT_TYPE_INVALID")
    if not isinstance(scene_state, Mapping) or scene_state.get("fresh") is not True:
        raise CognitiveStateError("BELIEF_UPDATE_REQUIRES_FRESH_SCENE")
    if not hypotheses:
        raise CognitiveStateError("BELIEF_UPDATE_HYPOTHESES_REQUIRED")
    if len(hypotheses) > MAX_HYPOTHESES:
        raise CognitiveStateError("BELIEF_UPDATE_HYPOTHESES_LIMIT")
    if len(scout_questions) > MAX_OPEN_QUESTIONS:
        raise CognitiveStateError("BELIEF_UPDATE_QUESTIONS_LIMIT")
    threshold = _validate_confidence(commit_threshold, code="BELIEF_UPDATE_COMMIT_THRESHOLD_INVALID")
    infer_floor = _validate_confidence(inference_threshold, code="BELIEF_UPDATE_INFERENCE_THRESHOLD_INVALID")
    if elapsed_ms is not None and (isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or elapsed_ms < 0):
        raise CognitiveStateError("BELIEF_UPDATE_ELAPSED_MS_INVALID")

    validated_specs: list[WorldHypothesisSpec] = []
    seen_ids: set[str] = set()
    for spec in hypotheses:
        if not isinstance(spec, WorldHypothesisSpec):
            raise CognitiveStateError("BELIEF_UPDATE_HYPOTHESIS_TYPE_INVALID")
        hid = _validate_identifier(spec.hypothesis_id, code="COGNITIVE_HYPOTHESIS_ID_INVALID")
        if hid in seen_ids:
            raise CognitiveStateError("COGNITIVE_STATE_DUPLICATE_HYPOTHESIS_ID")
        seen_ids.add(hid)
        if isinstance(spec.prior_probability, bool) or not isinstance(spec.prior_probability, (int, float)) or spec.prior_probability <= 0.0:
            raise CognitiveStateError("BELIEF_UPDATE_PRIOR_INVALID")
        if isinstance(spec.stale_decay, bool) or not isinstance(spec.stale_decay, (int, float)) or not (0.0 <= spec.stale_decay <= 1.0):
            raise CognitiveStateError("BELIEF_UPDATE_STALE_DECAY_INVALID")
        if spec.time_window_ms is not None:
            if (
                len(spec.time_window_ms) != 2
                or any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in spec.time_window_ms)
                or spec.time_window_ms[1] < spec.time_window_ms[0]
            ):
                raise CognitiveStateError("BELIEF_UPDATE_TIME_WINDOW_INVALID")
        validated_specs.append(spec)

    validated_questions: list[ScoutQuestionSpec] = []
    seen_qids: set[str] = set()
    for q in scout_questions:
        if not isinstance(q, ScoutQuestionSpec):
            raise CognitiveStateError("BELIEF_UPDATE_QUESTION_TYPE_INVALID")
        qid = _validate_identifier(q.question_id, code="COGNITIVE_OPEN_QUESTION_ID_INVALID")
        if qid in seen_qids:
            raise CognitiveStateError("COGNITIVE_STATE_DUPLICATE_QUESTION_ID")
        seen_qids.add(qid)
        if isinstance(q.cost, bool) or not isinstance(q.cost, (int, float)) or q.cost <= 0.0:
            raise CognitiveStateError("BELIEF_UPDATE_QUESTION_COST_INVALID")
        validated_questions.append(q)

    resolved_scene_ref = _validate_identifier(
        scene_ref or ("scene:sha256:" + sha256(_canonical_json(dict(scene_state)).encode("utf-8")).hexdigest()[:24]),
        code="BELIEF_UPDATE_SCENE_REF_INVALID",
    )
    prior_ref = "prior:world_hypothesis_model"

    # 1. Read ONLY explicitly relevant observed facts from the fresh SceneState.
    all_paths: set[str] = set()
    for spec in validated_specs:
        all_paths.update(str(p).strip() for p in spec.expected_facts.keys() if str(p).strip())
        all_paths.update(str(p).strip() for p in spec.inferred_facts.keys() if str(p).strip())
    fog_masked_paths: set[str] = set()
    for q in validated_questions:
        q_paths = [str(p).strip() for p in q.scene_paths if str(p).strip()]
        all_paths.update(q_paths)
        pred = q.scout_goal_predicate if isinstance(q.scout_goal_predicate, Mapping) else None
        pred_path = str(pred.get("scene_path", "") or "").strip() if pred else ""
        if pred_path:
            pred_found, pred_val = _read_dotted_scene_path(scene_state, pred_path)
            if pred_found and pred_val != pred.get("expected", True):
                fog_masked_paths.update(q_paths)

    observed_facts: dict[str, Any] = {}
    for path in sorted(all_paths):
        found, value = _read_dotted_scene_path(scene_state, path)
        if not found:
            continue
        # Absence of a presence_flag (False) while its governing scout predicate is explicitly
        # observed as not yet satisfied means the region is still under fog, not confirmed absent.
        if path in fog_masked_paths and value is False:
            continue
        observed_facts[path] = deepcopy(value)

    # 2. Prune hypotheses contradicted by observed evidence and apply bounded temporal decay.
    weights: dict[str, float] = {}
    eliminated_ids: list[str] = []
    contradictions: list[CognitiveContradiction] = []
    for spec in validated_specs:
        contradicted_path = ""
        for path, expected_value in spec.expected_facts.items():
            if path in observed_facts and observed_facts[path] != expected_value:
                contradicted_path = path
                break
        if contradicted_path:
            eliminated_ids.append(spec.hypothesis_id)
            weights[spec.hypothesis_id] = 0.0
            contradictions.append(
                CognitiveContradiction(
                    contradiction_id=f"contradiction.{spec.hypothesis_id}",
                    left_ref=f"observed:{contradicted_path}",
                    right_ref=f"hypothesis:{spec.hypothesis_id}",
                    evidence_refs=(resolved_scene_ref, prior_ref),
                    status="RESOLVED",
                )
            )
            continue
        weight = float(spec.prior_probability)
        if elapsed_ms is not None and spec.time_window_ms is not None:
            min_ms, max_ms = spec.time_window_ms
            if elapsed_ms < min_ms or elapsed_ms > max_ms:
                weight *= float(spec.stale_decay)
        weights[spec.hypothesis_id] = max(0.0, weight)

    total_weight = sum(weights.values())
    posteriors: dict[str, float] = {}
    if total_weight > 0.0:
        for spec in validated_specs:
            posteriors[spec.hypothesis_id] = round(weights[spec.hypothesis_id] / total_weight, 6)
        # Re-normalize rounding residual onto the strongest surviving hypothesis so sum == 1.0.
        surviving_ids = [s.hypothesis_id for s in validated_specs if weights[s.hypothesis_id] > 0.0]
        if surviving_ids:
            top_id = max(surviving_ids, key=lambda hid: (posteriors[hid], -validated_specs.index(next(s for s in validated_specs if s.hypothesis_id == hid))))
            residual = round(1.0 - sum(posteriors.values()), 6)
            posteriors[top_id] = max(0.0, min(1.0, round(posteriors[top_id] + residual, 6)))
    else:
        for spec in validated_specs:
            posteriors[spec.hypothesis_id] = 0.0

    surviving_specs = [spec for spec in validated_specs if posteriors[spec.hypothesis_id] > 0.0]
    surviving_specs.sort(key=lambda spec: (-posteriors[spec.hypothesis_id], spec.hypothesis_id))
    leading_spec = surviving_specs[0] if surviving_specs else None
    leading_id = leading_spec.hypothesis_id if leading_spec is not None else ""
    leading_conf = posteriors[leading_id] if leading_id else 0.0
    entropy_bits = round(_shannon_entropy_bits([posteriors[s.hypothesis_id] for s in surviving_specs]), 6)

    # 3. Compute inferred marginal facts STRICTLY separate from observed facts.
    inferred_facts: dict[str, tuple[Any, float]] = {}
    if surviving_specs:
        candidate_infer_paths: set[str] = set()
        for spec in surviving_specs:
            source_map = spec.inferred_facts or spec.expected_facts
            candidate_infer_paths.update(source_map.keys())
        for path in sorted(candidate_infer_paths):
            if path in observed_facts:
                continue
            mass_by_json: dict[str, tuple[Any, float]] = {}
            for spec in surviving_specs:
                source_map = spec.inferred_facts or spec.expected_facts
                if path not in source_map:
                    continue
                val = source_map[path]
                key = _canonical_json(val)
                prev_val, prev_mass = mass_by_json.get(key, (val, 0.0))
                mass_by_json[key] = (prev_val, prev_mass + posteriors[spec.hypothesis_id])
            if mass_by_json:
                best_val, best_mass = max(mass_by_json.values(), key=lambda pair: pair[1])
                best_mass = min(1.0, round(best_mass, 6))
                if best_mass >= infer_floor:
                    inferred_facts[path] = (deepcopy(best_val), best_mass)

    # 4. Score candidate scouting questions by exact Shannon Information Gain / cost.
    information_gains: dict[str, float] = {}
    ranked_questions: list[tuple[float, float, ScoutQuestionSpec]] = []
    for q in validated_questions:
        unprobed = tuple(p for p in q.scene_paths if p not in observed_facts)
        if not unprobed or len(surviving_specs) <= 1:
            information_gains[q.question_id] = 0.0
            continue
        groups: dict[str, list[float]] = {}
        for spec in surviving_specs:
            sig = tuple(
                (p, spec.expected_facts[p] if p in spec.expected_facts else "__unspecified__")
                for p in unprobed
            )
            sig_key = _canonical_json(sig)
            groups.setdefault(sig_key, []).append(posteriors[spec.hypothesis_id])
        expected_cond_entropy = 0.0
        for group_probs in groups.values():
            group_mass = sum(group_probs)
            if group_mass > 0.0:
                cond_probs = [p / group_mass for p in group_probs]
                expected_cond_entropy += group_mass * _shannon_entropy_bits(cond_probs)
        ig = max(0.0, round(entropy_bits - expected_cond_entropy, 6))
        information_gains[q.question_id] = ig
        if ig > 0.0:
            ranked_questions.append((ig / float(q.cost), ig, q))
    ranked_questions.sort(key=lambda row: (-row[0], -row[1], row[2].question_id))

    # 5. Select recommended action kind (advisory only; execution flows through SC3/AP1/Unique Runner).
    recommended_question_id = ""
    recommended_goal_predicate: Mapping[str, Any] | None = None
    if not surviving_specs:
        action_kind = "ALL_CONTRADICTED"
    elif leading_conf >= threshold and leading_spec is not None and leading_spec.recommended_goal_predicate is not None:
        action_kind = "COMMIT_COUNTER"
        recommended_goal_predicate = deepcopy(dict(leading_spec.recommended_goal_predicate))
    elif ranked_questions:
        action_kind = "SCOUT"
        best_q = ranked_questions[0][2]
        recommended_question_id = best_q.question_id
        recommended_goal_predicate = deepcopy(dict(best_q.scout_goal_predicate))
    elif hedge_goal_predicate is not None:
        action_kind = "HEDGE"
        recommended_goal_predicate = deepcopy(dict(hedge_goal_predicate))
    elif leading_spec is not None and leading_spec.recommended_goal_predicate is not None:
        action_kind = "COMMIT_COUNTER"
        recommended_goal_predicate = deepcopy(dict(leading_spec.recommended_goal_predicate))
    else:
        action_kind = "HEDGE"

    # 6. Project strictly typed facts into CognitiveState (preserving D1 contracts).
    beliefs: list[CognitiveBelief] = []
    for path, value in observed_facts.items():
        if len(beliefs) >= MAX_BELIEFS:
            break
        beliefs.append(
            CognitiveBelief(
                belief_id=f"belief.observed.{path}",
                proposition=f"{path}={_canonical_json(value)}",
                confidence=1.0,
                supporting_evidence_refs=(resolved_scene_ref,),
                freshness="FRESH",
                source_kind="scene_state",
                source_ref=resolved_scene_ref,
            )
        )
    for path, (value, conf) in inferred_facts.items():
        if len(beliefs) >= MAX_BELIEFS:
            break
        beliefs.append(
            CognitiveBelief(
                belief_id=f"belief.inferred.{path}",
                proposition=f"{path}={_canonical_json(value)}",
                confidence=conf,
                supporting_evidence_refs=(prior_ref,),
                freshness="UNKNOWN",
                source_kind="inferred",
                source_ref=prior_ref,
            )
        )

    cog_hypotheses = tuple(
        CognitiveHypothesis(
            hypothesis_id=spec.hypothesis_id,
            proposition=spec.proposition,
            confidence=posteriors[spec.hypothesis_id],
            evidence_refs=(resolved_scene_ref, prior_ref),
        )
        for spec in surviving_specs
    )
    open_questions = tuple(
        CognitiveOpenQuestion(
            question_id=q.question_id,
            question=q.question,
            reason_code="INFORMATION_GAIN_SCOUTING",
            required_evidence_kinds=tuple(p for p in q.scene_paths if p not in observed_facts)[:MAX_REQUIRED_EVIDENCE_KINDS],
        )
        for _, _, q in ranked_questions
    )
    uncertainties: list[CognitiveUncertainty] = []
    if action_kind in {"SCOUT", "HEDGE", "ALL_CONTRADICTED"}:
        uncertainties.append(
            CognitiveUncertainty(
                uncertainty_id="uncertainty.world_hypothesis",
                subject_ref=leading_id or "world:hypotheses",
                confidence_gap=round(max(0.0, 1.0 - leading_conf), 6),
                reason_code=(
                    "ALL_HYPOTHESES_CONTRADICTED"
                    if action_kind == "ALL_CONTRADICTED"
                    else "BELIEF_BELOW_COMMIT_THRESHOLD"
                ),
                evidence_refs=(resolved_scene_ref,),
            )
        )

    next_cycle = current.cycle_id + 1
    active_investigation = (
        CognitiveActiveInvestigation(
            investigation_id=f"investigate.{recommended_question_id}",
            investigation_kind="ACTIVE_SCOUTING",
            target_ref=recommended_question_id,
            opened_cycle_id=next_cycle,
            status="ACTIVE",
        )
        if action_kind == "SCOUT" and recommended_question_id
        else None
    )

    merged_evidence = tuple(
        dict.fromkeys((*current.evidence_refs, resolved_scene_ref, prior_ref))
    )[:MAX_EVIDENCE_REFS]
    coverage = round(len(observed_facts) / max(1, len(all_paths)), 6)
    evolved = evolve_cognitive_state(
        current,
        cycle_id=next_cycle,
        beliefs=beliefs,
        evidence_refs=merged_evidence,
        hypotheses=cog_hypotheses,
        open_questions=open_questions,
        uncertainties=uncertainties,
        contradictions=contradictions[:MAX_CONTRADICTIONS],
        active_investigation=active_investigation,
        confidence_summary=CognitiveConfidenceSummary(
            overall_confidence=leading_conf,
            evidence_coverage=coverage,
            uncertainty_count=len(uncertainties),
            contradiction_count=0,
        ),
        now_ms=now_ms,
    )

    return BeliefUpdateResult(
        cognitive_state=evolved,
        posteriors=posteriors,
        eliminated_ids=tuple(eliminated_ids),
        leading_hypothesis_id=leading_id,
        leading_confidence=leading_conf,
        entropy_bits=entropy_bits,
        recommended_action_kind=action_kind,
        recommended_question_id=recommended_question_id,
        recommended_goal_predicate=recommended_goal_predicate,
        information_gains=information_gains,
        observed_facts=observed_facts,
        inferred_facts=inferred_facts,
        execution_authority=False,
    )


__all__ = [
    "COGNITIVE_STATE_SCHEMA",
    "COGNITIVE_STATE_CONTRACT",
    "COGNITIVE_STATE_DURABLE",
    "COGNITIVE_STATE_EXECUTION_AUTHORITY",
    "COGNITIVE_STATE_SCHEDULER_PRESENT",
    "COGNITIVE_STATE_MODEL_REASONING_PRESENT",
    "COGNITIVE_STATE_EXTERNAL_ADVICE_PRESENT",
    "COGNITIVE_BUDGET_ENFORCEMENT_PRESENT",
    "MAX_EVIDENCE_REFS",
    "MAX_BELIEFS",
    "MAX_HYPOTHESES",
    "MAX_OPEN_QUESTIONS",
    "MAX_CAPABILITY_CANDIDATES",
    "MAX_PLAN_CANDIDATES",
    "MAX_REJECTED_CANDIDATES",
    "MAX_UNCERTAINTIES",
    "MAX_CONTRADICTIONS",
    "CognitiveStateError",
    "CognitiveBelief",
    "CognitiveHypothesis",
    "CognitiveOpenQuestion",
    "CognitiveCandidateRef",
    "CognitiveRejectedCandidateRef",
    "CognitiveUncertainty",
    "CognitiveContradiction",
    "CognitiveActiveInvestigation",
    "CognitiveConfidenceSummary",
    "CognitiveBudgetSnapshot",
    "CognitiveState",
    "CognitiveStateStore",
    "WorldHypothesisSpec",
    "ScoutQuestionSpec",
    "BeliefUpdateResult",
    "create_cognitive_state",
    "evolve_cognitive_state",
    "validate_cognitive_state",
    "update_belief_state",
]
