from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import islice
from typing import Any, Callable, Literal

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics
from .run_history import RunHistory

RunState = Literal[
    "created",
    "running",
    "paused",
    "stopping",
    "stopped",
    "cancelled",
    "failed",
    "completed",
    "timeout",
]

TERMINAL_STATES = {"stopped", "cancelled", "failed", "completed", "timeout"}
INTERRUPT_STATES = {"stopped", "cancelled", "timeout"}


def _utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass
class RunControlEvent:
    sequence: int
    timestamp: str
    event: str
    state: str
    detail: str = ""
    node_id: str = ""
    tick_index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "timestamp": self.timestamp,
            "event": self.event,
            "state": self.state,
            "detail": self.detail,
            "node_id": self.node_id,
            "tick_index": self.tick_index,
        }


@dataclass
class RunControl:
    """Small run lifecycle controller for RuntimePlan runner v0.1.

    This class deliberately stays independent from Qt and EventBus.  It gives
    Runner v2 a stable place for run_id, run state, pause/resume/stop/cancel,
    global timeout and cooperative polling guards.
    """

    run_id: str = ""
    run_timeout_ms: int = 0
    state: RunState = "created"
    tick_index: int = 0
    stop_requested: bool = False
    cancel_requested: bool = False
    _cancel_reason: str = field(default="", init=False, repr=False)
    watch_during_wait: bool = field(default=False, init=False)
    watch_sample_observer: Callable | None = field(default=None, init=False, repr=False)
    pause_requested: bool = False
    started_at: str = ""
    finished_at: str = ""
    elapsed_ms: int = 0
    events: list[RunControlEvent] | RunHistory[RunControlEvent] = field(default_factory=list)
    cancellation_event: threading.Event | None = field(default=None, repr=False, compare=False)
    sleep_pump: Callable[[], None] | None = None
    pause_input_release: Callable[[], bool] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.run_id:
            self.run_id = f"run_{uuid.uuid4().hex[:12]}"
        self.run_timeout_ms = max(0, int(self.run_timeout_ms or 0))
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._started_monotonic: float | None = None
        self._deadline_monotonic: float | None = None
        self._pause_wait_logged: bool = False
        self._pause_release_pending = False
        self._pause_release_running = False
        self.last_cooperative_wait_tick = 0
        self._event_sequence = len(self.events)
        self._earlier_lifecycle_events = RunHistory[RunControlEvent](64)
        self._event("created", "run control created")

    def retain_event_window(self, limit: int) -> None:
        with self._cond:
            self.events = RunHistory(limit, self.events)

    def _event(self, event: str, detail: str = "", node_id: str = "") -> None:
        interaction_diagnostics.control_event(event, self.run_id, self.state, node_id, self.tick_index)
        if isinstance(self.events, RunHistory) and len(self.events) == self.events.maxlen:
            oldest = self.events[0]
            if oldest.event != "tick":
                self._earlier_lifecycle_events.append(oldest)
        self.events.append(
            RunControlEvent(
                sequence=self._event_sequence,
                timestamp=_utc_timestamp_ms(),
                event=event,
                state=str(self.state),
                detail=detail,
                node_id=node_id,
                tick_index=self.tick_index,
            )
        )
        self._event_sequence += 1

    def start(self) -> None:
        with self._cond:
            if self.state in TERMINAL_STATES:
                return
            if self.state == "created":
                self.state = "running"
                self.started_at = _utc_timestamp_ms()
                self._started_monotonic = time.monotonic()
                self._deadline_monotonic = (
                    self._started_monotonic + self.run_timeout_ms / 1000.0
                    if self.run_timeout_ms > 0
                    else None
                )
                self._event("started", f"timeout_ms={self.run_timeout_ms}")
                self._cond.notify_all()

    def request_pause(self, detail: str = "") -> None:
        with self._cond:
            if self.state in TERMINAL_STATES or self.stop_requested or self.cancel_requested:
                return
            if not self.pause_requested:
                self._pause_release_pending = True
            self.pause_requested = True
            self.state = "paused"
            self._pause_wait_logged = False
            self._event("pause_requested", detail)
            self._cond.notify_all()

    def resume(self, detail: str = "") -> None:
        with self._cond:
            if self.state in TERMINAL_STATES or self.stop_requested or self.cancel_requested:
                return
            self.pause_requested = False
            self._pause_wait_logged = False
            self.state = "running"
            self._event("resumed", detail)
            self._cond.notify_all()

    def request_stop(self, detail: str = "") -> None:
        with self._cond:
            if self.state in TERMINAL_STATES:
                return
            self.stop_requested = True
            self.pause_requested = False
            self.state = "stopping"
            self._event("stop_requested", detail)
            self._cond.notify_all()

    def request_cancel(self, detail: str = "") -> None:
        with self._cond:
            if self.state in TERMINAL_STATES:
                return
            self.cancel_requested = True
            self._cancel_reason = detail
            self.pause_requested = False
            self.state = "cancelled"
            self._event("cancel_requested", detail)
            self._cond.notify_all()

    def request_timeout(self, detail: str = "") -> None:
        """Deterministically mark a cooperative run as timed out.

        Production timeouts still come from the configured deadline.  This
        explicit transition exists for narrow fault-injection/readiness tests
        that must not depend on machine timing.
        """
        with self._cond:
            if self.state in TERMINAL_STATES:
                return
            self.pause_requested = False
            self.state = "timeout"
            self._event("timeout_requested", detail)
            self._cond.notify_all()

    def tick(self, *, node_id: str = "", detail: str = "") -> int:
        with self._cond:
            self.tick_index += 1
            self._event("tick", detail, node_id=node_id)
            return self.tick_index

    def _deadline_expired_locked(self) -> bool:
        return self._deadline_monotonic is not None and time.monotonic() >= self._deadline_monotonic

    def hold_interruption(self) -> str:
        """Read whether an admitted hold must release before the next checkpoint."""
        with self._cond:
            if self.cancel_requested or (self.cancellation_event is not None and self.cancellation_event.is_set()):
                return "cancelled"
            if self.stop_requested:
                return "stopped"
            if self._deadline_expired_locked():
                return "timeout"
            return "" if self.state == "running" else str(self.state)

    def checkpoint(self, *, node_id: str = "", detail: str = "") -> str:
        """Return empty string when execution may continue, else an interrupt state."""
        with self._cond:
            if self.cancellation_event is not None and self.cancellation_event.is_set():
                self.request_cancel("upstream_request_cancelled")
            if self.state == "created":
                self.start()
            # Release on an execution/checkpoint thread, never the Windows hook
            # thread. A fast Resume cannot bypass pending or in-flight release.
            while True:
                while self._pause_release_running:
                    self._cond.wait(timeout=0.05)
                if self._pause_release_pending:
                    self._pause_release_pending = False
                    release = self.pause_input_release
                    if release is not None:
                        self._pause_release_running = True
                        self._cond.release()
                        try:
                            confirmed = release()
                        except Exception:
                            self.finish("failed", "PAUSE_INPUT_RELEASE_ERROR")
                            raise
                        finally:
                            self._cond.acquire()
                            self._pause_release_running = False
                            self._cond.notify_all()
                        if not confirmed:
                            self.finish("failed", "PAUSE_INPUT_RELEASE_UNCONFIRMED")
                            return "failed"
                if (self.state != "paused" or self.stop_requested or self.cancel_requested
                        or self._deadline_expired_locked()):
                    break
                if not self._pause_wait_logged:
                    self._event("pause_wait", detail, node_id=node_id)
                    self._pause_wait_logged = True
                self._cond.wait(timeout=0.05)
                if self.cancellation_event is not None and self.cancellation_event.is_set():
                    self.request_cancel("upstream_request_cancelled")
            if self.cancel_requested or self.state == "cancelled":
                self.state = "cancelled"
                self._event("interrupted", "cancelled", node_id=node_id)
                return "cancelled"
            if self.stop_requested or self.state == "stopping":
                self.state = "stopping"
                self._event("interrupted", "stopped", node_id=node_id)
                return "stopped"
            if self._deadline_expired_locked():
                self.state = "timeout"
                self._event("interrupted", "global timeout", node_id=node_id)
                self._cond.notify_all()
                return "timeout"
            if self.state not in {"running", "created"} and self.state in TERMINAL_STATES:
                return str(self.state)
            if self.state != "running":
                self.state = "running"
            return ""

    def _pump_sleep_once(self) -> None:
        pump = self.sleep_pump
        if pump is None:
            return
        try:
            pump()
        except Exception:
            # UI/event pumps are observability helpers.  They must never break
            # the cooperative runner or alter RunControl semantics.
            pass

    def sleep(self, seconds: float, *, node_id: str = "", detail: str = "",
              admission_check: Callable[[], str] | None = None) -> str:
        seconds = max(0.0, float(seconds or 0.0))
        # Windows/Python 3.11 monotonic can be GetTickCount64 (15.625ms).
        # Measure this relative wait with QPC; keep the existing run-deadline
        # clock/identity domain and condition notifications unchanged.
        end_at = time.perf_counter() + seconds
        while True:
            interrupt = self.checkpoint(node_id=node_id, detail=detail)
            if interrupt:
                return interrupt
            if admission_check is not None and (reason := admission_check()):
                return reason
            if time.perf_counter() >= end_at:
                break
            with self._cond:
                remaining = max(0.0, end_at - time.perf_counter())
                if self._deadline_monotonic is not None:
                    remaining = min(remaining, max(0.0, self._deadline_monotonic - time.monotonic()))
                if remaining > 0.0:
                    self._cond.wait(timeout=min(0.05, remaining))
                    self.last_cooperative_wait_tick = self.tick_index
            self._pump_sleep_once()
        if seconds > 0.0:
            with self._cond:
                self.last_cooperative_wait_tick = self.tick_index
        self._pump_sleep_once()
        return self.checkpoint(node_id=node_id, detail=detail)

    def finish(self, final_state: RunState, detail: str = "") -> None:
        with self._cond:
            if self.state in TERMINAL_STATES and self.finished_at:
                # Product-owned terminal cleanup can invalidate a Runner's
                # provisional completion. Permit only this one-way downgrade;
                # failed/interrupted history can never be upgraded to success.
                if self.state == "completed" and final_state in {"failed", "timeout", "cancelled", "stopped"}:
                    self.state = final_state
                    if final_state == "stopped":
                        self.stop_requested = True
                    elif final_state == "cancelled":
                        self.cancel_requested = True
                    self.finished_at = _utc_timestamp_ms()
                    if self._started_monotonic is not None:
                        self.elapsed_ms = int(round((time.monotonic() - self._started_monotonic) * 1000))
                    self._event("terminal_reconciled", detail or final_state)
                    self._cond.notify_all()
                return
            if final_state == "stopped":
                self.stop_requested = True
            elif final_state == "cancelled":
                self.cancel_requested = True
            self.state = final_state
            self.finished_at = _utc_timestamp_ms()
            if self._started_monotonic is not None:
                self.elapsed_ms = int(round((time.monotonic() - self._started_monotonic) * 1000))
            self._event("finished", detail or final_state)
            self._cond.notify_all()

    def finalize_result(self, ok: bool, error: str = "", *, outcome: str = "") -> tuple[bool, str, str]:
        """One terminal verdict for Runner and its enclosing product cleanup.

        Completion is provisional until product finalization. Interruptions and
        failures never become successful, and historical input facts are untouched.
        Only control state/deadline or an explicit node outcome proves timeout;
        error text (including node IDs) is diagnostic, never a state transition.
        """
        with self._cond:
            current = str(self.state)
            if current in TERMINAL_STATES and current != "completed":
                final = current
            elif self.cancel_requested or (self.cancellation_event is not None and self.cancellation_event.is_set()):
                final = "cancelled"
            elif self.stop_requested or current == "stopping":
                final = "stopped"
            elif self._deadline_expired_locked():
                final = "timeout"
            elif not ok:
                final = "timeout" if outcome == "timeout" else "failed"
            else:
                final = "completed"
            ok = bool(ok and final == "completed")
            if not ok and not error:
                error = f"run_control {final} at terminal fence"
            self.finish(final, error or final)
            return ok, str(self.state), error

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            return {
                "schema_version": "run_control_v0_1",
                "run_id": self.run_id,
                "state": self.state,
                "tick_index": self.tick_index,
                "stop_requested": self.stop_requested,
                "cancel_requested": self.cancel_requested,
                "pause_requested": self.pause_requested,
                "run_timeout_ms": self.run_timeout_ms,
                "started_at": self.started_at,
                "started_monotonic": float(self._started_monotonic or 0.0),
                "finished_at": self.finished_at,
                "elapsed_ms": self.elapsed_ms,
                "event_count": self._event_sequence,
                "recent_event_start_sequence": self._event_sequence - len(self.events),
                "earlier_lifecycle_event_count": len(self._earlier_lifecycle_events),
                "pause_input_release_pending": self._pause_release_pending or self._pause_release_running,
                "terminal": self.state in TERMINAL_STATES,
            }

    def observe_watch(self, provider) -> str:
        from automation_studio.scene_state_source import normalize_scene_state_source_result
        if provider is None:
            return "STEPWISE_WATCH_PROVIDER_REQUIRED"
        sample = normalize_scene_state_source_result(provider(phase="fresh_observation", envelope={}))
        if not sample.ok or sample.scene_state.get("fresh") is not True:
            return "STEPWISE_WATCH_OBSERVATION_UNAVAILABLE"
        if self.watch_sample_observer:
            self.watch_sample_observer(sample.scene_state)
        return ""

    def terminal_control(self) -> dict[str, Any]:
        from hashlib import sha256
        with self._cond:
            result = dict(state=self.state, terminal=self.state in TERMINAL_STATES,
                          cancel_requested=self.cancel_requested, stop_requested=self.stop_requested)
            if self._cancel_reason:
                result["cancel_reason_sha256"] = sha256(self._cancel_reason.encode()).hexdigest()
            return result

    def events_as_dicts(self) -> list[dict[str, Any]]:
        return list(self.events_since(0))

    def events_since(self, index: int) -> tuple[dict[str, Any], ...]:
        """Return only events appended at or after ``index``.

        Read-only observers must not rebuild the complete historical event list
        on every poll.  The returned dictionaries are detached snapshots of the
        bounded suffix requested by the observer and carry no execution authority.
        """

        start = max(0, int(index or 0))
        with self._cond:
            if start >= self._event_sequence:
                return ()
            if isinstance(self.events, list):
                return tuple(event.to_dict() for event in self.events[start:])
            newest_first = list(islice(reversed(self.events), self._event_sequence - start))
            older = (event.to_dict() for event in self._earlier_lifecycle_events if event.sequence >= start)
            return (*older, *(event.to_dict() for event in reversed(newest_first)))


def create_run_control(*, run_timeout_ms: int = 0, run_id: str = "") -> RunControl:
    return RunControl(run_id=run_id, run_timeout_ms=run_timeout_ms)
