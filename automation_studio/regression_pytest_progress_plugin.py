"""Best-effort pytest progress recorder for the local-regression watchdog.

Progress files are diagnostic only. A transient sharing violation, encoding issue,
or any other recorder failure must never alter pytest collection, execution, or its
exit status.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

ATOMIC_REPLACE_ATTEMPTS = 6
ATOMIC_REPLACE_DELAYS_SECONDS = (0.0, 0.01, 0.025, 0.05, 0.1, 0.2)


def _progress_dir() -> Path | None:
    raw = os.environ.get("AUTOMATION_STUDIO_PYTEST_PROGRESS_DIR", "").strip()
    return Path(raw) if raw else None


def _worker_key() -> str:
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in worker)
    return f"{safe}_{os.getpid()}"


def _safe_stderr(message: str) -> None:
    """Emit an ASCII-safe diagnostic without risking another encoding failure."""
    rendered = message.encode("ascii", errors="backslashreplace").decode("ascii")
    try:
        sys.stderr.write(rendered + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _best_effort_failure_record(operation: str, path: Path | None, exc: BaseException) -> None:
    directory = _progress_dir()
    payload = {
        "timestamp": time.time(),
        "kind": "progress_recorder_failure",
        "operation": operation,
        "worker": os.environ.get("PYTEST_XDIST_WORKER", "main"),
        "pid": os.getpid(),
        "path": str(path) if path is not None else None,
        "error_type": type(exc).__name__,
        "error": str(exc),
    }
    if directory is not None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            failure_path = directory / f"recorder_failures_{_worker_key()}.jsonl"
            with failure_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=True, sort_keys=True) + "\n")
        except Exception:
            pass
    _safe_stderr(
        "[PYTEST_PROGRESS][WARN] "
        f"operation={operation} path={str(path) if path is not None else ''} "
        f"error={type(exc).__name__}:{str(exc)}"
    )


def _best_effort_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except (OSError, UnicodeError):
        pass


def _atomic_write(path: Path, text: str) -> bool:
    """Atomically replace a diagnostic file with bounded Windows-safe retries.

    Returns whether the destination was replaced. Failures are recorded best-effort
    and never raised to pytest.
    """
    temp = path.with_name(
        path.name + f".{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(text, encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        _best_effort_failure_record("write_temp", path, exc)
        _best_effort_unlink(temp)
        return False

    last_error: BaseException | None = None
    for attempt in range(ATOMIC_REPLACE_ATTEMPTS):
        delay = ATOMIC_REPLACE_DELAYS_SECONDS[min(attempt, len(ATOMIC_REPLACE_DELAYS_SECONDS) - 1)]
        if delay > 0:
            time.sleep(delay)
        try:
            os.replace(temp, path)
            return True
        except (OSError, UnicodeError) as exc:
            last_error = exc

    assert last_error is not None
    _best_effort_failure_record("atomic_replace", path, last_error)
    _best_effort_unlink(temp)
    return False


def _append_event_impl(kind: str, nodeid: str | None = None, **extra: Any) -> None:
    directory = _progress_dir()
    if directory is None:
        return
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "timestamp": time.time(),
        "kind": kind,
        "worker": os.environ.get("PYTEST_XDIST_WORKER", "main"),
        "pid": os.getpid(),
        "nodeid": nodeid,
        **extra,
    }
    path = directory / f"events_{_worker_key()}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def _append_event(kind: str, nodeid: str | None = None, **extra: Any) -> None:
    try:
        _append_event_impl(kind, nodeid=nodeid, **extra)
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        _best_effort_failure_record("append_event", None, exc)


def _diagnostic_hook(operation: str, callback: Callable[[], None]) -> None:
    try:
        callback()
    except Exception as exc:
        _best_effort_failure_record(operation, None, exc)


def pytest_sessionstart(session: Any) -> None:
    _diagnostic_hook("pytest_sessionstart", lambda: _append_event("session_start"))


def pytest_runtest_logstart(nodeid: str, location: tuple[str, int | None, str]) -> None:
    def record() -> None:
        directory = _progress_dir()
        if directory is None:
            return
        key = _worker_key()
        stamp = time.time()
        _atomic_write(directory / f"current_{key}.txt", f"{stamp}\t{nodeid}\n")
        _atomic_write(directory / f"last_started_{key}.txt", f"{stamp}\t{nodeid}\n")
        _append_event("test_start", nodeid=nodeid)

    _diagnostic_hook("pytest_runtest_logstart", record)


def pytest_runtest_logreport(report: Any) -> None:
    def record() -> None:
        if getattr(report, "when", None) not in {"setup", "call", "teardown"}:
            return
        if getattr(report, "failed", False):
            _append_event(
                "test_phase_failed",
                nodeid=getattr(report, "nodeid", None),
                when=report.when,
            )

    _diagnostic_hook("pytest_runtest_logreport", record)


def pytest_runtest_logfinish(nodeid: str, location: tuple[str, int | None, str]) -> None:
    def record() -> None:
        directory = _progress_dir()
        if directory is None:
            return
        key = _worker_key()
        stamp = time.time()
        _atomic_write(directory / f"last_completed_{key}.txt", f"{stamp}\t{nodeid}\n")
        _atomic_write(directory / f"current_{key}.txt", "")
        _append_event("test_finish", nodeid=nodeid)

    _diagnostic_hook("pytest_runtest_logfinish", record)


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    def record() -> None:
        directory = _progress_dir()
        if directory is not None:
            _atomic_write(directory / f"current_{_worker_key()}.txt", "")
        _append_event("session_finish", exitstatus=int(exitstatus))

    _diagnostic_hook("pytest_sessionfinish", record)
