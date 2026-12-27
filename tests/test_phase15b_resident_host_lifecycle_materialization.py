from __future__ import annotations

import ast
import os
from pathlib import Path
import threading
import time

from automation_studio.canonical_application_run_service import (
    APPLICATION_RUN_BUSY,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.resident_application_host import (
    HOST_BUSY,
    HOST_QUARANTINED,
    HOST_RUN_LAUNCH_FAILED,
    HOST_SHUTDOWN_COMPLETE,
    HOST_STATE_IDLE,
    HOST_STATE_QUARANTINED,
    HOST_STATE_RUNNING,
    HOST_STATE_STOPPED,
    HOST_STOPPED,
    ResidentApplicationHost,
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
        source_surface="phase15b_test",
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


def test_phase15b_same_host_pid_reuses_same_canonical_service_for_sequential_runs() -> None:
    service = CanonicalApplicationRunService(completed_retention=8)
    host = ResidentApplicationHost(application_service=service)
    first_health = host.health()

    assert first_health.state == HOST_STATE_IDLE
    assert first_health.process_id == os.getpid()
    assert first_health.canonical_application_service_reused is True

    first = host.submit(_request("phase15b_seq_a"))
    assert first.accepted is True
    assert first.process_id == first_health.process_id
    first_done = _wait_for_state(host, {HOST_STATE_IDLE})
    first_snapshot = host.snapshot(first.run_id)
    assert first_snapshot is not None and first_snapshot.terminal is True

    second = host.submit(_request("phase15b_seq_b"))
    assert second.accepted is True
    assert second.process_id == first_health.process_id
    second_done = _wait_for_state(host, {HOST_STATE_IDLE})
    second_snapshot = host.snapshot(second.run_id)
    assert second_snapshot is not None and second_snapshot.terminal is True

    assert first.run_id != second.run_id
    assert first_done.process_id == second_done.process_id == first_health.process_id
    assert second_done.last_terminal_run_id == second.run_id
    assert service.active_run_ids() == ()
    assert len(service._completed) == 2

    stopped = host.shutdown()
    assert stopped.stopped is True
    assert stopped.reason == HOST_SHUTDOWN_COMPLETE


def test_phase15b_busy_projection_comes_from_canonical_application_admission() -> None:
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service)

    first = host.submit(_request("phase15b_busy_a", skip_wait=False))
    assert first.accepted is True

    second = host.submit(_request("phase15b_busy_b"))
    assert second.accepted is False
    assert second.reason == HOST_BUSY
    assert second.canonical_error_code == APPLICATION_RUN_BUSY
    assert service.active_run_ids() == (first.run_id,)

    host.command(first.run_id, "cancel", reason="phase15b busy test cleanup")
    _wait_for_state(host, {HOST_STATE_IDLE})
    host.shutdown()


def test_phase15b_command_and_snapshot_are_canonical_run_scoped_delegations() -> None:
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service)
    submission = host.submit(_request("phase15b_command", skip_wait=False))
    assert submission.accepted is True

    active_health = _wait_for_state(host, {HOST_STATE_RUNNING})
    assert active_health.active_run_id == submission.run_id
    snapshot = host.snapshot(submission.run_id)
    assert snapshot is not None
    assert snapshot.run_id == submission.run_id

    command = host.command(
        submission.run_id,
        "cancel",
        reason="phase15b canonical delegation",
    )
    assert command.accepted is True
    assert command.run_id == submission.run_id

    done = _wait_for_state(host, {HOST_STATE_IDLE})
    assert done.last_terminal_run_id == submission.run_id
    terminal = host.snapshot(submission.run_id)
    assert terminal is not None and terminal.terminal is True
    host.shutdown()


def test_phase15b_thread_launch_failure_aborts_canonical_reservation() -> None:
    calls = 0

    def thread_factory(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            class _FailingThread:
                def start(self) -> None:
                    raise RuntimeError("synthetic thread launch failure")

            return _FailingThread()
        return threading.Thread(**kwargs)

    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(
        application_service=service,
        thread_factory=thread_factory,
    )

    failed = host.submit(_request("phase15b_launch_fail"))
    assert failed.accepted is False
    assert failed.reason == HOST_RUN_LAUNCH_FAILED
    assert service.active_run_ids() == ()
    assert host.health().state == HOST_STATE_IDLE

    recovered = host.submit(_request("phase15b_after_launch_fail"))
    assert recovered.accepted is True
    _wait_for_state(host, {HOST_STATE_IDLE})
    host.shutdown()


def test_phase15b_host_projects_canonical_quarantine_without_input_authority() -> None:
    service = CanonicalApplicationRunService()
    service._quarantined = True
    service._quarantine_reason = "synthetic phase15b quarantine"
    service._quarantine_run_id = "previous-run"

    host = ResidentApplicationHost(application_service=service)
    health = host.health()
    assert health.state == HOST_STATE_QUARANTINED
    assert health.accepting_submissions is False
    assert health.host_direct_input_enabled is False
    assert health.host_runtime_plan_generation_enabled is False

    rejected = host.submit(_request("phase15b_quarantined"))
    assert rejected.accepted is False
    assert rejected.reason == HOST_QUARANTINED
    assert service.active_run_ids() == ()
    host.shutdown()



def test_phase15b_orderly_shutdown_cancels_active_run_through_canonical_command() -> None:
    service = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=service)
    submission = host.submit(_request("phase15b_shutdown_active", skip_wait=False))
    assert submission.accepted is True

    result = host.shutdown(timeout=2.0)

    assert result.stopped is True
    assert result.reason == HOST_SHUTDOWN_COMPLETE
    assert host.health().state == HOST_STATE_STOPPED
    assert service.active_run_ids() == ()
    terminal = host.snapshot(submission.run_id)
    assert terminal is not None and terminal.terminal is True
    assert terminal.terminal_reason

def test_phase15b_orderly_shutdown_is_idempotent_and_rejects_future_work() -> None:
    host = ResidentApplicationHost()
    first = host.shutdown()
    second = host.shutdown()

    assert first.stopped is True and second.stopped is True
    assert first.reason == second.reason == HOST_SHUTDOWN_COMPLETE
    assert host.health().state == HOST_STATE_STOPPED

    rejected = host.submit(_request("phase15b_after_stop"))
    assert rejected.accepted is False
    assert rejected.reason == HOST_STOPPED


def test_phase15b_host_source_has_no_runner_input_or_runtimeplan_authority_imports() -> None:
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
    assert "RuntimePlan" not in imported_names
    assert "InputService" not in imported_names
    assert "RuntimeServiceBundle" not in imported_names
    assert "run_canonical_product" not in imported_names
    assert "run_compiled_blueprint_product" not in imported_names
    assert "compile_saved_blueprint_product" not in imported_names
