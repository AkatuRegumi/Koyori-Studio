from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from automation_studio.canonical_application_run_service import (
    APPLICATION_SAFETY_QUARANTINED,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.process_containment import (
    WINDOWS_KILL_ON_JOB_CLOSE,
    attach_process_to_parent_lifetime,
)
from automation_studio.resident_application_host import (
    HOST_JOURNAL_WRITE_FAILED,
    HOST_QUARANTINED,
    HOST_SHUTDOWN_COMPLETE,
    HOST_STATE_IDLE,
    HOST_STATE_QUARANTINED,
    ResidentApplicationHost,
)
from automation_studio.resident_run_journal import (
    ABORTED_HOST_RESTART,
    HOST_RESTART_INPUT_SAFETY_UNCERTAIN,
    ResidentRunJournalRepository,
)

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / V4254_MINIMAL_PROJECT


def _request(run_id: str, *, skip_wait: bool = True) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=PROJECT,
        execution_mode="dry_run",
        requested_run_id=run_id,
        skip_wait=skip_wait,
        max_steps=32,
        source_surface="phase15c_test",
    )


def _wait_for_state(host: ResidentApplicationHost, states: set[str], timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    last = host.health()
    while time.monotonic() < deadline:
        last = host.health()
        if last.state in states:
            return last
        time.sleep(0.005)
    raise AssertionError(f"host did not reach {sorted(states)}; last={last.to_dict()}")


def _seed_crashed_run(
    journal_path: Path,
    *,
    execution_mode: str,
    may_have_real_input: bool,
    run_id: str,
) -> str:
    repo = ResidentRunJournalRepository(journal_path)
    old_epoch = "old-epoch-" + run_id
    repo.begin_host_epoch(
        host_epoch=old_epoch,
        host_id="old-host",
        process_id=111,
        started_at_ms=1000,
    )
    repo.mark_run_admitted(
        host_epoch=old_epoch,
        run_id=run_id,
        execution_mode=execution_mode,
        source_blueprint_path=str(PROJECT),
        admitted_at_ms=1100,
        may_have_real_input=may_have_real_input,
    )
    return old_epoch


def test_phase15c_dry_run_crash_is_terminalized_without_runner_resume(tmp_path: Path) -> None:
    journal = tmp_path / "resident.json"
    old_epoch = _seed_crashed_run(
        journal,
        execution_mode="dry_run",
        may_have_real_input=False,
        run_id="crashed-dry-run",
    )

    host = ResidentApplicationHost(journal_path=journal)
    health = host.health()
    reconciliation = dict(health.startup_reconciliation)

    assert health.state == HOST_STATE_IDLE
    assert health.host_epoch and health.host_epoch != old_epoch
    assert health.crash_restart_reconciliation_enabled is True
    assert health.durable_journal_enabled is True
    assert reconciliation["previous_host_unclean"] is True
    assert reconciliation["recovered_run_id"] == "crashed-dry-run"
    assert reconciliation["recovered_terminal_reason"] == ABORTED_HOST_RESTART
    assert reconciliation["runtime_resume_attempted"] is False
    assert reconciliation["authorization_restored"] is False
    assert reconciliation["input_ownership_restored"] is False
    assert reconciliation["framelease_restored"] is False
    assert host.snapshot("crashed-dry-run") is None

    payload = host.journal_snapshot()
    assert payload["active_run"] == {}
    assert payload["history"][-1]["terminal_reason"] == ABORTED_HOST_RESTART
    assert payload["history"][-1]["runtime_resume_attempted"] is False
    assert payload["safety"]["blocked"] is False
    assert host.shutdown().durable_shutdown_confirmed is True


def test_phase15c_real_input_crash_restarts_quarantined_and_rejects_new_run(tmp_path: Path) -> None:
    journal = tmp_path / "resident.json"
    _seed_crashed_run(
        journal,
        execution_mode="approved_real_input",
        may_have_real_input=True,
        run_id="crashed-real-input",
    )

    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, journal_path=journal)
    health = host.health()

    assert health.state == HOST_STATE_QUARANTINED
    assert health.accepting_submissions is False
    assert health.startup_reconciliation["input_safety_uncertain"] is True
    assert health.startup_reconciliation["safety_reason"] == HOST_RESTART_INPUT_SAFETY_UNCERTAIN
    assert health.interrupted_runner_resume_enabled is False
    assert health.durable_input_ownership_enabled is False
    assert health.durable_authorization_enabled is False
    assert health.durable_framelease_enabled is False
    canonical = service.application_safety_snapshot()
    assert canonical["quarantined"] is True
    assert canonical["reason"] == HOST_RESTART_INPUT_SAFETY_UNCERTAIN
    assert canonical["run_id"] == "crashed-real-input"

    rejected = host.submit(_request("must-not-run-after-crash"))
    assert rejected.accepted is False
    assert rejected.reason == HOST_QUARANTINED
    assert rejected.canonical_error_code == APPLICATION_SAFETY_QUARANTINED
    assert service.active_run_ids() == ()
    host.shutdown()


def test_phase15c_clean_shutdown_does_not_create_false_restart_abort(tmp_path: Path) -> None:
    journal = tmp_path / "resident.json"
    first = ResidentApplicationHost(journal_path=journal)
    submission = first.submit(_request("clean-run"))
    assert submission.accepted is True
    _wait_for_state(first, {HOST_STATE_IDLE})
    stopped = first.shutdown()
    assert stopped.stopped is True
    assert stopped.reason == HOST_SHUTDOWN_COMPLETE
    assert stopped.durable_shutdown_confirmed is True

    second = ResidentApplicationHost(journal_path=journal)
    reconciliation = dict(second.health().startup_reconciliation)
    assert reconciliation["previous_host_unclean"] is False
    assert reconciliation["recovered_run_id"] == ""
    assert reconciliation["recovered_terminal_reason"] == ""
    assert second.health().state == HOST_STATE_IDLE
    second.shutdown()


def test_phase15c_journal_persists_only_safe_identity_metadata(tmp_path: Path) -> None:
    journal = tmp_path / "resident.json"
    _seed_crashed_run(
        journal,
        execution_mode="approved_real_input",
        may_have_real_input=True,
        run_id="safe-metadata-only",
    )
    host = ResidentApplicationHost(journal_path=journal)
    text = journal.read_bytes().lower()
    payload = ResidentRunJournalRepository(journal).read()

    assert payload["schema"] == "resident_run_journal_v0_1"
    for forbidden in (
        "reservation_token",
        "inputownership",
        "input_ownership_object",
        "authorization_token",
        "window_hwnd",
        "framelease_object",
        "framelease_id",
        "lease_id",
        "frame_bus_object",
        "controller_instance",
        "executor_instance",
        "runtimeplan_state",
        "runner_stack",
        "runner_variables",
        "runner_timer",
    ):
        assert forbidden.encode("utf-8") not in text
    host.shutdown()


def test_phase15c_durable_admission_failure_aborts_reservation_before_worker_launch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, journal_path=tmp_path / "resident.json")
    assert host._journal is not None

    def fail_mark_run_admitted(**kwargs):  # type: ignore[no-untyped-def]
        raise OSError("synthetic durable admission failure")

    monkeypatch.setattr(host._journal, "mark_run_admitted", fail_mark_run_admitted)
    result = host.submit(_request("journal-admission-fail"))

    assert result.accepted is False
    assert result.reason == HOST_JOURNAL_WRITE_FAILED
    assert service.active_run_ids() == ()
    assert host.health().run_thread_alive is False
    host.shutdown()


def test_phase15c_terminal_journal_failure_quarantines_before_next_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service, journal_path=tmp_path / "resident.json")
    assert host._journal is not None

    def fail_mark_run_terminal(**kwargs):  # type: ignore[no-untyped-def]
        raise OSError("synthetic terminal journal failure")

    monkeypatch.setattr(host._journal, "mark_run_terminal", fail_mark_run_terminal)
    submission = host.submit(_request("journal-terminal-fail"))
    assert submission.accepted is True
    health = _wait_for_state(host, {HOST_STATE_QUARANTINED})
    assert HOST_JOURNAL_WRITE_FAILED in health.last_error
    assert service.application_safety_snapshot()["quarantined"] is True

    rejected = host.submit(_request("after-journal-terminal-fail"))
    assert rejected.accepted is False
    assert rejected.reason in {HOST_QUARANTINED, "HOST_SHUTTING_DOWN"}
    host.shutdown()


def test_phase15c_child_process_containment_is_wired_to_real_native_and_goal_provider_spawns() -> None:
    containment = (ROOT / "automation_studio" / "process_containment.py").read_text(encoding="utf-8")
    native = (ROOT / "automation_studio" / "native_wgc_gpu_surface.py").read_text(encoding="utf-8")
    goal = (ROOT / "automation_studio" / "goal_model_provider_host.py").read_text(encoding="utf-8")

    assert "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE" in containment
    assert "AssignProcessToJobObject" in containment
    assert "attach_process_to_parent_lifetime(" in native
    assert "NATIVE_CAPTURE_HOST_CONTAINMENT_FAILED" in native
    assert "attach_process_to_parent_lifetime(" in goal
    assert "required_on_windows=True" in native
    assert "required_on_windows=True" in goal


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows Job Object integration")
def test_phase15c_windows_kill_on_close_job_actually_terminates_child() -> None:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        creationflags=flags,
    )
    lease = attach_process_to_parent_lifetime(child, required_on_windows=True)
    try:
        assert lease.enabled is True
        assert lease.mode == WINDOWS_KILL_ON_JOB_CLOSE
        lease.close()
        child.wait(timeout=3.0)
        assert child.poll() is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2.0)


def test_phase15c_resident_host_source_still_has_no_runtime_or_input_authority() -> None:
    source_path = ROOT / "automation_studio" / "resident_application_host.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
            imported_names.update(alias.name for alias in node.names)

    assert not any(module.endswith("runtime_plan.runner") for module in imported_modules)
    for forbidden in (
        "RuntimePlan",
        "InputService",
        "RuntimeServiceBundle",
        "run_canonical_product",
        "run_compiled_blueprint_product",
        "compile_saved_blueprint_product",
    ):
        assert forbidden not in imported_names
    assert "ABORTED_HOST_RESTART" in source
    assert "runtime_resume_attempted" not in source or "False" in source


def test_phase15c_actual_abrupt_resident_process_death_reconciles_nonterminal_run(tmp_path: Path) -> None:
    journal = tmp_path / "resident-abrupt.json"
    script = r'''
import json
import sys
import time
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.resident_application_host import ResidentApplicationHost

host = ResidentApplicationHost(journal_path=sys.argv[1])
submission = host.submit(CanonicalApplicationRunRequest(
    project_path=sys.argv[2],
    execution_mode="dry_run",
    requested_run_id="phase15c-abrupt-child",
    skip_wait=False,
    max_steps=32,
    source_surface="phase15c_abrupt_child",
))
print(json.dumps({"accepted": submission.accepted, "run_id": submission.run_id, "epoch": submission.host_epoch}), flush=True)
time.sleep(60)
'''
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(journal), str(PROJECT)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        assert child.stdout is not None
        line = child.stdout.readline().strip()
        assert line, (child.stderr.read() if child.stderr is not None else "")
        started = json.loads(line)
        assert started["accepted"] is True
        old_epoch = started["epoch"]
        run_id = started["run_id"]
        child.kill()
        child.wait(timeout=3.0)

        recovered = ResidentApplicationHost(journal_path=journal)
        health = recovered.health()
        assert health.host_epoch != old_epoch
        assert health.startup_reconciliation["recovered_run_id"] == run_id
        assert health.startup_reconciliation["recovered_terminal_reason"] == ABORTED_HOST_RESTART
        assert health.startup_reconciliation["runtime_resume_attempted"] is False
        assert health.state == HOST_STATE_IDLE
        assert recovered.snapshot(run_id) is None
        recovered.shutdown()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=3.0)
