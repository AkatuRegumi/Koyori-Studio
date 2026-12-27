from __future__ import annotations

"""GT1 product-level Guided Teaching session envelope.

TeachingSession is a typed state/provenance envelope only.  It links an existing
Goal/CognitiveState to public, reviewable evidence references, attempts,
diagnoses, human corrections and verification references.  It intentionally has
no Capture, model/provider, Blueprint mutation, RuntimePlan, Runner, MCP/plugin,
shell or input-dispatch authority.

GT1 is process-local on purpose.  Resident restart never resumes a teaching
operation or execution path.  Durable continuation, if later required, must be a
separate explicit product delta rather than being hidden in this foundation.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence


TEACHING_SESSION_SCHEMA = "teaching_session_v0_1"
TEACHING_SESSION_CONTRACT = (
    "product_level_structured_guided_teaching_session_goal_cognitive_evidence_reference_"
    "attempt_diagnosis_human_correction_verification_provenance_public_facts_only_"
    "process_local_no_chain_of_thought_no_capture_no_model_or_provider_invocation_no_blueprint_"
    "mutation_no_runtimeplan_no_runner_no_input_no_shell_no_mcp_or_plugin_execution_no_learning_"
    "promotion_authority_v0_1"
)
TEACHING_SESSION_ATTEMPT_SCHEMA = "teaching_session_attempt_v0_1"
TEACHING_SESSION_DIAGNOSIS_SCHEMA = "teaching_session_diagnosis_v0_1"
TEACHING_SESSION_CORRECTION_SCHEMA = "teaching_session_human_correction_v0_1"
TEACHING_SESSION_TRANSITION_SCHEMA = "teaching_session_transition_v0_1"

STATE_CREATED = "CREATED"
STATE_ACTIVE = "ACTIVE"
STATE_AWAITING_EVIDENCE = "AWAITING_EVIDENCE"
STATE_DIAGNOSING = "DIAGNOSING"
STATE_AWAITING_CORRECTION = "AWAITING_CORRECTION"
STATE_VERIFYING = "VERIFYING"
STATE_COMPLETED = "COMPLETED"
STATE_CANCELLED = "CANCELLED"

TEACHING_SESSION_STATES = frozenset(
    {
        STATE_CREATED,
        STATE_ACTIVE,
        STATE_AWAITING_EVIDENCE,
        STATE_DIAGNOSING,
        STATE_AWAITING_CORRECTION,
        STATE_VERIFYING,
        STATE_COMPLETED,
        STATE_CANCELLED,
    }
)
TERMINAL_STATES = frozenset({STATE_COMPLETED, STATE_CANCELLED})

OUTCOME_NONE = ""
OUTCOME_LEARNED = "learned"
OUTCOME_UNRESOLVED = "unresolved"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_COMPLETED_WITHOUT_LEARNING = "completed_without_learning"
FINAL_OUTCOMES = frozenset(
    {
        OUTCOME_LEARNED,
        OUTCOME_UNRESOLVED,
        OUTCOME_CANCELLED,
        OUTCOME_COMPLETED_WITHOUT_LEARNING,
    }
)
NON_CANCEL_FINAL_OUTCOMES = frozenset(
    {OUTCOME_LEARNED, OUTCOME_UNRESOLVED, OUTCOME_COMPLETED_WITHOUT_LEARNING}
)

ATTEMPT_OBSERVATION = "observation_attempt"
ATTEMPT_ACTION = "action_attempt"
ATTEMPT_KINDS = frozenset({ATTEMPT_OBSERVATION, ATTEMPT_ACTION})
ATTEMPT_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "INCONCLUSIVE", "CANCELLED"})

FAILURE_KINDS = frozenset(
    {
        "observation_miss",
        "grounding_mismatch",
        "target_localization_uncertainty",
        "action_realization_missing",
        "output_dispatch_failed",
        "action_parameter_or_timing_invalid",
        "postcondition_not_observed",
        "environment_changed",
        "unknown",
    }
)

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    STATE_CREATED: frozenset({STATE_ACTIVE, STATE_CANCELLED}),
    STATE_ACTIVE: frozenset(
        {
            STATE_AWAITING_EVIDENCE,
            STATE_DIAGNOSING,
            STATE_VERIFYING,
            STATE_COMPLETED,
            STATE_CANCELLED,
        }
    ),
    STATE_AWAITING_EVIDENCE: frozenset({STATE_ACTIVE, STATE_DIAGNOSING, STATE_CANCELLED}),
    STATE_DIAGNOSING: frozenset(
        {STATE_ACTIVE, STATE_AWAITING_CORRECTION, STATE_VERIFYING, STATE_CANCELLED}
    ),
    STATE_AWAITING_CORRECTION: frozenset({STATE_ACTIVE, STATE_VERIFYING, STATE_CANCELLED}),
    STATE_VERIFYING: frozenset(
        {STATE_ACTIVE, STATE_AWAITING_CORRECTION, STATE_COMPLETED, STATE_CANCELLED}
    ),
    STATE_COMPLETED: frozenset(),
    STATE_CANCELLED: frozenset(),
}

MAX_IDENTIFIER_CHARS = 1024
MAX_SUMMARY_CHARS = 2000
MAX_REFERENCE_EVIDENCE = 256
MAX_ATTEMPTS = 256
MAX_DIAGNOSES = 256
MAX_CORRECTIONS = 256
MAX_VERIFICATION_REFS = 256
MAX_TRANSITIONS = 512
MAX_REFS_PER_ITEM = 64
MAX_SESSIONS = 128

NowMs = Callable[[], int]


class TeachingSessionError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str, allow_empty: bool = False) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_IDENTIFIER_CHARS or any(ord(ch) < 32 for ch in text):
        raise TeachingSessionError(code)
    return text


def _summary(value: Any, *, code: str, allow_empty: bool = True) -> str:
    text = _stable_text(value)
    if not text and allow_empty:
        return ""
    if not text or len(text) > MAX_SUMMARY_CHARS or any(ord(ch) < 9 for ch in text):
        raise TeachingSessionError(code)
    return text


def _refs(values: Sequence[Any] | None, *, code: str, limit: int) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TeachingSessionError(code)
    if len(values) > limit:
        raise TeachingSessionError(f"{code}_LIMIT")
    result: list[str] = []
    for raw in values:
        ref = _identifier(raw, code=code)
        if ref not in result:
            result.append(ref)
    return tuple(result)


def _append_unique(existing: Sequence[str], incoming: Sequence[str], *, limit: int, code: str) -> tuple[str, ...]:
    result = list(existing)
    for item in incoming:
        if item not in result:
            result.append(item)
    if len(result) > limit:
        raise TeachingSessionError(f"{code}_LIMIT")
    return tuple(result)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _semantic_hash(payload: Mapping[str, Any]) -> str:
    canonical = {
        key: value
        for key, value in payload.items()
        if key not in {"session_revision", "updated_at_ms", "content_hash"}
    }
    return "sha256:" + sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class TeachingSessionAttempt:
    attempt_id: str
    attempt_kind: str
    outcome: str
    subject_ref: str = ""
    result_ref: str = ""
    evidence_refs: tuple[str, ...] = ()
    reason_code: str = ""
    recorded_at_ms: int = 0

    def __post_init__(self) -> None:
        _identifier(self.attempt_id, code="GT1_ATTEMPT_ID_INVALID")
        if self.attempt_kind not in ATTEMPT_KINDS:
            raise TeachingSessionError("GT1_ATTEMPT_KIND_UNSUPPORTED")
        if self.outcome not in ATTEMPT_OUTCOMES:
            raise TeachingSessionError("GT1_ATTEMPT_OUTCOME_UNSUPPORTED")
        _identifier(self.subject_ref, code="GT1_ATTEMPT_SUBJECT_REF_INVALID", allow_empty=True)
        _identifier(self.result_ref, code="GT1_ATTEMPT_RESULT_REF_INVALID", allow_empty=True)
        _refs(self.evidence_refs, code="GT1_ATTEMPT_EVIDENCE_REF_INVALID", limit=MAX_REFS_PER_ITEM)
        _identifier(self.reason_code, code="GT1_ATTEMPT_REASON_CODE_INVALID", allow_empty=True)
        if isinstance(self.recorded_at_ms, bool) or int(self.recorded_at_ms) < 0:
            raise TeachingSessionError("GT1_ATTEMPT_RECORDED_AT_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TEACHING_SESSION_ATTEMPT_SCHEMA,
            "attempt_id": self.attempt_id,
            "attempt_kind": self.attempt_kind,
            "outcome": self.outcome,
            "subject_ref": self.subject_ref,
            "result_ref": self.result_ref,
            "evidence_refs": list(self.evidence_refs),
            "reason_code": self.reason_code,
            "recorded_at_ms": int(self.recorded_at_ms),
        }


@dataclass(frozen=True, slots=True)
class TeachingSessionDiagnosis:
    diagnosis_id: str
    attempt_ref: str
    failure_kind: str
    reason_code: str
    evidence_refs: tuple[str, ...] = ()
    summary: str = ""
    recorded_at_ms: int = 0

    def __post_init__(self) -> None:
        _identifier(self.diagnosis_id, code="GT1_DIAGNOSIS_ID_INVALID")
        _identifier(self.attempt_ref, code="GT1_DIAGNOSIS_ATTEMPT_REF_INVALID")
        if self.failure_kind not in FAILURE_KINDS:
            raise TeachingSessionError("GT1_DIAGNOSIS_FAILURE_KIND_UNSUPPORTED")
        _identifier(self.reason_code, code="GT1_DIAGNOSIS_REASON_CODE_INVALID")
        _refs(self.evidence_refs, code="GT1_DIAGNOSIS_EVIDENCE_REF_INVALID", limit=MAX_REFS_PER_ITEM)
        _summary(self.summary, code="GT1_DIAGNOSIS_SUMMARY_INVALID", allow_empty=True)
        if isinstance(self.recorded_at_ms, bool) or int(self.recorded_at_ms) < 0:
            raise TeachingSessionError("GT1_DIAGNOSIS_RECORDED_AT_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TEACHING_SESSION_DIAGNOSIS_SCHEMA,
            "diagnosis_id": self.diagnosis_id,
            "attempt_ref": self.attempt_ref,
            "failure_kind": self.failure_kind,
            "reason_code": self.reason_code,
            "evidence_refs": list(self.evidence_refs),
            "summary": self.summary,
            "recorded_at_ms": int(self.recorded_at_ms),
            "public_structured_fact": True,
            "private_chain_of_thought": False,
        }


@dataclass(frozen=True, slots=True)
class TeachingSessionHumanCorrection:
    correction_id: str
    correction_kind: str
    subject_ref: str
    evidence_refs: tuple[str, ...] = ()
    summary: str = ""
    recorded_at_ms: int = 0

    def __post_init__(self) -> None:
        _identifier(self.correction_id, code="GT1_CORRECTION_ID_INVALID")
        _identifier(self.correction_kind, code="GT1_CORRECTION_KIND_INVALID")
        _identifier(self.subject_ref, code="GT1_CORRECTION_SUBJECT_REF_INVALID")
        _refs(self.evidence_refs, code="GT1_CORRECTION_EVIDENCE_REF_INVALID", limit=MAX_REFS_PER_ITEM)
        _summary(self.summary, code="GT1_CORRECTION_SUMMARY_INVALID", allow_empty=True)
        if isinstance(self.recorded_at_ms, bool) or int(self.recorded_at_ms) < 0:
            raise TeachingSessionError("GT1_CORRECTION_RECORDED_AT_INVALID")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TEACHING_SESSION_CORRECTION_SCHEMA,
            "correction_id": self.correction_id,
            "correction_kind": self.correction_kind,
            "subject_ref": self.subject_ref,
            "evidence_refs": list(self.evidence_refs),
            "summary": self.summary,
            "recorded_at_ms": int(self.recorded_at_ms),
            "human_confirmed": True,
            "semantic_truth_promotion_authority": False,
        }


@dataclass(frozen=True, slots=True)
class TeachingSessionTransition:
    sequence: int
    from_state: str
    to_state: str
    reason_code: str
    recorded_at_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TEACHING_SESSION_TRANSITION_SCHEMA,
            "sequence": int(self.sequence),
            "from_state": self.from_state,
            "to_state": self.to_state,
            "reason_code": self.reason_code,
            "recorded_at_ms": int(self.recorded_at_ms),
        }


@dataclass(frozen=True, slots=True)
class TeachingSession:
    session_id: str
    session_revision: int
    state: str
    goal_ref: str
    cognitive_state_ref: str
    teaching_subject: str
    reference_evidence_refs: tuple[str, ...]
    attempts: tuple[TeachingSessionAttempt, ...]
    diagnoses: tuple[TeachingSessionDiagnosis, ...]
    human_corrections: tuple[TeachingSessionHumanCorrection, ...]
    verification_refs: tuple[str, ...]
    transitions: tuple[TeachingSessionTransition, ...]
    outcome: str
    outcome_reason_code: str
    created_at_ms: int
    updated_at_ms: int
    terminal_at_ms: int
    content_hash: str = ""
    schema: str = TEACHING_SESSION_SCHEMA
    contract: str = TEACHING_SESSION_CONTRACT

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": self.schema,
            "contract": self.contract,
            "session_id": self.session_id,
            "session_revision": int(self.session_revision),
            "state": self.state,
            "goal_ref": self.goal_ref,
            "cognitive_state_ref": self.cognitive_state_ref,
            "teaching_subject": self.teaching_subject,
            "reference_evidence_refs": list(self.reference_evidence_refs),
            "attempts": [item.to_dict() for item in self.attempts],
            "diagnoses": [item.to_dict() for item in self.diagnoses],
            "human_corrections": [item.to_dict() for item in self.human_corrections],
            "verification_refs": list(self.verification_refs),
            "transitions": [item.to_dict() for item in self.transitions],
            "outcome": self.outcome,
            "outcome_reason_code": self.outcome_reason_code,
            "created_at_ms": int(self.created_at_ms),
            "updated_at_ms": int(self.updated_at_ms),
            "terminal_at_ms": int(self.terminal_at_ms),
            "terminal": self.terminal,
            "content_hash": self.content_hash,
            "process_local": True,
            "durable": False,
            "public_structured_facts_only": True,
            "private_chain_of_thought_persisted": False,
            "capture_authority": False,
            "model_provider_invocation_authority": False,
            "blueprint_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "learning_promotion_authority": False,
        }
        return payload


def _with_hash(session: TeachingSession) -> TeachingSession:
    payload = session.to_dict()
    payload["content_hash"] = ""
    return replace(session, content_hash=_semantic_hash(payload))


class TeachingSessionService:
    """Host-owned, process-local GT1 session registry with one active session.

    The service only records/references public structured facts.  It never calls
    any execution, perception, model, training or mutation service.  References
    are intentionally opaque so canonical Goal/CognitiveState/Evidence/Receipt
    authorities remain the source of truth for their own payloads.
    """

    def __init__(self, *, now_ms: NowMs | None = None, max_sessions: int = MAX_SESSIONS) -> None:
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._max_sessions = max(1, min(int(max_sessions), MAX_SESSIONS))
        self._lock = threading.RLock()
        self._sessions: dict[str, TeachingSession] = {}
        self._order: list[str] = []
        self._active_session_id = ""

    def _current(self, session_id: str) -> TeachingSession:
        normalized = _identifier(session_id, code="GT1_SESSION_ID_INVALID")
        session = self._sessions.get(normalized)
        if session is None:
            raise TeachingSessionError("GT1_SESSION_NOT_FOUND")
        return session

    def _commit(self, current: TeachingSession, **changes: Any) -> TeachingSession:
        now = int(self._now_ms())
        if now < 0:
            raise TeachingSessionError("GT1_CLOCK_INVALID")
        updated = replace(
            current,
            session_revision=current.session_revision + 1,
            updated_at_ms=max(now, current.updated_at_ms),
            **changes,
        )
        updated = _with_hash(updated)
        self._sessions[updated.session_id] = updated
        if updated.terminal and self._active_session_id == updated.session_id:
            self._active_session_id = ""
        return updated

    @staticmethod
    def _ensure_mutable(session: TeachingSession) -> None:
        if session.terminal:
            raise TeachingSessionError("GT1_SESSION_TERMINAL")

    @staticmethod
    def _ensure_expected_revision(session: TeachingSession, expected_revision: int | None) -> None:
        if expected_revision is None:
            return
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise TeachingSessionError("GT1_EXPECTED_REVISION_INVALID")
        if session.session_revision != expected_revision:
            raise TeachingSessionError(
                f"GT1_SESSION_REVISION_CONFLICT:expected={expected_revision}:observed={session.session_revision}"
            )

    def start(
        self,
        *,
        goal_ref: str,
        cognitive_state_ref: str = "",
        teaching_subject: str = "",
        reference_evidence_refs: Sequence[str] = (),
        session_id: str = "",
    ) -> dict[str, Any]:
        goal = _identifier(goal_ref, code="GT1_GOAL_REF_REQUIRED")
        cognitive = _identifier(
            cognitive_state_ref, code="GT1_COGNITIVE_STATE_REF_INVALID", allow_empty=True
        )
        subject = _summary(teaching_subject, code="GT1_TEACHING_SUBJECT_INVALID", allow_empty=True)
        refs = _refs(
            reference_evidence_refs,
            code="GT1_REFERENCE_EVIDENCE_REF_INVALID",
            limit=MAX_REFERENCE_EVIDENCE,
        )
        with self._lock:
            if self._active_session_id:
                active = self._sessions.get(self._active_session_id)
                if active is not None and not active.terminal:
                    raise TeachingSessionError("GT1_ACTIVE_SESSION_EXISTS")
            identifier = _identifier(
                session_id or f"teaching.{uuid.uuid4().hex}", code="GT1_SESSION_ID_INVALID"
            )
            if identifier in self._sessions:
                raise TeachingSessionError("GT1_SESSION_ID_CONFLICT")
            now = int(self._now_ms())
            if now < 0:
                raise TeachingSessionError("GT1_CLOCK_INVALID")
            transition = TeachingSessionTransition(
                sequence=0,
                from_state=STATE_CREATED,
                to_state=STATE_ACTIVE,
                reason_code="explicit_start",
                recorded_at_ms=now,
            )
            session = TeachingSession(
                session_id=identifier,
                session_revision=0,
                state=STATE_ACTIVE,
                goal_ref=goal,
                cognitive_state_ref=cognitive,
                teaching_subject=subject,
                reference_evidence_refs=refs,
                attempts=(),
                diagnoses=(),
                human_corrections=(),
                verification_refs=(),
                transitions=(transition,),
                outcome=OUTCOME_NONE,
                outcome_reason_code="",
                created_at_ms=now,
                updated_at_ms=now,
                terminal_at_ms=0,
            )
            session = _with_hash(session)
            self._sessions[identifier] = session
            self._order.append(identifier)
            self._active_session_id = identifier
            while len(self._order) > self._max_sessions:
                evict_id = self._order[0]
                evict = self._sessions.get(evict_id)
                if evict is not None and not evict.terminal:
                    break
                self._order.pop(0)
                self._sessions.pop(evict_id, None)
            return session.to_dict()

    def snapshot(self, *, session_id: str = "") -> dict[str, Any]:
        with self._lock:
            target = _stable_text(session_id) or self._active_session_id
            if not target:
                return {
                    "schema": TEACHING_SESSION_SCHEMA,
                    "contract": TEACHING_SESSION_CONTRACT,
                    "found": False,
                    "active_session_id": "",
                    "process_local": True,
                    "durable": False,
                    "execution_authority": False,
                }
            session = self._sessions.get(target)
            if session is None:
                return {
                    "schema": TEACHING_SESSION_SCHEMA,
                    "contract": TEACHING_SESSION_CONTRACT,
                    "found": False,
                    "active_session_id": self._active_session_id,
                    "process_local": True,
                    "durable": False,
                    "execution_authority": False,
                }
            return {
                "schema": TEACHING_SESSION_SCHEMA,
                "contract": TEACHING_SESSION_CONTRACT,
                "found": True,
                "active_session_id": self._active_session_id,
                "session": deepcopy(session.to_dict()),
                "process_local": True,
                "durable": False,
                "execution_authority": False,
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            active = self._sessions.get(self._active_session_id) if self._active_session_id else None
            return {
                "schema": TEACHING_SESSION_SCHEMA,
                "contract": TEACHING_SESSION_CONTRACT,
                "available": True,
                "active_session_id": self._active_session_id,
                "active_state": active.state if active is not None else "",
                "session_count": len(self._sessions),
                "process_local": True,
                "durable": False,
                "automatic_restart_resume": False,
                "public_structured_facts_only": True,
                "private_chain_of_thought_persisted": False,
                "capture_authority": False,
                "model_provider_invocation_authority": False,
                "blueprint_mutation_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_authority": False,
                "shell_authority": False,
                "mcp_plugin_execution_authority": False,
                "learning_promotion_authority": False,
            }

    def transition(
        self,
        *,
        session_id: str,
        to_state: str,
        reason_code: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        target = _identifier(to_state, code="GT1_TARGET_STATE_INVALID")
        reason = _identifier(reason_code, code="GT1_TRANSITION_REASON_REQUIRED")
        if target not in TEACHING_SESSION_STATES or target == STATE_CREATED:
            raise TeachingSessionError("GT1_TARGET_STATE_UNSUPPORTED")
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if target == current.state:
                return current.to_dict()
            if target not in _ALLOWED_TRANSITIONS[current.state]:
                raise TeachingSessionError(f"GT1_STATE_TRANSITION_INVALID:{current.state}->{target}")
            if target == STATE_CANCELLED:
                return self._cancel_locked(current, reason_code=reason).to_dict()
            if target == STATE_COMPLETED:
                raise TeachingSessionError("GT1_COMPLETED_REQUIRES_FINALIZE")
            now = int(self._now_ms())
            transition = TeachingSessionTransition(
                sequence=len(current.transitions),
                from_state=current.state,
                to_state=target,
                reason_code=reason,
                recorded_at_ms=now,
            )
            transitions = current.transitions + (transition,)
            if len(transitions) > MAX_TRANSITIONS:
                raise TeachingSessionError("GT1_TRANSITION_LIMIT")
            return self._commit(current, state=target, transitions=transitions).to_dict()

    def append_reference_evidence(
        self,
        *,
        session_id: str,
        evidence_refs: Sequence[str],
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        incoming = _refs(evidence_refs, code="GT1_REFERENCE_EVIDENCE_REF_INVALID", limit=MAX_REFERENCE_EVIDENCE)
        if not incoming:
            raise TeachingSessionError("GT1_REFERENCE_EVIDENCE_REQUIRED")
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            merged = _append_unique(
                current.reference_evidence_refs,
                incoming,
                limit=MAX_REFERENCE_EVIDENCE,
                code="GT1_REFERENCE_EVIDENCE",
            )
            if merged == current.reference_evidence_refs:
                return current.to_dict()
            return self._commit(current, reference_evidence_refs=merged).to_dict()

    def record_attempt(
        self,
        *,
        session_id: str,
        attempt_kind: str,
        outcome: str,
        subject_ref: str = "",
        result_ref: str = "",
        evidence_refs: Sequence[str] = (),
        reason_code: str = "",
        attempt_id: str = "",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if len(current.attempts) >= MAX_ATTEMPTS:
                raise TeachingSessionError("GT1_ATTEMPT_LIMIT")
            payload_for_id = {
                "session_id": current.session_id,
                "sequence": len(current.attempts),
                "attempt_kind": attempt_kind,
                "outcome": outcome,
                "subject_ref": subject_ref,
                "result_ref": result_ref,
                "evidence_refs": list(evidence_refs),
                "reason_code": reason_code,
            }
            identifier = _identifier(
                attempt_id or _stable_id("teaching-attempt", payload_for_id),
                code="GT1_ATTEMPT_ID_INVALID",
            )
            if any(item.attempt_id == identifier for item in current.attempts):
                raise TeachingSessionError("GT1_ATTEMPT_ID_CONFLICT")
            attempt = TeachingSessionAttempt(
                attempt_id=identifier,
                attempt_kind=str(attempt_kind),
                outcome=str(outcome),
                subject_ref=_stable_text(subject_ref),
                result_ref=_stable_text(result_ref),
                evidence_refs=_refs(evidence_refs, code="GT1_ATTEMPT_EVIDENCE_REF_INVALID", limit=MAX_REFS_PER_ITEM),
                reason_code=_stable_text(reason_code),
                recorded_at_ms=int(self._now_ms()),
            )
            return self._commit(current, attempts=current.attempts + (attempt,)).to_dict()

    def record_diagnosis(
        self,
        *,
        session_id: str,
        attempt_ref: str,
        failure_kind: str,
        reason_code: str,
        evidence_refs: Sequence[str] = (),
        summary: str = "",
        diagnosis_id: str = "",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if current.state != STATE_DIAGNOSING:
                raise TeachingSessionError("GT1_DIAGNOSIS_REQUIRES_DIAGNOSING_STATE")
            if len(current.diagnoses) >= MAX_DIAGNOSES:
                raise TeachingSessionError("GT1_DIAGNOSIS_LIMIT")
            attempt = _identifier(attempt_ref, code="GT1_DIAGNOSIS_ATTEMPT_REF_INVALID")
            if not any(item.attempt_id == attempt or item.result_ref == attempt for item in current.attempts):
                raise TeachingSessionError("GT1_DIAGNOSIS_ATTEMPT_REF_UNKNOWN")
            payload_for_id = {
                "session_id": current.session_id,
                "sequence": len(current.diagnoses),
                "attempt_ref": attempt,
                "failure_kind": failure_kind,
                "reason_code": reason_code,
            }
            identifier = _identifier(
                diagnosis_id or _stable_id("teaching-diagnosis", payload_for_id),
                code="GT1_DIAGNOSIS_ID_INVALID",
            )
            if any(item.diagnosis_id == identifier for item in current.diagnoses):
                raise TeachingSessionError("GT1_DIAGNOSIS_ID_CONFLICT")
            diagnosis = TeachingSessionDiagnosis(
                diagnosis_id=identifier,
                attempt_ref=attempt,
                failure_kind=str(failure_kind),
                reason_code=str(reason_code),
                evidence_refs=_refs(
                    evidence_refs,
                    code="GT1_DIAGNOSIS_EVIDENCE_REF_INVALID",
                    limit=MAX_REFS_PER_ITEM,
                ),
                summary=_summary(summary, code="GT1_DIAGNOSIS_SUMMARY_INVALID", allow_empty=True),
                recorded_at_ms=int(self._now_ms()),
            )
            return self._commit(current, diagnoses=current.diagnoses + (diagnosis,)).to_dict()

    def record_human_correction(
        self,
        *,
        session_id: str,
        correction_kind: str,
        subject_ref: str,
        evidence_refs: Sequence[str] = (),
        summary: str = "",
        correction_id: str = "",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if current.state != STATE_AWAITING_CORRECTION:
                raise TeachingSessionError("GT1_CORRECTION_REQUIRES_AWAITING_CORRECTION_STATE")
            if len(current.human_corrections) >= MAX_CORRECTIONS:
                raise TeachingSessionError("GT1_CORRECTION_LIMIT")
            payload_for_id = {
                "session_id": current.session_id,
                "sequence": len(current.human_corrections),
                "correction_kind": correction_kind,
                "subject_ref": subject_ref,
            }
            identifier = _identifier(
                correction_id or _stable_id("teaching-correction", payload_for_id),
                code="GT1_CORRECTION_ID_INVALID",
            )
            if any(item.correction_id == identifier for item in current.human_corrections):
                raise TeachingSessionError("GT1_CORRECTION_ID_CONFLICT")
            correction = TeachingSessionHumanCorrection(
                correction_id=identifier,
                correction_kind=_identifier(correction_kind, code="GT1_CORRECTION_KIND_INVALID"),
                subject_ref=_identifier(subject_ref, code="GT1_CORRECTION_SUBJECT_REF_INVALID"),
                evidence_refs=_refs(
                    evidence_refs,
                    code="GT1_CORRECTION_EVIDENCE_REF_INVALID",
                    limit=MAX_REFS_PER_ITEM,
                ),
                summary=_summary(summary, code="GT1_CORRECTION_SUMMARY_INVALID", allow_empty=True),
                recorded_at_ms=int(self._now_ms()),
            )
            return self._commit(
                current, human_corrections=current.human_corrections + (correction,)
            ).to_dict()

    def record_verification_reference(
        self,
        *,
        session_id: str,
        verification_ref: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        verification = _identifier(verification_ref, code="GT1_VERIFICATION_REF_INVALID")
        with self._lock:
            current = self._current(session_id)
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if current.state != STATE_VERIFYING:
                raise TeachingSessionError("GT1_VERIFICATION_REQUIRES_VERIFYING_STATE")
            merged = _append_unique(
                current.verification_refs,
                (verification,),
                limit=MAX_VERIFICATION_REFS,
                code="GT1_VERIFICATION_REF",
            )
            if merged == current.verification_refs:
                return current.to_dict()
            return self._commit(current, verification_refs=merged).to_dict()

    def _cancel_locked(self, current: TeachingSession, *, reason_code: str) -> TeachingSession:
        if current.state == STATE_CANCELLED and current.outcome == OUTCOME_CANCELLED:
            return current
        if current.state == STATE_COMPLETED:
            raise TeachingSessionError("GT1_COMPLETED_SESSION_CANNOT_CANCEL")
        now = int(self._now_ms())
        transition = TeachingSessionTransition(
            sequence=len(current.transitions),
            from_state=current.state,
            to_state=STATE_CANCELLED,
            reason_code=reason_code,
            recorded_at_ms=now,
        )
        return self._commit(
            current,
            state=STATE_CANCELLED,
            transitions=current.transitions + (transition,),
            outcome=OUTCOME_CANCELLED,
            outcome_reason_code=reason_code,
            terminal_at_ms=now,
        )

    def cancel(
        self,
        *,
        session_id: str,
        reason_code: str = "explicit_cancel",
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        reason = _identifier(reason_code, code="GT1_CANCEL_REASON_INVALID")
        with self._lock:
            current = self._current(session_id)
            if current.state == STATE_CANCELLED:
                return current.to_dict()
            self._ensure_expected_revision(current, expected_revision)
            return self._cancel_locked(current, reason_code=reason).to_dict()

    def finalize(
        self,
        *,
        session_id: str,
        outcome: str,
        reason_code: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        final_outcome = _identifier(outcome, code="GT1_OUTCOME_INVALID")
        if final_outcome not in NON_CANCEL_FINAL_OUTCOMES:
            raise TeachingSessionError("GT1_OUTCOME_UNSUPPORTED")
        reason = _identifier(reason_code, code="GT1_FINALIZE_REASON_REQUIRED")
        with self._lock:
            current = self._current(session_id)
            if current.state == STATE_COMPLETED:
                if current.outcome == final_outcome and current.outcome_reason_code == reason:
                    return current.to_dict()
                raise TeachingSessionError("GT1_SESSION_ALREADY_FINALIZED")
            self._ensure_mutable(current)
            self._ensure_expected_revision(current, expected_revision)
            if STATE_COMPLETED not in _ALLOWED_TRANSITIONS[current.state]:
                raise TeachingSessionError(f"GT1_FINALIZE_FROM_STATE_INVALID:{current.state}")
            if final_outcome == OUTCOME_LEARNED and not current.verification_refs:
                raise TeachingSessionError("GT1_LEARNED_OUTCOME_REQUIRES_VERIFICATION_REF")
            now = int(self._now_ms())
            transition = TeachingSessionTransition(
                sequence=len(current.transitions),
                from_state=current.state,
                to_state=STATE_COMPLETED,
                reason_code=reason,
                recorded_at_ms=now,
            )
            completed = self._commit(
                current,
                state=STATE_COMPLETED,
                transitions=current.transitions + (transition,),
                outcome=final_outcome,
                outcome_reason_code=reason,
                terminal_at_ms=now,
            )
            return completed.to_dict()


__all__ = [
    "ATTEMPT_ACTION",
    "ATTEMPT_OBSERVATION",
    "ATTEMPT_OUTCOMES",
    "FAILURE_KINDS",
    "OUTCOME_CANCELLED",
    "OUTCOME_COMPLETED_WITHOUT_LEARNING",
    "OUTCOME_LEARNED",
    "OUTCOME_UNRESOLVED",
    "STATE_ACTIVE",
    "STATE_AWAITING_CORRECTION",
    "STATE_AWAITING_EVIDENCE",
    "STATE_CANCELLED",
    "STATE_COMPLETED",
    "STATE_CREATED",
    "STATE_DIAGNOSING",
    "STATE_VERIFYING",
    "TEACHING_SESSION_CONTRACT",
    "TEACHING_SESSION_SCHEMA",
    "TeachingSession",
    "TeachingSessionAttempt",
    "TeachingSessionDiagnosis",
    "TeachingSessionError",
    "TeachingSessionHumanCorrection",
    "TeachingSessionService",
    "TeachingSessionTransition",
]
