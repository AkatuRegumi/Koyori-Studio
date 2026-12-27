from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Mapping
import threading

PRODUCT_RUN_TRACE_SCHEMA = "product_run_trace_v0_1"
PRODUCT_RUN_TRACE_CONTRACT = (
    "canonical_ordered_bounded_phase_controller_control_failure_causality_v0_1"
)

TRACE_CATEGORY_PHASE = "phase"
TRACE_CATEGORY_RUNTIME = "runtime"
TRACE_CATEGORY_CONTROL = "control"
TRACE_CATEGORY_CONTROLLER = "controller"
TRACE_CATEGORY_CANCELLATION = "cancellation"
TRACE_CATEGORY_FAILURE = "failure"
TRACE_CATEGORY_TERMINAL = "terminal"

TRACE_STATUS_ACTIVE = "active"
TRACE_STATUS_COMPLETED = "completed"
TRACE_STATUS_FAILED = "failed"
TRACE_STATUS_CANCELLED = "cancelled"
TRACE_STATUS_UNKNOWN = "unknown"

FrozenValue = Any


def _utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _freeze(value: Any) -> FrozenValue:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return tuple(
            (str(key), _freeze(item))
            for key, item in sorted(value.items(), key=lambda row: str(row[0]))
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_freeze(item) for item in value]
        if isinstance(value, (set, frozenset)):
            return tuple(sorted(items, key=repr))
        return tuple(items)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _freeze(to_dict())
        except Exception:
            return repr(value)
    return repr(value)


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "")


def _iso_elapsed_ms(started_at: str, finished_at: str) -> int:
    if not started_at or not finished_at:
        return 0
    try:
        start = datetime.fromisoformat(started_at)
        finish = datetime.fromisoformat(finished_at)
        return max(0, int((finish - start).total_seconds() * 1000))
    except Exception:
        return 0


def _locked(method):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    wrapper.__name__ = getattr(method, "__name__", "locked")
    wrapper.__doc__ = getattr(method, "__doc__", None)
    return wrapper


@dataclass(frozen=True)
class ProductRunTraceEntry:
    sequence: int
    observed_at: str
    category: str
    event: str
    phase: str
    state: str
    outcome: str
    detail: str
    source_kind: str
    event_origin: str
    source_sequence: int | None
    source_timestamp: str
    node_id: str
    parent_node_id: str
    goal_id: str
    intent_id: str
    dispatch_id: str
    task_id: str
    controller_kind: str
    executor_ref: str
    entity_id: str
    caused_by_sequence: int | None
    attributes: tuple[tuple[str, FrozenValue], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "observed_at": self.observed_at,
            "category": self.category,
            "event": self.event,
            "phase": self.phase,
            "state": self.state,
            "outcome": self.outcome,
            "detail": self.detail,
            "source_kind": self.source_kind,
            "event_origin": self.event_origin,
            "source_sequence": self.source_sequence,
            "source_timestamp": self.source_timestamp,
            "node_id": self.node_id,
            "parent_node_id": self.parent_node_id,
            "goal_id": self.goal_id,
            "intent_id": self.intent_id,
            "dispatch_id": self.dispatch_id,
            "task_id": self.task_id,
            "controller_kind": self.controller_kind,
            "executor_ref": self.executor_ref,
            "entity_id": self.entity_id,
            "caused_by_sequence": self.caused_by_sequence,
            "attributes": {key: value for key, value in self.attributes},
        }


@dataclass(frozen=True)
class ProductRunPhaseSpan:
    phase: str
    status: str
    started_at: str
    finished_at: str
    elapsed_ms: int
    start_sequence: int
    finish_sequence: int
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_ms": self.elapsed_ms,
            "start_sequence": self.start_sequence,
            "finish_sequence": self.finish_sequence,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ProductRunFailureCause:
    sequence: int
    phase: str
    kind: str
    event: str
    reason: str
    entity_id: str
    caused_by_sequence: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "phase": self.phase,
            "kind": self.kind,
            "event": self.event,
            "reason": self.reason,
            "entity_id": self.entity_id,
            "caused_by_sequence": self.caused_by_sequence,
        }


@dataclass(frozen=True)
class ProductRunTerminalExplanation:
    classification: str = "pending"
    summary: str = ""
    terminal_reason: str = ""
    terminal_state: str = ""
    failure_phase: str = ""
    last_successful_phase: str = ""
    primary_cause_sequence: int | None = None
    cause_chain_sequences: tuple[int, ...] = ()
    input_cleanup_confirmed: bool = False
    replacement_barrier_opened: bool = False
    timed_out: bool = False
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "classification": self.classification,
            "summary": self.summary,
            "terminal_reason": self.terminal_reason,
            "terminal_state": self.terminal_state,
            "failure_phase": self.failure_phase,
            "last_successful_phase": self.last_successful_phase,
            "primary_cause_sequence": self.primary_cause_sequence,
            "cause_chain_sequences": list(self.cause_chain_sequences),
            "input_cleanup_confirmed": self.input_cleanup_confirmed,
            "replacement_barrier_opened": self.replacement_barrier_opened,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
        }


@dataclass(frozen=True)
class ProductRunTrace:
    schema: str
    contract: str
    revision: int
    run_id: str
    entries: tuple[ProductRunTraceEntry, ...]
    phase_spans: tuple[ProductRunPhaseSpan, ...]
    failure_chain: tuple[ProductRunFailureCause, ...]
    terminal_explanation: ProductRunTerminalExplanation
    dropped_entry_count: int
    truncated: bool

    @property
    def terminal(self) -> bool:
        return self.terminal_explanation.classification != "pending"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "revision": self.revision,
            "run_id": self.run_id,
            "entries": [item.to_dict() for item in self.entries],
            "phase_spans": [item.to_dict() for item in self.phase_spans],
            "failure_chain": [item.to_dict() for item in self.failure_chain],
            "terminal_explanation": self.terminal_explanation.to_dict(),
            "dropped_entry_count": self.dropped_entry_count,
            "truncated": self.truncated,
        }


def empty_product_run_trace(run_id: str) -> ProductRunTrace:
    return ProductRunTrace(
        schema=PRODUCT_RUN_TRACE_SCHEMA,
        contract=PRODUCT_RUN_TRACE_CONTRACT,
        revision=0,
        run_id=str(run_id),
        entries=(),
        phase_spans=(),
        failure_chain=(),
        terminal_explanation=ProductRunTerminalExplanation(),
        dropped_entry_count=0,
        truncated=False,
    )


_CONTROLLER_EVENTS = {
    "active_goal_transitioned",
    "active_goal_dispatch_started",
    "active_goal_dispatch_resolved",
    "controller_task_signal_accepted",
    "controller_task_started",
    "controller_task_finished",
    "controller_event",
    "inflight_task_started",
    "inflight_task_polled",
    "inflight_task_terminal_collected",
    "controller_task_supervision_paused",
    "controller_task_supervision_resumed",
    "controller_task_supervision_terminal_race_resolved",
    "controller_task_supervision_cancelled",
}

_CANCELLATION_EVENTS = {
    "inflight_task_cancellation_requested",
    "inflight_task_cancellation_accepted",
    "inflight_task_input_ownership_released",
    "inflight_task_emergency_release",
    "replacement_dispatch_barrier_opened",
    "replacement_dispatch_barrier_remains_closed",
}

_FAILURE_TOKENS = ("failed", "failure", "error", "rejected", "violation", "timeout", "hung")

_IGNORED_TRACE_ATTRIBUTE_KEYS = frozenset({
    "schema_version", "event_origin", "event", "phase", "state", "detail", "run_id",
    "tick_index", "sequence", "timestamp", "node_id", "parent_node_id", "controller_kind",
    "task_identity", "cancelled_task_identity", "dispatch_envelope",
    "replacement_dispatch_identity", "goal_record", "dispatch_id", "task_id", "outcome",
})


class ProductRunTraceBuilder:
    """Pure high-level trace projection for one canonical run.

    The builder consumes copies of already-authoritative facts. It never owns a
    Runner, RunControl, Controller, input capability or scheduling decision.
    """

    def __init__(self, *, run_id: str, capacity: int = 1024) -> None:
        self._run_id = str(run_id)
        self._lock = threading.RLock()
        self._capacity = max(32, int(capacity or 32))
        self._entries: deque[ProductRunTraceEntry] = deque()
        self._phase_spans: dict[str, ProductRunPhaseSpan] = {}
        self._failure_chain: list[ProductRunFailureCause] = []
        self._last_by_entity: dict[str, int] = {}
        self._entry_by_sequence: dict[int, ProductRunTraceEntry] = {}
        self._revision = 0
        self._sequence = 0
        self._dropped = 0
        self._terminal = ProductRunTerminalExplanation()
        self._input_cleanup_confirmed = False
        self._replacement_barrier_opened = False

    @_locked
    def snapshot(self) -> ProductRunTrace:
        return ProductRunTrace(
            schema=PRODUCT_RUN_TRACE_SCHEMA,
            contract=PRODUCT_RUN_TRACE_CONTRACT,
            revision=self._revision,
            run_id=self._run_id,
            entries=tuple(self._entries),
            phase_spans=tuple(
                self._phase_spans[key] for key in sorted(self._phase_spans, key=self._phase_sort_key)
            ),
            failure_chain=tuple(self._failure_chain),
            terminal_explanation=replace(
                self._terminal,
                input_cleanup_confirmed=self._input_cleanup_confirmed,
                replacement_barrier_opened=self._replacement_barrier_opened,
            ),
            dropped_entry_count=self._dropped,
            truncated=self._dropped > 0,
        )

    @staticmethod
    def _phase_sort_key(phase: str) -> tuple[int, str]:
        order = {"compile": 0, "materialization": 1, "runner": 2, "terminal": 3}
        return order.get(phase, 99), phase

    def _extract_identity(self, payload: Mapping[str, Any]) -> dict[str, str]:
        task = _mapping(payload.get("task_identity"))
        if not task:
            task = _mapping(payload.get("cancelled_task_identity"))
        dispatch = _mapping(payload.get("dispatch_envelope"))
        if not dispatch:
            dispatch = _mapping(payload.get("replacement_dispatch_identity"))
        goal = _mapping(payload.get("goal_record"))
        return {
            "node_id": _text(payload.get("node_id")),
            "parent_node_id": _text(payload.get("parent_node_id")),
            "goal_id": _text(task.get("goal_id") or dispatch.get("goal_id") or goal.get("goal_id")),
            "intent_id": _text(task.get("intent_id") or dispatch.get("intent_id") or goal.get("intent_id")),
            "dispatch_id": _text(task.get("dispatch_id") or dispatch.get("dispatch_id") or payload.get("dispatch_id")),
            "task_id": _text(task.get("task_id") or payload.get("task_id")),
            "controller_kind": _text(payload.get("controller_kind")),
            "executor_ref": _text(task.get("executor_ref") or dispatch.get("executor_ref")),
        }

    @staticmethod
    def _entity_keys(identity: Mapping[str, str]) -> list[str]:
        keys: list[str] = []
        for field in ("task_id", "dispatch_id", "goal_id", "intent_id", "node_id"):
            value = _text(identity.get(field))
            if value:
                keys.append(f"{field}:{value}")
        return keys

    @staticmethod
    def _category(event: str, source_kind: str, phase: str, outcome: str, detail: str) -> str:
        if source_kind == "phase_fact" or phase in {"compile", "materialization"}:
            return TRACE_CATEGORY_PHASE
        if source_kind == "run_control_event" or phase == "control":
            return TRACE_CATEGORY_CONTROL
        if source_kind == "terminal_fact" or phase == "terminal":
            return TRACE_CATEGORY_TERMINAL
        if event in {"node_enter", "node_exit"} and outcome in {"", "success"}:
            return TRACE_CATEGORY_RUNTIME
        if event in _CANCELLATION_EVENTS:
            return TRACE_CATEGORY_CANCELLATION
        if event in _CONTROLLER_EVENTS or event.startswith("controller_") or event.startswith("active_goal_"):
            return TRACE_CATEGORY_CONTROLLER
        failure_probe = " ".join((event, outcome)).lower()
        if any(token in failure_probe for token in _FAILURE_TOKENS):
            return TRACE_CATEGORY_FAILURE
        return TRACE_CATEGORY_RUNTIME

    @staticmethod
    def _failure_kind(event: str, phase: str, detail: str, outcome: str) -> str:
        lowered = " ".join((event, detail, outcome)).lower()
        if "timeout" in lowered:
            return "timeout"
        if "violation" in lowered or "hung" in lowered:
            return "supervision_violation"
        if "rejected" in lowered:
            return "rejected"
        if phase == "compile":
            return "compile_failure"
        if phase == "materialization":
            return "materialization_failure"
        if "controller" in lowered or "task" in lowered or "dispatch" in lowered:
            return "controller_failure"
        return "runtime_failure"

    @_locked
    def record(
        self,
        *,
        source_kind: str,
        event_origin: str,
        event: str,
        phase: str = "",
        state: str = "",
        outcome: str = "",
        detail: str = "",
        source_sequence: int | None = None,
        source_timestamp: str = "",
        payload: Mapping[str, Any] | None = None,
    ) -> ProductRunTraceEntry:
        payload = dict(payload or {})
        identity = self._extract_identity(payload)
        keys = self._entity_keys(identity)
        if not keys:
            keys = [f"run_id:{self._run_id}"]
        parent_candidates = [self._last_by_entity[key] for key in keys if key in self._last_by_entity]
        caused_by = max(parent_candidates) if parent_candidates else None
        self._sequence += 1
        category = self._category(event, source_kind, phase, outcome, detail)
        entity_id = next((identity[field] for field in ("task_id", "dispatch_id", "goal_id", "node_id") if identity[field]), "")
        attributes = tuple(
            (str(key), _freeze(value))
            for key, value in sorted(payload.items(), key=lambda row: str(row[0]))
            if key not in _IGNORED_TRACE_ATTRIBUTE_KEYS
        )
        entry = ProductRunTraceEntry(
            sequence=self._sequence,
            observed_at=_utc_timestamp_ms(),
            category=category,
            event=_text(event),
            phase=_text(phase),
            state=_text(state),
            outcome=_text(outcome),
            detail=_text(detail),
            source_kind=_text(source_kind),
            event_origin=_text(event_origin),
            source_sequence=source_sequence,
            source_timestamp=_text(source_timestamp),
            node_id=identity["node_id"],
            parent_node_id=identity["parent_node_id"],
            goal_id=identity["goal_id"],
            intent_id=identity["intent_id"],
            dispatch_id=identity["dispatch_id"],
            task_id=identity["task_id"],
            controller_kind=identity["controller_kind"],
            executor_ref=identity["executor_ref"],
            entity_id=entity_id,
            caused_by_sequence=caused_by,
            attributes=attributes,
        )
        self._entries.append(entry)
        self._entry_by_sequence[entry.sequence] = entry
        for key in keys:
            self._last_by_entity[key] = entry.sequence
        if len(self._entries) > self._capacity:
            removed = self._entries.popleft()
            self._entry_by_sequence.pop(removed.sequence, None)
            self._dropped += 1
        if event == "inflight_task_input_ownership_released":
            self._input_cleanup_confirmed = True
        if event == "replacement_dispatch_barrier_opened":
            self._replacement_barrier_opened = True
        if event == "run_started":
            self._phase_spans["runner"] = ProductRunPhaseSpan(
                phase="runner",
                status=TRACE_STATUS_ACTIVE,
                started_at=entry.observed_at,
                finished_at="",
                elapsed_ms=0,
                start_sequence=entry.sequence,
                finish_sequence=0,
                detail=entry.detail or "unique Runner started",
            )
        elif event == "run_finished":
            current_runner = self._phase_spans.get("runner")
            if current_runner is None:
                current_runner = ProductRunPhaseSpan(
                    phase="runner",
                    status=TRACE_STATUS_ACTIVE,
                    started_at=entry.observed_at,
                    finished_at="",
                    elapsed_ms=0,
                    start_sequence=entry.sequence,
                    finish_sequence=0,
                    detail="",
                )
            final_status = (
                TRACE_STATUS_COMPLETED
                if entry.state in {"completed", "success"}
                else TRACE_STATUS_CANCELLED
                if entry.state in {"stopped", "cancelled"}
                else TRACE_STATUS_FAILED
            )
            self._phase_spans["runner"] = replace(
                current_runner,
                status=final_status,
                finished_at=entry.observed_at,
                elapsed_ms=_iso_elapsed_ms(current_runner.started_at, entry.observed_at),
                finish_sequence=entry.sequence,
                detail=entry.detail or entry.state,
            )
        if category == TRACE_CATEGORY_FAILURE:
            self._failure_chain.append(
                ProductRunFailureCause(
                    sequence=entry.sequence,
                    phase=entry.phase,
                    kind=self._failure_kind(event, phase, detail, outcome),
                    event=entry.event,
                    reason=entry.detail or entry.outcome or entry.event,
                    entity_id=entry.entity_id,
                    caused_by_sequence=entry.caused_by_sequence,
                )
            )
            if len(self._failure_chain) > 64:
                self._failure_chain = self._failure_chain[-64:]
        self._revision += 1
        return entry

    @_locked
    def record_phase(
        self,
        *,
        event: str,
        phase: str,
        status: str,
        state: str,
        detail: str = "",
    ) -> ProductRunTraceEntry:
        entry = self.record(
            source_kind="phase_fact",
            event_origin="canonical_product_run_service",
            event=event,
            phase=phase,
            state=state,
            outcome=status,
            detail=detail,
        )
        current = self._phase_spans.get(phase)
        now = entry.observed_at
        if current is None:
            current = ProductRunPhaseSpan(
                phase=phase,
                status=TRACE_STATUS_ACTIVE,
                started_at=now,
                finished_at="",
                elapsed_ms=0,
                start_sequence=entry.sequence,
                finish_sequence=0,
                detail=detail,
            )
        if status in {TRACE_STATUS_COMPLETED, TRACE_STATUS_FAILED, TRACE_STATUS_CANCELLED}:
            current = replace(
                current,
                status=status,
                finished_at=now,
                elapsed_ms=_iso_elapsed_ms(current.started_at, now),
                finish_sequence=entry.sequence,
                detail=detail,
            )
        else:
            current = replace(current, status=status, detail=detail)
        self._phase_spans[phase] = current
        self._revision += 1
        return entry

    @_locked
    def record_runtime_event(self, payload: Mapping[str, Any]) -> ProductRunTraceEntry:
        event = _text(payload.get("event"))
        return self.record(
            source_kind="runtime_event",
            event_origin=_text(payload.get("event_origin") or "unique_runtime_plan_runner"),
            event=event,
            phase=_text(payload.get("phase") or "runner"),
            state=_text(payload.get("state")),
            outcome=_text(payload.get("outcome")),
            detail=_text(payload.get("detail")),
            source_sequence=(int(payload["sequence"]) if payload.get("sequence") is not None else None),
            source_timestamp=_text(payload.get("timestamp")),
            payload=payload,
        )

    @_locked
    def record_control_event(self, payload: Mapping[str, Any]) -> ProductRunTraceEntry:
        return self.record(
            source_kind="run_control_event",
            event_origin="run_control",
            event=_text(payload.get("event")),
            phase="control",
            state=_text(payload.get("state")),
            detail=_text(payload.get("detail")),
            source_sequence=(int(payload["sequence"]) if payload.get("sequence") is not None else None),
            source_timestamp=_text(payload.get("timestamp")),
            payload=payload,
        )

    def _cause_chain(self, primary: ProductRunTraceEntry | None) -> tuple[int, ...]:
        if primary is None:
            return ()
        result: list[int] = []
        seen: set[int] = set()
        current: ProductRunTraceEntry | None = primary
        while current is not None and current.sequence not in seen and len(result) < 24:
            result.append(current.sequence)
            seen.add(current.sequence)
            parent = current.caused_by_sequence
            current = self._entry_by_sequence.get(parent) if parent is not None else None
        result.reverse()
        return tuple(result)

    @_locked
    def record_terminal(
        self,
        *,
        lifecycle_state: str,
        terminal_reason: str,
        failure_phase: str = "",
        result_summary: Mapping[str, Any] | None = None,
        receipt_summary: Mapping[str, Any] | None = None,
        input_cleanup_confirmed: bool | None = None,
    ) -> ProductRunTraceEntry:
        state = _text(lifecycle_state)
        reason = _text(terminal_reason)
        receipt = dict(receipt_summary or {})
        result = dict(result_summary or {})
        run_state = _text(receipt.get("run_state") or result.get("run_state") or state)
        phase = _text(failure_phase or receipt.get("phase") or "terminal")
        if input_cleanup_confirmed is not None:
            self._input_cleanup_confirmed = bool(input_cleanup_confirmed)
        lowered = " ".join((state, reason, run_state)).lower()
        if state == "SUCCEEDED":
            classification = "success"
            summary = "Canonical product run completed successfully."
        elif "timeout" in lowered:
            classification = "timeout"
            summary = f"Canonical product run timed out during {phase or 'runtime'}."
        elif state == "CANCELLED" or run_state in {"cancelled", "stopped"}:
            classification = "cancelled"
            summary = "Canonical product run was cancelled or stopped through RunControl."
        elif phase == "compile":
            classification = "compile_failure"
            summary = "Saved Blueprint compilation failed before service materialization and Runner start."
        elif phase == "materialization":
            classification = "materialization_failure"
            summary = "Product service materialization failed before the unique Runner started."
        else:
            classification = "runner_failure"
            summary = "The unique Runner terminated with a failed result."
        entry = self.record(
            source_kind="terminal_fact",
            event_origin="canonical_product_run_service",
            event="product_run_terminal",
            phase="terminal",
            state=state,
            outcome=classification,
            detail=reason,
            payload={"receipt_summary": receipt, "result_summary": result},
        )
        if classification not in {"success", "cancelled"} and not self._failure_chain:
            self._failure_chain.append(
                ProductRunFailureCause(
                    sequence=entry.sequence,
                    phase=phase,
                    kind=classification,
                    event=entry.event,
                    reason=reason or summary,
                    entity_id=entry.entity_id,
                    caused_by_sequence=entry.caused_by_sequence,
                )
            )
        primary: ProductRunTraceEntry | None = None
        if classification != "success" and self._failure_chain:
            primary = self._entry_by_sequence.get(self._failure_chain[-1].sequence)
        if primary is None and classification != "success":
            for candidate in reversed(self._entries):
                if candidate is entry:
                    continue
                if candidate.category in {TRACE_CATEGORY_CONTROL, TRACE_CATEGORY_CANCELLATION, TRACE_CATEGORY_CONTROLLER}:
                    primary = candidate
                    break
        completed = [span.phase for span in self._phase_spans.values() if span.status == TRACE_STATUS_COMPLETED]
        self._terminal = ProductRunTerminalExplanation(
            classification=classification,
            summary=summary,
            terminal_reason=reason,
            terminal_state=state,
            failure_phase=("" if classification == "success" else phase),
            last_successful_phase=(completed[-1] if completed else ""),
            primary_cause_sequence=(primary.sequence if primary is not None else None),
            cause_chain_sequences=self._cause_chain(primary),
            input_cleanup_confirmed=self._input_cleanup_confirmed,
            replacement_barrier_opened=self._replacement_barrier_opened,
            timed_out=(classification == "timeout"),
            cancelled=(classification == "cancelled"),
        )
        self._revision += 1
        return entry


__all__ = [
    "PRODUCT_RUN_TRACE_SCHEMA",
    "PRODUCT_RUN_TRACE_CONTRACT",
    "TRACE_CATEGORY_PHASE",
    "TRACE_CATEGORY_RUNTIME",
    "TRACE_CATEGORY_CONTROL",
    "TRACE_CATEGORY_CONTROLLER",
    "TRACE_CATEGORY_CANCELLATION",
    "TRACE_CATEGORY_FAILURE",
    "TRACE_CATEGORY_TERMINAL",
    "TRACE_STATUS_ACTIVE",
    "TRACE_STATUS_COMPLETED",
    "TRACE_STATUS_FAILED",
    "TRACE_STATUS_CANCELLED",
    "ProductRunTraceEntry",
    "ProductRunPhaseSpan",
    "ProductRunFailureCause",
    "ProductRunTerminalExplanation",
    "ProductRunTrace",
    "ProductRunTraceBuilder",
    "empty_product_run_trace",
]
