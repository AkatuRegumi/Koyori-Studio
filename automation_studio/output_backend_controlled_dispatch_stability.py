from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import gc
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable

from automation_studio.output_backend_controlled_dispatch import (
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
    dispatch_output_backend_candidate,
    make_output_backend_controlled_dispatch_request,
)
from automation_studio.runtime_plan.controlled_real_input import CONTROLLED_REAL_INPUT_CONTRACT


OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT = (
    "output_backend_controlled_dispatch_stability_recovery_emergency_stop_v0_1"
)
OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA = (
    "output_backend_controlled_dispatch_host_session_v0_1"
)
OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_REPORT_SCHEMA = (
    "output_backend_controlled_dispatch_stability_report_v0_1"
)
OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_JSON = (
    "output_backend_controlled_dispatch_stability.json"
)
OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_TXT = (
    "output_backend_controlled_dispatch_stability.txt"
)
OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT = 128
OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT = False

_TERMINAL_STATES = frozenset({"stopping", "stopped", "cancelled", "canceled", "timeout", "timed_out"})
Dispatcher = Callable[[dict[str, Any]], dict[str, Any]]
StateProbe = Callable[[], dict[str, Any] | str | None]


def _bounded(value: Any, *, depth: int = 0) -> Any:
    if depth > 6:
        return "<depth-limit>"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _bounded(v, depth=depth + 1) for k, v in list(value.items())[:128]}
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        return [_bounded(v, depth=depth + 1) for v in list(value)[:128]]
    return str(value)


def _state_payload(value: dict[str, Any] | str | None) -> dict[str, Any]:
    if isinstance(value, dict):
        state = str(value.get("run_control_state", value.get("state", "running")) or "running").lower()
        return {
            "run_control_state": state,
            "emergency_stop_requested": bool(value.get("emergency_stop_requested", False)),
        }
    if isinstance(value, str):
        return {"run_control_state": value.lower(), "emergency_stop_requested": False}
    return {"run_control_state": "running", "emergency_stop_requested": False}


def _authorized_real_click() -> dict[str, Any]:
    return {
        "schema_version": "controlled_real_input_decision_v0_2",
        "contract": CONTROLLED_REAL_INPUT_CONTRACT,
        "eligible": True,
        "authorization_granted": True,
        "execution_enabled": True,
        "requested_backend": "bound_foreground_pyautogui",
        "requested_action": "mouse_click",
        "rejection_reason": "",
        "emergency_stop_available": True,
        "run_stop_control_available": True,
        "pyautogui_failsafe_enabled": True,
    }


def make_stability_ready_request(
    *,
    backend: str = "dry_run",
    action: str = "mouse_click",
    execution_mode: str = "simulated",
) -> dict[str, Any]:
    request = make_output_backend_controlled_dispatch_request(
        backend_id=backend,
        action=action,
        execution_mode=execution_mode,
        authorization=_authorized_real_click() if execution_mode == "real" else {},
    )
    request.update(
        {
            "candidate_enabled": True,
            "project_opt_in": True,
            # The host session owns the actual armed state and overwrites this field.
            "dispatch_armed": True,
            "confirmation_phrase": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
            "real_input_enabled": execution_mode == "real",
        }
    )
    return request


class OutputBackendControlledDispatchSession:
    """Host-owned one-shot arming and bounded diagnostics around the V4.36.14 candidate.

    The object is deliberately not a Runner service.  It is a synchronous host-side
    safety primitive for the future guarded pilot.  Arming is consumed atomically
    before candidate evaluation, so concurrent callers cannot reuse one confirmation.
    """

    def __init__(self, *, record_limit: int = OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT) -> None:
        self._lock = threading.RLock()
        self._record_limit = max(8, min(int(record_limit), OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT))
        self._records: deque[dict[str, Any]] = deque(maxlen=self._record_limit)
        self._armed = False
        self._arm_generation = 0
        self._arm_dispatch_count = 0
        self._attempt_count = 0
        self._dispatcher_call_count = 0
        self._successful_dispatch_count = 0
        self._failure_count = 0
        self._recovery_count = 0
        self._active_call_count = 0
        self._run_control_state = "running"
        self._emergency_stop_requested = False
        self._closed = False

    def arm_once(self, confirmation_phrase: str) -> dict[str, Any]:
        with self._lock:
            reason = ""
            if self._closed:
                reason = "output_dispatch_session_closed"
            elif self._active_call_count:
                reason = "output_dispatch_session_busy"
            elif self._run_control_state != "running":
                reason = "output_dispatch_session_not_running"
            elif self._emergency_stop_requested:
                reason = "output_dispatch_session_emergency_stop_latched"
            elif confirmation_phrase != OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION:
                reason = "output_dispatch_confirmation_phrase_mismatch"
            if reason:
                return {"ok": False, "armed": self._armed, "reason": reason, "generation": self._arm_generation}
            self._arm_generation += 1
            self._arm_dispatch_count = 0
            self._armed = True
            return {"ok": True, "armed": True, "reason": "", "generation": self._arm_generation}

    def request_stop(self) -> None:
        with self._lock:
            self._run_control_state = "stopping"
            self._armed = False

    def request_cancel(self) -> None:
        with self._lock:
            self._run_control_state = "cancelled"
            self._armed = False

    def request_timeout(self) -> None:
        with self._lock:
            self._run_control_state = "timeout"
            self._armed = False

    def request_emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stop_requested = True
            self._armed = False

    def recover_to_running(self) -> dict[str, Any]:
        with self._lock:
            if self._active_call_count:
                return {"ok": False, "reason": "output_dispatch_session_busy"}
            was_interrupted = self._run_control_state != "running" or self._emergency_stop_requested
            self._run_control_state = "running"
            self._emergency_stop_requested = False
            self._armed = False
            self._arm_dispatch_count = 0
            if was_interrupted:
                self._recovery_count += 1
            return {"ok": True, "reason": "", "recovered": was_interrupted}

    def close(self) -> dict[str, Any]:
        with self._lock:
            self._closed = True
            self._armed = False
            return {
                "ok": self._active_call_count == 0,
                "temporary_state_empty": self._active_call_count == 0 and not self._armed,
                "active_call_count": self._active_call_count,
            }

    def _session_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "run_control_state": self._run_control_state,
                "emergency_stop_requested": self._emergency_stop_requested,
            }

    def dispatch(
        self,
        request: dict[str, Any],
        dispatcher: Dispatcher | None,
        *,
        state_probe: StateProbe | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            armed_for_attempt = bool(self._armed and not self._closed)
            generation = self._arm_generation
            # Consume before releasing the lock.  This is the atomic one-shot boundary.
            if armed_for_attempt:
                self._armed = False
            self._attempt_count += 1
            attempt_index = self._attempt_count
            self._active_call_count += 1
            request_copy = deepcopy(request)
            request_copy["dispatch_armed"] = armed_for_attempt
            request_copy["dispatch_count_before"] = self._arm_dispatch_count
            request_copy["max_dispatch_count"] = 1
            request_copy["run_control_state"] = self._run_control_state
            request_copy["emergency_stop_requested"] = self._emergency_stop_requested

        def combined_state_probe() -> dict[str, Any]:
            external = _state_payload(state_probe() if state_probe is not None else None)
            session_state = self._session_state()
            session_run_state = str(session_state["run_control_state"])
            external_run_state = str(external["run_control_state"])
            run_state = session_run_state if session_run_state != "running" else external_run_state
            return {
                "run_control_state": run_state,
                "emergency_stop_requested": bool(
                    session_state["emergency_stop_requested"] or external["emergency_stop_requested"]
                ),
            }

        try:
            decision = dispatch_output_backend_candidate(
                request_copy,
                dispatcher,
                state_probe=combined_state_probe,
            )
        finally:
            # decision may not exist only if the candidate violates its isolation contract.
            with self._lock:
                self._active_call_count -= 1

        with self._lock:
            dispatcher_calls = int(decision.get("dispatcher_call_count", 0) or 0)
            self._dispatcher_call_count += dispatcher_calls
            self._arm_dispatch_count += dispatcher_calls
            if bool(decision.get("simulated_dispatch", False) or decision.get("real_input_dispatched", False)):
                self._successful_dispatch_count += 1
            elif decision.get("outcome") in {"dispatch_failed", "aborted_before_dispatch"}:
                self._failure_count += 1
            record = {
                "attempt_index": attempt_index,
                "arm_generation": generation,
                "armed_for_attempt": armed_for_attempt,
                "outcome": str(decision.get("outcome", "")),
                "reason": str(decision.get("terminal_reason") or decision.get("rejection_reason") or ""),
                "dispatcher_called": bool(decision.get("dispatcher_called", False)),
                "real_input_dispatched": bool(decision.get("real_input_dispatched", False)),
            }
            self._records.append(record)
            decision["host_session"] = {
                "schema_version": OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA,
                "attempt_index": attempt_index,
                "arm_generation": generation,
                "armed_for_attempt": armed_for_attempt,
                "arm_consumed": armed_for_attempt,
                "session_dispatch_count": self._arm_dispatch_count,
                "temporary_state_empty": self._active_call_count == 0 and not self._armed,
            }
            return decision

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema_version": OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA,
                "armed": self._armed,
                "arm_generation": self._arm_generation,
                "arm_dispatch_count": self._arm_dispatch_count,
                "attempt_count": self._attempt_count,
                "dispatcher_call_count": self._dispatcher_call_count,
                "successful_dispatch_count": self._successful_dispatch_count,
                "failure_count": self._failure_count,
                "recovery_count": self._recovery_count,
                "active_call_count": self._active_call_count,
                "run_control_state": self._run_control_state,
                "emergency_stop_requested": self._emergency_stop_requested,
                "closed": self._closed,
                "record_limit": self._record_limit,
                "record_count": len(self._records),
                "records": _bounded(list(self._records)),
                "temporary_state_empty": self._active_call_count == 0 and not self._armed,
            }


@dataclass(slots=True)
class OutputBackendDispatchStabilityScenario:
    name: str
    ok: bool
    runs: int = 0
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OutputBackendDispatchStabilityReport:
    ok: bool
    cycles: int
    elapsed_ms: int
    scenarios: list[OutputBackendDispatchStabilityScenario]
    attempts: int
    dispatcher_calls: int
    successful_dispatches: int
    failures: int
    recoveries: int
    thread_delta: int
    real_input_dispatched: bool
    temporary_state_empty: bool
    errors: list[str] = field(default_factory=list)
    schema_version: str = OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_REPORT_SCHEMA
    contract: str = OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "candidate_contract": OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT,
            "session_schema": OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA,
            "ok": self.ok,
            "cycles": self.cycles,
            "elapsed_ms": self.elapsed_ms,
            "attempts": self.attempts,
            "dispatcher_calls": self.dispatcher_calls,
            "successful_dispatches": self.successful_dispatches,
            "failures": self.failures,
            "recoveries": self.recoveries,
            "thread_delta": self.thread_delta,
            "real_input_dispatched": self.real_input_dispatched,
            "temporary_state_empty": self.temporary_state_empty,
            "scenario_count": len(self.scenarios),
            "passed_count": sum(1 for item in self.scenarios if item.ok),
            "failed_count": sum(1 for item in self.scenarios if not item.ok),
            "scenarios": [asdict(item) for item in self.scenarios],
            "errors": list(self.errors),
            "boundaries": {
                "default_armed": False,
                "one_shot_arm_consumed_atomically": True,
                "explicit_rearm_required": True,
                "state_probe_exception_isolated": True,
                "record_limit": OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT,
                "live_game_pilot_enabled": OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT,
                "plugin_dispatch_enabled": False,
                "runtime_integration_enabled": False,
                "blueprint_v2_changed": False,
                "runtime_plan_changed": False,
                "runner_semantics_changed": False,
                "self_test_real_input": False,
            },
        }


def _success_dispatcher(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "backend": payload.get("backend"),
        "action": payload.get("action"),
        "dry_run": payload.get("execution_mode") != "real",
        # Real-route tests deliberately use simulated host transport.
        "simulated_transport": payload.get("execution_mode") == "real",
    }


def run_output_backend_controlled_dispatch_stability(
    *,
    cycles: int = 48,
) -> OutputBackendDispatchStabilityReport:
    started = time.perf_counter()
    cycle_count = max(12, min(int(cycles), 512))
    initial_threads = threading.active_count()
    scenarios: list[OutputBackendDispatchStabilityScenario] = []
    sessions: list[OutputBackendControlledDispatchSession] = []

    def add(name: str, ok: bool, *, runs: int = 1, detail: str = "", metrics: dict[str, Any] | None = None) -> None:
        scenarios.append(OutputBackendDispatchStabilityScenario(name, bool(ok), runs, detail, metrics or {}))

    default_session = OutputBackendControlledDispatchSession()
    sessions.append(default_session)
    default_result = default_session.dispatch(
        make_stability_ready_request(),
        _success_dispatcher,
    )
    add(
        "default_unarmed_rejected",
        default_result.get("rejection_reason") == "output_dispatch_not_armed"
        and not default_result.get("dispatcher_called"),
        metrics=default_result,
    )

    atomic_session = OutputBackendControlledDispatchSession()
    sessions.append(atomic_session)
    atomic_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    atomic_results: list[dict[str, Any]] = []
    atomic_lock = threading.Lock()
    start_barrier = threading.Barrier(8)

    def atomic_worker() -> None:
        start_barrier.wait()
        result = atomic_session.dispatch(make_stability_ready_request(), _success_dispatcher)
        with atomic_lock:
            atomic_results.append(result)

    workers = [threading.Thread(target=atomic_worker, name=f"output-dispatch-atomic-{index}") for index in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5.0)
    atomic_calls = sum(int(item.get("dispatcher_call_count", 0) or 0) for item in atomic_results)
    atomic_success = sum(1 for item in atomic_results if item.get("outcome") == "simulated_dispatch")
    add(
        "atomic_one_shot_blocks_concurrent_reuse",
        len(atomic_results) == 8 and atomic_calls == 1 and atomic_success == 1,
        runs=8,
        metrics={"result_count": len(atomic_results), "dispatcher_calls": atomic_calls, "successes": atomic_success},
    )

    repeated_session = OutputBackendControlledDispatchSession()
    sessions.append(repeated_session)
    repeated_ok = True
    for _ in range(cycle_count):
        arm = repeated_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
        decision = repeated_session.dispatch(make_stability_ready_request(), _success_dispatcher)
        repeated_ok = bool(
            repeated_ok
            and arm.get("ok")
            and decision.get("outcome") == "simulated_dispatch"
            and decision.get("dispatcher_call_count") == 1
            and not decision.get("real_input_dispatched")
        )
    repeated_snapshot = repeated_session.snapshot()
    add(
        "bounded_rearm_dispatch_soak",
        repeated_ok
        and repeated_snapshot["dispatcher_call_count"] == cycle_count
        and repeated_snapshot["record_count"] <= OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT,
        runs=cycle_count,
        metrics=repeated_snapshot,
    )

    budget_session = OutputBackendControlledDispatchSession()
    sessions.append(budget_session)
    budget_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    first = budget_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    second = budget_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    add(
        "explicit_rearm_required_after_attempt",
        first.get("dispatcher_call_count") == 1
        and second.get("rejection_reason") == "output_dispatch_not_armed"
        and second.get("dispatcher_call_count") == 0,
        runs=2,
        metrics={"first": first, "second": second},
    )

    preflight_session = OutputBackendControlledDispatchSession()
    sessions.append(preflight_session)
    preflight_ok = True
    preflight_metrics: dict[str, Any] = {}
    for kind, apply_interrupt in (
        ("stop", preflight_session.request_stop),
        ("cancel", preflight_session.request_cancel),
        ("timeout", preflight_session.request_timeout),
    ):
        preflight_session.recover_to_running()
        preflight_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
        apply_interrupt()
        decision = preflight_session.dispatch(make_stability_ready_request(), _success_dispatcher)
        preflight_ok = bool(
            preflight_ok
            and decision.get("dispatcher_call_count") == 0
            and decision.get("rejection_reason") in {"output_dispatch_not_armed", "output_dispatch_run_not_running"}
        )
        preflight_metrics[kind] = {"outcome": decision.get("outcome"), "reason": decision.get("rejection_reason")}
    add("stop_cancel_timeout_preflight_matrix", preflight_ok, runs=3, metrics=preflight_metrics)

    race_session = OutputBackendControlledDispatchSession()
    sessions.append(race_session)
    race_ok = True
    race_metrics: dict[str, Any] = {}
    for kind, apply_interrupt in (
        ("stop", race_session.request_stop),
        ("cancel", race_session.request_cancel),
        ("timeout", race_session.request_timeout),
    ):
        race_session.recover_to_running()
        race_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)

        def race_probe(interrupt=apply_interrupt) -> dict[str, Any]:
            interrupt()
            return {"run_control_state": "running", "emergency_stop_requested": False}

        decision = race_session.dispatch(
            make_stability_ready_request(),
            _success_dispatcher,
            state_probe=race_probe,
        )
        race_ok = bool(
            race_ok
            and decision.get("outcome") == "aborted_before_dispatch"
            and decision.get("rejection_reason") == "output_dispatch_run_stopped_after_preflight"
            and not decision.get("dispatcher_called")
        )
        race_metrics[kind] = {"outcome": decision.get("outcome"), "reason": decision.get("rejection_reason")}
    add("stop_cancel_timeout_after_preflight_race", race_ok, runs=3, metrics=race_metrics)

    emergency_session = OutputBackendControlledDispatchSession()
    sessions.append(emergency_session)
    emergency_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    emergency_session.request_emergency_stop()
    emergency_preflight = emergency_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    emergency_session.recover_to_running()
    emergency_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)

    def emergency_race_probe() -> dict[str, Any]:
        emergency_session.request_emergency_stop()
        return {"run_control_state": "running", "emergency_stop_requested": False}

    emergency_race = emergency_session.dispatch(
        make_stability_ready_request(),
        _success_dispatcher,
        state_probe=emergency_race_probe,
    )
    add(
        "emergency_stop_preflight_and_race_matrix",
        emergency_preflight.get("dispatcher_call_count") == 0
        and emergency_race.get("outcome") == "aborted_before_dispatch"
        and emergency_race.get("rejection_reason") == "output_dispatch_emergency_stop_requested_after_preflight"
        and emergency_race.get("dispatcher_call_count") == 0,
        runs=2,
        metrics={"preflight": emergency_preflight, "race": emergency_race},
    )

    probe_session = OutputBackendControlledDispatchSession()
    sessions.append(probe_session)
    probe_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)

    def exploding_probe() -> dict[str, Any]:
        raise RuntimeError("deterministic state probe failure")

    probe_failed = probe_session.dispatch(
        make_stability_ready_request(),
        _success_dispatcher,
        state_probe=exploding_probe,
    )
    probe_session.recover_to_running()
    probe_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    probe_recovered = probe_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    add(
        "state_probe_exception_isolated_and_recoverable",
        probe_failed.get("rejection_reason") == "output_dispatch_state_probe_exception"
        and not probe_failed.get("dispatcher_called")
        and probe_recovered.get("outcome") == "simulated_dispatch",
        runs=2,
        metrics={"failure": probe_failed, "recovered": probe_recovered},
    )

    exception_session = OutputBackendControlledDispatchSession()
    sessions.append(exception_session)
    exception_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)

    def exploding_dispatcher(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("deterministic dispatcher failure")

    dispatcher_failed = exception_session.dispatch(make_stability_ready_request(), exploding_dispatcher)
    exception_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    dispatcher_recovered = exception_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    add(
        "dispatcher_exception_isolated_and_recoverable",
        dispatcher_failed.get("rejection_reason") == "output_dispatch_dispatcher_exception"
        and dispatcher_failed.get("dispatcher_call_count") == 1
        and dispatcher_recovered.get("outcome") == "simulated_dispatch",
        runs=2,
        metrics={"failure": dispatcher_failed, "recovered": dispatcher_recovered},
    )

    negative_session = OutputBackendControlledDispatchSession()
    sessions.append(negative_session)
    negative_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    negative = negative_session.dispatch(
        make_stability_ready_request(),
        lambda payload: {
            "ok": False,
            "backend": payload.get("backend"),
            "action": payload.get("action"),
            "dry_run": True,
            "error": "deterministic_transport_failure",
        },
    )
    negative_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    negative_recovered = negative_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    add(
        "negative_result_isolated_and_recoverable",
        negative.get("rejection_reason") == "deterministic_transport_failure"
        and negative_recovered.get("outcome") == "simulated_dispatch",
        runs=2,
        metrics={"failure": negative, "recovered": negative_recovered},
    )

    mismatch_session = OutputBackendControlledDispatchSession()
    sessions.append(mismatch_session)
    mismatch_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    mismatch = mismatch_session.dispatch(
        make_stability_ready_request(),
        lambda payload: {
            "ok": True,
            "backend": "wrong_backend",
            "action": payload.get("action"),
            "dry_run": True,
        },
    )
    mismatch_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    mismatch_recovered = mismatch_session.dispatch(make_stability_ready_request(), _success_dispatcher)
    add(
        "mismatched_result_rejected_and_recoverable",
        mismatch.get("rejection_reason") == "output_dispatch_result_backend_mismatch"
        and mismatch_recovered.get("outcome") == "simulated_dispatch",
        runs=2,
        metrics={"failure": mismatch, "recovered": mismatch_recovered},
    )

    real_session = OutputBackendControlledDispatchSession()
    sessions.append(real_session)
    real_ok = True
    real_cycles = max(4, cycle_count // 4)
    for _ in range(real_cycles):
        real_session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
        decision = real_session.dispatch(
            make_stability_ready_request(
                backend="bound_foreground_pyautogui",
                action="mouse_click",
                execution_mode="real",
            ),
            _success_dispatcher,
        )
        real_ok = bool(
            real_ok
            and decision.get("outcome") == "simulated_dispatch"
            and decision.get("simulated_dispatch") is True
            and decision.get("real_input_dispatched") is False
        )
    add(
        "real_candidate_soak_uses_simulated_transport_only",
        real_ok,
        runs=real_cycles,
        metrics=real_session.snapshot(),
    )

    close_ok = True
    aggregate_attempts = 0
    aggregate_calls = 0
    aggregate_successes = 0
    aggregate_failures = 0
    aggregate_recoveries = 0
    any_real_input = False
    for session in sessions:
        close_result = session.close()
        snapshot = session.snapshot()
        close_ok = bool(
            close_ok
            and close_result.get("temporary_state_empty") is True
            and snapshot.get("temporary_state_empty") is True
            and int(snapshot.get("record_count", 0)) <= OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT
        )
        aggregate_attempts += int(snapshot.get("attempt_count", 0))
        aggregate_calls += int(snapshot.get("dispatcher_call_count", 0))
        aggregate_successes += int(snapshot.get("successful_dispatch_count", 0))
        aggregate_failures += int(snapshot.get("failure_count", 0))
        aggregate_recoveries += int(snapshot.get("recovery_count", 0))
        any_real_input = bool(
            any_real_input
            or any(bool(item.get("real_input_dispatched", False)) for item in snapshot.get("records", []))
        )

    gc.collect()
    thread_delta = threading.active_count() - initial_threads
    add(
        "bounded_records_threads_and_cleanup",
        close_ok and thread_delta == 0 and not any_real_input,
        runs=len(sessions),
        metrics={
            "session_count": len(sessions),
            "thread_delta": thread_delta,
            "real_input_dispatched": any_real_input,
            "record_limit": OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT,
            "temporary_state_empty": close_ok,
        },
    )

    boundary_ok = bool(
        OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT is False
        and all(not bool(item.metrics.get("real_input_dispatched", False)) for item in scenarios)
    )
    add(
        "pilot_remains_disabled_and_runtime_boundaries_unchanged",
        boundary_ok,
        metrics={
            "live_game_pilot_enabled": OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT,
            "plugin_dispatch_enabled": False,
            "runtime_integration_enabled": False,
            "blueprint_v2_changed": False,
            "runtime_plan_changed": False,
            "runner_semantics_changed": False,
        },
    )

    errors = [item.name for item in scenarios if not item.ok]
    return OutputBackendDispatchStabilityReport(
        ok=not errors,
        cycles=cycle_count,
        elapsed_ms=int((time.perf_counter() - started) * 1000.0),
        scenarios=scenarios,
        attempts=aggregate_attempts,
        dispatcher_calls=aggregate_calls,
        successful_dispatches=aggregate_successes,
        failures=aggregate_failures,
        recoveries=aggregate_recoveries,
        thread_delta=thread_delta,
        real_input_dispatched=any_real_input,
        temporary_state_empty=close_ok,
        errors=errors,
    )


def validate_output_backend_controlled_dispatch_stability(
    report: OutputBackendDispatchStabilityReport,
) -> list[str]:
    errors = list(report.errors)
    if report.schema_version != OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_REPORT_SCHEMA:
        errors.append("unexpected stability report schema")
    if report.contract != OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT:
        errors.append("unexpected stability contract")
    if len(report.scenarios) != 14:
        errors.append(f"expected 14 scenarios, got {len(report.scenarios)}")
    if report.real_input_dispatched:
        errors.append("stability self-test must never perform real input")
    if report.thread_delta != 0:
        errors.append(f"thread delta must remain zero, got {report.thread_delta}")
    if not report.temporary_state_empty:
        errors.append("temporary state must be empty after stability matrix")
    boundaries = report.to_dict().get("boundaries", {})
    expected = {
        "default_armed": False,
        "one_shot_arm_consumed_atomically": True,
        "explicit_rearm_required": True,
        "state_probe_exception_isolated": True,
        "live_game_pilot_enabled": False,
        "plugin_dispatch_enabled": False,
        "runtime_integration_enabled": False,
        "blueprint_v2_changed": False,
        "runtime_plan_changed": False,
        "runner_semantics_changed": False,
        "self_test_real_input": False,
    }
    for key, value in expected.items():
        if boundaries.get(key) != value:
            errors.append(f"boundary mismatch: {key}={boundaries.get(key)!r} expected={value!r}")
    return list(dict.fromkeys(errors))


def render_output_backend_controlled_dispatch_stability(
    report: OutputBackendDispatchStabilityReport,
) -> str:
    payload = report.to_dict()
    lines = [
        "Output Backend Controlled Dispatch Stability / Recovery / Emergency-stop",
        "=======================================================================",
        f"Schema: {report.schema_version}",
        f"Contract: {report.contract}",
        f"Candidate contract: {OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONTRACT}",
        f"Session schema: {OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA}",
        f"OK: {report.ok}",
        f"Cycles: {report.cycles}",
        f"Elapsed: {report.elapsed_ms}ms",
        f"Scenarios: {payload.get('passed_count')}/{payload.get('scenario_count')}",
        f"Attempts / dispatcher calls / successes: {report.attempts} / {report.dispatcher_calls} / {report.successful_dispatches}",
        f"Failures / recoveries: {report.failures} / {report.recoveries}",
        f"Thread delta: {report.thread_delta}",
        f"Temporary state empty: {report.temporary_state_empty}",
        f"Real input performed by self-test: {report.real_input_dispatched}",
        f"Live-game pilot enabled: {OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT}",
        "",
        "Scenarios:",
    ]
    for item in report.scenarios:
        lines.append(
            f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: runs={item.runs} — {item.detail or item.metrics}"
        )
    lines.extend(
        [
            "",
            "Boundaries:",
            "  The host session starts unarmed and atomically consumes one explicit arm.",
            "  Concurrent reuse cannot call the dispatcher more than once per arm generation.",
            "  stop/cancel/timeout and emergency-stop are rechecked after preflight.",
            "  state-probe and dispatcher failures are isolated and require explicit re-arm.",
            "  No plugin dispatch, Runner integration, Blueprint/RuntimePlan change or real OS input is enabled.",
            "  The live-game pilot remains disabled until this Windows stability gate passes.",
        ]
    )
    if report.errors:
        lines.extend(["", "Errors:"] + [f"  - {error}" for error in report.errors])
    return "\n".join(lines) + "\n"


def write_output_backend_controlled_dispatch_stability(
    report: OutputBackendDispatchStabilityReport,
    output_dir: str | Path = "runs/latest/output_backend_controlled_dispatch_stability",
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_JSON
    text_path = root / OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_TXT
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_output_backend_controlled_dispatch_stability(report), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_REPORT_SCHEMA",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT",
    "OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT",
    "OutputBackendControlledDispatchSession",
    "OutputBackendDispatchStabilityScenario",
    "OutputBackendDispatchStabilityReport",
    "make_stability_ready_request",
    "run_output_backend_controlled_dispatch_stability",
    "validate_output_backend_controlled_dispatch_stability",
    "render_output_backend_controlled_dispatch_stability",
    "write_output_backend_controlled_dispatch_stability",
]
