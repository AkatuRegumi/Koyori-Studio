from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time

import pytest

# The Qt monkey is a deterministic lifecycle smoke, not a wall-clock performance
# benchmark.  Windows offscreen duration varies substantially under antivirus,
# CI and a loaded developer workstation, so guard actual deadlock/no-progress
# separately from an absolute runaway ceiling.  The child flushes the operation
# log after every scenario and Qt operation.
QT_TORTURE_NO_PROGRESS_TIMEOUT_SECONDS = 90
QT_TORTURE_ABSOLUTE_TIMEOUT_SECONDS = 360
QT_TORTURE_WATCHDOG_POLL_SECONDS = 0.25


from automation_studio.torture_suite import (
    TORTURE_OPERATION_LOG,
    TORTURE_REPORT_JSON,
    TORTURE_REPORT_TEXT,
    build_linear_stress_project,
    check_torture_result,
    run_torture_suite,
)


def _decode_captured_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _structured_torture_failure(report_path: Path) -> str:
    if not report_path.is_file():
        return ""
    try:
        report_payload = json.loads(report_path.read_text(encoding="utf-8"))
        failed = [
            item
            for item in report_payload.get("scenarios", [])
            if isinstance(item, dict) and item.get("ok") is not True
        ]
    except (OSError, ValueError, TypeError):
        return "\nstructured torture report unreadable"
    if not failed:
        return ""
    return "\nstructured torture failure: " + json.dumps(
        failed, ensure_ascii=False, sort_keys=True
    )


def _operation_log_signature(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return int(stat.st_size), int(stat.st_mtime_ns)


def _operation_log_tail(path: Path, *, limit: int = 12) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "operation log unavailable"
    if not lines:
        return "operation log is empty"
    return "\n".join(lines[-max(1, int(limit)):])


def _terminate_torture_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _run_torture_with_progress_watchdog(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    output_dir: Path,
) -> subprocess.CompletedProcess[bytes]:
    """Run the child under a progress-aware deadlock watchdog.

    A fixed 60/120-second wall timeout conflated variable Qt offscreen duration
    with deadlock.  The operation log is the child-owned heartbeat: continued
    progress may use the full bounded absolute budget, while a real stall is
    terminated after the no-progress budget and reports the last operations.
    """

    stdout_path = output_dir / "qt_torture_subprocess.stdout.log"
    stderr_path = output_dir / "qt_torture_subprocess.stderr.log"
    operation_path = output_dir / TORTURE_OPERATION_LOG
    started = time.monotonic()
    last_progress = started
    last_signature: tuple[int, int] | None = None
    timeout_reason = ""

    with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=stdout_handle,
            stderr=stderr_handle,
        )
        while process.poll() is None:
            now = time.monotonic()
            signature = _operation_log_signature(operation_path)
            if signature is not None and signature != last_signature:
                last_signature = signature
                last_progress = now
            if now - last_progress > QT_TORTURE_NO_PROGRESS_TIMEOUT_SECONDS:
                timeout_reason = (
                    "Qt torture subprocess made no flushed operation progress for "
                    f"{QT_TORTURE_NO_PROGRESS_TIMEOUT_SECONDS}s"
                )
                _terminate_torture_process(process)
                break
            if now - started > QT_TORTURE_ABSOLUTE_TIMEOUT_SECONDS:
                timeout_reason = (
                    "Qt torture subprocess exceeded the bounded absolute ceiling of "
                    f"{QT_TORTURE_ABSOLUTE_TIMEOUT_SECONDS}s while still making progress"
                )
                _terminate_torture_process(process)
                break
            time.sleep(QT_TORTURE_WATCHDOG_POLL_SECONDS)

        returncode = process.wait()

    stdout = stdout_path.read_bytes() if stdout_path.exists() else b""
    stderr = stderr_path.read_bytes() if stderr_path.exists() else b""
    if timeout_reason:
        diagnostic = (
            "\n"
            + timeout_reason
            + "\nLast flushed torture operations:\n"
            + _operation_log_tail(operation_path)
            + "\n"
        ).encode("utf-8", errors="replace")
        stderr += diagnostic
        if returncode == 0:
            returncode = -1
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


def test_linear_stress_project_is_deterministic_and_structurally_predictable() -> None:
    first = build_linear_stress_project(32, 12345)
    second = build_linear_stress_project(32, 12345)
    different = build_linear_stress_project(32, 54321)

    assert first.to_dict() == second.to_dict()
    assert first.to_dict() != different.to_dict()
    assert len(first.nodes) == 33
    assert len(first.edges) == 32
    assert first.entry_node == "start"
    assert first.settings["expected_visited"] == 33


def test_smoke_torture_suite_writes_replayable_reports(tmp_path: Path) -> None:
    result = run_torture_suite(
        profile_name="smoke",
        seed=24680,
        output_dir=tmp_path,
        enable_qt=False,
    )

    assert result.ok
    assert result.seed == 24680
    assert result.operation_count > 0
    assert result.qt_executed is False
    assert check_torture_result(result) == []
    assert (tmp_path / TORTURE_REPORT_JSON).exists()
    assert (tmp_path / TORTURE_REPORT_TEXT).exists()
    assert (tmp_path / TORTURE_OPERATION_LOG).exists()

    payload = json.loads((tmp_path / TORTURE_REPORT_JSON).read_text(encoding="utf-8"))
    assert payload["seed"] == 24680
    assert payload["ok"] is True
    assert payload["schema_version"] == "automation_studio_torture_suite_v0_1"
    subblueprint = next(item for item in payload["scenarios"] if item["name"] == "subblueprint_long_run")
    assert subblueprint["ok"] is True
    assert subblueprint["operations"] >= 6
    assert (tmp_path / "work" / "subblueprint_long_run" / "subblueprint_long_run_stability.json").exists()
    operation_lines = (tmp_path / TORTURE_OPERATION_LOG).read_text(encoding="utf-8").splitlines()
    assert len(operation_lines) == result.operation_count
    assert all(json.loads(line)["seed"] == 24680 for line in operation_lines)


def test_torture_suite_same_seed_replays_operation_sequence(tmp_path: Path) -> None:
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first = run_torture_suite(
        profile_name="smoke",
        seed=777,
        output_dir=first_dir,
        enable_qt=False,
    )
    second = run_torture_suite(
        profile_name="smoke",
        seed=777,
        output_dir=second_dir,
        enable_qt=False,
    )
    assert first.ok and second.ok

    def normalized(path: Path) -> list[dict]:
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            payload = dict(item["payload"])
            # Temporary output roots differ by design; replay identity is based
            # on operation/action/order and non-path parameters.
            payload.pop("path", None)
            rows.append({"index": item["index"], "scenario": item["scenario"], "action": item["action"], "payload": payload})
        return rows

    assert normalized(first_dir / TORTURE_OPERATION_LOG) == normalized(second_dir / TORTURE_OPERATION_LOG)


def test_qt_torture_monkey_smoke_when_pyside6_available(tmp_path: Path) -> None:
    import importlib.util
    import sys

    if importlib.util.find_spec("PySide6") is None:
        pytest.skip("PySide6 unavailable")

    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    command = [
        sys.executable,
        "-c",
        (
            "import sys; from automation_studio.torture_suite import check_torture_result, run_torture_suite; "
            "r = run_torture_suite(profile_name='ui', seed=13579, output_dir=sys.argv[1], "
            "enable_qt=True, require_qt=True, overrides={'blueprint_nodes': 12, 'blueprint_roundtrips': 1, "
            "'document_operations': 10, 'runtime_runs': 2, 'fault_cycles': 1, 'ui_operations': 20}); "
            "errs = check_torture_result(r); raise SystemExit(1 if errs or not r.ok else 0)"
        ),
        str(tmp_path),
    ]
    completed = _run_torture_with_progress_watchdog(
        command,
        cwd=root,
        env=env,
        output_dir=tmp_path,
    )
    stdout = _decode_captured_output(completed.stdout)
    stderr = _decode_captured_output(completed.stderr)
    report_path = tmp_path / TORTURE_REPORT_JSON
    structured_error = _structured_torture_failure(report_path)
    assert completed.returncode == 0, stdout + stderr + structured_error
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["qt_executed"] is True
    qt_result = next(item for item in payload["scenarios"] if item["name"] == "qt_ui_monkey")
    assert qt_result["operations"] == 20



def test_qt_torture_event_pump_is_bounded_and_modal_failfast() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "torture_suite.py"
    ).read_text(encoding="utf-8")
    helper_start = source.index("def _process_qt_events_for_torture")
    helper_end = source.index("def _close_and_delete_qt_torture_window", helper_start)
    helper = source[helper_start:helper_end]
    scenario_start = source.index("def _scenario_qt_monkey")
    scenario_end = source.index("def ", scenario_start + len("def _scenario_qt_monkey"))
    scenario = source[scenario_start:scenario_end]

    assert "QEventLoop.AllEvents" in helper
    assert "slice_ms" in helper
    assert "activeModalWidget" in helper
    assert "unexpected modal during Qt torture event pump" in helper
    assert "_process_qt_events_for_torture(" in scenario
    assert "app.processEvents()" not in scenario
