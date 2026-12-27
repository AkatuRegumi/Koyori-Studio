from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .controller_task import RuntimeControllerTaskResult, normalize_controller_task_result
from .run_history import RunHistory

INFLIGHT_TASK_IDENTITY_SCHEMA = "runner_inflight_task_identity_v0_1"
INFLIGHT_TASK_CANCELLATION_REQUEST_SCHEMA = "runner_inflight_task_cancellation_request_v0_1"
INFLIGHT_TASK_CANCELLATION_RECEIPT_SCHEMA = "runner_inflight_task_cancellation_receipt_v0_1"
INFLIGHT_TASK_SUPERVISOR_CONTRACT = "runner_managed_cooperative_inflight_task_cancellation_v0_1"
TASK_SUPERVISION_POLICY_SCHEMA = "runner_task_supervision_policy_v0_1"
CONTROLLER_TASK_SIGNAL_SCHEMA = "runner_controller_task_signal_v0_1"
TASK_SUPERVISION_VIOLATION_SCHEMA = "runner_task_supervision_violation_v0_1"
TASK_SUPERVISION_CONTRACT = "runner_managed_controller_task_supervision_v0_1"
TASK_SIGNAL_HEARTBEAT = "HEARTBEAT"
TASK_SIGNAL_PROGRESS = "PROGRESS"
TASK_SUPERVISION_HEARTBEAT_TIMEOUT = "TASK_HEARTBEAT_TIMEOUT"
TASK_SUPERVISION_PROGRESS_STALLED = "TASK_PROGRESS_STALLED"
TASK_SUPERVISION_DEADLINE_EXCEEDED = "TASK_DEADLINE_EXCEEDED"


@dataclass(frozen=True)
class InFlightTaskIdentity:
    task_id: str
    dispatch_id: str
    goal_id: str
    intent_id: str
    binding_id: str
    executor_ref: str
    priority: int = 0
    schema_version: str = INFLIGHT_TASK_IDENTITY_SCHEMA
    phase_identity: tuple[str, str, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.phase_identity is None:
            payload.pop("phase_identity")
        return payload

    def matches(self, other: "InFlightTaskIdentity") -> bool:
        return bool(
            self.task_id == other.task_id
            and self.dispatch_id == other.dispatch_id
            and self.goal_id == other.goal_id
            and self.intent_id == other.intent_id
            and self.binding_id == other.binding_id
            and self.executor_ref == other.executor_ref
        )


@dataclass(frozen=True)
class InFlightTaskCancellationRequest:
    request_id: str
    expected_task_id: str
    expected_dispatch_id: str
    expected_goal_id: str
    replacement_goal_id: str
    replacement_intent_id: str
    reason: str
    requested_at_ms: int
    schema_version: str = INFLIGHT_TASK_CANCELLATION_REQUEST_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TaskSupervisionPolicy:
    startup_grace_ms: int = 0
    heartbeat_timeout_ms: int = 0
    progress_timeout_ms: int = 0
    task_deadline_ms: int = 0
    schema_version: str = TASK_SUPERVISION_POLICY_SCHEMA

    @property
    def enabled(self) -> bool:
        return any(
            int(value) > 0
            for value in (
                self.heartbeat_timeout_ms,
                self.progress_timeout_ms,
                self.task_deadline_ms,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["enabled"] = bool(self.enabled)
        return payload


def normalize_task_supervision_policy(value: Any) -> TaskSupervisionPolicy:
    if isinstance(value, TaskSupervisionPolicy):
        return value
    if value in (None, False, ""):
        return TaskSupervisionPolicy()
    if not isinstance(value, dict):
        raise TypeError(f"task supervision policy must be dict, got {type(value).__name__}")
    return TaskSupervisionPolicy(
        startup_grace_ms=max(0, int(value.get("startup_grace_ms", 0) or 0)),
        heartbeat_timeout_ms=max(0, int(value.get("heartbeat_timeout_ms", 0) or 0)),
        progress_timeout_ms=max(0, int(value.get("progress_timeout_ms", 0) or 0)),
        task_deadline_ms=max(0, int(value.get("task_deadline_ms", 0) or 0)),
        schema_version=str(value.get("schema_version", TASK_SUPERVISION_POLICY_SCHEMA) or TASK_SUPERVISION_POLICY_SCHEMA),
    )


@dataclass(frozen=True)
class ControllerTaskSignalRecord:
    signal_kind: str
    sequence: int
    task_identity: dict[str, Any]
    runner_received_at_ms: int
    active_elapsed_ms: int
    detail: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = CONTROLLER_TASK_SIGNAL_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TaskSupervisionViolation:
    reason: str
    task_identity: dict[str, Any]
    active_elapsed_ms: int
    heartbeat_age_ms: int | None
    progress_age_ms: int | None
    policy: dict[str, Any]
    observed_at_ms: int
    detail: str = ""
    schema_version: str = TASK_SUPERVISION_VIOLATION_SCHEMA
    contract: str = TASK_SUPERVISION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InFlightTaskCancellationReceipt:
    request_id: str
    task_identity: dict[str, Any]
    replacement_goal_id: str
    replacement_intent_id: str
    status: str
    accepted: bool
    terminal_observed: bool
    terminal_outcome: str
    input_clean: bool
    barrier_open: bool
    detail: str
    task_result: dict[str, Any] = field(default_factory=dict)
    requested_at_ms: int = 0
    finished_at_ms: int = 0
    emergency_release_attempted: bool = False
    emergency_release_ok: bool = False
    emergency_release_input_clean: bool = False
    emergency_release_detail: str = ""
    schema_version: str = INFLIGHT_TASK_CANCELLATION_RECEIPT_SCHEMA
    contract: str = INFLIGHT_TASK_SUPERVISOR_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["accepted"] = bool(self.accepted)
        payload["terminal_observed"] = bool(self.terminal_observed)
        payload["input_clean"] = bool(self.input_clean)
        payload["barrier_open"] = bool(self.barrier_open)
        payload["emergency_release_attempted"] = bool(self.emergency_release_attempted)
        payload["emergency_release_ok"] = bool(self.emergency_release_ok)
        payload["emergency_release_input_clean"] = bool(self.emergency_release_input_clean)
        return payload


class ControllerTaskCancellationToken:
    """Per-task cooperative cancellation signal.

    This token is intentionally separate from RunControl. Goal replacement may
    cancel one current child task without changing the parent Runner state.
    """

    def __init__(self, identity: InFlightTaskIdentity) -> None:
        self.identity = identity
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._request: InFlightTaskCancellationRequest | None = None

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    @property
    def request_record(self) -> InFlightTaskCancellationRequest | None:
        with self._lock:
            return self._request

    def request(self, request: InFlightTaskCancellationRequest) -> bool:
        with self._lock:
            if self._request is not None:
                return self._request.request_id == request.request_id
            self._request = request
            self._event.set()
            return True

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def snapshot(self) -> dict[str, Any]:
        request = self.request_record
        return {
            "schema_version": "controller_task_cancellation_token_snapshot_v0_1",
            "task_identity": self.identity.to_dict(),
            "requested": self.requested,
            "request": request.to_dict() if request is not None else None,
            "global_run_control": False,
        }


@dataclass
class _InFlightTaskRecord:
    identity: InFlightTaskIdentity
    token: ControllerTaskCancellationToken
    thread: threading.Thread
    result_holder: dict[str, Any]
    started_at_ms: int
    supervision_policy: TaskSupervisionPolicy = field(default_factory=TaskSupervisionPolicy)
    last_signal_sequence: int = -1
    last_heartbeat_active_ms: int | None = None
    last_progress_active_ms: int | None = None
    signal_history: list[dict[str, Any]] = field(default_factory=list)
    rejected_signal_history: list[dict[str, Any]] = field(default_factory=list)
    paused: bool = False
    pause_started_at_ms: int | None = None
    total_paused_ms: int = 0
    supervision_violation: dict[str, Any] | None = None
    supervision_cancellation_receipt: dict[str, Any] | None = None


class RunnerInFlightTaskSupervisor:
    """One-active-task Runner-owned supervisor with a replacement barrier."""

    def __init__(
        self,
        emergency_release: Callable[..., Any] | None = None,
        clock_ms: Callable[[], int] | None = None,
        history_limit: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._active: _InFlightTaskRecord | None = None
        self._last_cancellation_receipt: dict[str, Any] | None = None
        self._terminal_history = RunHistory[dict[str, Any]](history_limit)
        self._emergency_release = emergency_release
        self._emergency_release_history = RunHistory[dict[str, Any]](history_limit)
        self._clock_ms = clock_ms or (lambda: int(time.monotonic() * 1000))

    def _now_ms(self) -> int:
        return int(self._clock_ms())

    @property
    def has_active_task(self) -> bool:
        with self._lock:
            return self._active is not None

    def active_identity(self) -> InFlightTaskIdentity | None:
        with self._lock:
            return self._active.identity if self._active is not None else None

    def observed_progress(self, detail: str) -> bool:
        with self._lock:
            return self._active is not None and any(
                signal["signal_kind"] == TASK_SIGNAL_PROGRESS and signal["detail"] == detail
                for signal in self._active.signal_history
            )

    def start(
        self,
        identity: InFlightTaskIdentity,
        target: Callable[[ControllerTaskCancellationToken], RuntimeControllerTaskResult | dict[str, Any]],
        supervision_policy: TaskSupervisionPolicy | dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            if self._active is not None:
                return False, "INFLIGHT_TASK_ALREADY_ACTIVE"
            token = ControllerTaskCancellationToken(identity)
            result_holder: dict[str, Any] = {}

            def _run() -> None:
                try:
                    result_holder["result"] = normalize_controller_task_result(target(token))
                except Exception as exc:  # fail-closed child boundary
                    result_holder["result"] = RuntimeControllerTaskResult(
                        ok=False,
                        outcome="failure",
                        detail=f"INFLIGHT_TASK_EXECUTOR_ERROR: {type(exc).__name__}: {exc}",
                        diagnostics={
                            "runner_owned": True,
                            "inflight_task": True,
                            "exception_type": type(exc).__name__,
                            "input_clean": False,
                        },
                    )

            thread = threading.Thread(
                target=_run,
                name=f"runner-inflight-{identity.task_id}",
                daemon=False,
            )
            policy = normalize_task_supervision_policy(supervision_policy)
            record = _InFlightTaskRecord(
                identity=identity,
                token=token,
                thread=thread,
                result_holder=result_holder,
                started_at_ms=self._now_ms(),
                supervision_policy=policy,
            )
            self._active = record
            thread.start()
            return True, "INFLIGHT_TASK_STARTED"

    def _active_elapsed_ms(self, record: _InFlightTaskRecord, now_ms: int | None = None) -> int:
        now = self._now_ms() if now_ms is None else int(now_ms)
        paused_ms = int(record.total_paused_ms)
        if record.paused and record.pause_started_at_ms is not None:
            paused_ms += max(0, now - int(record.pause_started_at_ms))
        return max(0, now - int(record.started_at_ms) - paused_ms)

    def set_paused(
        self,
        expected: InFlightTaskIdentity,
        paused: bool,
        *,
        observed_at_ms: int | None = None,
    ) -> dict[str, Any]:
        now = self._now_ms() if observed_at_ms is None else int(observed_at_ms)
        with self._lock:
            record = self._active
            if record is None:
                return {"ok": False, "status": "NO_ACTIVE_INFLIGHT_TASK"}
            if not record.identity.matches(expected):
                return {"ok": False, "status": "INFLIGHT_TASK_IDENTITY_MISMATCH"}
            requested = bool(paused)
            if requested and not record.paused:
                record.paused = True
                record.pause_started_at_ms = now
            elif not requested and record.paused:
                if record.pause_started_at_ms is not None:
                    record.total_paused_ms += max(0, now - int(record.pause_started_at_ms))
                record.paused = False
                record.pause_started_at_ms = None
            return {
                "ok": True,
                "status": "TASK_SUPERVISION_PAUSED" if record.paused else "TASK_SUPERVISION_RUNNING",
                "paused": bool(record.paused),
                "active_elapsed_ms": self._active_elapsed_ms(record, now),
                "task_identity": record.identity.to_dict(),
            }

    def publish_signal(
        self,
        expected: InFlightTaskIdentity,
        payload: dict[str, Any],
        *,
        received_at_ms: int | None = None,
    ) -> dict[str, Any]:
        now = self._now_ms() if received_at_ms is None else int(received_at_ms)
        raw = dict(payload or {})
        kind = str(raw.get("signal_kind", "") or "").strip().upper()
        sequence = int(raw.get("sequence", -1))
        with self._lock:
            record = self._active
            if record is None:
                return {"ok": False, "accepted": False, "status": "NO_ACTIVE_INFLIGHT_TASK"}
            if not record.identity.matches(expected):
                rejected = {
                    "ok": False,
                    "accepted": False,
                    "status": "INFLIGHT_TASK_IDENTITY_MISMATCH",
                    "expected_task_identity": expected.to_dict(),
                    "active_task_identity": record.identity.to_dict(),
                    "runner_received_at_ms": now,
                }
                record.rejected_signal_history.append(dict(rejected))
                return rejected
            if not record.thread.is_alive():
                rejected = {
                    "ok": False,
                    "accepted": False,
                    "status": "TASK_SIGNAL_AFTER_TERMINAL",
                    "task_identity": record.identity.to_dict(),
                    "runner_received_at_ms": now,
                }
                record.rejected_signal_history.append(dict(rejected))
                return rejected
            if kind not in {TASK_SIGNAL_HEARTBEAT, TASK_SIGNAL_PROGRESS}:
                rejected = {
                    "ok": False,
                    "accepted": False,
                    "status": "UNSUPPORTED_TASK_SIGNAL_KIND",
                    "signal_kind": kind,
                    "task_identity": record.identity.to_dict(),
                    "runner_received_at_ms": now,
                }
                record.rejected_signal_history.append(dict(rejected))
                return rejected
            if sequence == record.last_signal_sequence:
                duplicate = {
                    "ok": True,
                    "accepted": False,
                    "status": "DUPLICATE_TASK_SIGNAL_IGNORED",
                    "signal_kind": kind,
                    "sequence": sequence,
                    "task_identity": record.identity.to_dict(),
                    "runner_received_at_ms": now,
                }
                record.rejected_signal_history.append(dict(duplicate))
                return duplicate
            if sequence < 0 or sequence < record.last_signal_sequence:
                rejected = {
                    "ok": False,
                    "accepted": False,
                    "status": "OUT_OF_ORDER_TASK_SIGNAL_REJECTED",
                    "signal_kind": kind,
                    "sequence": sequence,
                    "last_sequence": record.last_signal_sequence,
                    "task_identity": record.identity.to_dict(),
                    "runner_received_at_ms": now,
                }
                record.rejected_signal_history.append(dict(rejected))
                return rejected
            active_elapsed = self._active_elapsed_ms(record, now)
            signal = ControllerTaskSignalRecord(
                signal_kind=kind,
                sequence=sequence,
                task_identity=record.identity.to_dict(),
                runner_received_at_ms=now,
                active_elapsed_ms=active_elapsed,
                detail=str(raw.get("detail", "") or ""),
                payload=dict(raw.get("payload", {}) or {}),
            )
            record.last_signal_sequence = sequence
            record.last_heartbeat_active_ms = active_elapsed
            if kind == TASK_SIGNAL_PROGRESS:
                record.last_progress_active_ms = active_elapsed
            record.signal_history.append(signal.to_dict())
            return {
                "ok": True,
                "accepted": True,
                "status": "TASK_SIGNAL_ACCEPTED",
                "signal": signal.to_dict(),
                "heartbeat_refreshed": True,
                "progress_refreshed": kind == TASK_SIGNAL_PROGRESS,
            }

    def evaluate_supervision(
        self,
        expected: InFlightTaskIdentity,
        *,
        observed_at_ms: int | None = None,
    ) -> TaskSupervisionViolation | None:
        now = self._now_ms() if observed_at_ms is None else int(observed_at_ms)
        with self._lock:
            record = self._active
            if record is None or not record.identity.matches(expected):
                return None
            if not record.thread.is_alive() or record.paused:
                return None
            policy = record.supervision_policy
            if not policy.enabled:
                return None
            if record.supervision_violation is not None:
                return TaskSupervisionViolation(**record.supervision_violation)
            active_elapsed = self._active_elapsed_ms(record, now)
            heartbeat_age = (
                active_elapsed - int(record.last_heartbeat_active_ms)
                if record.last_heartbeat_active_ms is not None
                else active_elapsed
            )
            progress_age = (
                active_elapsed - int(record.last_progress_active_ms)
                if record.last_progress_active_ms is not None
                else active_elapsed
            )
            reason = ""
            detail = ""
            if policy.task_deadline_ms > 0 and active_elapsed >= policy.task_deadline_ms:
                reason = TASK_SUPERVISION_DEADLINE_EXCEEDED
                detail = f"active_elapsed_ms={active_elapsed} deadline_ms={policy.task_deadline_ms}"
            elif active_elapsed > policy.startup_grace_ms:
                if policy.heartbeat_timeout_ms > 0 and heartbeat_age >= policy.heartbeat_timeout_ms:
                    reason = TASK_SUPERVISION_HEARTBEAT_TIMEOUT
                    detail = f"heartbeat_age_ms={heartbeat_age} timeout_ms={policy.heartbeat_timeout_ms}"
                elif policy.progress_timeout_ms > 0 and progress_age >= policy.progress_timeout_ms:
                    reason = TASK_SUPERVISION_PROGRESS_STALLED
                    detail = f"progress_age_ms={progress_age} timeout_ms={policy.progress_timeout_ms}"
            if not reason:
                return None
            violation = TaskSupervisionViolation(
                reason=reason,
                task_identity=record.identity.to_dict(),
                active_elapsed_ms=active_elapsed,
                heartbeat_age_ms=heartbeat_age,
                progress_age_ms=progress_age,
                policy=policy.to_dict(),
                observed_at_ms=now,
                detail=detail,
            )
            record.supervision_violation = violation.to_dict()
            return violation

    def cancel_for_supervision_violation(
        self,
        *,
        expected: InFlightTaskIdentity,
        violation: TaskSupervisionViolation,
        timeout_ms: int,
    ) -> InFlightTaskCancellationReceipt:
        receipt = self.cancel_for_replacement(
            expected=expected,
            replacement_goal_id=f"supervision:{violation.reason}",
            replacement_intent_id="",
            replacement_priority=max(int(expected.priority) + 1, 2_147_483_647),
            timeout_ms=timeout_ms,
            reason=violation.reason.lower(),
        )
        receipt.replacement_goal_id = ""
        receipt.replacement_intent_id = ""
        receipt.barrier_open = False
        receipt.detail = f"{violation.reason}: {receipt.detail}"
        with self._lock:
            self._last_cancellation_receipt = receipt.to_dict()
            if self._active is not None and self._active.identity.matches(expected):
                self._active.supervision_cancellation_receipt = receipt.to_dict()
        return receipt

    def _normalized_result(self, record: _InFlightTaskRecord) -> RuntimeControllerTaskResult | None:
        value = record.result_holder.get("result")
        if value is None:
            return None
        return normalize_controller_task_result(value)

    def peek_terminal(self) -> RuntimeControllerTaskResult | None:
        with self._lock:
            record = self._active
            if record is None or record.thread.is_alive():
                return None
            return self._normalized_result(record)

    def consume_terminal(self, expected: InFlightTaskIdentity) -> tuple[RuntimeControllerTaskResult | None, str]:
        with self._lock:
            record = self._active
            if record is None:
                return None, "NO_ACTIVE_INFLIGHT_TASK"
            if not record.identity.matches(expected):
                return None, "INFLIGHT_TASK_IDENTITY_MISMATCH"
            if record.thread.is_alive():
                return None, "INFLIGHT_TASK_STILL_RUNNING"
            result = self._normalized_result(record)
            if result is None:
                result = RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="INFLIGHT_TASK_MISSING_TERMINAL_RESULT",
                    diagnostics={"runner_owned": True, "inflight_task": True, "input_clean": False},
                )
            terminal_record = {
                "task_identity": record.identity.to_dict(),
                "task_result": result.to_dict(),
                "consumed_at_ms": self._now_ms(),
            }
            self._terminal_history.append(terminal_record)
            self._active = None
            return result, "INFLIGHT_TASK_TERMINAL_CONSUMED"

    @staticmethod
    def _input_clean(result: RuntimeControllerTaskResult) -> bool:
        controller = dict(result.controller_result or {})
        diagnostics = dict(result.diagnostics or {})
        return bool(controller.get("input_clean", diagnostics.get("input_clean", False)))

    def _invoke_emergency_release(
        self,
        *,
        reason: str,
        identity: InFlightTaskIdentity,
        phase: str,
        request: InFlightTaskCancellationRequest | None = None,
    ) -> dict[str, Any]:
        callback = self._emergency_release
        record = {
            "schema_version": "runner_inflight_task_emergency_release_v0_1",
            "attempted": callback is not None,
            "ok": False,
            "input_clean": False,
            "detail": "EMERGENCY_RELEASE_CALLBACK_NOT_CONFIGURED",
            "reason": str(reason),
            "phase": str(phase),
            "task_identity": identity.to_dict(),
            "cancellation_request": request.to_dict() if request is not None else None,
            "finished_at_ms": self._now_ms(),
        }
        if callback is not None:
            try:
                raw = callback(
                    reason=str(reason),
                    phase=str(phase),
                    task_identity=identity.to_dict(),
                    cancellation_request=request.to_dict() if request is not None else None,
                )
                if isinstance(raw, dict):
                    record["ok"] = bool(raw.get("ok", raw.get("input_clean", False)))
                    record["input_clean"] = bool(raw.get("input_clean", raw.get("ok", False)))
                    record["detail"] = str(raw.get("detail", "EMERGENCY_RELEASE_COMPLETED") or "EMERGENCY_RELEASE_COMPLETED")
                    record["result"] = dict(raw)
                elif isinstance(raw, bool):
                    record["ok"] = bool(raw)
                    record["input_clean"] = bool(raw)
                    record["detail"] = "EMERGENCY_RELEASE_COMPLETED" if raw else "EMERGENCY_RELEASE_REPORTED_FAILURE"
                else:
                    record["detail"] = "EMERGENCY_RELEASE_INVALID_RESULT"
            except Exception as exc:  # fail-closed host capability boundary
                record["detail"] = f"EMERGENCY_RELEASE_ERROR: {type(exc).__name__}: {exc}"
                record["exception_type"] = type(exc).__name__
        with self._lock:
            self._emergency_release_history.append(dict(record))
        return record

    @staticmethod
    def _attach_emergency_release(
        receipt: InFlightTaskCancellationReceipt,
        emergency: dict[str, Any],
    ) -> InFlightTaskCancellationReceipt:
        receipt.emergency_release_attempted = bool(emergency.get("attempted", False))
        receipt.emergency_release_ok = bool(emergency.get("ok", False))
        receipt.emergency_release_input_clean = bool(emergency.get("input_clean", False))
        receipt.emergency_release_detail = str(emergency.get("detail", "") or "")
        return receipt

    def cancel_for_replacement(
        self,
        *,
        expected: InFlightTaskIdentity,
        replacement_goal_id: str,
        replacement_intent_id: str,
        replacement_priority: int,
        timeout_ms: int,
        reason: str = "higher_priority_goal_replacement",
    ) -> InFlightTaskCancellationReceipt:
        return self._cancel_for_transfer(
            expected=expected, replacement_goal_id=replacement_goal_id,
            replacement_intent_id=replacement_intent_id, replacement_priority=replacement_priority,
            timeout_ms=timeout_ms, reason=reason,
        )

    def cancel_for_handoff(
        self, *, expected: InFlightTaskIdentity, timeout_ms: int,
    ) -> InFlightTaskCancellationReceipt:
        """Give up the exact default task at an explicitly connected handoff boundary."""
        return self._cancel_for_transfer(
            expected=expected, replacement_goal_id="", replacement_intent_id="",
            replacement_priority=None, timeout_ms=timeout_ms, reason="explicit_conditional_task_handoff",
        )

    def _cancel_for_transfer(
        self,
        *,
        expected: InFlightTaskIdentity,
        replacement_goal_id: str,
        replacement_intent_id: str,
        replacement_priority: int | None,
        timeout_ms: int,
        reason: str,
    ) -> InFlightTaskCancellationReceipt:
        requested_at_ms = self._now_ms()
        request = InFlightTaskCancellationRequest(
            request_id=f"cancel:{expected.task_id}:{replacement_goal_id}:{requested_at_ms}",
            expected_task_id=expected.task_id,
            expected_dispatch_id=expected.dispatch_id,
            expected_goal_id=expected.goal_id,
            replacement_goal_id=str(replacement_goal_id),
            replacement_intent_id=str(replacement_intent_id),
            reason=str(reason),
            requested_at_ms=requested_at_ms,
        )
        with self._lock:
            record = self._active
            if record is None:
                receipt = InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=expected.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REJECTED",
                    accepted=False,
                    terminal_observed=False,
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="NO_ACTIVE_INFLIGHT_TASK",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                )
                self._last_cancellation_receipt = receipt.to_dict()
                return receipt
            if not record.identity.matches(expected):
                receipt = InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=record.identity.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REJECTED",
                    accepted=False,
                    terminal_observed=not record.thread.is_alive(),
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="INFLIGHT_TASK_IDENTITY_MISMATCH",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                )
                self._last_cancellation_receipt = receipt.to_dict()
                return receipt
            if replacement_priority is not None and int(replacement_priority) <= int(record.identity.priority):
                receipt = InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=record.identity.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REJECTED",
                    accepted=False,
                    terminal_observed=not record.thread.is_alive(),
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="REPLACEMENT_PRIORITY_NOT_HIGHER",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                )
                self._last_cancellation_receipt = receipt.to_dict()
                return receipt
            already_terminal = not record.thread.is_alive()
            accepted = True if already_terminal else record.token.request(request)
            thread = record.thread
            active_identity = record.identity

        if not accepted:
            emergency = self._invoke_emergency_release(
                reason="cancellation_request_refused",
                identity=active_identity,
                phase="replacement_cancel_refused",
                request=request,
            )
            receipt = self._attach_emergency_release(
                InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=active_identity.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REFUSED",
                    accepted=False,
                    terminal_observed=not thread.is_alive(),
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="INFLIGHT_TASK_CANCELLATION_REQUEST_REFUSED",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                ),
                emergency,
            )
            with self._lock:
                self._last_cancellation_receipt = receipt.to_dict()
            return receipt

        if not already_terminal:
            thread.join(timeout=max(0.001, int(timeout_ms) / 1000.0))

        with self._lock:
            record = self._active
            if record is None:
                receipt = InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=expected.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REJECTED",
                    accepted=False,
                    terminal_observed=False,
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="ACTIVE_TASK_CHANGED_DURING_CANCELLATION",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                )
                self._last_cancellation_receipt = receipt.to_dict()
                return receipt
            still_alive = record.thread.is_alive()

        if still_alive:
            emergency = self._invoke_emergency_release(
                reason="cancellation_timeout",
                identity=active_identity,
                phase="replacement_cancel_timeout",
                request=request,
            )
            receipt = self._attach_emergency_release(
                InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=active_identity.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="TIMEOUT",
                    accepted=True,
                    terminal_observed=False,
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="INFLIGHT_TASK_CANCELLATION_TIMEOUT",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                ),
                emergency,
            )
            with self._lock:
                self._last_cancellation_receipt = receipt.to_dict()
            return receipt

        with self._lock:
            record = self._active
            if record is None or not record.identity.matches(expected):
                receipt = InFlightTaskCancellationReceipt(
                    request_id=request.request_id,
                    task_identity=expected.to_dict(),
                    replacement_goal_id=replacement_goal_id,
                    replacement_intent_id=replacement_intent_id,
                    status="REJECTED",
                    accepted=False,
                    terminal_observed=False,
                    terminal_outcome="",
                    input_clean=False,
                    barrier_open=False,
                    detail="ACTIVE_TASK_CHANGED_DURING_CANCELLATION",
                    requested_at_ms=requested_at_ms,
                    finished_at_ms=self._now_ms(),
                )
                self._last_cancellation_receipt = receipt.to_dict()
                return receipt
            result = self._normalized_result(record)
            if result is None:
                result = RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="INFLIGHT_TASK_MISSING_TERMINAL_RESULT",
                    diagnostics={"runner_owned": True, "inflight_task": True, "input_clean": False},
                )
            outcome = str(result.outcome or "failure").lower()
            input_clean = self._input_clean(result)
            if already_terminal and result.ok:
                status = "SUCCEEDED_BEFORE_CANCEL"
                detail = "TASK_SUCCEEDED_BEFORE_CANCELLATION_ACCEPTED"
                barrier_open = input_clean
            elif outcome == "cancelled":
                status = "CANCELLED"
                detail = "TASK_CANCELLED_AND_INPUT_RELEASED" if input_clean else "TASK_CANCELLED_WITH_INPUT_RESIDUE"
                barrier_open = input_clean
            else:
                status = "REJECTED"
                detail = "TASK_TERMINATED_WITHOUT_CANCELLATION"
                barrier_open = False
            receipt = InFlightTaskCancellationReceipt(
                request_id=request.request_id,
                task_identity=record.identity.to_dict(),
                replacement_goal_id=replacement_goal_id,
                replacement_intent_id=replacement_intent_id,
                status=status,
                accepted=True,
                terminal_observed=True,
                terminal_outcome=outcome,
                input_clean=input_clean,
                barrier_open=barrier_open,
                detail=detail,
                task_result=result.to_dict(),
                requested_at_ms=requested_at_ms,
                finished_at_ms=self._now_ms(),
            )
            self._active = None

        if not input_clean:
            emergency = self._invoke_emergency_release(
                reason="terminal_input_not_clean",
                identity=active_identity,
                phase="replacement_terminal_cleanup",
                request=request,
            )
            self._attach_emergency_release(receipt, emergency)
            # Emergency cleanup prevents residue, but it never upgrades a dirty
            # task receipt into permission to dispatch the replacement.
            receipt.barrier_open = False

        with self._lock:
            self._last_cancellation_receipt = receipt.to_dict()
            self._terminal_history.append(
                {
                    "task_identity": active_identity.to_dict(),
                    "task_result": result.to_dict(),
                    "cancellation_receipt": receipt.to_dict(),
                }
            )
        return receipt

    def shutdown(self, timeout_ms: int = 1000) -> dict[str, Any]:
        with self._lock:
            record = self._active
            if record is None:
                return {
                    "ok": True,
                    "active_after_shutdown": False,
                    "input_clean": True,
                    "detail": "NO_ACTIVE_TASK",
                    "emergency_release": {},
                }
            request = InFlightTaskCancellationRequest(
                request_id=f"cancel:{record.identity.task_id}:runner_shutdown:{self._now_ms()}",
                expected_task_id=record.identity.task_id,
                expected_dispatch_id=record.identity.dispatch_id,
                expected_goal_id=record.identity.goal_id,
                replacement_goal_id="",
                replacement_intent_id="",
                reason="runner_shutdown",
                requested_at_ms=self._now_ms(),
            )
            request_accepted = record.token.request(request)
            thread = record.thread
            identity = record.identity
        thread.join(timeout=max(0.001, int(timeout_ms) / 1000.0))
        with self._lock:
            record = self._active
            if record is None:
                return {
                    "ok": True,
                    "active_after_shutdown": False,
                    "input_clean": True,
                    "detail": "TASK_ALREADY_CLEARED",
                    "shutdown_request_accepted": request_accepted,
                    "emergency_release": {},
                }
            still_alive = record.thread.is_alive()

        if still_alive:
            emergency = self._invoke_emergency_release(
                reason="shutdown_timeout",
                identity=identity,
                phase="runner_shutdown_timeout",
                request=request,
            )
            return {
                "ok": False,
                "active_after_shutdown": True,
                "input_clean": bool(emergency.get("input_clean", False)),
                "detail": "INFLIGHT_TASK_SHUTDOWN_TIMEOUT",
                "task_identity": identity.to_dict(),
                "shutdown_request_accepted": request_accepted,
                "emergency_release": dict(emergency),
            }

        with self._lock:
            record = self._active
            if record is None:
                return {
                    "ok": True,
                    "active_after_shutdown": False,
                    "input_clean": True,
                    "detail": "TASK_ALREADY_CLEARED",
                    "shutdown_request_accepted": request_accepted,
                    "emergency_release": {},
                }
            result = self._normalized_result(record)
            result_payload = result.to_dict() if result is not None else {}
            input_clean = bool(result is not None and self._input_clean(result))
            self._active = None

        emergency: dict[str, Any] = {}
        if not input_clean:
            emergency = self._invoke_emergency_release(
                reason="shutdown_terminal_input_not_clean",
                identity=identity,
                phase="runner_shutdown_terminal_cleanup",
                request=request,
            )
        final_input_clean = bool(input_clean or emergency.get("input_clean", False))
        with self._lock:
            self._terminal_history.append(
                {
                    "task_identity": identity.to_dict(),
                    "task_result": result_payload,
                    "shutdown_cleanup": True,
                    "emergency_release": dict(emergency),
                }
            )
        return {
            "ok": final_input_clean,
            "active_after_shutdown": False,
            "input_clean": final_input_clean,
            "detail": "INFLIGHT_TASK_SHUTDOWN_CLEAN" if final_input_clean else "INFLIGHT_TASK_SHUTDOWN_INPUT_NOT_CLEAN",
            "task_identity": identity.to_dict(),
            "task_result": result_payload,
            "shutdown_request_accepted": request_accepted,
            "emergency_release": dict(emergency),
        }

    def _snapshot_locked(self, *, include_history: bool) -> dict[str, Any]:
        record = self._active
        active = None
        if record is not None:
            now = self._now_ms()
            active_elapsed = self._active_elapsed_ms(record, now)
            active = {
                "task_identity": record.identity.to_dict(),
                "thread_alive": record.thread.is_alive(),
                "started_at_ms": record.started_at_ms,
                "active_elapsed_ms": active_elapsed,
                "paused": bool(record.paused),
                "total_paused_ms": int(record.total_paused_ms),
                "supervision_policy": record.supervision_policy.to_dict(),
                "last_signal_sequence": int(record.last_signal_sequence),
                "last_heartbeat_active_ms": record.last_heartbeat_active_ms,
                "last_progress_active_ms": record.last_progress_active_ms,
                "heartbeat_age_ms": (
                    active_elapsed - int(record.last_heartbeat_active_ms)
                    if record.last_heartbeat_active_ms is not None
                    else active_elapsed
                ),
                "progress_age_ms": (
                    active_elapsed - int(record.last_progress_active_ms)
                    if record.last_progress_active_ms is not None
                    else active_elapsed
                ),
                "signal_history": [dict(item) for item in record.signal_history],
                "rejected_signal_history": [dict(item) for item in record.rejected_signal_history],
                "supervision_violation": dict(record.supervision_violation or {}),
                "supervision_cancellation_receipt": dict(record.supervision_cancellation_receipt or {}),
                "cancellation_token": record.token.snapshot(),
                "terminal_result_present": self._normalized_result(record) is not None,
            }
        payload = {
            "schema_version": "runner_inflight_task_supervisor_snapshot_v0_2",
            "contract": INFLIGHT_TASK_SUPERVISOR_CONTRACT,
            "one_active_task_invariant": True,
            "active_task": active,
            "active_task_count": 1 if active is not None else 0,
            "last_cancellation_receipt": dict(self._last_cancellation_receipt or {}),
            "emergency_release_configured": self._emergency_release is not None,
        }
        if include_history:
            payload["history_projection"] = "full" if self._terminal_history.maxlen is None else "retained_window"
            payload["terminal_history"] = [dict(item) for item in self._terminal_history]
            payload["emergency_release_history"] = [dict(item) for item in self._emergency_release_history]
        else:
            # The Runner calls this projection inside the active dispatch loop.
            # Do not recursively carry every prior terminal controller result into
            # each new RuntimeEvent / dispatch diagnostic: ProductRunTrace freezes
            # those payloads, so an ever-growing history here turns audit detail
            # into O(run_length) work on the reaction hot path.  The complete
            # history remains authoritative in snapshot() and the final RunResult.
            payload["history_projection"] = "hotpath_compact"
        payload["terminal_history_count"] = self._terminal_history.total
        payload["emergency_release_history_count"] = self._emergency_release_history.total
        return payload

    def snapshot(self) -> dict[str, Any]:
        """Return the full product/audit snapshot, including bounded histories."""
        with self._lock:
            return self._snapshot_locked(include_history=True)

    def hotpath_snapshot(self) -> dict[str, Any]:
        """Return active-task facts without replaying prior terminal histories.

        This is a projection optimization only. It does not change task state,
        cancellation, replacement barriers, input ownership, or the final full
        RunResult history.
        """
        with self._lock:
            return self._snapshot_locked(include_history=False)


__all__ = [
    "INFLIGHT_TASK_CANCELLATION_RECEIPT_SCHEMA",
    "INFLIGHT_TASK_CANCELLATION_REQUEST_SCHEMA",
    "INFLIGHT_TASK_IDENTITY_SCHEMA",
    "INFLIGHT_TASK_SUPERVISOR_CONTRACT",
    "CONTROLLER_TASK_SIGNAL_SCHEMA",
    "TASK_SIGNAL_HEARTBEAT",
    "TASK_SIGNAL_PROGRESS",
    "TASK_SUPERVISION_CONTRACT",
    "TASK_SUPERVISION_DEADLINE_EXCEEDED",
    "TASK_SUPERVISION_HEARTBEAT_TIMEOUT",
    "TASK_SUPERVISION_POLICY_SCHEMA",
    "TASK_SUPERVISION_PROGRESS_STALLED",
    "TASK_SUPERVISION_VIOLATION_SCHEMA",
    "ControllerTaskCancellationToken",
    "ControllerTaskSignalRecord",
    "TaskSupervisionPolicy",
    "TaskSupervisionViolation",
    "normalize_task_supervision_policy",
    "InFlightTaskCancellationReceipt",
    "InFlightTaskCancellationRequest",
    "InFlightTaskIdentity",
    "RunnerInFlightTaskSupervisor",
]
