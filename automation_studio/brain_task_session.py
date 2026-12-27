from __future__ import annotations

"""BE4 long-horizon cognitive session / task kernel.

This module coordinates a bounded, process-local cognitive task across multiple
BE1 -> BE2 -> BE3 turns.  It owns only cognitive session state: goal identity,
turn budgets, one active turn at a time, unresolved routed work, explicit
pause/resume/cancel/complete state and detached checkpoints.

It does not invoke a brain provider, call a BE3 route owner, create RuntimePlan,
dispatch Runner/InputService, refresh capture, write memory, mutate SceneState or
CognitiveState, admit capabilities, own network trust, or auto-resume old work.
Action and memory tickets stay inert outstanding work until a later product slice
(BE5+) consumes them through existing canonical product owners.
"""

from collections import deque
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import time
import threading
import uuid
from typing import Any, Mapping, Sequence
from automation_studio.brain_sensory_attachment import BrainSensoryAttachmentBudget, BrainSensoryAttachmentRef

from automation_studio.brain_context_projection import (
    BrainContextProjection,
    BrainContextSourceFact,
    create_brain_context_source_fact,
)
from automation_studio.brain_embodiment_contract import BrainTurnRequest
from automation_studio.brain_intent_admission_routing import BrainIntentRouteTicket


BRAIN_TASK_SESSION_CONTRACT = (
    "be4_process_local_restart_conservative_long_horizon_cognitive_session_goal_binding_"
    "bounded_turn_elapsed_outstanding_and_checkpoint_budgets_one_active_be1_turn_at_a_time_"
    "explicit_pause_resume_cancel_complete_unresolved_typed_work_detached_checkpoint_"
    "restore_always_paused_no_provider_or_route_owner_invocation_no_execution_runtimeplan_"
    "runner_input_capture_memory_scene_cognitive_truth_capability_trust_network_or_auto_resume_v0_1"
)
BRAIN_TASK_POLICY_SCHEMA = "brain_task_policy_v0_1"
BRAIN_TASK_WORK_SCHEMA = "brain_task_work_item_v0_1"
BRAIN_TASK_SESSION_SCHEMA = "brain_task_session_v0_1"
BRAIN_TASK_CHECKPOINT_SCHEMA = "brain_task_checkpoint_v0_1"

SESSION_STATES = frozenset({"RUNNING", "PAUSED", "CANCELLED", "COMPLETED", "EXHAUSTED"})
TERMINAL_STATES = frozenset({"CANCELLED", "COMPLETED", "EXHAUSTED"})
WORK_STATES = frozenset({"PENDING", "RESOLVED", "CANCELLED"})
SESSION_CONTROL_INTENTS = frozenset({"WAIT", "CANCEL", "COMPLETE"})
DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT = 32

WORK_KIND_BY_INTENT = {
    "RESPOND": "CONVERSATION_RESPONSE",
    "ASK_USER": "USER_QUERY",
    "REQUEST_OBSERVATION": "OBSERVATION_REQUEST",
    "REQUEST_REASONING": "REASONING_REQUEST",
    "REQUEST_HONEYCOMB_DELIBERATION": "HONEYCOMB_DELIBERATION_REQUEST",
    "PROPOSE_ACTION": "ACTION_PROPOSAL",
    "SELECT_SKILL": "SKILL_SELECTION",
    "PROPOSE_MEMORY": "MEMORY_REVIEW_PROPOSAL",
    "PROPOSE_TASK_PLAN": "TASK_PLAN_REVIEW_PROPOSAL",
}

BLOCKING_WORK_KINDS = frozenset(
    {
        "USER_QUERY",
        "OBSERVATION_REQUEST",
        "REASONING_REQUEST",
        "HONEYCOMB_DELIBERATION_REQUEST",
        "ACTION_PROPOSAL",
        "SKILL_SELECTION",
        "MEMORY_REVIEW_PROPOSAL",
        "TASK_PLAN_REVIEW_PROPOSAL",
    }
)

# A provider turn may legitimately end exactly on the BE4 turn budget after
# admitting a response that still has to be published by the product surface.
# This is a terminal drain only: it may resolve that already-admitted work, but
# it never reopens the session or permits another provider turn.
TERMINAL_DRAIN_WORK_KINDS = frozenset({"CONVERSATION_RESPONSE"})


class BrainTaskSessionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int = 4096, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainTaskSessionError(code)
    return text


def _positive_int(value: Any, *, code: str, minimum: int = 1, maximum: int = 1_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise BrainTaskSessionError(code)
    return int(value)


@dataclass(frozen=True, slots=True)
class BrainTaskPolicy:
    max_turns: int = 64
    max_elapsed_ms: int = 4 * 60 * 60 * 1000
    max_outstanding_work: int = 64
    max_checkpoints: int = 128
    turn_ttl_ms: int = 60_000
    schema: str = BRAIN_TASK_POLICY_SCHEMA

    def __post_init__(self) -> None:
        _positive_int(self.max_turns, code="BE4_POLICY_MAX_TURNS_INVALID", maximum=4096)
        _positive_int(self.max_elapsed_ms, code="BE4_POLICY_MAX_ELAPSED_INVALID", maximum=7 * 24 * 60 * 60 * 1000)
        _positive_int(self.max_outstanding_work, code="BE4_POLICY_MAX_WORK_INVALID", maximum=4096)
        _positive_int(self.max_checkpoints, code="BE4_POLICY_MAX_CHECKPOINTS_INVALID", maximum=4096)
        _positive_int(self.turn_ttl_ms, code="BE4_POLICY_TURN_TTL_INVALID", maximum=10 * 60 * 1000)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "max_turns": self.max_turns,
            "max_elapsed_ms": self.max_elapsed_ms,
            "max_outstanding_work": self.max_outstanding_work,
            "max_checkpoints": self.max_checkpoints,
            "turn_ttl_ms": self.turn_ttl_ms,
            "product_owned": True,
            "provider_mutable": False,
        }


@dataclass(frozen=True, slots=True)
class BrainTaskWorkItem:
    work_ref: str
    work_kind: str
    route_ticket_id: str
    route_owner: str
    route_effect: str
    source_turn_id: str
    summary: str
    subject_ref: str
    candidate_ref: str
    provider_id: str
    model_id: str
    evidence_refs: tuple[str, ...]
    constraint_refs: tuple[str, ...]
    created_at_ms: int
    arguments: Mapping[str, Any] = field(default_factory=dict)
    status: str = "PENDING"
    resolution_ref: str = ""
    resolved_at_ms: int = 0
    schema: str = BRAIN_TASK_WORK_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "work_ref": self.work_ref,
            "work_kind": self.work_kind,
            "route_ticket_id": self.route_ticket_id,
            "route_owner": self.route_owner,
            "route_effect": self.route_effect,
            "source_turn_id": self.source_turn_id,
            "summary": self.summary,
            "subject_ref": self.subject_ref,
            "candidate_ref": self.candidate_ref,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "evidence_refs": list(self.evidence_refs),
            "constraint_refs": list(self.constraint_refs),
            "created_at_ms": self.created_at_ms,
            "arguments": dict(self.arguments),
            "status": self.status,
            "resolution_ref": self.resolution_ref,
            "resolved_at_ms": self.resolved_at_ms,
            "coordination_only": True,
            "route_owner_invoked": False,
            "downstream_effect_admitted": False,
            "execution_authority": False,
            "memory_write_authority": False,
        }


@dataclass(slots=True)
class BrainTaskSession:
    session_id: str
    goal_ref: str
    goal_summary: str
    constraints: tuple[str, ...]
    policy: BrainTaskPolicy
    created_at_ms: int
    updated_at_ms: int
    status: str = "RUNNING"
    turns_started: int = 0
    turns_committed: int = 0
    active_request: BrainTurnRequest | None = None
    last_turn_id: str = ""
    last_route_ticket_id: str = ""
    interrupted_turn_id: str = ""
    recovery_required: bool = False
    outstanding_work: dict[str, BrainTaskWorkItem] = field(default_factory=dict)
    consumed_route_ticket_ids: set[str] = field(default_factory=set)
    checkpoint_count: int = 0
    schema: str = BRAIN_TASK_SESSION_SCHEMA

    cancellation_event: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)

    def pending_work(self) -> tuple[BrainTaskWorkItem, ...]:
        return tuple(item for item in self.outstanding_work.values() if item.status == "PENDING")

    def blocking_work(self) -> tuple[BrainTaskWorkItem, ...]:
        return tuple(item for item in self.pending_work() if item.work_kind in BLOCKING_WORK_KINDS)

    def to_dict(self) -> dict[str, Any]:
        active = self.active_request
        return {
            "schema": self.schema,
            "contract": BRAIN_TASK_SESSION_CONTRACT,
            "session_id": self.session_id,
            "goal_ref": self.goal_ref,
            "goal_summary": self.goal_summary,
            "constraints": list(self.constraints),
            "policy": self.policy.to_dict(),
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "status": self.status,
            "turns_started": self.turns_started,
            "turns_committed": self.turns_committed,
            "active_turn": None
            if active is None
            else {
                "request_id": active.request_id,
                "turn_id": active.turn_id,
                "context_digest": active.context_digest,
                "expires_at_ms": active.expires_at_ms,
            },
            "last_turn_id": self.last_turn_id,
            "last_route_ticket_id": self.last_route_ticket_id,
            "interrupted_turn_id": self.interrupted_turn_id,
            "recovery_required": self.recovery_required,
            "outstanding_work": [item.to_dict() for item in sorted(self.outstanding_work.values(), key=lambda x: x.work_ref)],
            "pending_work_count": len(self.pending_work()),
            "blocking_work_count": len(self.blocking_work()),
            "checkpoint_count": self.checkpoint_count,
            "automatic_resume": False,
            "provider_invoked": False,
            "route_owner_invoked": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "capture_authority": False,
            "memory_mutated": False,
            "scene_state_mutated": False,
            "cognitive_state_mutated": False,
            "capability_admitted": False,
            "network_authority": False,
            "background_scheduler_present": False,
        }


@dataclass(frozen=True, slots=True)
class BrainTaskCheckpoint:
    checkpoint_id: str
    session_id: str
    created_at_ms: int
    snapshot: Mapping[str, Any]
    snapshot_hash: str
    schema: str = BRAIN_TASK_CHECKPOINT_SCHEMA
    contract: str = BRAIN_TASK_SESSION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "checkpoint_id": self.checkpoint_id,
            "session_id": self.session_id,
            "created_at_ms": self.created_at_ms,
            "snapshot": dict(self.snapshot),
            "snapshot_hash": self.snapshot_hash,
            "detached_snapshot_only": True,
            "auto_persisted": False,
            "auto_resumed": False,
            "execution_authority": False,
        }


class BrainTaskKernel:
    """Explicit-call cognitive coordination kernel; never a body runtime."""

    def __init__(self, *, retired_session_summary_limit: int = DEFAULT_RETIRED_SESSION_SUMMARY_LIMIT) -> None:
        limit = int(retired_session_summary_limit)
        if not 1 <= limit <= 256:
            raise BrainTaskSessionError("BE4_RETIRED_SESSION_SUMMARY_LIMIT_INVALID")
        self._lock = threading.RLock()
        self._sessions: dict[str, BrainTaskSession] = {}
        self._checkpoints: dict[str, BrainTaskCheckpoint] = {}
        self._retired_session_summaries: deque[dict[str, Any]] = deque(maxlen=limit)
        self._retired_session_count = 0

    @property
    def transition_lock(self):
        """Serialize admission/cancel/publication in this existing BE4 owner."""
        return self._lock

    def create_session(
        self,
        *,
        goal_ref: str,
        goal_summary: str,
        constraints: Sequence[str] = (),
        policy: BrainTaskPolicy | None = None,
        session_id: str | None = None,
        now_ms: int | None = None,
    ) -> BrainTaskSession:
        with self._lock:
            sid = _text(session_id or f"brain.task.{uuid.uuid4().hex}", code="BE4_SESSION_ID_INVALID", limit=512)
            if sid in self._sessions:
                raise BrainTaskSessionError("BE4_SESSION_ALREADY_EXISTS")
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            if now <= 0:
                raise BrainTaskSessionError("BE4_SESSION_TIME_INVALID")
            normalized_constraints = tuple(dict.fromkeys(_text(x, code="BE4_CONSTRAINT_INVALID", limit=1000) for x in constraints))
            session = BrainTaskSession(
                session_id=sid,
                goal_ref=_text(goal_ref, code="BE4_GOAL_REF_INVALID", limit=512),
                goal_summary=_text(goal_summary, code="BE4_GOAL_SUMMARY_INVALID", limit=4000),
                constraints=normalized_constraints,
                policy=policy or BrainTaskPolicy(),
                created_at_ms=now,
                updated_at_ms=now,
            )
            self._sessions[sid] = session
            return session

    def session(self, session_id: str) -> BrainTaskSession:
        try:
            return self._sessions[session_id]
        except KeyError as exc:
            raise BrainTaskSessionError("BE4_SESSION_NOT_FOUND") from exc

    def _check_budget(self, session: BrainTaskSession, now: int, *, resuming_work: bool = False) -> None:
        if now - session.created_at_ms > session.policy.max_elapsed_ms:
            session.status = "EXHAUSTED"
            session.updated_at_ms = now
            session.active_request = None
            raise BrainTaskSessionError("BE4_SESSION_ELAPSED_BUDGET_EXHAUSTED")
        if session.turns_started >= session.policy.max_turns and not resuming_work:
            session.status = "EXHAUSTED"
            session.updated_at_ms = now
            session.active_request = None
            raise BrainTaskSessionError("BE4_SESSION_TURN_BUDGET_EXHAUSTED")

    def begin_turn(
        self,
        session_id: str,
        projection: BrainContextProjection,
        *,
        sensory_attachments: Sequence[BrainSensoryAttachmentRef] = (),
        sensory_attachment_budget: BrainSensoryAttachmentBudget | None = None,
        now_ms: int | None = None,
    ) -> BrainTurnRequest:
        with self._lock:
            session = self.session(session_id)
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            if session.status != "RUNNING":
                raise BrainTaskSessionError("BE4_SESSION_NOT_RUNNING")
            if session.recovery_required:
                raise BrainTaskSessionError("BE4_EXPLICIT_RECOVERY_RESUME_REQUIRED")
            if session.active_request is not None:
                raise BrainTaskSessionError("BE4_TURN_ALREADY_ACTIVE")
            if not isinstance(projection, BrainContextProjection):
                raise BrainTaskSessionError("BE4_PROJECTION_TYPE_INVALID")
            if projection.goal_ref != session.goal_ref:
                raise BrainTaskSessionError("BE4_PROJECTION_GOAL_MISMATCH")
            self._check_budget(session, now)
            ordinal = session.turns_started + 1
            request = projection.build_turn_request(
                session_id=session.session_id,
                constraints=session.constraints,
                sensory_attachments=sensory_attachments,
                sensory_attachment_budget=sensory_attachment_budget,
                turn_id=f"brain.turn.task.{ordinal}.{uuid.uuid4().hex[:16]}",
                request_id=f"brain.request.task.{ordinal}.{uuid.uuid4().hex[:16]}",
                ttl_ms=session.policy.turn_ttl_ms,
            )
            session.turns_started = ordinal
            session.active_request = request
            session.last_turn_id = request.turn_id
            session.updated_at_ms = now
            return request

    def accept_route_ticket(
        self,
        session_id: str,
        request: BrainTurnRequest,
        ticket: BrainIntentRouteTicket,
        *,
        now_ms: int | None = None,
    ) -> BrainTaskSession:
        with self._lock:
            session = self.session(session_id)
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            if session.status != "RUNNING":
                raise BrainTaskSessionError("BE4_SESSION_NOT_RUNNING")
            active = session.active_request
            if active is None:
                raise BrainTaskSessionError("BE4_NO_ACTIVE_TURN")
            if not isinstance(request, BrainTurnRequest) or not isinstance(ticket, BrainIntentRouteTicket):
                raise BrainTaskSessionError("BE4_ROUTE_INPUT_TYPE_INVALID")
            for actual, expected, code in (
                (request.request_id, active.request_id, "BE4_REQUEST_ID_NOT_ACTIVE"),
                (request.turn_id, active.turn_id, "BE4_TURN_ID_NOT_ACTIVE"),
                (request.context_digest, active.context_digest, "BE4_CONTEXT_DIGEST_NOT_ACTIVE"),
                (ticket.request_id, active.request_id, "BE4_TICKET_REQUEST_ID_MISMATCH"),
                (ticket.session_id, session.session_id, "BE4_TICKET_SESSION_ID_MISMATCH"),
                (ticket.turn_id, active.turn_id, "BE4_TICKET_TURN_ID_MISMATCH"),
                (ticket.goal_ref, session.goal_ref, "BE4_TICKET_GOAL_REF_MISMATCH"),
                (ticket.context_digest, active.context_digest, "BE4_TICKET_CONTEXT_DIGEST_MISMATCH"),
            ):
                if actual != expected:
                    raise BrainTaskSessionError(code)
            if ticket.route_ticket_id in session.consumed_route_ticket_ids:
                raise BrainTaskSessionError("BE4_ROUTE_TICKET_REPLAY_REJECTED")

            pending_count = len(session.pending_work())
            if ticket.intent_kind not in SESSION_CONTROL_INTENTS and pending_count >= session.policy.max_outstanding_work:
                raise BrainTaskSessionError("BE4_OUTSTANDING_WORK_BUDGET_EXHAUSTED")
            if ticket.intent_kind == "COMPLETE" and session.blocking_work():
                raise BrainTaskSessionError("BE4_COMPLETE_WITH_BLOCKING_WORK")

            if ticket.intent_kind in WORK_KIND_BY_INTENT:
                work_kind = WORK_KIND_BY_INTENT[ticket.intent_kind]
                work_ref = "brain.work." + sha256(
                    f"{session.session_id}|{ticket.route_ticket_id}|{work_kind}".encode("utf-8")
                ).hexdigest()[:32]
                session.outstanding_work[work_ref] = BrainTaskWorkItem(
                    work_ref=work_ref,
                    work_kind=work_kind,
                    route_ticket_id=ticket.route_ticket_id,
                    route_owner=ticket.route_owner,
                    route_effect=ticket.route_effect,
                    source_turn_id=ticket.turn_id,
                    summary=ticket.summary,
                    subject_ref=ticket.subject_ref,
                    candidate_ref=ticket.candidate_ref,
                    provider_id=ticket.provider_id,
                    model_id=ticket.model_id,
                    evidence_refs=tuple(ticket.evidence_refs),
                    constraint_refs=tuple(ticket.constraint_refs),
                    created_at_ms=now,
                    arguments=dict(ticket.arguments),
                )
            elif ticket.intent_kind == "WAIT":
                session.status = "PAUSED"
            elif ticket.intent_kind == "CANCEL":
                session.cancellation_event.set()
                session.status = "CANCELLED"
                for ref, item in tuple(session.outstanding_work.items()):
                    if item.status == "PENDING":
                        session.outstanding_work[ref] = replace(item, status="CANCELLED", resolved_at_ms=now)
            elif ticket.intent_kind == "COMPLETE":
                session.status = "COMPLETED"
            else:
                raise BrainTaskSessionError("BE4_INTENT_KIND_UNSUPPORTED")

            session.consumed_route_ticket_ids.add(ticket.route_ticket_id)
            session.last_route_ticket_id = ticket.route_ticket_id
            session.turns_committed += 1
            session.active_request = None
            session.updated_at_ms = now
            # A turn budget bounds *new provider turns*, not execution of work that was
            # already admitted by the final allowed turn.  If that turn created pending
            # work, leave the session RUNNING long enough for the existing owner path to
            # terminalize that work.  resolve_work() will mark EXHAUSTED afterwards.
            if (
                session.status == "RUNNING"
                and session.turns_committed >= session.policy.max_turns
                and not session.blocking_work()
            ):
                session.status = "EXHAUSTED"
            return session

    def approve_skill_selection(self, session_id: str, work_ref: str, *, candidate_ref: str,
                               blueprint_sha256: str, registry_revision: str, source_ref: str,
                             source_frame_identity: Mapping[str, Any] | None = None,
                             resident_observation_binding: Mapping[str, Any] | None = None,
                             renew_execution_approval: bool = False,
                               now_ms: int | None = None) -> BrainTaskWorkItem:
        """Local user approval of admitted selection; never a provider operation.

        Old observation refs remain history. P2S5 must acquire fresh evidence;
        this transition alone grants neither a body run nor live input authority.
        """
        with self._lock:
            session = self.session(session_id)
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            self._check_budget(session, now)
            work = session.outstanding_work.get(work_ref)
            if (session.status != ("PAUSED" if renew_execution_approval else "RUNNING") or session.cancellation_event.is_set() or work is None
                or work.work_kind != ("ACTION_PROPOSAL" if renew_execution_approval else "SKILL_SELECTION") or work.status != "PENDING"
                or work.candidate_ref != candidate_ref):
                raise BrainTaskSessionError("BE4_SKILL_SELECTION_NOT_APPROVABLE")
            source_fields = dict(source_frame_identity or {})
            resident_binding = dict(resident_observation_binding or {})
            if source_fields and sha256(json.dumps(source_fields, sort_keys=True).encode()).hexdigest() != source_ref:
                raise BrainTaskSessionError("BE4_SKILL_SELECTION_SOURCE_REF_MISMATCH")
            expected = {"selected_blueprint_sha256": blueprint_sha256, "selected_registry_revision": registry_revision,
                "expected_scene_source_ref": source_ref,
                **({"expected_scene_source": source_fields} if source_fields else {}),
                **({"expected_resident_observation_binding": resident_binding} if resident_binding else {})}
            if renew_execution_approval:
                if any(work.arguments.get(key) != value for key, value in expected.items()):
                    raise BrainTaskSessionError("BE4_EXECUTION_REAPPROVAL_IDENTITY_MISMATCH")
                self.resume(session_id, now_ms=now)
                approved = replace(work, arguments={**work.arguments, "execution_reapproved_at_ms": now})
                session.outstanding_work[work_ref] = approved
                session.updated_at_ms = now
                return approved
            approved = replace(work, work_kind="ACTION_PROPOSAL", route_effect="ACTION_PROPOSAL_CANDIDATE",
                evidence_refs=(), arguments={**expected,
                    "user_approved_at_ms": now, "strategy_memory_commit_authorized": False})
            session.outstanding_work[work_ref] = approved
            session.updated_at_ms = now
            return approved

    def abandon_active_turn(self, session_id: str, *, reason_ref: str, now_ms: int | None = None, request_id: str = "") -> BrainTaskSession:
        with self._lock:
            session = self.session(session_id)
            if session.active_request is None:
                raise BrainTaskSessionError("BE4_NO_ACTIVE_TURN")
            if request_id and session.active_request.request_id != request_id:
                raise BrainTaskSessionError("BE4_REQUEST_ID_NOT_ACTIVE")
            _text(reason_ref, code="BE4_ABANDON_REASON_INVALID", limit=512)
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            session.interrupted_turn_id = session.active_request.turn_id
            session.active_request = None
            session.status = "PAUSED"
            session.updated_at_ms = now
            return session

    def resolve_work(
        self,
        session_id: str,
        work_ref: str,
        *,
        resolution_ref: str,
        now_ms: int | None = None,
    ) -> BrainTaskWorkItem:
        with self._lock:
            session = self.session(session_id)
            try:
                item = session.outstanding_work[work_ref]
            except KeyError as exc:
                raise BrainTaskSessionError("BE4_WORK_NOT_FOUND") from exc
            if session.status in TERMINAL_STATES and session.status != "COMPLETED":
                terminal_drain_allowed = (
                    session.status == "EXHAUSTED"
                    and item.work_kind in TERMINAL_DRAIN_WORK_KINDS
                    and item.status == "PENDING"
                )
                if not terminal_drain_allowed:
                    raise BrainTaskSessionError("BE4_SESSION_TERMINAL")
            if item.status != "PENDING":
                raise BrainTaskSessionError("BE4_WORK_NOT_PENDING")
            resolution = _text(resolution_ref, code="BE4_WORK_RESOLUTION_REF_INVALID", limit=512)
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            updated = replace(item, status="RESOLVED", resolution_ref=resolution, resolved_at_ms=now)
            session.outstanding_work[work_ref] = updated
            session.updated_at_ms = now
            if (
                session.status in {"RUNNING", "PAUSED"}
                and session.turns_committed >= session.policy.max_turns
                and not session.blocking_work()
            ):
                session.status = "EXHAUSTED"
            return updated

    def complete_from_local_result(self, session_id: str) -> BrainTaskSession:
        """Close a task whose product-owned execution has already succeeded."""
        with self._lock:
            session = self.session(session_id)
            if session.status != "RUNNING" or session.active_request is not None or session.pending_work():
                raise BrainTaskSessionError("BE4_LOCAL_COMPLETION_REQUIRES_IDLE_RUNNING_SESSION")
            session.status = "COMPLETED"
            session.updated_at_ms = int(time.time() * 1000)
            return session

    def pause(self, session_id: str, *, now_ms: int | None = None) -> BrainTaskSession:
        with self._lock:
            session = self.session(session_id)
            if session.status != "RUNNING" or session.active_request is not None:
                raise BrainTaskSessionError("BE4_PAUSE_NOT_ALLOWED")
            session.status = "PAUSED"
            session.updated_at_ms = int(now_ms if now_ms is not None else time.time() * 1000)
            return session

    def resume(self, session_id: str, *, now_ms: int | None = None) -> BrainTaskSession:
        with self._lock:
            session = self.session(session_id)
            if session.status != "PAUSED":
                raise BrainTaskSessionError("BE4_RESUME_NOT_ALLOWED")
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            self._check_budget(session, now, resuming_work=bool(session.blocking_work()))
            session.status = "RUNNING"
            session.recovery_required = False
            session.updated_at_ms = now
            return session

    def cancel(self, session_id: str, *, now_ms: int | None = None) -> BrainTaskSession:
        with self._lock:
            session = self.session(session_id)
            if session.status in TERMINAL_STATES:
                raise BrainTaskSessionError("BE4_CANCEL_NOT_ALLOWED")
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            session.cancellation_event.set()
            session.active_request = None
            session.status = "CANCELLED"
            for ref, item in tuple(session.outstanding_work.items()):
                if item.status == "PENDING":
                    session.outstanding_work[ref] = replace(item, status="CANCELLED", resolved_at_ms=now)
            session.updated_at_ms = now
            return session

    def outstanding_work_source_facts(self, session_id: str, *, now_ms: int | None = None) -> tuple[BrainContextSourceFact, ...]:
        session = self.session(session_id)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        result: list[BrainContextSourceFact] = []
        for item in sorted(session.pending_work(), key=lambda x: (x.created_at_ms, x.work_ref)):
            result.append(
                create_brain_context_source_fact(
                    kind="OUTSTANDING_WORK",
                    ref=item.work_ref,
                    source_schema=BRAIN_TASK_WORK_SCHEMA,
                    payload={
                        "work_kind": item.work_kind,
                        "route_owner": item.route_owner,
                        "route_effect": item.route_effect,
                        "source_turn_id": item.source_turn_id,
                        "subject_ref": item.subject_ref,
                        "candidate_ref": item.candidate_ref,
                        "provider_id": item.provider_id,
                        "model_id": item.model_id,
                        "evidence_refs": list(item.evidence_refs),
                        "constraint_refs": list(item.constraint_refs),
                        "arguments": dict(item.arguments),
                        "status": item.status,
                    },
                    summary=item.summary,
                    observed_at_ms=max(1, min(item.created_at_ms, now)),
                    freshness="FRESH",
                    priority=95 if item.work_kind in BLOCKING_WORK_KINDS else 80,
                    provenance_refs=(item.route_ticket_id,),
                    relevance_terms=(item.work_kind.lower(), item.route_owner.lower()),
                )
            )
        return tuple(result)

    def checkpoint(self, session_id: str, *, now_ms: int | None = None) -> BrainTaskCheckpoint:
        with self._lock:
            session = self.session(session_id)
            if session.checkpoint_count >= session.policy.max_checkpoints:
                raise BrainTaskSessionError("BE4_CHECKPOINT_BUDGET_EXHAUSTED")
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            snapshot = session.to_dict()
            checkpoint_id = f"brain.checkpoint.{uuid.uuid4().hex}"
            checkpoint = BrainTaskCheckpoint(
                checkpoint_id=checkpoint_id,
                session_id=session.session_id,
                created_at_ms=now,
                snapshot=snapshot,
                snapshot_hash=_hash(snapshot),
            )
            self._checkpoints[checkpoint_id] = checkpoint
            session.checkpoint_count += 1
            session.updated_at_ms = now
            return checkpoint

    def restore_checkpoint(self, checkpoint: BrainTaskCheckpoint, *, now_ms: int | None = None) -> BrainTaskSession:
        with self._lock:
            if not isinstance(checkpoint, BrainTaskCheckpoint):
                raise BrainTaskSessionError("BE4_CHECKPOINT_TYPE_INVALID")
            if _hash(checkpoint.snapshot) != checkpoint.snapshot_hash:
                raise BrainTaskSessionError("BE4_CHECKPOINT_HASH_MISMATCH")
            data = dict(checkpoint.snapshot)
            if data.get("schema") != BRAIN_TASK_SESSION_SCHEMA or data.get("contract") != BRAIN_TASK_SESSION_CONTRACT:
                raise BrainTaskSessionError("BE4_CHECKPOINT_SNAPSHOT_SCHEMA_INVALID")
            sid = _text(data.get("session_id"), code="BE4_CHECKPOINT_SESSION_ID_INVALID", limit=512)
            if sid in self._sessions:
                raise BrainTaskSessionError("BE4_SESSION_ALREADY_EXISTS")
            p = dict(data.get("policy") or {})
            policy = BrainTaskPolicy(
                max_turns=int(p.get("max_turns", 0)),
                max_elapsed_ms=int(p.get("max_elapsed_ms", 0)),
                max_outstanding_work=int(p.get("max_outstanding_work", 0)),
                max_checkpoints=int(p.get("max_checkpoints", 0)),
                turn_ttl_ms=int(p.get("turn_ttl_ms", 0)),
            )
            now = int(now_ms if now_ms is not None else time.time() * 1000)
            restored = BrainTaskSession(
                session_id=sid,
                goal_ref=_text(data.get("goal_ref"), code="BE4_CHECKPOINT_GOAL_REF_INVALID", limit=512),
                goal_summary=_text(data.get("goal_summary"), code="BE4_CHECKPOINT_GOAL_SUMMARY_INVALID", limit=4000),
                constraints=tuple(str(x) for x in data.get("constraints", [])),
                policy=policy,
                created_at_ms=int(data.get("created_at_ms", now)),
                updated_at_ms=now,
                status=str(data.get("status", "PAUSED")),
                turns_started=int(data.get("turns_started", 0)),
                turns_committed=int(data.get("turns_committed", 0)),
                last_turn_id=str(data.get("last_turn_id", "")),
                last_route_ticket_id=str(data.get("last_route_ticket_id", "")),
                interrupted_turn_id=str((data.get("active_turn") or {}).get("turn_id") or data.get("interrupted_turn_id", "")),
                recovery_required=True,
                checkpoint_count=int(data.get("checkpoint_count", 0)),
            )
            if restored.status not in SESSION_STATES:
                raise BrainTaskSessionError("BE4_CHECKPOINT_STATUS_INVALID")
            if restored.status not in TERMINAL_STATES:
                restored.status = "PAUSED"
            else:
                restored.recovery_required = False
            for raw in data.get("outstanding_work", []):
                if not isinstance(raw, Mapping):
                    raise BrainTaskSessionError("BE4_CHECKPOINT_WORK_INVALID")
                item = BrainTaskWorkItem(
                    work_ref=_text(raw.get("work_ref"), code="BE4_CHECKPOINT_WORK_REF_INVALID", limit=512),
                    work_kind=_text(raw.get("work_kind"), code="BE4_CHECKPOINT_WORK_KIND_INVALID", limit=128),
                    route_ticket_id=_text(raw.get("route_ticket_id"), code="BE4_CHECKPOINT_ROUTE_TICKET_INVALID", limit=512),
                    route_owner=_text(raw.get("route_owner"), code="BE4_CHECKPOINT_ROUTE_OWNER_INVALID", limit=512),
                    route_effect=_text(raw.get("route_effect"), code="BE4_CHECKPOINT_ROUTE_EFFECT_INVALID", limit=256),
                    source_turn_id=_text(raw.get("source_turn_id"), code="BE4_CHECKPOINT_SOURCE_TURN_INVALID", limit=512),
                    summary=_text(raw.get("summary"), code="BE4_CHECKPOINT_SUMMARY_INVALID", limit=2000),
                    subject_ref=str(raw.get("subject_ref", "")),
                    candidate_ref=str(raw.get("candidate_ref", "")),
                    provider_id=str(raw.get("provider_id", "")),
                    model_id=str(raw.get("model_id", "")),
                    evidence_refs=tuple(str(x) for x in raw.get("evidence_refs", []) if str(x)),
                    constraint_refs=tuple(str(x) for x in raw.get("constraint_refs", []) if str(x)),
                    created_at_ms=int(raw.get("created_at_ms", now)),
                    arguments=dict(raw.get("arguments", {}) or {}) if isinstance(raw.get("arguments", {}), Mapping) else {},
                    status=str(raw.get("status", "PENDING")),
                    resolution_ref=str(raw.get("resolution_ref", "")),
                    resolved_at_ms=int(raw.get("resolved_at_ms", 0)),
                )
                if item.status not in WORK_STATES:
                    raise BrainTaskSessionError("BE4_CHECKPOINT_WORK_STATUS_INVALID")
                restored.outstanding_work[item.work_ref] = item
            # Route tickets in a restored snapshot are considered consumed even though
            # we do not reconstruct provider responses or active turns.
            restored.consumed_route_ticket_ids = {item.route_ticket_id for item in restored.outstanding_work.values()}
            if restored.last_route_ticket_id:
                restored.consumed_route_ticket_ids.add(restored.last_route_ticket_id)
            restored.active_request = None
            self._sessions[sid] = restored
            return restored

    def retire_terminal_session(self, session_id: str) -> dict[str, Any]:
        """Release one quiescent terminal session from process-local working state."""
        with self._lock:
            session = self.session(session_id)
            if session.active_request is not None:
                raise BrainTaskSessionError("BE4_RETIRE_ACTIVE_TURN_FORBIDDEN")
            if session.status not in TERMINAL_STATES:
                raise BrainTaskSessionError("BE4_RETIRE_NON_TERMINAL_SESSION_FORBIDDEN")
            if session.pending_work():
                raise BrainTaskSessionError("BE4_RETIRE_PENDING_WORK_FORBIDDEN")
            checkpoint_ids = [
                checkpoint_id
                for checkpoint_id, checkpoint in self._checkpoints.items()
                if checkpoint.session_id == session.session_id
            ]
            summary = {
                "session_id": session.session_id,
                "goal_ref": session.goal_ref,
                "status": session.status,
                "created_at_ms": int(session.created_at_ms),
                "updated_at_ms": int(session.updated_at_ms),
                "turns_started": int(session.turns_started),
                "turns_committed": int(session.turns_committed),
                "checkpoint_count": int(session.checkpoint_count),
                "consumed_route_ticket_count": len(session.consumed_route_ticket_ids),
                "outstanding_work_count": len(session.outstanding_work),
                "checkpoint_records_released": len(checkpoint_ids),
            }
            for checkpoint_id in checkpoint_ids:
                self._checkpoints.pop(checkpoint_id, None)
            self._sessions.pop(session.session_id, None)
            self._retired_session_summaries.append(summary)
            self._retired_session_count += 1
            return dict(summary)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "brain_task_kernel_diagnostics_v0_1",
            "contract": BRAIN_TASK_SESSION_CONTRACT,
            "session_count": len(self._sessions),
            "active_turn_count": sum(1 for s in self._sessions.values() if s.active_request is not None),
            "running_session_count": sum(1 for s in self._sessions.values() if s.status == "RUNNING"),
            "checkpoint_count": len(self._checkpoints),
            "retired_session_count": int(self._retired_session_count),
            "retained_terminal_summary_count": len(self._retired_session_summaries),
            "retired_session_summary_limit": int(self._retired_session_summaries.maxlen or 0),
            "latest_retired_session_summary": (
                dict(self._retired_session_summaries[-1])
                if self._retired_session_summaries
                else {}
            ),
            "automatic_resume": False,
            "provider_invocation_present": False,
            "route_owner_invocation_present": False,
            "runtime_plan_creation_present": False,
            "runner_dispatch_present": False,
            "input_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "cognitive_state_write_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
            "background_scheduler_present": False,
        }


def brain_task_session_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_TASK_SESSION_SCHEMA,
        "contract": BRAIN_TASK_SESSION_CONTRACT,
        "long_horizon_session_present": True,
        "bounded_turn_budget_present": True,
        "one_active_turn_present": True,
        "outstanding_work_projection_present": True,
        "detached_checkpoint_present": True,
        "explicit_recovery_resume_required": True,
        "automatic_resume": False,
        "provider_invocation_present": False,
        "route_owner_invocation_present": False,
        "runtime_plan_creation_present": False,
        "runner_dispatch_present": False,
        "input_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "cognitive_state_write_authority": False,
        "capability_admission_authority": False,
        "network_authority": False,
        "second_runtime_present": False,
        "background_scheduler_present": False,
    }


__all__ = [
    "BRAIN_TASK_SESSION_CONTRACT",
    "BRAIN_TASK_POLICY_SCHEMA",
    "BRAIN_TASK_WORK_SCHEMA",
    "BRAIN_TASK_SESSION_SCHEMA",
    "BRAIN_TASK_CHECKPOINT_SCHEMA",
    "SESSION_STATES",
    "TERMINAL_STATES",
    "WORK_STATES",
    "WORK_KIND_BY_INTENT",
    "BLOCKING_WORK_KINDS",
    "BrainTaskSessionError",
    "BrainTaskPolicy",
    "BrainTaskWorkItem",
    "BrainTaskSession",
    "BrainTaskCheckpoint",
    "BrainTaskKernel",
    "brain_task_session_authority_facts",
]
