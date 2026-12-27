from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.debug_coverage import (
    DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX,
    DEFAULT_EXECUTION_LOG,
    DEMO_KINDS,
)

# V4.14.0.3 Python Debug Runner
# ------------------------------------------------------------
# The previous batch-only debug runner could drift from the coverage checker.
# This module is the single source for the one-click regression execution order.
# It is deliberately a test harness only: no UI imports, no legacy PipelineRunner,
# no Blueprint v2 schema changes, and no business-node behavior.


@dataclass(frozen=True)
class DebugRunStep:
    label: str
    args: tuple[str, ...]


def _demo_steps() -> list[DebugRunStep]:
    steps: list[DebugRunStep] = []
    for kind, project, plan in DEMO_KINDS:
        steps.extend(
            [
                DebugRunStep(f"{kind}: create", ("main.py", "create-demo", "--kind", kind, "--output", project)),
                DebugRunStep(f"{kind}: validate", ("main.py", "validate", project)),
                DebugRunStep(f"{kind}: compile", ("main.py", "compile", project, "--output", plan)),
                DebugRunStep(f"{kind}: run", ("main.py", "run", project, "--trace")),
                DebugRunStep(
                    f"{kind}: self-check",
                    ("main.py", "run", project, "--self-check", "--skip-wait", "--trace"),
                ),
            ]
        )
    return steps


def build_debug_run_steps(log_path: str | Path) -> list[DebugRunStep]:
    log_text = str(log_path)
    return [
        DebugRunStep("python version", ("--version",)),
        *_demo_steps(),
        DebugRunStep("runtime contract", ("main.py", "runtime-contract", "--check")),
        DebugRunStep("architecture guard", ("main.py", "architecture-guard", "--root", ".")),
        DebugRunStep("smoke test", ("tests\\smoke_test.py",)),
        DebugRunStep("debug artifacts", ("main.py", "debug-artifacts", "--check")),
        DebugRunStep("run report", ("main.py", "run-report", "--check")),
        DebugRunStep("debug surface summary", ("main.py", "debug-surface-summary", "--check")),
        DebugRunStep("ui debug surface", ("main.py", "ui-debug-surface", "--check")),
        DebugRunStep("watcher monitor report", ("main.py", "watcher-monitor-report", "--check")),
        DebugRunStep("resource audit", ("main.py", "resource-audit", "--check")),
        DebugRunStep("project bundle", ("main.py", "project-bundle", "--self-test")),
        DebugRunStep("debug coverage", ("main.py", "debug-coverage", "--check", "--execution-log", log_text)),
    ]


def _display_command(executable_label: str, args: Sequence[str]) -> str:
    return " ".join([executable_label, *args])


def _actual_command(args: Sequence[str]) -> list[str]:
    return [sys.executable, *args]


def _write_line(log_path: Path, line: str = "") -> None:
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _stream_to_log(log_path: Path, text: str) -> None:
    if not text:
        return
    with log_path.open("a", encoding="utf-8") as f:
        f.write(text)
        if not text.endswith("\n"):
            f.write("\n")


def run_debug_regression(*, log_path: str | Path = DEFAULT_EXECUTION_LOG, root: str | Path = ".") -> int:
    root_path = Path(root).resolve()
    log = Path(log_path)
    if not log.is_absolute():
        log = root_path / log
    log.parent.mkdir(parents=True, exist_ok=True)

    executable_label = ".venv\\Scripts\\python.exe" if (root_path / ".venv" / "Scripts" / "python.exe").exists() else sys.executable
    header = f"Automation Studio {APP_VERSION} debug run"
    log.write_text(f"{header}\nWorkdir: {root_path}\n\n", encoding="utf-8")
    print(header)
    print(f"Workdir: {root_path}")
    print(f"[INFO] PYTHON_EXE={executable_label}")
    _write_line(log, f"[INFO] PYTHON_EXE={executable_label}")

    from automation_studio.cli.diagnostic_commands import (
        _expected_declared_host_capability_fail_closed,
        isolated_diagnostic_environment,
    )

    with isolated_diagnostic_environment(root_path, apply_process_env=False) as isolated_env:
        for step in build_debug_run_steps(log):
            display = _display_command(executable_label, step.args)
            print(f"\n> {display}")
            _write_line(log)
            _write_line(log, f"> {display}")
            try:
                result = subprocess.run(
                    _actual_command(step.args),
                    cwd=str(root_path),
                    env=isolated_env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=120,
                )
            except subprocess.TimeoutExpired as exc:
                partial = exc.stdout or ""
                if isinstance(partial, bytes):
                    partial = partial.decode("utf-8", errors="replace")
                if partial:
                    print(partial, end="" if partial.endswith("\n") else "\n")
                    _stream_to_log(log, partial)
                msg = f"[ERROR] command timed out after {exc.timeout}s: {display}"
                print(msg)
                _write_line(log, msg)
                return 1
            if result.stdout:
                _stream_to_log(log, result.stdout)
            if result.returncode != 0:
                expected_capabilities = _expected_declared_host_capability_fail_closed(
                    list(step.args),
                    result.stdout or "",
                    int(result.returncode),
                )
                if expected_capabilities:
                    # Full native command evidence is already retained verbatim in
                    # the dedicated execution log. Reprinting it to the outer
                    # regression log duplicates large failure-closed payloads.
                    marker = (
                        f"{DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX} "
                        f"project={step.args[2]} "
                        f"required={','.join(expected_capabilities)}"
                    )
                    print(marker)
                    _write_line(log, marker)
                    continue
                if result.stdout:
                    # The full command trace remains at log; bound only the
                    # duplicated console tail. This keeps the outer regression
                    # readable even if one failed command emits millions of lines.
                    tail = result.stdout[-12000:]
                    if len(result.stdout) > len(tail):
                        print(f"[INFO] full failed-step output saved at {log}; console shows last {len(tail)} characters")
                    print(tail, end="" if tail.endswith("\n") else "\n")
                msg = f"[ERROR] command failed with code {result.returncode}: {display}"
                print(msg)
                _write_line(log, msg)
                return int(result.returncode)
            print(f"[OK] {step.label}")

    done = f"[DONE] Debug run finished. Open {str(log.relative_to(root_path)) if log.is_relative_to(root_path) else log} if needed."
    print("\n" + done)
    _write_line(log, done)
    return 0


__all__ = ["DebugRunStep", "build_debug_run_steps", "run_debug_regression"]
