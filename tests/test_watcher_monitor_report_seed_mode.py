"""The report preview seed is self-check evidence, never live watcher admission."""

from __future__ import annotations

import argparse
from pathlib import Path

from automation_studio.cli import diagnostic_commands


def test_watcher_monitor_seed_uses_self_check_and_preserves_cwd(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []
    reports: list[dict] = []

    def run_cli(argv):
        calls.append(list(argv))
        return 0

    def report(**kwargs):
        reports.append(kwargs)
        return 0

    monkeypatch.setattr(diagnostic_commands, "_run_internal_cli", run_cli)
    monkeypatch.setattr(diagnostic_commands, "print_watcher_monitor_report", report)
    cwd = Path.cwd()
    args = argparse.Namespace(
        seed_demo=True, root=str(tmp_path), check=True,
        report_dir="runs/latest", print=True,
    )
    assert diagnostic_commands.cmd_watcher_monitor_report(args) == 0
    assert Path.cwd() == cwd
    assert calls == [
        ["main.py", "create-demo", "--kind", "watcher-report-preview",
         "--output", r"examples\watcher_report_preview_demo.blueprint_v2.json"],
        ["main.py", "run", r"examples\watcher_report_preview_demo.blueprint_v2.json",
         "--self-check", "--skip-wait", "--trace"],
    ]
    assert len(reports) == 1
    assert reports[0] == {
        "root": str(tmp_path), "check": True, "report_dir": "runs/latest",
        "print_text": True,
    }


def test_watcher_monitor_seed_failure_stops_before_report(tmp_path: Path, monkeypatch) -> None:
    seen: list[list[str]] = []

    def run_cli(argv):
        seen.append(list(argv))
        return 17 if "run" in argv else 0

    def unexpected_report(**_kwargs):
        raise AssertionError("report must not run after seed failure")

    monkeypatch.setattr(diagnostic_commands, "_run_internal_cli", run_cli)
    monkeypatch.setattr(diagnostic_commands, "print_watcher_monitor_report", unexpected_report)
    cwd = Path.cwd()
    args = argparse.Namespace(
        seed_demo=True, root=str(tmp_path), check=True,
        report_dir="runs/latest", print=False,
    )
    assert diagnostic_commands.cmd_watcher_monitor_report(args) == 17
    assert Path.cwd() == cwd
    assert len(seen) == 2
