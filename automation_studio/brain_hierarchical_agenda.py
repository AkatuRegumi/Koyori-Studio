from __future__ import annotations

"""EC3 hierarchical Goal / Milestone / Subtask agenda coordination for Brain Embodiment.

EC3 turns BE4's intentionally flat outstanding-work ledger into a bounded cognitive
*coordination view*.  It lets product code organize one BE4 session as:

    Goal -> Milestones -> Subtasks -> dependencies / waits / BE4 work bindings

The agenda is not an executor and is deliberately explicit-call only.  It never
invokes a Brain provider or route owner, never dispatches RuntimePlan/Runner work,
never owns timers/events/input, and never mutates SceneState, memory, capability
admission, trust, or network state.  Dependency readiness is recomputed only when
product code explicitly calls ``refresh`` (or another state-transition method).

Detached checkpoints preserve hierarchy metadata only.  Restoring a checkpoint
requires an already-existing matching BE4 session and leaves the agenda behind an
explicit recovery acknowledgement gate; it never resumes execution or old work.
"""

from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import time
import uuid
from typing import Any, Mapping, Sequence

from automation_studio.brain_context_projection import BrainContextSourceFact, create_brain_context_source_fact
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskSessionError


BRAIN_HIERARCHICAL_AGENDA_CONTRACT = (
    "ec3_bounded_hierarchical_goal_milestone_subtask_agenda_over_existing_be4_session_"
    "explicit_dependency_wait_and_be4_work_gates_explicit_call_readiness_refresh_bounded_"
    "frontier_projection_detached_checkpoint_restore_requires_matching_be4_session_and_"
    "explicit_recovery_ack_no_provider_route_owner_runtimeplan_runner_input_capture_memory_"
    "scene_capability_trust_network_scheduler_timer_eventloop_auto_dispatch_or_auto_resume_v0_1"
)
BRAIN_AGENDA_ITEM_SCHEMA = "brain_hierarchical_agenda_item_v0_1"
BRAIN_AGENDA_SCHEMA = "brain_hierarchical_agenda_v0_1"
BRAIN_AGENDA_CHECKPOINT_SCHEMA = "brain_hierarchical_agenda_checkpoint_v0_1"
BRAIN_AGENDA_SOURCE_SCHEMA = "brain_hierarchical_agenda_projection_v0_1"

AGENDA_ITEM_KINDS = frozenset({"GOAL", "MILESTONE", "SUBTASK"})
AGENDA_STATES = frozenset({"PLANNED", "READY", "BLOCKED", "WAITING", "IN_PROGRESS", "COMPLETED", "CANCELLED"})
AGENDA_TERMINAL_STATES = frozenset({"COMPLETED", "CANCELLED"})

MAX_AGENDA_ITEMS = 256
MAX_DEPENDENCIES_PER_ITEM = 32
MAX_WORK_REFS_PER_ITEM = 32
MAX_FRONTIER_REFS = 16
MAX_IDENTIFIER_CHARS = 512
MAX_TITLE_CHARS = 512
MAX_SUMMARY_CHARS = 4_000
DEFAULT_SOURCE_TTL_MS = 60_000


class BrainHierarchicalAgendaError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise BrainHierarchicalAgendaError("EC3_JSON_INVALID") from exc


def _hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, limit: int = MAX_IDENTIFIER_CHARS, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and allow_empty:
        return ""
    if not text or len(text) > limit or any(ord(ch) < 9 for ch in text):
        raise BrainHierarchicalAgendaError(code)
    return text


def _refs(values: Sequence[str], *, code: str, limit: int) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)) or len(values) > limit:
        raise BrainHierarchicalAgendaError(code)
    result: list[str] = []
    for raw in values:
        ref = _text(raw, code=code)
        if ref not in result:
            result.append(ref)
    return tuple(result)


def _priority(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise BrainHierarchicalAgendaError("EC3_PRIORITY_INVALID")
    return int(value)


def _timestamp(value: Any, *, code: str, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BrainHierarchicalAgendaError(code)
    if value < 0 or (value == 0 and not allow_zero):
        raise BrainHierarchicalAgendaError(code)
    return int(value)


@dataclass(frozen=True, slots=True)
class BrainAgendaItem:
    item_ref: str
    item_kind: str
    parent_ref: str
    title: str
    summary: str
    dependency_refs: tuple[str, ...]
    bound_work_refs: tuple[str, ...]
    wait_ref: str
    wait_reason: str
    state: str
    priority: int
    created_at_ms: int
    updated_at_ms: int
    completed_at_ms: int = 0
    resolution_ref: str = ""
    schema: str = BRAIN_AGENDA_ITEM_SCHEMA

    def __post_init__(self) -> None:
        _text(self.item_ref, code="EC3_ITEM_REF_INVALID")
        kind = _text(self.item_kind, code="EC3_ITEM_KIND_INVALID", limit=64).upper()
        if kind not in AGENDA_ITEM_KINDS:
            raise BrainHierarchicalAgendaError("EC3_ITEM_KIND_UNSUPPORTED")
        object.__setattr__(self, "item_kind", kind)
        _text(self.parent_ref, code="EC3_PARENT_REF_INVALID", allow_empty=True)
        _text(self.title, code="EC3_TITLE_INVALID", limit=MAX_TITLE_CHARS)
        _text(self.summary, code="EC3_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS, allow_empty=True)
        _refs(self.dependency_refs, code="EC3_DEPENDENCY_REFS_INVALID", limit=MAX_DEPENDENCIES_PER_ITEM)
        _refs(self.bound_work_refs, code="EC3_BOUND_WORK_REFS_INVALID", limit=MAX_WORK_REFS_PER_ITEM)
        _text(self.wait_ref, code="EC3_WAIT_REF_INVALID", allow_empty=True)
        _text(self.wait_reason, code="EC3_WAIT_REASON_INVALID", limit=1_000, allow_empty=True)
        state = _text(self.state, code="EC3_STATE_INVALID", limit=64).upper()
        if state not in AGENDA_STATES:
            raise BrainHierarchicalAgendaError("EC3_STATE_UNSUPPORTED")
        object.__setattr__(self, "state", state)
        _priority(self.priority)
        _timestamp(self.created_at_ms, code="EC3_CREATED_AT_INVALID")
        _timestamp(self.updated_at_ms, code="EC3_UPDATED_AT_INVALID")
        _timestamp(self.completed_at_ms, code="EC3_COMPLETED_AT_INVALID", allow_zero=True)
        _text(self.resolution_ref, code="EC3_RESOLUTION_REF_INVALID", allow_empty=True)
        if self.updated_at_ms < self.created_at_ms:
            raise BrainHierarchicalAgendaError("EC3_ITEM_TIME_ORDER_INVALID")
        if state == "COMPLETED":
            if self.completed_at_ms <= 0 or not self.resolution_ref:
                raise BrainHierarchicalAgendaError("EC3_COMPLETION_METADATA_REQUIRED")
        elif self.completed_at_ms or self.resolution_ref:
            raise BrainHierarchicalAgendaError("EC3_NONCOMPLETED_HAS_COMPLETION_METADATA")
        if bool(self.wait_ref) != bool(self.wait_reason):
            raise BrainHierarchicalAgendaError("EC3_WAIT_METADATA_INCOMPLETE")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "item_ref": self.item_ref,
            "item_kind": self.item_kind,
            "parent_ref": self.parent_ref,
            "title": self.title,
            "summary": self.summary,
            "dependency_refs": list(self.dependency_refs),
            "bound_work_refs": list(self.bound_work_refs),
            "wait_ref": self.wait_ref,
            "wait_reason": self.wait_reason,
            "state": self.state,
            "priority": self.priority,
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "completed_at_ms": self.completed_at_ms,
            "resolution_ref": self.resolution_ref,
            "coordination_only": True,
            "execution_authority": False,
        }


@dataclass(slots=True)
class BrainHierarchicalAgenda:
    agenda_id: str
    session_id: str
    goal_ref: str
    root_item_ref: str
    created_at_ms: int
    updated_at_ms: int
    revision: int = 1
    items: dict[str, BrainAgendaItem] = field(default_factory=dict)
    recovery_required: bool = False
    restored_from_checkpoint_id: str = ""
    schema: str = BRAIN_AGENDA_SCHEMA

    def children_of(self, item_ref: str) -> tuple[BrainAgendaItem, ...]:
        return tuple(
            sorted(
                (item for item in self.items.values() if item.parent_ref == item_ref),
                key=lambda item: (-item.priority, item.created_at_ms, item.item_ref),
            )
        )

    def counts(self) -> dict[str, int]:
        result = {state: 0 for state in sorted(AGENDA_STATES)}
        for item in self.items.values():
            result[item.state] += 1
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": BRAIN_HIERARCHICAL_AGENDA_CONTRACT,
            "agenda_id": self.agenda_id,
            "session_id": self.session_id,
            "goal_ref": self.goal_ref,
            "root_item_ref": self.root_item_ref,
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "revision": self.revision,
            "recovery_required": self.recovery_required,
            "restored_from_checkpoint_id": self.restored_from_checkpoint_id,
            "item_count": len(self.items),
            "state_counts": self.counts(),
            "items": [self.items[ref].to_dict() for ref in sorted(self.items)],
            "coordination_only": True,
            "automatic_progression": False,
            "background_scheduler_present": False,
            "provider_invoked": False,
            "route_owner_invoked": False,
            "runtime_plan_created": False,
            "runner_dispatched": False,
            "input_authority": False,
            "capture_authority": False,
            "memory_mutated": False,
            "scene_state_mutated": False,
            "capability_admitted": False,
            "trust_mutated": False,
            "network_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BrainHierarchicalAgendaCheckpoint:
    checkpoint_id: str
    agenda_id: str
    session_id: str
    created_at_ms: int
    snapshot: Mapping[str, Any]
    snapshot_hash: str
    schema: str = BRAIN_AGENDA_CHECKPOINT_SCHEMA
    contract: str = BRAIN_HIERARCHICAL_AGENDA_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "checkpoint_id": self.checkpoint_id,
            "agenda_id": self.agenda_id,
            "session_id": self.session_id,
            "created_at_ms": self.created_at_ms,
            "snapshot": dict(self.snapshot),
            "snapshot_hash": self.snapshot_hash,
            "detached_snapshot_only": True,
            "auto_persisted": False,
            "auto_resumed": False,
            "execution_authority": False,
        }


class BrainHierarchicalAgendaKernel:
    """Bounded explicit-call hierarchy coordinator over an existing BE4 kernel."""

    def __init__(self, task_kernel: BrainTaskKernel) -> None:
        if not isinstance(task_kernel, BrainTaskKernel):
            raise BrainHierarchicalAgendaError("EC3_TASK_KERNEL_REQUIRED")
        self._task_kernel = task_kernel
        self._agendas: dict[str, BrainHierarchicalAgenda] = {}
        self._checkpoints: dict[str, BrainHierarchicalAgendaCheckpoint] = {}

    def agenda(self, agenda_id: str) -> BrainHierarchicalAgenda:
        try:
            return self._agendas[agenda_id]
        except KeyError as exc:
            raise BrainHierarchicalAgendaError("EC3_AGENDA_NOT_FOUND") from exc

    def _session_for(self, agenda: BrainHierarchicalAgenda):
        try:
            session = self._task_kernel.session(agenda.session_id)
        except BrainTaskSessionError as exc:
            raise BrainHierarchicalAgendaError("EC3_BE4_SESSION_NOT_FOUND") from exc
        if session.goal_ref != agenda.goal_ref:
            raise BrainHierarchicalAgendaError("EC3_BE4_GOAL_MISMATCH")
        return session

    def _require_mutable(self, agenda: BrainHierarchicalAgenda) -> None:
        if agenda.recovery_required:
            raise BrainHierarchicalAgendaError("EC3_EXPLICIT_RECOVERY_ACK_REQUIRED")

    def _touch(self, agenda: BrainHierarchicalAgenda, now: int) -> None:
        agenda.revision += 1
        agenda.updated_at_ms = now

    def create_agenda(
        self,
        *,
        session_id: str,
        goal_title: str,
        goal_summary: str = "",
        agenda_id: str | None = None,
        root_item_ref: str | None = None,
        priority: int = 100,
        now_ms: int | None = None,
    ) -> BrainHierarchicalAgenda:
        sid = _text(session_id, code="EC3_SESSION_ID_INVALID")
        try:
            session = self._task_kernel.session(sid)
        except BrainTaskSessionError as exc:
            raise BrainHierarchicalAgendaError("EC3_BE4_SESSION_NOT_FOUND") from exc
        aid = _text(agenda_id or f"brain.agenda.{uuid.uuid4().hex}", code="EC3_AGENDA_ID_INVALID")
        if aid in self._agendas:
            raise BrainHierarchicalAgendaError("EC3_AGENDA_ALREADY_EXISTS")
        root_ref = _text(root_item_ref or f"{aid}.goal", code="EC3_ROOT_REF_INVALID")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        _timestamp(now, code="EC3_TIME_INVALID")
        root = BrainAgendaItem(
            item_ref=root_ref,
            item_kind="GOAL",
            parent_ref="",
            title=_text(goal_title, code="EC3_GOAL_TITLE_INVALID", limit=MAX_TITLE_CHARS),
            summary=_text(goal_summary, code="EC3_GOAL_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS, allow_empty=True),
            dependency_refs=(),
            bound_work_refs=(),
            wait_ref="",
            wait_reason="",
            state="READY",
            priority=_priority(priority),
            created_at_ms=now,
            updated_at_ms=now,
        )
        agenda = BrainHierarchicalAgenda(
            agenda_id=aid,
            session_id=sid,
            goal_ref=session.goal_ref,
            root_item_ref=root_ref,
            created_at_ms=now,
            updated_at_ms=now,
            items={root_ref: root},
        )
        self._agendas[aid] = agenda
        return agenda

    def add_item(
        self,
        agenda_id: str,
        *,
        item_ref: str,
        item_kind: str,
        parent_ref: str,
        title: str,
        summary: str = "",
        dependency_refs: Sequence[str] = (),
        priority: int = 50,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        if len(agenda.items) >= MAX_AGENDA_ITEMS:
            raise BrainHierarchicalAgendaError("EC3_ITEM_BUDGET_EXHAUSTED")
        ref = _text(item_ref, code="EC3_ITEM_REF_INVALID")
        if ref in agenda.items:
            raise BrainHierarchicalAgendaError("EC3_ITEM_ALREADY_EXISTS")
        parent_key = _text(parent_ref, code="EC3_PARENT_REF_INVALID")
        try:
            parent = agenda.items[parent_key]
        except KeyError as exc:
            raise BrainHierarchicalAgendaError("EC3_PARENT_NOT_FOUND") from exc
        kind = _text(item_kind, code="EC3_ITEM_KIND_INVALID", limit=64).upper()
        allowed_parent_kind = {"MILESTONE": "GOAL", "SUBTASK": "MILESTONE"}.get(kind)
        if allowed_parent_kind is None or parent.item_kind != allowed_parent_kind:
            raise BrainHierarchicalAgendaError("EC3_HIERARCHY_KIND_INVALID")
        dependencies = _refs(dependency_refs, code="EC3_DEPENDENCY_REFS_INVALID", limit=MAX_DEPENDENCIES_PER_ITEM)
        for dep in dependencies:
            if dep == ref:
                raise BrainHierarchicalAgendaError("EC3_SELF_DEPENDENCY_FORBIDDEN")
            if dep not in agenda.items:
                raise BrainHierarchicalAgendaError("EC3_DEPENDENCY_NOT_FOUND")
            if dep == parent_key:
                raise BrainHierarchicalAgendaError("EC3_PARENT_AS_DEPENDENCY_FORBIDDEN")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        item = BrainAgendaItem(
            item_ref=ref,
            item_kind=kind,
            parent_ref=parent_key,
            title=_text(title, code="EC3_TITLE_INVALID", limit=MAX_TITLE_CHARS),
            summary=_text(summary, code="EC3_SUMMARY_INVALID", limit=MAX_SUMMARY_CHARS, allow_empty=True),
            dependency_refs=dependencies,
            bound_work_refs=(),
            wait_ref="",
            wait_reason="",
            state="PLANNED",
            priority=_priority(priority),
            created_at_ms=now,
            updated_at_ms=now,
        )
        agenda.items[ref] = item
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[ref]

    def bind_work(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        work_ref: str,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        session = self._session_for(agenda)
        item = self._item(agenda, item_ref)
        if item.state in AGENDA_TERMINAL_STATES:
            raise BrainHierarchicalAgendaError("EC3_TERMINAL_ITEM_IMMUTABLE")
        work_key = _text(work_ref, code="EC3_WORK_REF_INVALID")
        if work_key not in session.outstanding_work:
            raise BrainHierarchicalAgendaError("EC3_BE4_WORK_NOT_FOUND")
        refs = list(item.bound_work_refs)
        if work_key not in refs:
            if len(refs) >= MAX_WORK_REFS_PER_ITEM:
                raise BrainHierarchicalAgendaError("EC3_BOUND_WORK_BUDGET_EXHAUSTED")
            refs.append(work_key)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.items[item.item_ref] = replace(item, bound_work_refs=tuple(refs), updated_at_ms=now)
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[item.item_ref]

    def mark_waiting(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        wait_ref: str,
        reason: str,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        item = self._item(agenda, item_ref)
        if item.state in AGENDA_TERMINAL_STATES:
            raise BrainHierarchicalAgendaError("EC3_TERMINAL_ITEM_IMMUTABLE")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.items[item.item_ref] = replace(
            item,
            wait_ref=_text(wait_ref, code="EC3_WAIT_REF_INVALID"),
            wait_reason=_text(reason, code="EC3_WAIT_REASON_INVALID", limit=1_000),
            state="WAITING",
            updated_at_ms=now,
        )
        self._touch(agenda, now)
        return agenda.items[item.item_ref]

    def clear_wait(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        wait_ref: str,
        resolution_ref: str,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        item = self._item(agenda, item_ref)
        if not item.wait_ref:
            raise BrainHierarchicalAgendaError("EC3_ITEM_NOT_WAITING")
        if _text(wait_ref, code="EC3_WAIT_REF_INVALID") != item.wait_ref:
            raise BrainHierarchicalAgendaError("EC3_WAIT_REF_MISMATCH")
        _text(resolution_ref, code="EC3_WAIT_RESOLUTION_REF_INVALID")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.items[item.item_ref] = replace(item, wait_ref="", wait_reason="", state="PLANNED", updated_at_ms=now)
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[item.item_ref]

    def start_item(self, agenda_id: str, item_ref: str, *, now_ms: int | None = None) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        item = self._item(agenda, item_ref)
        if item.state != "READY":
            raise BrainHierarchicalAgendaError("EC3_ITEM_NOT_READY")
        agenda.items[item.item_ref] = replace(item, state="IN_PROGRESS", updated_at_ms=now)
        self._touch(agenda, now)
        return agenda.items[item.item_ref]

    def complete_item(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        resolution_ref: str,
        now_ms: int | None = None,
        historical_completed_at_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        item = self._item(agenda, item_ref)
        if item.state not in {"READY", "IN_PROGRESS"}:
            raise BrainHierarchicalAgendaError("EC3_ITEM_NOT_COMPLETABLE")
        children = agenda.children_of(item.item_ref)
        if any(child.state != "COMPLETED" for child in children):
            raise BrainHierarchicalAgendaError("EC3_CHILDREN_NOT_COMPLETED")
        blockers = self._gate_reasons(agenda, item)
        if blockers:
            raise BrainHierarchicalAgendaError("EC3_ITEM_HAS_UNRESOLVED_GATES")
        resolution = _text(resolution_ref, code="EC3_RESOLUTION_REF_INVALID")
        # The domain owner may replay an admitted historical fact into a new
        # agenda. Its event time is distinct from this projection's update time.
        completed_at = now if historical_completed_at_ms is None else _timestamp(
            historical_completed_at_ms, code="EC3_COMPLETION_EVIDENCE_TIME_INVALID")
        agenda.items[item.item_ref] = replace(
            item,
            state="COMPLETED",
            completed_at_ms=completed_at,
            resolution_ref=resolution,
            updated_at_ms=now,
        )
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[item.item_ref]

    def reopen_regressed_item(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        reason_ref: str,
        evidence_ref: str,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        """Reopen a COMPLETED subtask in the current live session when fresh world evidence regressed.

        Durable historical completion archives stay immutable in Project Asset Index; this
        updates only the live EC3 coordination projection so downstream dependencies re-gate.
        """
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        item = self._item(agenda, item_ref)
        if item.item_kind != "SUBTASK":
            raise BrainHierarchicalAgendaError("EC3_REOPEN_SUBTASK_ONLY")
        if item.state != "COMPLETED":
            raise BrainHierarchicalAgendaError("EC3_REOPEN_REQUIRES_COMPLETED_ITEM")
        _text(reason_ref, code="EC3_REOPEN_REASON_INVALID")
        _text(evidence_ref, code="EC3_REOPEN_EVIDENCE_INVALID")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.items[item.item_ref] = replace(
            item,
            state="PLANNED",
            completed_at_ms=0,
            resolution_ref="",
            wait_ref="",
            wait_reason="",
            updated_at_ms=now,
        )
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[item.item_ref]

    def cancel_item(
        self,
        agenda_id: str,
        item_ref: str,
        *,
        reason_ref: str,
        now_ms: int | None = None,
    ) -> BrainAgendaItem:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        item = self._item(agenda, item_ref)
        if item.state in AGENDA_TERMINAL_STATES:
            raise BrainHierarchicalAgendaError("EC3_TERMINAL_ITEM_IMMUTABLE")
        if any(child.state not in AGENDA_TERMINAL_STATES for child in agenda.children_of(item.item_ref)):
            raise BrainHierarchicalAgendaError("EC3_CHILDREN_MUST_TERMINALIZE_FIRST")
        _text(reason_ref, code="EC3_CANCEL_REASON_INVALID")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.items[item.item_ref] = replace(item, state="CANCELLED", updated_at_ms=now)
        self._touch(agenda, now)
        self.refresh(agenda_id, now_ms=now, _touch_revision=False)
        return agenda.items[item.item_ref]

    def _item(self, agenda: BrainHierarchicalAgenda, item_ref: str) -> BrainAgendaItem:
        key = _text(item_ref, code="EC3_ITEM_REF_INVALID")
        try:
            return agenda.items[key]
        except KeyError as exc:
            raise BrainHierarchicalAgendaError("EC3_ITEM_NOT_FOUND") from exc

    def _gate_reasons(self, agenda: BrainHierarchicalAgenda, item: BrainAgendaItem) -> tuple[str, ...]:
        session = self._session_for(agenda)
        reasons: list[str] = []
        if session.status in {"CANCELLED", "EXHAUSTED"}:
            reasons.append(f"BE4_SESSION_{session.status}")
        if item.wait_ref:
            reasons.append("WAIT_CONDITION_OPEN")
        for dep_ref in item.dependency_refs:
            dep = agenda.items[dep_ref]
            if dep.state == "CANCELLED":
                reasons.append(f"DEPENDENCY_CANCELLED:{dep_ref}")
            elif dep.state != "COMPLETED":
                reasons.append(f"DEPENDENCY_INCOMPLETE:{dep_ref}")
        for work_ref in item.bound_work_refs:
            work = session.outstanding_work.get(work_ref)
            if work is None:
                reasons.append(f"BE4_WORK_MISSING:{work_ref}")
            elif work.status == "CANCELLED":
                reasons.append(f"BE4_WORK_CANCELLED:{work_ref}")
            elif work.status != "RESOLVED":
                reasons.append(f"BE4_WORK_PENDING:{work_ref}")
        return tuple(reasons)

    def _derive_state(self, agenda: BrainHierarchicalAgenda, item: BrainAgendaItem) -> str:
        if item.state in AGENDA_TERMINAL_STATES:
            return item.state
        reasons = self._gate_reasons(agenda, item)
        if any(reason == "WAIT_CONDITION_OPEN" or reason.startswith("BE4_WORK_PENDING:") for reason in reasons):
            return "WAITING"
        if reasons:
            return "BLOCKED"
        if item.state == "IN_PROGRESS":
            return "IN_PROGRESS"
        return "READY"

    def refresh(
        self,
        agenda_id: str,
        *,
        now_ms: int | None = None,
        _touch_revision: bool = True,
    ) -> BrainHierarchicalAgenda:
        agenda = self.agenda(agenda_id)
        self._require_mutable(agenda)
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        changed = False
        # Explicit refresh computes a bounded dependency fixed point.  There is no
        # background loop: this closure exists only inside the caller's refresh.
        # The iteration bound is the agenda item budget, so malformed state cannot
        # turn readiness propagation into an unbounded scheduler.
        for _ in range(max(1, len(agenda.items))):
            pass_changed = False
            ordered = sorted(agenda.items.values(), key=lambda item: (item.created_at_ms, item.item_ref))
            for item in ordered:
                next_state = self._derive_state(agenda, item)
                if next_state != item.state:
                    agenda.items[item.item_ref] = replace(item, state=next_state, updated_at_ms=now)
                    pass_changed = True
                    changed = True
            if not pass_changed:
                break
        if changed and _touch_revision:
            self._touch(agenda, now)
        elif changed:
            agenda.updated_at_ms = now
        return agenda

    def acknowledge_restored_checkpoint(self, agenda_id: str, *, now_ms: int | None = None) -> BrainHierarchicalAgenda:
        agenda = self.agenda(agenda_id)
        if not agenda.recovery_required:
            raise BrainHierarchicalAgendaError("EC3_RECOVERY_ACK_NOT_REQUIRED")
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        agenda.recovery_required = False
        self._touch(agenda, now)
        return agenda

    def checkpoint(self, agenda_id: str, *, now_ms: int | None = None) -> BrainHierarchicalAgendaCheckpoint:
        agenda = self.agenda(agenda_id)
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        snapshot = agenda.to_dict()
        checkpoint = BrainHierarchicalAgendaCheckpoint(
            checkpoint_id=f"brain.agenda.checkpoint.{uuid.uuid4().hex}",
            agenda_id=agenda.agenda_id,
            session_id=agenda.session_id,
            created_at_ms=now,
            snapshot=snapshot,
            snapshot_hash=_hash(snapshot),
        )
        self._checkpoints[checkpoint.checkpoint_id] = checkpoint
        return checkpoint

    def restore_checkpoint(
        self,
        checkpoint: BrainHierarchicalAgendaCheckpoint,
        *,
        now_ms: int | None = None,
    ) -> BrainHierarchicalAgenda:
        if not isinstance(checkpoint, BrainHierarchicalAgendaCheckpoint):
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_TYPE_INVALID")
        if checkpoint.contract != BRAIN_HIERARCHICAL_AGENDA_CONTRACT or checkpoint.schema != BRAIN_AGENDA_CHECKPOINT_SCHEMA:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_SCHEMA_INVALID")
        if _hash(checkpoint.snapshot) != checkpoint.snapshot_hash:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_HASH_MISMATCH")
        data = dict(checkpoint.snapshot)
        if data.get("schema") != BRAIN_AGENDA_SCHEMA or data.get("contract") != BRAIN_HIERARCHICAL_AGENDA_CONTRACT:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_SNAPSHOT_SCHEMA_INVALID")
        agenda_id = _text(data.get("agenda_id"), code="EC3_AGENDA_ID_INVALID")
        if agenda_id in self._agendas:
            raise BrainHierarchicalAgendaError("EC3_AGENDA_ALREADY_EXISTS")
        session_id = _text(data.get("session_id"), code="EC3_SESSION_ID_INVALID")
        try:
            session = self._task_kernel.session(session_id)
        except BrainTaskSessionError as exc:
            raise BrainHierarchicalAgendaError("EC3_RESTORE_REQUIRES_EXISTING_BE4_SESSION") from exc
        goal_ref = _text(data.get("goal_ref"), code="EC3_GOAL_REF_INVALID")
        if session.goal_ref != goal_ref:
            raise BrainHierarchicalAgendaError("EC3_BE4_GOAL_MISMATCH")
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        items: dict[str, BrainAgendaItem] = {}
        raw_items = data.get("items")
        if not isinstance(raw_items, list) or not raw_items or len(raw_items) > MAX_AGENDA_ITEMS:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_ITEMS_INVALID")
        for raw in raw_items:
            if not isinstance(raw, Mapping) or raw.get("schema") != BRAIN_AGENDA_ITEM_SCHEMA:
                raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_ITEM_INVALID")
            item = BrainAgendaItem(
                item_ref=str(raw.get("item_ref", "")),
                item_kind=str(raw.get("item_kind", "")),
                parent_ref=str(raw.get("parent_ref", "")),
                title=str(raw.get("title", "")),
                summary=str(raw.get("summary", "")),
                dependency_refs=tuple(str(x) for x in raw.get("dependency_refs", [])),
                bound_work_refs=tuple(str(x) for x in raw.get("bound_work_refs", [])),
                wait_ref=str(raw.get("wait_ref", "")),
                wait_reason=str(raw.get("wait_reason", "")),
                state=str(raw.get("state", "")),
                priority=int(raw.get("priority", 0)),
                created_at_ms=int(raw.get("created_at_ms", 0)),
                updated_at_ms=int(raw.get("updated_at_ms", 0)),
                completed_at_ms=int(raw.get("completed_at_ms", 0)),
                resolution_ref=str(raw.get("resolution_ref", "")),
            )
            if item.item_ref in items:
                raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_DUPLICATE_ITEM")
            items[item.item_ref] = item
        root_ref = _text(data.get("root_item_ref"), code="EC3_ROOT_REF_INVALID")
        root = items.get(root_ref)
        if root is None or root.item_kind != "GOAL" or root.parent_ref:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_ROOT_INVALID")
        for item in items.values():
            if item.item_ref == root_ref:
                if item.dependency_refs:
                    raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_ROOT_DEPENDENCY_INVALID")
            else:
                parent = items.get(item.parent_ref)
                if parent is None:
                    raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_PARENT_MISSING")
                expected_parent = {"MILESTONE": "GOAL", "SUBTASK": "MILESTONE"}.get(item.item_kind)
                if expected_parent is None or parent.item_kind != expected_parent:
                    raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_HIERARCHY_INVALID")
                if any(dep not in items or dep == item.item_ref or dep == item.parent_ref for dep in item.dependency_refs):
                    raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_DEPENDENCY_INVALID")
            if any(work_ref not in session.outstanding_work for work_ref in item.bound_work_refs):
                raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_BE4_WORK_MISSING")

        # Checkpoint hashes prove byte integrity, not semantic acyclicity.  A caller
        # that constructs a fresh hash over malformed external data must still fail
        # closed at this boundary.
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(ref: str) -> None:
            if ref in visiting:
                raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_DEPENDENCY_CYCLE")
            if ref in visited:
                return
            visiting.add(ref)
            for dep in items[ref].dependency_refs:
                visit(dep)
            visiting.remove(ref)
            visited.add(ref)

        for ref in items:
            visit(ref)
        agenda = BrainHierarchicalAgenda(
            agenda_id=agenda_id,
            session_id=session_id,
            goal_ref=goal_ref,
            root_item_ref=root_ref,
            created_at_ms=int(data.get("created_at_ms", now)),
            updated_at_ms=now,
            revision=int(data.get("revision", 1)),
            items=items,
            recovery_required=True,
            restored_from_checkpoint_id=checkpoint.checkpoint_id,
        )
        if agenda.revision < 1:
            raise BrainHierarchicalAgendaError("EC3_CHECKPOINT_REVISION_INVALID")
        self._agendas[agenda_id] = agenda
        return agenda

    def source_fact(self, agenda_id: str, *, now_ms: int | None = None, ttl_ms: int = DEFAULT_SOURCE_TTL_MS) -> BrainContextSourceFact:
        agenda = self.agenda(agenda_id)
        self._session_for(agenda)
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if not 1_000 <= int(ttl_ms) <= 10 * 60 * 1000:
            raise BrainHierarchicalAgendaError("EC3_SOURCE_TTL_INVALID")
        items = tuple(agenda.items.values())
        children_by_parent: dict[str, list[str]] = {}
        for item in items:
            if item.parent_ref:
                children_by_parent.setdefault(item.parent_ref, []).append(item.item_ref)

        def refs_for(state: str) -> list[str]:
            return [
                item.item_ref
                for item in sorted(items, key=lambda x: (-x.priority, x.created_at_ms, x.item_ref))
                if item.state == state
            ][:MAX_FRONTIER_REFS]

        ready_leaf_refs = [
            item.item_ref
            for item in sorted(items, key=lambda x: (-x.priority, x.created_at_ms, x.item_ref))
            if item.state == "READY" and not children_by_parent.get(item.item_ref)
        ][:MAX_FRONTIER_REFS]
        waiting_details = [
            {
                "item_ref": item.item_ref,
                "wait_ref": item.wait_ref,
                "reason": item.wait_reason or "BE4_WORK_PENDING",
                "bound_work_refs": list(item.bound_work_refs[:4]),
            }
            for item in sorted(items, key=lambda x: (-x.priority, x.created_at_ms, x.item_ref))
            if item.state == "WAITING"
        ][:MAX_FRONTIER_REFS]
        blocked_details = [
            {"item_ref": item.item_ref, "gate_reasons": list(self._gate_reasons(agenda, item)[:4])}
            for item in sorted(items, key=lambda x: (-x.priority, x.created_at_ms, x.item_ref))
            if item.state == "BLOCKED"
        ][:MAX_FRONTIER_REFS]
        payload = {
            "agenda_id": agenda.agenda_id,
            "session_id": agenda.session_id,
            "goal_ref": agenda.goal_ref,
            "root_item_ref": agenda.root_item_ref,
            "revision": agenda.revision,
            "item_count": len(agenda.items),
            "state_counts": agenda.counts(),
            "ready_frontier_refs": ready_leaf_refs,
            "in_progress_refs": refs_for("IN_PROGRESS"),
            "waiting": waiting_details,
            "blocked": blocked_details,
            "completed_refs": refs_for("COMPLETED"),
            "recovery_required": agenda.recovery_required,
            "hierarchical_summary_only": True,
            "full_item_graph_embedded": False,
            "automatic_progression": False,
            "scheduler_present": False,
            "execution_authority": False,
        }
        return create_brain_context_source_fact(
            kind="OUTSTANDING_WORK",
            ref=f"brain.agenda:{agenda.agenda_id}",
            source_schema=BRAIN_AGENDA_SOURCE_SCHEMA,
            payload=payload,
            summary=(
                f"Hierarchical agenda {agenda.agenda_id}: {len(ready_leaf_refs)} ready frontier, "
                f"{agenda.counts().get('WAITING', 0)} waiting, {agenda.counts().get('BLOCKED', 0)} blocked."
            ),
            observed_at_ms=now,
            expires_at_ms=now + int(ttl_ms),
            freshness="FRESH",
            priority=96,
            provenance_refs=(agenda.session_id, agenda.root_item_ref),
            relevance_terms=("goal", "milestone", "subtask", "agenda", "dependency", "waiting"),
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "brain_hierarchical_agenda_diagnostics_v0_1",
            "contract": BRAIN_HIERARCHICAL_AGENDA_CONTRACT,
            "agenda_count": len(self._agendas),
            "checkpoint_count": len(self._checkpoints),
            "item_count": sum(len(agenda.items) for agenda in self._agendas.values()),
            "recovery_required_count": sum(1 for agenda in self._agendas.values() if agenda.recovery_required),
            "automatic_progression": False,
            "background_scheduler_present": False,
            "timer_loop_present": False,
            "provider_invocation_present": False,
            "route_owner_invocation_present": False,
            "runtime_plan_creation_present": False,
            "runner_dispatch_present": False,
            "input_authority": False,
            "capture_authority": False,
            "memory_write_authority": False,
            "scene_truth_authority": False,
            "capability_admission_authority": False,
            "trust_authority": False,
            "network_authority": False,
        }


def brain_hierarchical_agenda_authority_facts() -> dict[str, Any]:
    return {
        "schema": BRAIN_AGENDA_SCHEMA,
        "contract": BRAIN_HIERARCHICAL_AGENDA_CONTRACT,
        "hierarchical_goal_milestone_subtask_present": True,
        "dependency_gating_present": True,
        "explicit_wait_condition_present": True,
        "be4_work_binding_present": True,
        "bounded_frontier_projection_present": True,
        "detached_checkpoint_present": True,
        "restore_requires_existing_be4_session": True,
        "explicit_recovery_ack_required": True,
        "automatic_progression": False,
        "automatic_resume": False,
        "background_scheduler_present": False,
        "timer_loop_present": False,
        "event_loop_present": False,
        "provider_invocation_present": False,
        "route_owner_invocation_present": False,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "memory_write_authority": False,
        "scene_truth_authority": False,
        "capability_admission_authority": False,
        "trust_authority": False,
        "network_authority": False,
        "second_runner_present": False,
        "second_runtime_present": False,
    }


__all__ = [
    "BRAIN_HIERARCHICAL_AGENDA_CONTRACT",
    "BRAIN_AGENDA_ITEM_SCHEMA",
    "BRAIN_AGENDA_SCHEMA",
    "BRAIN_AGENDA_CHECKPOINT_SCHEMA",
    "BRAIN_AGENDA_SOURCE_SCHEMA",
    "AGENDA_ITEM_KINDS",
    "AGENDA_STATES",
    "AGENDA_TERMINAL_STATES",
    "MAX_AGENDA_ITEMS",
    "BrainHierarchicalAgendaError",
    "BrainAgendaItem",
    "BrainHierarchicalAgenda",
    "BrainHierarchicalAgendaCheckpoint",
    "BrainHierarchicalAgendaKernel",
    "brain_hierarchical_agenda_authority_facts",
]
