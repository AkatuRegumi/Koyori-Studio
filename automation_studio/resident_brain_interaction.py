from __future__ import annotations

"""OC2 bounded product interaction owner for admitted Resident Brain routes.

This service consumes only already-admitted BE4 work for:
- RESPOND -> product-visible Koyori reply event;
- ASK_USER -> exact pending user question plus one explicit reply;
- PROPOSE_MEMORY -> existing EC4 BrainMemoryReviewOwner candidate materialization.

It is process-local and bounded. It is not a chat runtime, memory authority,
scheduler, execution path, Runner/Input owner, or durable conversation store.
"""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import threading
from typing import Any, Mapping

from automation_studio.brain_context_projection import create_brain_context_source_fact
from automation_studio.brain_episodic_self_model import (
    BrainMemoryProposalCandidate,
    BrainMemoryReviewOwner,
    BrainTaskEpisodeStore,
    MemoryAdmissionDecision,
)
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID, UserMemoryStore


RESIDENT_BRAIN_INTERACTION_SCHEMA = "resident_brain_interaction_v0_1"
RESIDENT_BRAIN_INTERACTION_CONTRACT = (
    "oc2_process_local_bounded_existing_be4_conversation_response_user_query_and_ec4_memory_review_"
    "candidate_consumption_exact_work_identity_explicit_user_reply_plus_oc3_explicit_user_review_delegation_"
    "to_existing_usermemory_or_ec4_task_episode_authority_no_chat_runtime_no_model_memory_write_no_runtimeplan_"
    "runner_input_capture_shell_network_scheduler_second_memory_store_or_hidden_fallback_authority_v0_2"
)

EVENT_RESPOND = "RESPOND"
EVENT_ASK_USER = "ASK_USER"
EVENT_PROPOSE_MEMORY = "PROPOSE_MEMORY"
MEMORY_REVIEW_APPROVE = "APPROVE"
MEMORY_REVIEW_REJECT = "REJECT"
MEMORY_TARGET_USER = "USER_MEMORY"
MEMORY_TARGET_TASK_EXPERIENCE = "TASK_EXPERIENCE"
MEMORY_REVIEW_TARGETS = frozenset({MEMORY_TARGET_USER, MEMORY_TARGET_TASK_EXPERIENCE})
DEFAULT_EVENT_RETENTION = 64
DEFAULT_REPLY_FACT_RETENTION = 8
MAX_INTERACTION_TEXT_CHARS = 4000


class ResidentBrainInteractionError(ValueError):
    pass


def _text(value: Any, *, code: str, allow_empty: bool = False, limit: int = MAX_INTERACTION_TEXT_CHARS) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > limit:
        raise ResidentBrainInteractionError(code)
    return result


def _stable_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + sha256(raw.encode("utf-8")).hexdigest()


def _work_text(work: BrainTaskWorkItem, *, keys: tuple[str, ...]) -> str:
    arguments = dict(work.arguments or {})
    for key in keys:
        value = str(arguments.get(key, "") or "").strip()
        if value:
            return value[:MAX_INTERACTION_TEXT_CHARS]
    return str(work.summary or "").strip()[:MAX_INTERACTION_TEXT_CHARS]


@dataclass(frozen=True, slots=True)
class ResidentBrainInteractionEvent:
    sequence: int
    event_id: str
    event_kind: str
    session_id: str
    work_ref: str
    route_ticket_id: str
    source_turn_id: str
    text: str
    created_at_ms: int
    pending_user_reply: bool = False
    memory_review_candidate: Mapping[str, Any] | None = None
    schema: str = RESIDENT_BRAIN_INTERACTION_SCHEMA
    contract: str = RESIDENT_BRAIN_INTERACTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "sequence": int(self.sequence),
            "event_id": self.event_id,
            "event_kind": self.event_kind,
            "session_id": self.session_id,
            "work_ref": self.work_ref,
            "route_ticket_id": self.route_ticket_id,
            "source_turn_id": self.source_turn_id,
            "text": self.text,
            "created_at_ms": int(self.created_at_ms),
            "pending_user_reply": bool(self.pending_user_reply),
            "memory_review_candidate": deepcopy(dict(self.memory_review_candidate or {})),
            "process_local": True,
            "durable_conversation_history": False,
            "memory_write_authority": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "automatic_followup": False,
        }


class ResidentBrainInteractionService:
    def __init__(
        self,
        task_kernel: BrainTaskKernel,
        *,
        memory_review_owner: BrainMemoryReviewOwner | None = None,
        user_memory_store: UserMemoryStore | None = None,
        task_episode_store: BrainTaskEpisodeStore | None = None,
        event_retention: int = DEFAULT_EVENT_RETENTION,
        reply_fact_retention: int = DEFAULT_REPLY_FACT_RETENTION,
        now_ms: Any,
    ) -> None:
        if not isinstance(task_kernel, BrainTaskKernel):
            raise ResidentBrainInteractionError("OC2_TASK_KERNEL_REQUIRED")
        if not 1 <= int(event_retention) <= 512:
            raise ResidentBrainInteractionError("OC2_EVENT_RETENTION_INVALID")
        if not 1 <= int(reply_fact_retention) <= 64:
            raise ResidentBrainInteractionError("OC2_REPLY_FACT_RETENTION_INVALID")
        self._kernel = task_kernel
        self._memory_review_owner = memory_review_owner
        self._user_memory_store = user_memory_store
        self._task_episode_store = task_episode_store
        self._event_retention = int(event_retention)
        self._reply_fact_retention = int(reply_fact_retention)
        self._now_ms = now_ms
        self._lock = threading.RLock()
        self._events: deque[ResidentBrainInteractionEvent] = deque(maxlen=self._event_retention)
        self._reply_facts: deque[Any] = deque(maxlen=self._reply_fact_retention)
        self._sequence = 0
        self._pending_query_event_id = ""
        self._pending_memory_event_id = ""

    def _pending_work(self, session_id: str, work_ref: str, *, work_kind: str, route_owner: str) -> BrainTaskWorkItem:
        session = self._kernel.session(session_id)
        try:
            work = session.outstanding_work[work_ref]
        except KeyError as exc:
            raise ResidentBrainInteractionError("OC2_WORK_NOT_FOUND") from exc
        if work.status != "PENDING":
            raise ResidentBrainInteractionError("OC2_WORK_NOT_PENDING")
        if work.work_kind != work_kind:
            raise ResidentBrainInteractionError("OC2_WORK_KIND_MISMATCH")
        if work.route_owner != route_owner:
            raise ResidentBrainInteractionError("OC2_ROUTE_OWNER_MISMATCH")
        return work

    def _append(
        self,
        *,
        event_kind: str,
        session_id: str,
        work: BrainTaskWorkItem,
        text: str,
        pending_user_reply: bool = False,
        memory_review_candidate: Mapping[str, Any] | None = None,
        now_ms: int,
    ) -> ResidentBrainInteractionEvent:
        with self._lock:
            self._sequence += 1
            sequence = self._sequence
            identity = {
                "sequence": sequence,
                "event_kind": event_kind,
                "session_id": session_id,
                "work_ref": work.work_ref,
                "route_ticket_id": work.route_ticket_id,
                "source_turn_id": work.source_turn_id,
            }
            event = ResidentBrainInteractionEvent(
                sequence=sequence,
                event_id="resident.brain.interaction." + _stable_hash(identity).split(":", 1)[1][:32],
                event_kind=event_kind,
                session_id=session_id,
                work_ref=work.work_ref,
                route_ticket_id=work.route_ticket_id,
                source_turn_id=work.source_turn_id,
                text=_text(text, code="OC2_INTERACTION_TEXT_INVALID"),
                created_at_ms=int(now_ms),
                pending_user_reply=bool(pending_user_reply),
                memory_review_candidate=deepcopy(dict(memory_review_candidate or {})),
            )
            self._events.append(event)
            if event_kind == EVENT_ASK_USER and pending_user_reply:
                self._pending_query_event_id = event.event_id
            if event_kind == EVENT_PROPOSE_MEMORY:
                self._pending_memory_event_id = event.event_id
            return event

    def consume_response(self, *, session_id: str, work_ref: str, now_ms: int | None = None) -> dict[str, Any]:
        work = self._pending_work(
            session_id,
            work_ref,
            work_kind="CONVERSATION_RESPONSE",
            route_owner="resident.conversation.response_candidate",
        )
        now = int(now_ms if now_ms is not None else self._now_ms())
        event = self._append(
            event_kind=EVENT_RESPOND,
            session_id=session_id,
            work=work,
            text=_work_text(work, keys=("text", "message", "response")),
            now_ms=now,
        )
        self._kernel.resolve_work(
            session_id,
            work_ref,
            resolution_ref=f"resident.interaction.respond:{event.event_id}",
            now_ms=now,
        )
        delivered_fact = create_brain_context_source_fact(
            kind="COGNITIVE_STATE",
            ref=f"resident.response.delivered.{event.event_id}",
            source_schema="resident_brain_response_publication_v0_1",
            payload={
                "session_id": session_id,
                "event_id": event.event_id,
                "work_ref": work_ref,
                "response_published_to_product_interaction": True,
                "response_text": event.text,
                "durable_conversation_history": False,
            },
            summary=f"Koyori response was published to the bounded product interaction surface: {event.text}",
            observed_at_ms=now,
            freshness="FRESH",
            priority=95,
            provenance_refs=(work.route_ticket_id,),
            relevance_terms=("response", "delivered", "user", "conversation"),
        )
        with self._lock:
            self._reply_facts.append(delivered_fact)
        return {
            "ok": True,
            "reason": "OC2_RESPONSE_CONSUMED",
            "event": event.to_dict(),
            "work_resolved": True,
            "automatic_followup": False,
        }

    def consume_user_query(self, *, session_id: str, work_ref: str, now_ms: int | None = None) -> dict[str, Any]:
        work = self._pending_work(
            session_id,
            work_ref,
            work_kind="USER_QUERY",
            route_owner="resident.conversation.user_query_candidate",
        )
        with self._lock:
            if self._pending_query_event_id:
                raise ResidentBrainInteractionError("OC2_PENDING_USER_QUERY_ALREADY_EXISTS")
        now = int(now_ms if now_ms is not None else self._now_ms())
        event = self._append(
            event_kind=EVENT_ASK_USER,
            session_id=session_id,
            work=work,
            text=_work_text(work, keys=("question", "prompt", "text", "message")),
            pending_user_reply=True,
            now_ms=now,
        )
        return {
            "ok": True,
            "reason": "OC2_USER_QUERY_PRESENTED",
            "event": event.to_dict(),
            "work_resolved": False,
            "user_reply_required": True,
        }

    def consume_memory_proposal(self, *, session_id: str, work_ref: str, now_ms: int | None = None) -> dict[str, Any]:
        work = self._pending_work(
            session_id,
            work_ref,
            work_kind="MEMORY_REVIEW_PROPOSAL",
            route_owner="memory.review_candidate",
        )
        if self._memory_review_owner is None:
            raise ResidentBrainInteractionError("OC2_MEMORY_REVIEW_OWNER_UNAVAILABLE")
        with self._lock:
            if self._pending_memory_event_id:
                raise ResidentBrainInteractionError("OC2_PENDING_MEMORY_REVIEW_ALREADY_EXISTS")
        candidate = self._memory_review_owner.materialize_candidate(session_id, work_ref)
        now = int(now_ms if now_ms is not None else self._now_ms())
        event = self._append(
            event_kind=EVENT_PROPOSE_MEMORY,
            session_id=session_id,
            work=work,
            text=f"我想把这件事记下来：{candidate.summary}",
            memory_review_candidate=candidate.to_dict(),
            now_ms=now,
        )
        return {
            "ok": True,
            "reason": "OC2_MEMORY_REVIEW_CANDIDATE_PRESENTED",
            "event": event.to_dict(),
            "work_resolved": False,
            "explicit_memory_review_required": True,
            "memory_written": False,
        }

    def submit_user_reply(
        self,
        *,
        session_id: str,
        work_ref: str,
        event_id: str,
        reply_text: str,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        sid = _text(session_id, code="OC2_REPLY_SESSION_REQUIRED", limit=512)
        work_identity = _text(work_ref, code="OC2_REPLY_WORK_REQUIRED", limit=512)
        expected_event = _text(event_id, code="OC2_REPLY_EVENT_REQUIRED", limit=512)
        reply = _text(reply_text, code="OC2_REPLY_TEXT_REQUIRED")
        with self._lock:
            if self._pending_query_event_id != expected_event:
                raise ResidentBrainInteractionError("OC2_REPLY_EVENT_NOT_CURRENT")
            matches = [item for item in self._events if item.event_id == expected_event]
            if len(matches) != 1:
                raise ResidentBrainInteractionError("OC2_REPLY_EVENT_NOT_FOUND")
            event = matches[0]
        if event.session_id != sid or event.work_ref != work_identity or event.event_kind != EVENT_ASK_USER:
            raise ResidentBrainInteractionError("OC2_REPLY_IDENTITY_MISMATCH")
        self._pending_work(
            sid,
            work_identity,
            work_kind="USER_QUERY",
            route_owner="resident.conversation.user_query_candidate",
        )
        now = int(now_ms if now_ms is not None else self._now_ms())
        resolved = self._kernel.resolve_work(
            sid,
            work_identity,
            resolution_ref=f"resident.interaction.user-reply:{expected_event}",
            now_ms=now,
        )
        fact = create_brain_context_source_fact(
            kind="USER_CONTEXT",
            ref=f"resident.user.reply.{expected_event}",
            source_schema="resident_brain_user_reply_v0_1",
            payload={
                "session_id": sid,
                "event_id": expected_event,
                "work_ref": work_identity,
                "reply_text": reply,
                "explicit_user_reply": True,
                "durable_memory_admission": False,
            },
            summary=f"User replied to Koyori's explicit question: {reply}",
            observed_at_ms=now,
            freshness="FRESH",
            priority=100,
            provenance_refs=(event.route_ticket_id,),
            relevance_terms=("user", "reply", "question", "clarification"),
        )
        with self._lock:
            self._reply_facts.append(fact)
            self._pending_query_event_id = ""
        return {
            "ok": True,
            "reason": "OC2_USER_REPLY_ACCEPTED",
            "session_id": sid,
            "work_ref": work_identity,
            "event_id": expected_event,
            "resolved_work": resolved.to_dict(),
            "reply_text_persisted": False,
            "memory_written": False,
            "execution_authority": False,
            "resume_required": True,
        }

    def review_memory_candidate(
        self,
        *,
        session_id: str,
        work_ref: str,
        event_id: str,
        decision: str,
        target_kind: str = "",
        review_text: str = "",
        user_scope_id: str = DEFAULT_USER_SCOPE_ID,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Resolve one exact pending PROPOSE_MEMORY through an existing memory authority.

        The provider candidate never writes memory.  APPROVE requires the local user
        to choose either the existing PM1 UserMemory authority or the existing EC4
        task-episode authority.  Strategy Memory is intentionally not a target here;
        it keeps its verified/reviewed terminal learning path.
        """
        sid = _text(session_id, code="OC3_REVIEW_SESSION_REQUIRED", limit=512)
        work_identity = _text(work_ref, code="OC3_REVIEW_WORK_REQUIRED", limit=512)
        expected_event = _text(event_id, code="OC3_REVIEW_EVENT_REQUIRED", limit=512)
        normalized_decision = _text(decision, code="OC3_REVIEW_DECISION_REQUIRED", limit=32).upper()
        if normalized_decision not in {MEMORY_REVIEW_APPROVE, MEMORY_REVIEW_REJECT}:
            raise ResidentBrainInteractionError("OC3_REVIEW_DECISION_UNSUPPORTED")
        target = str(target_kind or "").strip().upper()
        if normalized_decision == MEMORY_REVIEW_APPROVE and target not in MEMORY_REVIEW_TARGETS:
            raise ResidentBrainInteractionError("OC3_REVIEW_TARGET_REQUIRED")
        if normalized_decision == MEMORY_REVIEW_REJECT:
            target = ""

        with self._lock:
            if self._pending_memory_event_id != expected_event:
                raise ResidentBrainInteractionError("OC3_REVIEW_EVENT_NOT_CURRENT")
            matches = [item for item in self._events if item.event_id == expected_event]
            if len(matches) != 1:
                raise ResidentBrainInteractionError("OC3_REVIEW_EVENT_NOT_FOUND")
            event = matches[0]
        if event.session_id != sid or event.work_ref != work_identity or event.event_kind != EVENT_PROPOSE_MEMORY:
            raise ResidentBrainInteractionError("OC3_REVIEW_IDENTITY_MISMATCH")
        if self._memory_review_owner is None:
            raise ResidentBrainInteractionError("OC3_MEMORY_REVIEW_OWNER_UNAVAILABLE")

        candidate = self._memory_review_owner.materialize_candidate(sid, work_identity)
        if not isinstance(candidate, BrainMemoryProposalCandidate):
            raise ResidentBrainInteractionError("OC3_MEMORY_CANDIDATE_INVALID")
        presented = dict(event.memory_review_candidate or {})
        if str(presented.get("candidate_id", "") or "") != candidate.candidate_id:
            raise ResidentBrainInteractionError("OC3_MEMORY_CANDIDATE_CHANGED")

        now = int(now_ms if now_ms is not None else self._now_ms())
        approved = normalized_decision == MEMORY_REVIEW_APPROVE
        decision_ref = "resident.memory.review." + _stable_hash(
            {
                "event_id": expected_event,
                "candidate_id": candidate.candidate_id,
                "decision": normalized_decision,
                "target": target,
                "decided_at_ms": now,
            }
        ).split(":", 1)[1][:32]
        admission = MemoryAdmissionDecision(
            decision_ref=decision_ref,
            approved=approved,
            reviewer_kind="USER_APPROVED",
            reason_ref=(
                "resident.memory.user_approved"
                if approved
                else "resident.memory.user_rejected"
            ),
            decided_at_ms=now,
        )

        if not approved:
            resolved = self._memory_review_owner.reject(candidate, decision=admission)
            memory_result: dict[str, Any] = {}
            memory_written = False
            authority = "none"
        else:
            text = _text(
                review_text or candidate.summary,
                code="OC3_REVIEW_TEXT_REQUIRED",
                limit=2000,
            )
            if target == MEMORY_TARGET_USER:
                if self._user_memory_store is None:
                    raise ResidentBrainInteractionError("OC3_USER_MEMORY_AUTHORITY_UNAVAILABLE")
                user_snapshot = self._user_memory_store.snapshot(user_scope_id=user_scope_id)
                fact_id = "resident.memory." + sha256(candidate.candidate_id.encode("utf-8")).hexdigest()[:32]
                fact = self._user_memory_store.admit_fact(
                    user_scope_id=user_scope_id,
                    fact_id=fact_id,
                    category="resident_memory",
                    predicate="user_approved_memory",
                    value={"text": text},
                    provenance={
                        "source_kind": "explicit_user",
                        "source_id": decision_ref,
                        "evidence_refs": list(candidate.evidence_refs[:16]),
                        "note": "Explicit OC3 user approval of a provider candidate; provider held no write authority.",
                    },
                    expected_repository_revision=user_snapshot.repository_revision,
                    expected_fact_revision=0,
                    privacy_class="personal",
                    retention_policy="until_forget",
                    now_ms=now,
                )
                resolved = self._memory_review_owner.resolve_after_external_admission(
                    candidate,
                    decision=admission,
                    resolution_ref=f"user.memory.admitted:{fact_id}",
                )
                memory_result = {
                    "user_memory_fact": deepcopy(fact),
                    "user_scope_id": user_scope_id,
                }
                memory_written = True
                authority = "UserMemoryStore"
            else:
                if self._task_episode_store is None:
                    raise ResidentBrainInteractionError("OC3_TASK_EPISODE_AUTHORITY_UNAVAILABLE")
                episode_state = self._task_episode_store.load()
                episode_id = "brain.episode.review." + sha256(candidate.candidate_id.encode("utf-8")).hexdigest()[:32]
                episode = self._memory_review_owner.admit_task_episode(
                    candidate,
                    decision=admission,
                    episode_id=episode_id,
                    event_kind="MEMORY_REVIEW",
                    outcome="COMPLETED",
                    summary=text,
                    expected_repository_revision=int(episode_state.get("revision", 0) or 0),
                )
                resolved = self._kernel.session(sid).outstanding_work[work_identity]
                memory_result = {"task_episode": deepcopy(episode)}
                memory_written = True
                authority = "BrainTaskEpisodeStore"

        with self._lock:
            self._pending_memory_event_id = ""
        return {
            "ok": True,
            "reason": "OC3_MEMORY_REVIEW_APPLIED",
            "session_id": sid,
            "work_ref": work_identity,
            "event_id": expected_event,
            "decision": normalized_decision,
            "target_kind": target,
            "decision_ref": decision_ref,
            "memory_written": memory_written,
            "memory_authority": authority,
            "memory_result": memory_result,
            "resolved_work": resolved.to_dict(),
            "provider_memory_write_authority": False,
            "strategy_memory_write_attempted": False,
            "resume_required": True,
        }

    def source_facts(self, session_id: str) -> tuple[Any, ...]:
        sid = str(session_id or "").strip()
        if not sid:
            return ()
        with self._lock:
            return tuple(
                item
                for item in self._reply_facts
                if str(item.payload.get("session_id", "") or "") == sid
            )

    def snapshot(self, *, after_sequence: int = 0) -> dict[str, Any]:
        cursor = max(0, int(after_sequence))
        with self._lock:
            events = [item.to_dict() for item in self._events if item.sequence > cursor]
            pending_query = next(
                (item.to_dict() for item in reversed(self._events) if item.event_id == self._pending_query_event_id),
                {},
            )
            pending_memory = next(
                (item.to_dict() for item in reversed(self._events) if item.event_id == self._pending_memory_event_id),
                {},
            )
            latest_sequence = self._sequence
        return {
            "schema": RESIDENT_BRAIN_INTERACTION_SCHEMA,
            "contract": RESIDENT_BRAIN_INTERACTION_CONTRACT,
            "available": True,
            "after_sequence": cursor,
            "latest_sequence": int(latest_sequence),
            "event_count": len(events),
            "events": events,
            "pending_user_query": pending_query,
            "pending_memory_review": pending_memory,
            "process_local": True,
            "durable_conversation_history": False,
            "memory_write_authority": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "background_scheduler_present": False,
        }

    def diagnostics(self) -> dict[str, Any]:
        return self.snapshot(after_sequence=max(0, self._sequence - self._event_retention))


__all__ = [
    "RESIDENT_BRAIN_INTERACTION_SCHEMA",
    "RESIDENT_BRAIN_INTERACTION_CONTRACT",
    "EVENT_RESPOND",
    "EVENT_ASK_USER",
    "EVENT_PROPOSE_MEMORY",
    "MEMORY_REVIEW_APPROVE",
    "MEMORY_REVIEW_REJECT",
    "MEMORY_TARGET_USER",
    "MEMORY_TARGET_TASK_EXPERIENCE",
    "MEMORY_REVIEW_TARGETS",
    "ResidentBrainInteractionError",
    "ResidentBrainInteractionEvent",
    "ResidentBrainInteractionService",
]
