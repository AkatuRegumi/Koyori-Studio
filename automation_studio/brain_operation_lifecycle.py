from __future__ import annotations

"""Bounded one-shot lifecycle containment for Brain-owned local operations.

This module is deliberately *not* a Runtime, Runner, executor, scheduler or tool
implementation.  It contains one already-admitted Python owner invocation so the
calling BE/EC product boundary can regain control on deadline/cancellation, record
late completion without accepting it as a result, and distinguish retry-safe
no-effect timeouts from side-effect uncertainty.

Owners remain product-owned.  A cooperative owner may optionally accept a keyword
argument named ``operation_context`` and inspect its cancellation event/deadline.
Legacy one-argument owners remain valid.  There is no retry and no fallback.
"""

from dataclasses import dataclass, field
import inspect
import threading
import time
from typing import Any, Callable


BRAIN_OPERATION_LIFECYCLE_CONTRACT = (
    "one_shot_product_owner_invocation_containment_deadline_cancel_race_late_result_"
    "discard_effect_uncertainty_no_retry_no_fallback_no_runtime_runner_scheduler_v0_1"
)
BRAIN_OPERATION_CONTEXT_SCHEMA = "brain_operation_context_v0_1"
BRAIN_OPERATION_OUTCOME_SCHEMA = "brain_operation_outcome_v0_1"

OP_STARTED = "STARTED"
OP_COMPLETED = "COMPLETED"
OP_FAILED = "FAILED"
OP_TIMED_OUT_KNOWN_NO_EFFECT = "TIMED_OUT_KNOWN_NO_EFFECT"
OP_EFFECT_UNKNOWN = "EFFECT_UNKNOWN"
OP_CANCELLED = "CANCELLED"
OP_CANCEL_REQUESTED_EFFECT_UNKNOWN = "CANCEL_REQUESTED_EFFECT_UNKNOWN"

READ_ONLY_EFFECT_CLASSES = frozenset({"READ_ONLY", "OBSERVATION_READ_ONLY", "NO_SIDE_EFFECT"})


@dataclass(slots=True)
class BrainOperationContext:
    operation_id: str
    deadline_ms: int
    effect_class: str
    started_at_monotonic: float
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    _cancel_reason: str = field(default="", repr=False)
    _cancel_requested_at_monotonic: float = field(default=0.0, repr=False)
    schema: str = BRAIN_OPERATION_CONTEXT_SCHEMA

    def request_cancel(self, reason: str = "local_cancel") -> bool:
        normalized = str(reason or "local_cancel")[:512]
        with self._lock:
            if self._cancel_requested_at_monotonic > 0:
                return False
            self._cancel_reason = normalized
            self._cancel_requested_at_monotonic = time.monotonic()
            self.cancel_event.set()
            return True

    @property
    def cancel_requested(self) -> bool:
        return self.cancel_event.is_set()

    @property
    def cancel_reason(self) -> str:
        with self._lock:
            return self._cancel_reason

    @property
    def cancel_requested_at_monotonic(self) -> float:
        with self._lock:
            return float(self._cancel_requested_at_monotonic)

    def remaining_ms(self) -> int:
        elapsed = max(0.0, time.monotonic() - self.started_at_monotonic)
        return max(0, int(self.deadline_ms - elapsed * 1000.0))


@dataclass(frozen=True, slots=True)
class BrainOperationOutcome:
    operation_id: str
    state: str
    value: Any = field(default=None, repr=False, compare=False)
    error_type: str = ""
    error_detail: str = ""
    elapsed_ms: int = 0
    cancel_requested: bool = False
    cancel_reason: str = ""
    effect_known: bool = True
    retry_safe: bool = False
    late_result_possible: bool = False
    schema: str = BRAIN_OPERATION_OUTCOME_SCHEMA
    contract: str = BRAIN_OPERATION_LIFECYCLE_CONTRACT

    @property
    def completed(self) -> bool:
        return self.state == OP_COMPLETED

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "operation_id": self.operation_id,
            "state": self.state,
            "error_type": self.error_type,
            "error_detail": self.error_detail,
            "elapsed_ms": int(self.elapsed_ms),
            "cancel_requested": bool(self.cancel_requested),
            "cancel_reason": self.cancel_reason,
            "effect_known": bool(self.effect_known),
            "retry_safe": bool(self.retry_safe),
            "late_result_possible": bool(self.late_result_possible),
        }


@dataclass(slots=True)
class _InvocationHandle:
    context: BrainOperationContext
    completion_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    value: Any = None
    error: BaseException | None = None
    completed_at_monotonic: float = 0.0
    terminalized_at_monotonic: float = 0.0
    terminal_state: str = ""
    late_recorded: bool = False


class BrainOperationSupervisor:
    """Contain explicit one-shot owner calls; never schedules autonomous work."""

    def __init__(self, *, name: str) -> None:
        self._name = str(name or "brain-operation")[:128]
        self._lock = threading.RLock()
        self._active: dict[str, _InvocationHandle] = {}
        self._started_count = 0
        self._completed_count = 0
        self._failed_count = 0
        self._timeout_count = 0
        self._cancel_count = 0
        self._effect_unknown_count = 0
        self._late_result_count = 0

    @staticmethod
    def _invoke_owner(owner: Callable[..., Any], plan: Any, context: BrainOperationContext) -> Any:
        """Pass cancellation context only through an explicit named opt-in."""
        try:
            signature = inspect.signature(owner)
            parameter = signature.parameters.get("operation_context")
        except (TypeError, ValueError):
            parameter = None
        if parameter is not None and parameter.kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }:
            return owner(plan, operation_context=context)
        return owner(plan)

    @staticmethod
    def _is_read_only(effect_class: str) -> bool:
        return str(effect_class or "").strip().upper() in READ_ONLY_EFFECT_CLASSES

    def _worker(self, handle: _InvocationHandle, owner: Callable[..., Any], plan: Any) -> None:
        try:
            value = self._invoke_owner(owner, plan, handle.context)
            error: BaseException | None = None
        except BaseException as exc:  # captured so worker exceptions never become unhandled-thread warnings
            value = None
            error = exc
        completed_at = time.monotonic()
        late = False
        with handle.lock:
            handle.value = value
            handle.error = error
            handle.completed_at_monotonic = completed_at
            if handle.terminal_state in {
                OP_CANCELLED, OP_CANCEL_REQUESTED_EFFECT_UNKNOWN,
                OP_TIMED_OUT_KNOWN_NO_EFFECT, OP_EFFECT_UNKNOWN,
            }:
                # A terminal claim under this handle lock already won. Windows
                # monotonic timestamps may tie within one tick; a tied clock
                # cannot make this later publication non-late.
                late = True
                if not handle.late_recorded:
                    handle.late_recorded = True
        if late:
            with self._lock:
                self._late_result_count += 1
        handle.completion_event.set()
        with self._lock:
            current = self._active.get(handle.context.operation_id)
            if current is handle and handle.terminalized_at_monotonic > 0:
                self._active.pop(handle.context.operation_id, None)

    def invoke(
        self,
        *,
        operation_id: str,
        owner: Callable[..., Any],
        plan: Any,
        timeout_ms: int,
        effect_class: str,
        cancel_event: threading.Event | None = None,
    ) -> BrainOperationOutcome:
        op_id = str(operation_id or "").strip()
        if not op_id:
            raise ValueError("BRAIN_OPERATION_ID_REQUIRED")
        if not callable(owner):
            raise ValueError("BRAIN_OPERATION_OWNER_REQUIRED")
        timeout = int(timeout_ms)
        if timeout <= 0:
            raise ValueError("BRAIN_OPERATION_TIMEOUT_INVALID")
        start = time.monotonic()
        context = BrainOperationContext(
            operation_id=op_id,
            deadline_ms=timeout,
            effect_class=str(effect_class or ""),
            started_at_monotonic=start,
        )
        handle = _InvocationHandle(context=context)
        with self._lock:
            if op_id in self._active:
                raise ValueError("BRAIN_OPERATION_ALREADY_ACTIVE")
            self._active[op_id] = handle
            self._started_count += 1

        thread = threading.Thread(
            target=self._worker,
            args=(handle, owner, plan),
            name=f"{self._name}:{op_id[-32:]}",
            daemon=True,
        )
        if cancel_event is not None and cancel_event.is_set():
            with self._lock:
                self._active.pop(op_id, None)
                self._cancel_count += 1
            return BrainOperationOutcome(
                operation_id=op_id, state=OP_CANCELLED,
                cancel_requested=True, cancel_reason="session_cancelled_before_issue",
                effect_known=True, retry_safe=True, late_result_possible=False,
            )
        thread.start()
        deadline_mono = start + timeout / 1000.0

        # One-shot wait loop exists only for this invocation.  There is no persistent
        # scheduler/background polling service.
        while True:
            if cancel_event is not None and cancel_event.is_set():
                context.request_cancel("session_cancelled")
            now = time.monotonic()
            with handle.lock:
                completed_at = float(handle.completed_at_monotonic)
                cancel_at = float(handle.context.cancel_requested_at_monotonic)
                value = handle.value
                error = handle.error

            earliest_terminal = deadline_mono
            if cancel_at > 0:
                earliest_terminal = min(earliest_terminal, cancel_at)

            if completed_at > 0 and completed_at <= earliest_terminal:
                state = OP_FAILED if error is not None else OP_COMPLETED
                with handle.lock:
                    handle.terminalized_at_monotonic = completed_at
                    handle.terminal_state = state
                with self._lock:
                    self._active.pop(op_id, None)
                    if error is None:
                        self._completed_count += 1
                    else:
                        self._failed_count += 1
                elapsed = max(0, int(round((completed_at - start) * 1000.0)))
                return BrainOperationOutcome(
                    operation_id=op_id,
                    state=state,
                    value=value,
                    error_type=(type(error).__name__ if error is not None else ""),
                    error_detail=(str(error)[:1000] if error is not None else ""),
                    elapsed_ms=elapsed,
                    cancel_requested=bool(cancel_at > 0),
                    cancel_reason=handle.context.cancel_reason,
                    effect_known=(error is None or self._is_read_only(effect_class)),
                    retry_safe=(error is not None and self._is_read_only(effect_class)),
                    late_result_possible=False,
                )

            if cancel_at > 0 and cancel_at <= deadline_mono and (completed_at <= 0 or cancel_at < completed_at):
                read_only = self._is_read_only(effect_class)
                state = OP_CANCELLED if read_only else OP_CANCEL_REQUESTED_EFFECT_UNKNOWN
                late_already_completed = False
                with handle.lock:
                    handle.terminalized_at_monotonic = cancel_at
                    handle.terminal_state = state
                    if handle.completed_at_monotonic > cancel_at and not handle.late_recorded:
                        handle.late_recorded = True
                        late_already_completed = True
                with self._lock:
                    self._cancel_count += 1
                    if not read_only:
                        self._effect_unknown_count += 1
                    if late_already_completed:
                        self._late_result_count += 1
                        self._active.pop(op_id, None)
                elapsed = max(0, int(round((cancel_at - start) * 1000.0)))
                return BrainOperationOutcome(
                    operation_id=op_id,
                    state=state,
                    elapsed_ms=elapsed,
                    cancel_requested=True,
                    cancel_reason=handle.context.cancel_reason,
                    effect_known=read_only,
                    retry_safe=read_only,
                    late_result_possible=not handle.completion_event.is_set(),
                )

            if now >= deadline_mono:
                read_only = self._is_read_only(effect_class)
                state = OP_TIMED_OUT_KNOWN_NO_EFFECT if read_only else OP_EFFECT_UNKNOWN
                late_already_completed = False
                with handle.lock:
                    handle.terminalized_at_monotonic = deadline_mono
                    handle.terminal_state = state
                    if handle.completed_at_monotonic > deadline_mono and not handle.late_recorded:
                        handle.late_recorded = True
                        late_already_completed = True
                with self._lock:
                    self._timeout_count += 1
                    if not read_only:
                        self._effect_unknown_count += 1
                    if late_already_completed:
                        self._late_result_count += 1
                        self._active.pop(op_id, None)
                return BrainOperationOutcome(
                    operation_id=op_id,
                    state=state,
                    elapsed_ms=timeout,
                    cancel_requested=bool(cancel_at > 0),
                    cancel_reason=handle.context.cancel_reason,
                    effect_known=read_only,
                    retry_safe=read_only,
                    late_result_possible=not handle.completion_event.is_set(),
                )

            sleep_for = min(0.01, max(0.0, deadline_mono - now))
            handle.completion_event.wait(timeout=sleep_for)

    def cancel(self, operation_id: str, *, reason: str = "local_cancel") -> bool:
        with self._lock:
            handle = self._active.get(str(operation_id or ""))
        if handle is None:
            return False
        return handle.context.request_cancel(reason)

    def cancel_all(self, *, reason: str = "local_cancel") -> int:
        with self._lock:
            handles = tuple(self._active.values())
        count = 0
        for handle in handles:
            if handle.context.request_cancel(reason):
                count += 1
        return count

    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def diagnostics(self) -> dict[str, Any]:
        with self._lock:
            return {
                "contract": BRAIN_OPERATION_LIFECYCLE_CONTRACT,
                "active_operation_count": len(self._active),
                "started_count": self._started_count,
                "completed_count": self._completed_count,
                "failed_count": self._failed_count,
                "timeout_count": self._timeout_count,
                "cancel_count": self._cancel_count,
                "effect_unknown_count": self._effect_unknown_count,
                "late_result_discarded_count": self._late_result_count,
                "one_shot_worker_containment": True,
                "cooperative_cancellation_context_supported": True,
                "late_results_never_reopen_terminal_operation": True,
                "automatic_retry": False,
                "hidden_fallback": False,
                "background_scheduler_present": False,
                "runtime_authority": False,
                "runner_authority": False,
                "input_authority": False,
            }


__all__ = [
    "BRAIN_OPERATION_LIFECYCLE_CONTRACT",
    "BRAIN_OPERATION_CONTEXT_SCHEMA",
    "BRAIN_OPERATION_OUTCOME_SCHEMA",
    "OP_STARTED",
    "OP_COMPLETED",
    "OP_FAILED",
    "OP_TIMED_OUT_KNOWN_NO_EFFECT",
    "OP_EFFECT_UNKNOWN",
    "OP_CANCELLED",
    "OP_CANCEL_REQUESTED_EFFECT_UNKNOWN",
    "BrainOperationContext",
    "BrainOperationOutcome",
    "BrainOperationSupervisor",
]
