"""Run a subprocess with hard/inactivity timeouts and pytest node diagnostics."""
from __future__ import annotations

import argparse
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Iterable

HARD_TIMEOUT_EXIT = 124
INACTIVITY_TIMEOUT_EXIT = 125


def _write_console(text: str) -> None:
    """Forward child output without inheriting the parent console code page risk."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        safe = text.encode(encoding, errors="backslashreplace").decode(encoding)
        sys.stdout.write(safe)
    _flush_console()


def _flush_console() -> None:
    try:
        sys.stdout.flush()
    except Exception:
        pass


def _latest_progress_mtime(directory: Path) -> float:
    latest = 0.0
    if not directory.exists():
        return latest
    for path in directory.glob("*"):
        try:
            latest = max(latest, path.stat().st_mtime)
        except OSError:
            continue
    return latest


def _read_nonempty(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def collect_progress_summary(directory: Path) -> list[str]:
    lines: list[str] = []
    for path in sorted(directory.glob("current_*.txt")):
        value = _read_nonempty(path)
        if value:
            lines.append(f"CURRENT {path.stem.removeprefix('current_')}: {value}")
    for path in sorted(directory.glob("last_started_*.txt")):
        value = _read_nonempty(path)
        if value:
            lines.append(f"LAST_STARTED {path.stem.removeprefix('last_started_')}: {value}")
    for path in sorted(directory.glob("last_completed_*.txt")):
        value = _read_nonempty(path)
        if value:
            lines.append(f"LAST_COMPLETED {path.stem.removeprefix('last_completed_')}: {value}")
    return lines


def _terminate_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except Exception:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except Exception:
                process.kill()


def run_with_watchdog(
    command: list[str],
    *,
    hard_timeout_seconds: float,
    inactivity_timeout_seconds: float,
    progress_dir: Path,
    label: str,
) -> int:
    if not command:
        raise ValueError("command must not be empty")
    if progress_dir.exists():
        shutil.rmtree(progress_dir)
    progress_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["AUTOMATION_STUDIO_PYTEST_PROGRESS_DIR"] = str(progress_dir.resolve())
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    popen_kwargs: dict[str, object] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "backslashreplace",
        "bufsize": 1,
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    print(f"[WATCHDOG] label={label}")
    print(f"[WATCHDOG] hard_timeout_seconds={hard_timeout_seconds:g}")
    print(f"[WATCHDOG] inactivity_timeout_seconds={inactivity_timeout_seconds:g}")
    print("[WATCHDOG] command=" + " ".join(command))
    process = subprocess.Popen(command, **popen_kwargs)  # type: ignore[arg-type]
    output_queue: queue.Queue[str | None] = queue.Queue()

    def reader() -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                output_queue.put(line)
        finally:
            output_queue.put(None)

    thread = threading.Thread(target=reader, name="regression-pytest-output", daemon=True)
    thread.start()
    started = time.monotonic()
    last_activity = started
    last_progress_mtime = _latest_progress_mtime(progress_dir)
    stream_closed = False
    timeout_kind: str | None = None

    while process.poll() is None:
        try:
            item = output_queue.get(timeout=0.5)
        except queue.Empty:
            item = ""
        if item is None:
            stream_closed = True
        elif item:
            _write_console(item)
            last_activity = time.monotonic()

        progress_mtime = _latest_progress_mtime(progress_dir)
        if progress_mtime > last_progress_mtime:
            last_progress_mtime = progress_mtime
            last_activity = time.monotonic()

        now = time.monotonic()
        if hard_timeout_seconds > 0 and now - started >= hard_timeout_seconds:
            timeout_kind = "hard_timeout"
            break
        if inactivity_timeout_seconds > 0 and now - last_activity >= inactivity_timeout_seconds:
            timeout_kind = "inactivity_timeout"
            break

    if timeout_kind is not None:
        print(f"[WATCHDOG][FAILED] {timeout_kind}: terminating PID tree rooted at {process.pid}")
        _terminate_process_tree(process)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        summary = collect_progress_summary(progress_dir)
        if not summary:
            summary = ["No pytest progress node was recorded."]
        for line in summary:
            print(f"[WATCHDOG] {line}")
        summary_path = progress_dir / "watchdog_summary.txt"
        summary_path.write_text(
            f"label={label}\ntimeout={timeout_kind}\npid={process.pid}\n" + "\n".join(summary) + "\n",
            encoding="utf-8",
        )
        return HARD_TIMEOUT_EXIT if timeout_kind == "hard_timeout" else INACTIVITY_TIMEOUT_EXIT

    while not stream_closed:
        try:
            item = output_queue.get_nowait()
        except queue.Empty:
            break
        if item is None:
            stream_closed = True
        elif item:
            _write_console(item)
    _flush_console()
    rc = int(process.returncode or 0)
    if rc != 0:
        print(f"[WATCHDOG][FAILED] child_exit={rc}")
        for line in collect_progress_summary(progress_dir):
            print(f"[WATCHDOG] {line}")
    else:
        print(f"[WATCHDOG][OK] child_exit=0 label={label}")
    return rc


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run pytest or another command with bounded watchdog diagnostics.")
    parser.add_argument("--hard-timeout-seconds", type=float, default=10800.0)
    parser.add_argument("--inactivity-timeout-seconds", type=float, default=1200.0)
    parser.add_argument("--progress-dir", required=True)
    parser.add_argument("--label", default="pytest")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("[ERROR] watchdog command is empty", file=sys.stderr)
        return 2
    return run_with_watchdog(
        command,
        hard_timeout_seconds=args.hard_timeout_seconds,
        inactivity_timeout_seconds=args.inactivity_timeout_seconds,
        progress_dir=Path(args.progress_dir),
        label=args.label,
    )


if __name__ == "__main__":
    raise SystemExit(main())
