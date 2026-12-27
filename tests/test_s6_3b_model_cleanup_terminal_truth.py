from __future__ import annotations

from concurrent.futures import Future
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading

import pytest

import automation_studio.persistent_yolo_inference as persistent
from automation_studio.approved_model_runtime_product import (
    MODEL_RUNTIME_CLEANUP_INCOMPLETE,
    ApprovedModelRuntimeError,
    ApprovedYoloModelStackRuntime,
)
from automation_studio.persistent_yolo_inference import (
    PERSISTENT_READY_MARKER,
    PERSISTENT_READY_SCHEMA,
    PersistentUltralyticsYOLOSession,
    PersistentYOLOInferenceError,
)
from automation_studio.read_only_perception_product import ReadOnlyPerceptionProductRuntime
from automation_studio.unified_perception import ObserverRuntimeRegistry


REGRESSION_META = {
    "tiers": ("focused", "s6_3b"),
    "area": "model_process_cleanup_terminal_truth",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _QueueTextStream:
    def __init__(self, lines: tuple[str, ...] = ()) -> None:
        self._queue: queue.Queue[str] = queue.Queue()
        self._closed = threading.Event()
        for line in lines:
            self._queue.put(line)

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def __iter__(self):
        return self

    def __next__(self) -> str:
        while not self._closed.is_set():
            try:
                return self._queue.get(timeout=0.02)
            except queue.Empty:
                continue
        raise StopIteration

    def close(self) -> None:
        self._closed.set()


class _FakeStdin:
    def __init__(self) -> None:
        self.closed = False
        self.writes: list[str] = []

    def write(self, value: str) -> int:
        if self.closed:
            raise ValueError("stdin closed")
        self.writes.append(value)
        return len(value)

    def flush(self) -> None:
        if self.closed:
            raise ValueError("stdin closed")

    def close(self) -> None:
        self.closed = True


class _FakeProcess:
    def __init__(self, *, ready_line: str, wait_outcomes: list[str], pid: int = 43210) -> None:
        self.pid = pid
        self.stdin = _FakeStdin()
        self.stdout = _QueueTextStream((ready_line,))
        self.stderr = _QueueTextStream()
        self.returncode = None
        self.wait_outcomes = list(wait_outcomes)
        self.wait_calls: list[float] = []
        self.terminate_called = False
        self.kill_called = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminate_called = True

    def kill(self) -> None:
        self.kill_called = True

    def wait(self, timeout=None):
        self.wait_calls.append(float(timeout or 0.0))
        outcome = self.wait_outcomes.pop(0) if self.wait_outcomes else "timeout"
        if outcome == "timeout":
            raise subprocess.TimeoutExpired("fake-yolo", timeout)
        self.returncode = -9 if self.kill_called else 0
        return self.returncode


def _ready_line(model_sha: str, *, ok: bool = True) -> str:
    return PERSISTENT_READY_MARKER + json.dumps(
        {
            "schema": PERSISTENT_READY_SCHEMA,
            "ok": ok,
            "metadata": {
                "model_sha256": model_sha,
                "device": "cpu",
                "cuda_available": False,
                "model_load_count": 1,
            },
        },
        separators=(",", ":"),
    ) + "\n"


def _build_session(tmp_path: Path, monkeypatch, *, wait_outcomes: list[str]) -> tuple[PersistentUltralyticsYOLOSession, _FakeProcess]:
    model = tmp_path / "model.pt"
    model.write_bytes(b"s6.3b-model")
    model_sha = hashlib.sha256(model.read_bytes()).hexdigest()
    worker = tmp_path / "worker.py"
    worker.write_text("# fake worker path\n", encoding="utf-8")
    process = _FakeProcess(ready_line=_ready_line(model_sha), wait_outcomes=wait_outcomes)
    monkeypatch.setattr(persistent.subprocess, "Popen", lambda *args, **kwargs: process)
    session = PersistentUltralyticsYOLOSession(
        model_path=model,
        model_sha256=model_sha,
        device="cpu",
        training_python=sys.executable,
        project_root=tmp_path,
        worker_path_override=worker,
        startup_timeout_seconds=1.0,
        request_timeout_seconds=0.1,
        cleanup_timeout_seconds=0.6,
        reader_join_timeout_seconds=0.2,
    )
    return session, process


def test_persistent_close_waits_after_kill_closes_pipes_and_joins_readers(tmp_path: Path, monkeypatch) -> None:
    session, process = _build_session(tmp_path, monkeypatch, wait_outcomes=["timeout", "exit"])
    session.close()
    summary = session.summary()

    assert process.terminate_called is True
    assert process.kill_called is True
    assert len(process.wait_calls) >= 2
    assert process.stdin.closed and process.stdout.closed and process.stderr.closed
    assert summary["closed"] is True
    assert summary["worker_alive"] is False
    assert summary["process_exit_confirmed"] is True
    assert summary["process_reference_retained"] is False
    assert summary["reader_threads_joined"] is True
    assert summary["reader_threads_alive"] == []
    assert summary["pipes_closed"] is True
    assert summary["cleanup_confirmed"] is True
    assert summary["cleanup_error"] == ""
    assert any("GRACEFUL_SHUTDOWN:" in item for item in summary["cleanup_notes"])
    assert summary["last_process_pid"] == process.pid


def test_unconfirmed_kill_keeps_process_identity_and_reports_cleanup_failure(tmp_path: Path, monkeypatch) -> None:
    session, process = _build_session(tmp_path, monkeypatch, wait_outcomes=["timeout", "timeout"])

    with pytest.raises(PersistentYOLOInferenceError, match="PERSISTENT_YOLO_CLEANUP_INCOMPLETE"):
        session.close()

    summary = session.summary()
    assert process.kill_called is True
    assert len(process.wait_calls) >= 2
    assert summary["closed"] is True
    assert summary["worker_alive"] is True
    assert summary["process_pid"] == process.pid
    assert summary["process_reference_retained"] is True
    assert summary["process_exit_confirmed"] is False
    assert summary["cleanup_confirmed"] is False
    assert "PROCESS_EXIT_UNCONFIRMED" in summary["cleanup_error"]


def test_initialization_failure_performs_post_kill_wait_and_pipe_cleanup(tmp_path: Path, monkeypatch) -> None:
    model = tmp_path / "model.pt"
    model.write_bytes(b"s6.3b-init-failure")
    model_sha = hashlib.sha256(model.read_bytes()).hexdigest()
    worker = tmp_path / "worker.py"
    worker.write_text("# fake worker path\n", encoding="utf-8")
    process = _FakeProcess(
        ready_line=_ready_line(model_sha, ok=False),
        wait_outcomes=["timeout", "exit"],
    )
    monkeypatch.setattr(persistent.subprocess, "Popen", lambda *args, **kwargs: process)

    with pytest.raises(PersistentYOLOInferenceError, match="PERSISTENT_YOLO_WORKER_INIT_FAILED"):
        PersistentUltralyticsYOLOSession(
            model_path=model,
            model_sha256=model_sha,
            device="cpu",
            training_python=sys.executable,
            project_root=tmp_path,
            worker_path_override=worker,
            startup_timeout_seconds=1.0,
            request_timeout_seconds=0.1,
            cleanup_timeout_seconds=0.6,
            reader_join_timeout_seconds=0.2,
        )

    assert process.terminate_called is True
    assert process.kill_called is True
    assert len(process.wait_calls) >= 2
    assert process.stdin.closed and process.stdout.closed and process.stderr.closed


class _FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[bool, bool | None]] = []
        self._threads: set[threading.Thread] = set()

    def shutdown(self, *, wait: bool, cancel_futures: bool | None = None) -> None:
        self.calls.append((wait, cancel_futures))


class _FakeSession:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.close_count = 0
        self.closed = False

    def close(self) -> None:
        self.close_count += 1
        self.closed = True
        if self.fail:
            raise RuntimeError("isolated close failure")

    def summary(self) -> dict:
        return {"closed": self.closed, "cleanup_confirmed": not self.fail}


def _stack(*, sessions=None, observer_executor=None, warm_executor=None, timeout=0.1) -> ApprovedYoloModelStackRuntime:
    return ApprovedYoloModelStackRuntime(
        models_by_observer={},
        sessions_by_model_resource=dict(sessions or {}),
        observer_registry=ObserverRuntimeRegistry(),
        observer_executor=observer_executor,
        session_warm_executor=warm_executor,
        cleanup_timeout_seconds=timeout,
    )


def test_stack_cleanup_uses_close_capability_not_runtime_symbol_identity(monkeypatch) -> None:
    import automation_studio.approved_model_runtime_product as model_runtime_module

    class _DeterministicSubstituteSession:
        def __init__(self) -> None:
            self.closed = False
            self.close_count = 0

        def close(self) -> None:
            self.close_count += 1
            self.closed = True

        def summary(self) -> dict:
            return {
                "closed": self.closed,
                "cleanup_confirmed": True,
                "worker_alive": not self.closed,
            }

    # MSI2/MP1 deterministic validation replaces this module symbol. The cleanup
    # contract must inspect the actual close callable, not infer a timeout kwarg
    # from the patched class identity.
    monkeypatch.setattr(
        model_runtime_module,
        "PersistentUltralyticsYOLOSession",
        _DeterministicSubstituteSession,
    )
    session = _DeterministicSubstituteSession()
    runtime = _stack(sessions={"deterministic": session}, timeout=0.05)

    runtime.close()

    assert session.close_count == 1
    assert runtime.summary()["cleanup_complete"] is True


def test_stack_cleanup_attempts_every_session_and_never_waits_unbounded_on_executors() -> None:
    bad = _FakeSession(fail=True)
    good = _FakeSession()
    observer_executor = _FakeExecutor()
    warm_executor = _FakeExecutor()
    runtime = _stack(
        sessions={"bad": bad, "good": good},
        observer_executor=observer_executor,
        warm_executor=warm_executor,
    )

    with pytest.raises(ApprovedModelRuntimeError) as exc_info:
        runtime.close()

    assert exc_info.value.code == MODEL_RUNTIME_CLEANUP_INCOMPLETE
    assert bad.close_count == 1
    assert good.close_count == 1
    assert observer_executor.calls == [(False, True)]
    assert warm_executor.calls == [(False, True)]
    summary = runtime.summary()
    assert summary["closed"] is True
    assert summary["cleanup_complete"] is False
    assert any("session:bad:" in item for item in summary["cleanup_failures"])


def test_running_warm_future_is_not_forgotten_and_late_session_is_closed() -> None:
    warm_executor = _FakeExecutor()
    runtime = _stack(warm_executor=warm_executor, timeout=0.05)
    future: Future = Future()
    assert future.set_running_or_notify_cancel() is True
    with runtime.session_start_lock:
        runtime.session_warm_futures["late-model"] = future
    runtime._attach_warm_future_callback("late-model", future)

    with pytest.raises(ApprovedModelRuntimeError) as exc_info:
        runtime.close()
    assert exc_info.value.code == MODEL_RUNTIME_CLEANUP_INCOMPLETE
    assert "late-model" in runtime.summary()["warm_start_inflight_model_resource_ids"]

    late = _FakeSession()
    future.set_result(late)
    assert late.close_count == 1
    assert "late-model" not in runtime.summary()["warm_start_inflight_model_resource_ids"]

    # A later idempotent close can confirm the now-quiescent runtime without
    # erasing the historical fact that the first terminal attempt was incomplete.
    runtime.close()
    summary = runtime.summary()
    assert summary["cleanup_complete"] is True
    assert any("warm_future_inflight:late-model" == item for item in summary["cleanup_failure_history"])



def test_completed_warm_future_callback_attaches_without_reentrant_start_lock_deadlock() -> None:
    runtime = _stack(warm_executor=_FakeExecutor(), timeout=0.05)
    runtime.closed = True
    late = _FakeSession()
    future: Future = Future()
    future.set_result(late)
    with runtime.session_start_lock:
        runtime.session_warm_futures["already-done"] = future

    # add_done_callback executes synchronously for an already-finished Future.
    # The callback must therefore be attached only after session_start_lock is free.
    runtime._attach_warm_future_callback("already-done", future)

    assert late.close_count == 1
    assert "already-done" not in runtime.session_warm_futures
    assert runtime.warm_cleanup_inflight_model_resource_ids == set()

def test_stack_retains_live_executor_thread_for_later_terminal_retry() -> None:
    release = threading.Event()

    def blocked() -> None:
        release.wait(timeout=2.0)

    thread = threading.Thread(target=blocked, name="s6-3b-retained-executor-thread", daemon=True)
    thread.start()

    class _ThreadExecutor(_FakeExecutor):
        def __init__(self) -> None:
            super().__init__()
            self._threads = {thread}

    runtime = _stack(observer_executor=_ThreadExecutor(), timeout=0.05)
    with pytest.raises(ApprovedModelRuntimeError) as exc_info:
        runtime.close()
    assert exc_info.value.code == MODEL_RUNTIME_CLEANUP_INCOMPLETE
    assert runtime.summary()["observer_executor_threads_alive"] == [thread.name]

    release.set()
    thread.join(timeout=1.0)
    runtime.close()
    summary = runtime.summary()
    assert summary["cleanup_complete"] is True
    assert summary["observer_executor_threads_alive"] == []
    assert any(
        item == f"observer_executor_thread_alive:{thread.name}"
        for item in summary["cleanup_failure_history"]
    )


def test_read_only_perception_propagates_model_cleanup_failure_after_attempting_capture(tmp_path: Path) -> None:
    capture = _FakeSession()
    bad = _FakeSession(fail=True)
    good = _FakeSession()
    model = _stack(sessions={"bad": bad, "good": good})
    runtime = ReadOnlyPerceptionProductRuntime(
        capture_runtime=capture,
        model_runtime=model,
        source_blueprint_path=tmp_path / "source.blueprint_v2.json",
    )

    with pytest.raises(RuntimeError, match="READ_ONLY_PERCEPTION_CLOSE_FAILED"):
        runtime.close()

    assert capture.close_count == 1
    assert bad.close_count == 1
    assert good.close_count == 1
    summary = runtime.summary()
    assert summary["closed"] is True
    assert summary["close_errors"]
    assert summary["approved_model_runtime"]["cleanup_complete"] is False
