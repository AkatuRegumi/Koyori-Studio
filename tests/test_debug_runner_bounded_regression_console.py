"""Console I/O regression: retain complete debug evidence without duplicate outer logs."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio import debug_runner
from automation_studio.cli import diagnostic_commands


@pytest.mark.parametrize("expected", [True, False])
def test_debug_runner_retains_full_failed_command_evidence_but_bounds_console(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], expected: bool,
) -> None:
    command = ("main.py", "run", "examples/a.blueprint_v2.json", "--trace")
    monkeypatch.setattr(
        debug_runner, "build_debug_run_steps",
        lambda _log: [debug_runner.DebugRunStep("isolated", command)],
    )
    payload = "VERY_LARGE_DEBUG_PAYLOAD\n" * 1500 + "EXACT_FINAL_CAUSE\n"
    monkeypatch.setattr(
        debug_runner.subprocess, "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout=payload),
    )
    monkeypatch.setattr(
        diagnostic_commands, "_expected_declared_host_capability_fail_closed",
        lambda *_args: ["probe_executor"] if expected else [],
    )
    log = tmp_path / "debug.log"
    rc = debug_runner.run_debug_regression(log_path=log, root=tmp_path)
    console = capsys.readouterr().out
    evidence = log.read_text(encoding="utf-8")
    assert payload in evidence
    assert console.count("VERY_LARGE_DEBUG_PAYLOAD") < 1500
    if expected:
        assert rc == 0
        assert "[OK] canonical normal run fail-closed on declared host capability" in console
        assert "VERY_LARGE_DEBUG_PAYLOAD" not in console
    else:
        assert rc == 1
        assert "EXACT_FINAL_CAUSE" in console
        assert "full failed-step output saved" in console
        assert "[ERROR] command failed with code 1" in console


@pytest.mark.parametrize("expected", [True, False])
def test_active_cli_debug_run_retains_full_log_and_bounded_outer_console(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], expected: bool,
) -> None:
    from argparse import Namespace

    step = ("main.py", "run", "examples/a.blueprint_v2.json", "--trace")
    monkeypatch.setattr(diagnostic_commands, "debug_run_steps", lambda _log: [("synthetic", list(step))])
    payload = "ACTIVE_COMMAND_DEBUG_DETAIL\\n" * 1500 + "FINAL_DIAGNOSTIC\\n"

    def fake_internal_cli(_argv):
        print(payload, end="")
        return 1

    monkeypatch.setattr(diagnostic_commands, "_run_internal_cli", fake_internal_cli)
    monkeypatch.setattr(
        diagnostic_commands, "_expected_declared_host_capability_fail_closed",
        lambda *_args: ("probe_executor",) if expected else (),
    )
    log = tmp_path / "active-debug.log"
    rc = diagnostic_commands.cmd_debug_run(Namespace(root=str(tmp_path), log=str(log)))
    console = capsys.readouterr().out
    evidence = log.read_text(encoding="utf-8")
    assert payload in evidence
    assert console.count("ACTIVE_COMMAND_DEBUG_DETAIL") < 1500
    assert "[TIMING_FINISH] debug-step" in evidence
    if expected:
        assert rc == 0
        assert "ACTIVE_COMMAND_DEBUG_DETAIL" not in console
        assert "[OK] canonical normal run fail-closed on declared host capability" in console
    else:
        assert rc == 1
        assert "FINAL_DIAGNOSTIC" in console
        assert "[ERROR] command failed with code 1" in console
        assert "full failed-step output saved at" in console


def test_debug_run_steps_share_single_source_and_use_registered_cli_commands() -> None:
    from automation_studio import debug_coverage
    from automation_studio.cli.command_registry import bootstrap_command_specs

    registered = {spec.name for spec in bootstrap_command_specs()}
    steps = debug_runner.build_debug_run_steps("runs/latest/test_debug.log")
    assert diagnostic_commands.debug_run_steps("runs/latest/test_debug.log") == [
        (step.label, list(step.args)) for step in steps
    ]

    step_main_commands = [step.args[1] for step in steps if len(step.args) >= 2 and step.args[0] == "main.py"]
    assert step_main_commands
    assert all(cmd in registered for cmd in step_main_commands)

    meta_main_commands = [
        cmd.split()[1] for cmd in debug_coverage.REQUIRED_META_COMMANDS if cmd.startswith("main.py ")
    ]
    assert meta_main_commands
    assert all(cmd in registered for cmd in meta_main_commands)

    marker_names = {name for name, _marker in debug_coverage.META_SUCCESS_MARKERS}
    expected_marker_names = {
        cmd if cmd != "tests\\smoke_test.py" else "smoke_test"
        for cmd in meta_main_commands
        if cmd != "debug-coverage"
    } | {"smoke_test"}
    assert marker_names == expected_marker_names


def test_diagnostic_demo_runners_isolate_from_busy_live_resident_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from argparse import Namespace
    import os

    from automation_studio.resident_product_process import ResidentSingleInstanceLock

    monkeypatch.delenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", raising=False)
    live_dir = tmp_path / "resident_state"
    live_dir.mkdir(parents=True, exist_ok=True)
    live_lock = ResidentSingleInstanceLock(live_dir / "qt_run_journal.writer.lock")
    assert live_lock.acquire()
    seen_dirs: list[Path] = []
    try:
        def fake_cli(argv):
            if "run" in argv:
                state_dir = Path(os.environ["AUTOMATION_STUDIO_RESIDENT_STATE_DIR"])
                seen_dirs.append(state_dir)
                assert state_dir != live_dir
                assert (state_dir.parent / ".automation_studio_disposable_workspace.json").is_file()
            return 0

        monkeypatch.setattr(diagnostic_commands, "debug_run_steps", lambda _log: [("run", ["main.py", "run", "a.json"])])
        monkeypatch.setattr(diagnostic_commands, "_run_internal_cli", fake_cli)
        monkeypatch.setattr(diagnostic_commands, "print_watcher_monitor_report", lambda **_k: 0)

        assert diagnostic_commands.cmd_debug_run(Namespace(root=str(tmp_path), log="runs/latest/d.log")) == 0
        assert diagnostic_commands.cmd_watcher_monitor_report(
            Namespace(seed_demo=True, root=str(tmp_path), check=True, report_dir="runs/latest", print=False)
        ) == 0
    finally:
        live_lock.release()

    assert len(seen_dirs) == 2
    assert "AUTOMATION_STUDIO_RESIDENT_STATE_DIR" not in os.environ
    assert not any(path.exists() for path in seen_dirs)
