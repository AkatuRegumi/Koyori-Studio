from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from automation_studio.intent_arbiter import ActiveIntent, normalize_active_intent

ACTIVE_GOAL_LIFECYCLE_OP = "active_goal_lifecycle"
ACTIVE_GOAL_SCHEMA_V1 = "active_goal_v0_1"
ACTIVE_GOAL_SCHEMA = "active_goal_v0_2"
GOAL_RESULT_FEEDBACK_SCHEMA = "goal_result_feedback_v0_1"
ACTIVE_GOAL_LIFECYCLE_RESULT_SCHEMA = "active_goal_lifecycle_result_v0_1"
ACTIVE_GOAL_LIFECYCLE_CONTRACT = "reactive_active_goal_lifecycle_and_result_feedback_v0_1"

GOAL_STATE_ACTIVE = "ACTIVE"
GOAL_STATE_RESOLVED = "RESOLVED"
GOAL_STATE_FAILED = "FAILED"
GOAL_STATE_CANCELLED = "CANCELLED"
TERMINAL_GOAL_STATES = frozenset({GOAL_STATE_RESOLVED, GOAL_STATE_FAILED, GOAL_STATE_CANCELLED})


@dataclass(frozen=True)
class ActiveGoal:
    goal_id: str
    intent_id: str
    candidate_id: str
    intent_kind: str
    state: str = GOAL_STATE_ACTIVE
    priority: int = 0
    utility: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    source_evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    dedupe_key: str = ""
    created_at_ms: int = 0
    updated_at_ms: int = 0
    terminal_reason: str = ""
    result_id: str = ""
    attempt_count: int = 0
    interruptible: bool = True
    semantic_kind: str = ""
    target_ref: dict[str, Any] = field(default_factory=dict)
    scene_identity: dict[str, Any] = field(default_factory=dict)
    observed_at_ms: int = 0
    deadline_at_monotonic_ms: int = 0
    confidence: float = 0.0
    retention_policy: str = "persistent_until_terminal"
    arbitration_revision: str = ""
    schema_version: str = ACTIVE_GOAL_SCHEMA

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL_GOAL_STATES

    @property
    def stable_key(self) -> str:
        return str(self.dedupe_key or self.candidate_id)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_evidence_ids"] = list(self.source_evidence_ids)
        payload["terminal"] = self.terminal
        payload["stable_key"] = self.stable_key
        return payload


@dataclass(frozen=True)
class GoalResultFeedback:
    feedback_id: str
    status: str
    goal_id: str = ""
    intent_id: str = ""
    candidate_id: str = ""
    reason: str = ""
    receipt_id: str = ""
    observed_at_ms: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = GOAL_RESULT_FEEDBACK_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActiveGoalLifecycleResult:
    ok: bool
    outcome: str
    goal_record: ActiveGoal | None = None
    current_active_goal: ActiveGoal | None = None
    closed_goal: ActiveGoal | None = None
    previous_goal_id: str = ""
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = ACTIVE_GOAL_LIFECYCLE_RESULT_SCHEMA
    contract: str = ACTIVE_GOAL_LIFECYCLE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "outcome": str(self.outcome),
            "goal_record": self.goal_record.to_dict() if self.goal_record is not None else None,
            "current_active_goal": self.current_active_goal.to_dict() if self.current_active_goal is not None else None,
            "closed_goal": self.closed_goal.to_dict() if self.closed_goal is not None else None,
            "previous_goal_id": str(self.previous_goal_id),
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def normalize_active_goal(value: Any) -> ActiveGoal | None:
    if value is None or value == {}:
        return None
    if isinstance(value, ActiveGoal):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"active goal must be dict or ActiveGoal, got {type(value).__name__}")
    state = str(value.get("state", GOAL_STATE_ACTIVE) or GOAL_STATE_ACTIVE).upper()
    if state not in {GOAL_STATE_ACTIVE, *TERMINAL_GOAL_STATES}:
        raise ValueError(f"unsupported active goal state: {state}")
    goal_id = str(value.get("goal_id", "") or "").strip()
    intent_id = str(value.get("intent_id", "") or "").strip()
    candidate_id = str(value.get("candidate_id", "") or "").strip()
    intent_kind = str(value.get("intent_kind", value.get("kind", "")) or "").strip()
    if not goal_id or not intent_id or not candidate_id or not intent_kind:
        raise ValueError("active goal requires goal_id, intent_id, candidate_id and intent_kind")
    evidence = value.get("source_evidence_ids", value.get("evidence_ids", ()))
    if isinstance(evidence, str):
        evidence = (evidence,)
    return ActiveGoal(
        goal_id=goal_id,
        intent_id=intent_id,
        candidate_id=candidate_id,
        intent_kind=intent_kind,
        state=state,
        priority=int(value.get("priority", 0) or 0),
        utility=int(value.get("utility", 0) or 0),
        payload=dict(value.get("payload", {}) or {}),
        source_evidence_ids=tuple(str(item) for item in (evidence or ()) if str(item)),
        dedupe_key=str(value.get("dedupe_key", "") or ""),
        created_at_ms=int(value.get("created_at_ms", 0) or 0),
        updated_at_ms=int(value.get("updated_at_ms", value.get("created_at_ms", 0)) or 0),
        terminal_reason=str(value.get("terminal_reason", "") or ""),
        result_id=str(value.get("result_id", "") or ""),
        attempt_count=int(value.get("attempt_count", 0) or 0),
        interruptible=bool(value.get("interruptible", True)),
        semantic_kind=str(value.get("semantic_kind", "") or ""),
        target_ref=dict(value.get("target_ref", {}) or {}),
        scene_identity=dict(value.get("scene_identity", value.get("selected_from_scene_identity", {})) or {}),
        observed_at_ms=int(value.get("observed_at_ms", 0) or 0),
        deadline_at_monotonic_ms=int(value.get("deadline_at_monotonic_ms", 0) or 0),
        confidence=float(value.get("confidence", 0.0) or 0.0),
        retention_policy=str(value.get("retention_policy", "persistent_until_terminal") or "persistent_until_terminal"),
        arbitration_revision=str(value.get("arbitration_revision", "") or ""),
        schema_version=str(value.get("schema_version", ACTIVE_GOAL_SCHEMA) or ACTIVE_GOAL_SCHEMA),
    )


def _normalize_feedback_status(value: Any) -> str:
    status = str(value or "").strip().upper()
    aliases = {
        "SUCCESS": GOAL_STATE_RESOLVED,
        "SUCCEEDED": GOAL_STATE_RESOLVED,
        "COMPLETED": GOAL_STATE_RESOLVED,
        "RESOLVED": GOAL_STATE_RESOLVED,
        "FAIL": GOAL_STATE_FAILED,
        "FAILED": GOAL_STATE_FAILED,
        "ERROR": GOAL_STATE_FAILED,
        "TIMEOUT": GOAL_STATE_FAILED,
        "TIMED_OUT": GOAL_STATE_FAILED,
        "CANCEL": GOAL_STATE_CANCELLED,
        "CANCELLED": GOAL_STATE_CANCELLED,
        "CANCELED": GOAL_STATE_CANCELLED,
        "STOPPED": GOAL_STATE_CANCELLED,
        "ABORTED": GOAL_STATE_CANCELLED,
        "RUNNING": GOAL_STATE_ACTIVE,
        "ACTIVE": GOAL_STATE_ACTIVE,
        "PENDING": GOAL_STATE_ACTIVE,
    }
    if status not in aliases:
        raise ValueError(f"unsupported goal result feedback status: {status or '<empty>'}")
    return aliases[status]


def normalize_goal_result_feedback(value: Any) -> GoalResultFeedback | None:
    if value is None or value == {}:
        return None
    if isinstance(value, GoalResultFeedback):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"goal result feedback must be dict or GoalResultFeedback, got {type(value).__name__}")
    feedback_id = str(value.get("feedback_id", value.get("result_id", value.get("receipt_id", ""))) or "").strip()
    if not feedback_id:
        raise ValueError("goal result feedback requires feedback_id/result_id/receipt_id")
    return GoalResultFeedback(
        feedback_id=feedback_id,
        status=_normalize_feedback_status(value.get("status", value.get("outcome", ""))),
        goal_id=str(value.get("goal_id", "") or ""),
        intent_id=str(value.get("intent_id", "") or ""),
        candidate_id=str(value.get("candidate_id", "") or ""),
        reason=str(value.get("reason", value.get("detail", "")) or ""),
        receipt_id=str(value.get("receipt_id", "") or ""),
        observed_at_ms=int(value.get("observed_at_ms", value.get("completed_at_ms", 0)) or 0),
        payload=dict(value.get("payload", {}) or {}),
        schema_version=str(value.get("schema_version", GOAL_RESULT_FEEDBACK_SCHEMA) or GOAL_RESULT_FEEDBACK_SCHEMA),
    )


def _goal_from_intent(intent: ActiveIntent, *, now_ms: int) -> ActiveGoal:
    return ActiveGoal(
        goal_id=f"goal:{intent.intent_id}",
        intent_id=intent.intent_id,
        candidate_id=intent.candidate_id,
        intent_kind=intent.intent_kind,
        state=GOAL_STATE_ACTIVE,
        priority=intent.priority,
        utility=intent.utility,
        payload=dict(intent.payload),
        source_evidence_ids=tuple(intent.source_evidence_ids),
        dedupe_key=intent.dedupe_key,
        created_at_ms=int(now_ms),
        updated_at_ms=int(now_ms),
        attempt_count=1,
        interruptible=bool(intent.interruptible),
        semantic_kind=str(intent.semantic_kind),
        target_ref=dict(intent.target_ref),
        scene_identity=dict(intent.scene_identity),
        observed_at_ms=int(intent.observed_at_ms),
        deadline_at_monotonic_ms=int(intent.deadline_at_monotonic_ms),
        confidence=float(intent.confidence),
        retention_policy=str(intent.retention_policy),
        arbitration_revision=str(intent.arbitration_revision),
    )




def _refresh_goal_from_intent(goal: ActiveGoal, intent: ActiveIntent, *, now_ms: int) -> ActiveGoal:
    """Refresh selection provenance without changing the stable ActiveGoal identity."""
    return ActiveGoal(
        goal_id=goal.goal_id,
        intent_id=intent.intent_id,
        candidate_id=intent.candidate_id,
        intent_kind=intent.intent_kind,
        state=GOAL_STATE_ACTIVE,
        priority=intent.priority,
        utility=intent.utility,
        payload=dict(intent.payload),
        source_evidence_ids=tuple(intent.source_evidence_ids),
        dedupe_key=intent.dedupe_key,
        created_at_ms=goal.created_at_ms,
        updated_at_ms=int(now_ms),
        terminal_reason="",
        result_id="",
        attempt_count=goal.attempt_count,
        interruptible=bool(intent.interruptible),
        semantic_kind=str(intent.semantic_kind),
        target_ref=dict(intent.target_ref),
        scene_identity=dict(intent.scene_identity),
        observed_at_ms=int(intent.observed_at_ms),
        deadline_at_monotonic_ms=int(intent.deadline_at_monotonic_ms),
        confidence=float(intent.confidence),
        retention_policy=str(intent.retention_policy),
        arbitration_revision=str(intent.arbitration_revision),
    )

def _transition_goal(goal: ActiveGoal, *, state: str, now_ms: int, reason: str, result_id: str = "") -> ActiveGoal:
    return ActiveGoal(
        goal_id=goal.goal_id,
        intent_id=goal.intent_id,
        candidate_id=goal.candidate_id,
        intent_kind=goal.intent_kind,
        state=state,
        priority=goal.priority,
        utility=goal.utility,
        payload=dict(goal.payload),
        source_evidence_ids=tuple(goal.source_evidence_ids),
        dedupe_key=goal.dedupe_key,
        created_at_ms=goal.created_at_ms,
        updated_at_ms=int(now_ms),
        terminal_reason=str(reason or state.lower()),
        result_id=str(result_id or ""),
        attempt_count=goal.attempt_count,
        interruptible=goal.interruptible,
        semantic_kind=goal.semantic_kind,
        target_ref=dict(goal.target_ref),
        scene_identity=dict(goal.scene_identity),
        observed_at_ms=goal.observed_at_ms,
        deadline_at_monotonic_ms=goal.deadline_at_monotonic_ms,
        confidence=goal.confidence,
        retention_policy=goal.retention_policy,
        arbitration_revision=goal.arbitration_revision,
    )


def _feedback_matches(goal: ActiveGoal, feedback: GoalResultFeedback) -> bool:
    if feedback.goal_id and feedback.goal_id != goal.goal_id:
        return False
    if feedback.intent_id and feedback.intent_id != goal.intent_id:
        return False
    if feedback.candidate_id and feedback.candidate_id != goal.candidate_id:
        return False
    return bool(feedback.goal_id or feedback.intent_id or feedback.candidate_id)


def resolve_active_goal_lifecycle(
    active_intent: Any,
    *,
    current_active_goal: Any = None,
    result_feedback: Any = None,
    now_ms: int = 0,
) -> ActiveGoalLifecycleResult:
    """Resolve one explicit ActiveGoal lifecycle without dispatching input.

    This is a pure state transition. The unique RuntimePlan Runner invokes it;
    executors/controllers only provide result feedback. Qt, Provider and input
    services are not involved.
    """

    try:
        intent = normalize_active_intent(active_intent)
        current = normalize_active_goal(current_active_goal)
        feedback = normalize_goal_result_feedback(result_feedback)
    except (TypeError, ValueError) as exc:
        return ActiveGoalLifecycleResult(
            ok=False,
            outcome="failure",
            detail=f"malformed_goal_lifecycle_input:{type(exc).__name__}:{exc}",
            diagnostics={"real_input": False, "error_type": type(exc).__name__},
        )

    diagnostics: dict[str, Any] = {
        "real_input": False,
        "active_intent_present": intent is not None,
        "current_goal_present": current is not None,
        "feedback_present": feedback is not None,
    }

    if current is not None and current.terminal:
        if feedback is not None:
            if not _feedback_matches(current, feedback):
                return ActiveGoalLifecycleResult(
                    ok=False,
                    outcome="failure",
                    goal_record=current,
                    closed_goal=current,
                    previous_goal_id=current.goal_id,
                    detail="terminal_goal_feedback_identity_mismatch",
                    diagnostics=diagnostics,
                )
            if feedback.status != current.state:
                return ActiveGoalLifecycleResult(
                    ok=False,
                    outcome="failure",
                    goal_record=current,
                    closed_goal=current,
                    previous_goal_id=current.goal_id,
                    detail="terminal_goal_feedback_conflicts_with_sealed_state",
                    diagnostics=diagnostics,
                )
        if intent is None or intent.intent_id == current.intent_id or (
            intent.dedupe_key and current.dedupe_key and intent.dedupe_key == current.dedupe_key
        ):
            outcome = {
                GOAL_STATE_RESOLVED: "resolved",
                GOAL_STATE_FAILED: "failed",
                GOAL_STATE_CANCELLED: "cancelled",
            }[current.state]
            return ActiveGoalLifecycleResult(
                ok=True,
                outcome=outcome,
                goal_record=current,
                closed_goal=current,
                previous_goal_id=current.goal_id,
                detail="terminal_goal_state_is_idempotent",
                diagnostics={**diagnostics, "idempotent_terminal": True},
            )
        new_goal = _goal_from_intent(intent, now_ms=now_ms)
        return ActiveGoalLifecycleResult(
            ok=True,
            outcome="activated",
            goal_record=new_goal,
            current_active_goal=new_goal,
            closed_goal=current,
            previous_goal_id=current.goal_id,
            detail="new_intent_activated_after_terminal_goal",
            diagnostics={**diagnostics, "prior_goal_terminal": True},
        )

    if current is None:
        if feedback is not None:
            return ActiveGoalLifecycleResult(
                ok=False,
                outcome="failure",
                detail="result_feedback_without_current_goal",
                diagnostics=diagnostics,
            )
        if intent is None:
            return ActiveGoalLifecycleResult(
                ok=True,
                outcome="no_goal",
                detail="no_active_intent_and_no_current_goal",
                diagnostics=diagnostics,
            )
        goal = _goal_from_intent(intent, now_ms=now_ms)
        return ActiveGoalLifecycleResult(
            ok=True,
            outcome="activated",
            goal_record=goal,
            current_active_goal=goal,
            detail="active_intent_materialized_as_active_goal",
            diagnostics=diagnostics,
        )

    # current is ACTIVE from here.
    if feedback is not None:
        if not _feedback_matches(current, feedback):
            return ActiveGoalLifecycleResult(
                ok=False,
                outcome="failure",
                goal_record=current,
                current_active_goal=current,
                previous_goal_id=current.goal_id,
                detail="result_feedback_identity_mismatch",
                diagnostics=diagnostics,
            )
        if feedback.status == GOAL_STATE_ACTIVE:
            return ActiveGoalLifecycleResult(
                ok=True,
                outcome="kept_active",
                goal_record=current,
                current_active_goal=current,
                previous_goal_id=current.goal_id,
                detail="nonterminal_result_feedback_keeps_goal_active",
                diagnostics=diagnostics,
            )
        terminal = _transition_goal(
            current,
            state=feedback.status,
            now_ms=feedback.observed_at_ms or now_ms,
            reason=feedback.reason or feedback.status.lower(),
            result_id=feedback.feedback_id,
        )
        outcome = {
            GOAL_STATE_RESOLVED: "resolved",
            GOAL_STATE_FAILED: "failed",
            GOAL_STATE_CANCELLED: "cancelled",
        }[terminal.state]
        return ActiveGoalLifecycleResult(
            ok=True,
            outcome=outcome,
            goal_record=terminal,
            closed_goal=terminal,
            previous_goal_id=current.goal_id,
            detail=f"goal_terminal_feedback_applied:{terminal.state.lower()}",
            diagnostics=diagnostics,
        )

    if intent is None:
        cancelled = _transition_goal(
            current,
            state=GOAL_STATE_CANCELLED,
            now_ms=now_ms,
            reason="active_intent_cleared",
        )
        return ActiveGoalLifecycleResult(
            ok=True,
            outcome="cancelled",
            goal_record=cancelled,
            closed_goal=cancelled,
            previous_goal_id=current.goal_id,
            detail="active_intent_cleared_cancels_active_goal",
            diagnostics=diagnostics,
        )

    if intent.intent_id == current.intent_id or (
        intent.dedupe_key and current.dedupe_key and intent.dedupe_key == current.dedupe_key
    ):
        refreshed = _refresh_goal_from_intent(current, intent, now_ms=now_ms)
        return ActiveGoalLifecycleResult(
            ok=True,
            outcome="kept_active",
            goal_record=refreshed,
            current_active_goal=refreshed,
            previous_goal_id=current.goal_id,
            detail="same_semantic_intent_refreshes_current_goal_provenance",
            diagnostics={
                **diagnostics,
                "selection_provenance_refreshed": True,
                "arbitration_revision_changed": current.arbitration_revision != refreshed.arbitration_revision,
            },
        )

    if not current.interruptible:
        return ActiveGoalLifecycleResult(
            ok=False,
            outcome="failure",
            goal_record=current,
            current_active_goal=current,
            previous_goal_id=current.goal_id,
            detail="non_interruptible_active_goal_preemption_conflict",
            diagnostics=diagnostics,
        )

    cancelled = _transition_goal(
        current,
        state=GOAL_STATE_CANCELLED,
        now_ms=now_ms,
        reason=f"preempted_by:{intent.intent_id}",
    )
    replacement = _goal_from_intent(intent, now_ms=now_ms)
    return ActiveGoalLifecycleResult(
        ok=True,
        outcome="replaced",
        goal_record=replacement,
        current_active_goal=replacement,
        closed_goal=cancelled,
        previous_goal_id=current.goal_id,
        detail="interruptible_active_goal_replaced_by_new_intent",
        diagnostics=diagnostics,
    )


__all__ = [
    "ACTIVE_GOAL_LIFECYCLE_CONTRACT",
    "ACTIVE_GOAL_LIFECYCLE_OP",
    "ACTIVE_GOAL_LIFECYCLE_RESULT_SCHEMA",
    "ACTIVE_GOAL_SCHEMA",
    "ACTIVE_GOAL_SCHEMA_V1",
    "GOAL_RESULT_FEEDBACK_SCHEMA",
    "GOAL_STATE_ACTIVE",
    "GOAL_STATE_CANCELLED",
    "GOAL_STATE_FAILED",
    "GOAL_STATE_RESOLVED",
    "ActiveGoal",
    "ActiveGoalLifecycleResult",
    "GoalResultFeedback",
    "normalize_active_goal",
    "normalize_goal_result_feedback",
    "resolve_active_goal_lifecycle",
]
