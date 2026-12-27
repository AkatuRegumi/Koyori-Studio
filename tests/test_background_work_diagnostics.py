import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from automation_studio.background_work_diagnostics import BackgroundWorkDiagnostics


def test_disabled_profiler_and_snapshot_do_not_call_work():
    profiler = BackgroundWorkDiagnostics()
    calls = []

    @profiler.observe("capture", counter="capture_calls")
    def capture():
        calls.append(1)
        return object()

    assert profiler.snapshot()["sources"] == []
    assert calls == []
    result = capture()
    assert result is not None and calls == [1]
    assert profiler.snapshot()["sources"] == []


def test_observes_errors_threads_counters_and_detached_snapshots():
    profiler = BackgroundWorkDiagnostics(enabled=True)

    @profiler.observe("worker", counter="subprocess_calls")
    def work(fail=False):
        if fail:
            raise ValueError("original error")
        return 17

    with pytest.raises(ValueError, match="original error"):
        work(True)
    assert profiler.snapshot()["sources"][0]["main_thread"] is True
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: work(), range(100))) == [17] * 100
    snapshot = profiler.snapshot()
    row = snapshot["sources"][0]
    assert row["wake_count"] == 101
    assert row["error_count"] == 1
    assert row["counters"] == {"subprocess_calls": 101}
    assert row["main_thread"] is False
    assert row["thread_id"] != threading.get_ident()
    assert row["total_elapsed_ms"] >= row["max_elapsed_ms"] >= row["last_elapsed_ms"] >= 0
    assert row["last_wake"] > 0
    row["counters"].clear()
    assert profiler.snapshot()["sources"][0]["counters"]["subprocess_calls"] == 101


def test_source_cardinality_is_bounded():
    profiler = BackgroundWorkDiagnostics(enabled=True, max_sources=2)
    for source in range(10):
        profiler.observe(str(source))(lambda: None)()
    snapshot = profiler.snapshot()
    assert len(snapshot["sources"]) == 2
    assert snapshot["dropped_records"] == 8


def test_control_snapshot_needs_no_host_or_producer():
    from automation_studio.resident_local_control import (
        CONTROL_BACKGROUND_WORK_DIAGNOSTICS,
        RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
        RESIDENT_LOCAL_CONTROL_OPERATIONS,
        ResidentLocalControlServer,
    )
    # No constructor/host/services: this request must only project counters.
    server = object.__new__(ResidentLocalControlServer)
    result = server._dispatch(CONTROL_BACKGROUND_WORK_DIAGNOSTICS, {})
    assert result["execution_authority"] is False
    assert result["scheduler_present"] is False
    assert CONTROL_BACKGROUND_WORK_DIAGNOSTICS in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_BACKGROUND_WORK_DIAGNOSTICS in RESIDENT_LOCAL_CONTROL_OPERATIONS
    with pytest.raises(Exception):
        server._dispatch(CONTROL_BACKGROUND_WORK_DIAGNOSTICS, {"capture": True})
