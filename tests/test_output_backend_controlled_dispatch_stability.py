from __future__ import annotations

import threading
from pathlib import Path

from automation_studio.output_backend_controlled_dispatch import (
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION,
)
from automation_studio.output_backend_controlled_dispatch_stability import (
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA,
    OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT,
    OutputBackendControlledDispatchSession,
    make_stability_ready_request,
    render_output_backend_controlled_dispatch_stability,
    run_output_backend_controlled_dispatch_stability,
    validate_output_backend_controlled_dispatch_stability,
    write_output_backend_controlled_dispatch_stability,
)


def _dispatcher(payload: dict) -> dict:
    return {
        "ok": True,
        "backend": payload["backend"],
        "action": payload["action"],
        "dry_run": payload["execution_mode"] != "real",
        "simulated_transport": payload["execution_mode"] == "real",
    }


def test_stability_matrix_passes_and_never_performs_real_input(tmp_path: Path) -> None:
    report = run_output_backend_controlled_dispatch_stability(cycles=12)
    assert report.ok is True
    assert validate_output_backend_controlled_dispatch_stability(report) == []
    assert report.contract == OUTPUT_BACKEND_CONTROLLED_DISPATCH_STABILITY_CONTRACT
    assert len(report.scenarios) == 14
    assert report.thread_delta == 0
    assert report.real_input_dispatched is False
    assert report.temporary_state_empty is True
    assert OUTPUT_BACKEND_CONTROLLED_DISPATCH_LIVE_GAME_PILOT is False
    names = {item.name for item in report.scenarios}
    assert {
        "atomic_one_shot_blocks_concurrent_reuse",
        "bounded_rearm_dispatch_soak",
        "stop_cancel_timeout_after_preflight_race",
        "emergency_stop_preflight_and_race_matrix",
        "state_probe_exception_isolated_and_recoverable",
        "bounded_records_threads_and_cleanup",
        "pilot_remains_disabled_and_runtime_boundaries_unchanged",
    }.issubset(names)
    text = render_output_backend_controlled_dispatch_stability(report)
    assert "Real input performed by self-test: False" in text
    json_path, text_path = write_output_backend_controlled_dispatch_stability(report, tmp_path)
    assert json_path.is_file()
    assert text_path.is_file()


def test_host_session_atomically_consumes_one_arm_across_threads() -> None:
    session = OutputBackendControlledDispatchSession()
    assert session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)["ok"] is True
    barrier = threading.Barrier(6)
    results: list[dict] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        result = session.dispatch(make_stability_ready_request(), _dispatcher)
        with lock:
            results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 6
    assert sum(int(item["dispatcher_call_count"]) for item in results) == 1
    assert sum(item["outcome"] == "simulated_dispatch" for item in results) == 1
    snapshot = session.snapshot()
    assert snapshot["schema_version"] == OUTPUT_BACKEND_CONTROLLED_DISPATCH_SESSION_SCHEMA
    assert snapshot["armed"] is False
    assert snapshot["active_call_count"] == 0
    assert snapshot["record_count"] <= OUTPUT_BACKEND_CONTROLLED_DISPATCH_RECORD_LIMIT


def test_state_probe_exception_is_fail_closed_and_requires_rearm() -> None:
    session = OutputBackendControlledDispatchSession()
    session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)

    def exploding_probe() -> dict:
        raise RuntimeError("probe exploded")

    failed = session.dispatch(
        make_stability_ready_request(),
        _dispatcher,
        state_probe=exploding_probe,
    )
    assert failed["outcome"] == "aborted_before_dispatch"
    assert failed["rejection_reason"] == "output_dispatch_state_probe_exception"
    assert failed["dispatcher_called"] is False

    without_rearm = session.dispatch(make_stability_ready_request(), _dispatcher)
    assert without_rearm["rejection_reason"] == "output_dispatch_not_armed"

    assert session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)["ok"] is True
    recovered = session.dispatch(make_stability_ready_request(), _dispatcher)
    assert recovered["outcome"] == "simulated_dispatch"


def test_emergency_stop_transition_after_preflight_prevents_dispatch() -> None:
    session = OutputBackendControlledDispatchSession()
    session.arm_once(OUTPUT_BACKEND_CONTROLLED_DISPATCH_CONFIRMATION)
    calls: list[dict] = []

    def race_probe() -> dict:
        session.request_emergency_stop()
        return {"run_control_state": "running", "emergency_stop_requested": False}

    decision = session.dispatch(
        make_stability_ready_request(),
        lambda payload: calls.append(payload) or _dispatcher(payload),
        state_probe=race_probe,
    )
    assert decision["outcome"] == "aborted_before_dispatch"
    assert decision["rejection_reason"] == "output_dispatch_emergency_stop_requested_after_preflight"
    assert decision["dispatcher_called"] is False
    assert calls == []
