from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

import automation_studio.resident_product_process as resident_process_module
from automation_studio.resident_run_journal import ResidentRunJournalRepository
from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
    EXIT_ALREADY_RUNNING,
    EXIT_OK,
    PROCESS_STOPPED,
    RESIDENT_JOURNAL_FILENAME,
    RESIDENT_LOCK_OWNER_FILENAME,
    RESIDENT_STATE_DIR_ENV,
    RESIDENT_STATUS_FILENAME,
    ResidentProductProcessPaths,
    ResidentSingleInstanceLock,
    default_resident_state_dir,
    request_resident_shutdown,
    resolve_resident_state_dir,
    wait_for_resident_running,
    wait_for_resident_stopped,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE = "automation_studio.resident_product_process"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _wait_for(path: Path, predicate, timeout: float = 6.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        if path.exists():
            try:
                last = _read_json(path)
            except (OSError, json.JSONDecodeError):
                last = None
            if last is not None and predicate(last):
                return last
        time.sleep(0.025)
    raise AssertionError(f"timed out waiting for {path}; last={last!r}")


def test_r1_state_dir_is_configurable_and_never_hardcodes_a_windows_drive(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(RESIDENT_STATE_DIR_ENV, str(tmp_path / "resident-data"))
    resolved = default_resident_state_dir(cwd=tmp_path / "ignored")
    assert resolved == (tmp_path / "resident-data").resolve()

    monkeypatch.delenv(RESIDENT_STATE_DIR_ENV, raising=False)
    cwd = tmp_path / "portable-root"
    cwd.mkdir()
    fallback = default_resident_state_dir(cwd=cwd)
    assert fallback == (cwd / "resident_state").resolve()
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "C:\\\\" not in source
    assert "%LOCALAPPDATA%" not in source



def test_lifecycle_does_not_rebuild_historical_practice_feedback(tmp_path):
    process = resident_process_module.ResidentProductProcess(state_dir=tmp_path / "resident")
    calls = []

    class Episodes:
        def status(self):
            calls.append("metadata")
            return {"available": True, "store": {"record_count": 519, "repository_revision": 521}}

    class Feedback:
        def status(self):
            pytest.fail("Lifecycle must not derive historical candidates")

    process._practice_episode_service = Episodes()
    process._practice_learning_feedback_service = Feedback()
    running = process._status_payload(state=resident_process_module.PROCESS_RUNNING, reason="test")
    feedback = running["practice_learning_feedback"]
    assert feedback["source_episode_count"] == 519
    assert feedback["source_repository_revision"] == 521
    assert feedback["candidates_evaluated"] is False
    assert "strategy_candidate_count" not in feedback
    for state in (resident_process_module.PROCESS_STOPPING, PROCESS_STOPPED):
        payload = process._status_payload(state=state, reason="test")
        assert payload["practice_learning_feedback"] == {}
    assert calls == ["metadata"] * 3


def test_start_timeout_rejects_stale_status_without_dumping_private_context(tmp_path):
    paths = ResidentProductProcessPaths.from_state_dir(tmp_path)
    paths.status_path.write_text(json.dumps({
        "process_state": "RUNNING", "process_id": 11, "started_at_ms": 10, "context": "private" * 50000,
    }), encoding="utf-8")
    paths.lock_owner_path.write_text(json.dumps({
        "process_id": 22, "started_at_ms": 20, "private": "owner details",
    }), encoding="utf-8")
    with pytest.raises(TimeoutError, match="RESIDENT_PROCESS_WAIT_RUNNING_TIMEOUT") as error:
        wait_for_resident_running(tmp_path, timeout_s=0.1)
    assert "private" not in str(error.value) and len(str(error.value)) < 180


def test_stopped_requires_lock_release_and_timeout_omits_status_dump(tmp_path):
    paths = ResidentProductProcessPaths.from_state_dir(tmp_path)
    paths.status_path.write_text(json.dumps({
        "process_state": PROCESS_STOPPED, "context": "private" * 50000,
    }), encoding="utf-8")
    lock = ResidentSingleInstanceLock(paths.lock_path)
    assert lock.acquire()
    try:
        with pytest.raises(TimeoutError) as error:
            wait_for_resident_stopped(tmp_path, timeout_s=0.1)
        assert str(error.value) == f"RESIDENT_PROCESS_WAIT_STOPPED_TIMEOUT: process_state={PROCESS_STOPPED}"
    finally:
        lock.release()
    assert wait_for_resident_stopped(tmp_path)["process_state"] == PROCESS_STOPPED


def test_r1_status_projection_failure_is_diagnostics_only(tmp_path) -> None:
    process = resident_process_module.ResidentProductProcess(state_dir=tmp_path / "resident")

    class BrokenHealth:
        def health(self):
            raise RuntimeError("synthetic terminal health race")

    process._consultation_service = BrokenHealth()  # type: ignore[assignment]
    payload = process._status_payload(state=PROCESS_STOPPED, reason="test")
    consultation = payload["consultation"]
    assert consultation["available"] is False
    assert consultation["component"] == "consultation"
    assert "synthetic terminal health race" in consultation["error"]
    assert consultation["diagnostics_only"] is True
    assert consultation["execution_authority"] is False


def test_r1_atomic_status_publication_retries_transient_replace_denial(tmp_path, monkeypatch) -> None:
    target = tmp_path / "resident" / RESIDENT_STATUS_FILENAME
    real_replace = resident_process_module.os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst):
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError("synthetic Windows sharing violation")
        return real_replace(src, dst)

    monkeypatch.setattr(resident_process_module.os, "replace", flaky_replace)
    resident_process_module._atomic_write_json(target, {"process_state": PROCESS_STOPPED})
    assert calls["count"] == 2
    assert _read_json(target)["process_state"] == PROCESS_STOPPED
    assert not list(target.parent.glob(f".{target.name}.*.tmp"))

def test_r1_state_dir_rejects_file_path(tmp_path) -> None:
    target = tmp_path / "not-a-directory"
    target.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="RESIDENT_PROCESS_STATE_DIR_INVALID"):
        resolve_resident_state_dir(target)


def test_r1_single_instance_lock_is_process_scoped_and_released_cleanly(tmp_path) -> None:
    path = tmp_path / "resident.lock"
    owner_path = tmp_path / RESIDENT_LOCK_OWNER_FILENAME
    first = ResidentSingleInstanceLock(path, owner_path=owner_path)
    second = ResidentSingleInstanceLock(path, owner_path=owner_path)
    assert first.acquire() is True
    first.write_owner({"process_id": 101, "started_at_ms": 202})
    assert _read_json(owner_path) == {"process_id": 101, "started_at_ms": 202}
    assert second.acquire() is False
    first.release()
    assert not owner_path.exists()
    assert second.acquire() is True
    second.release()


def test_r1_shutdown_request_is_state_dir_scoped(tmp_path) -> None:
    path = request_resident_shutdown(tmp_path)
    paths = ResidentProductProcessPaths.from_state_dir(tmp_path)
    assert path == paths.shutdown_request_path
    payload = _read_json(path)
    assert payload["schema"] == "resident_product_shutdown_request_v0_1"
    assert payload["requesting_process_id"] == os.getpid()


def test_r1_lifecycle_wait_helpers_require_live_lock_and_confirm_release(tmp_path) -> None:
    state_dir = tmp_path / "resident"
    status_path = state_dir / RESIDENT_STATUS_FILENAME
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            MODULE,
            "--state-dir",
            str(state_dir),
            "--poll-ms",
            "40",
            "--lifetime-seconds",
            "30",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        assert running["process_state"] == "RUNNING"
        assert int(running["process_id"]) > 0

        request_resident_shutdown(state_dir)
        stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        assert stopped["process_state"] == PROCESS_STOPPED
        rc = process.wait(timeout=3)
        if rc != EXIT_OK:
            stdout = process.stdout.read() if process.stdout is not None else ""
            stderr = process.stderr.read() if process.stderr is not None else ""
            pytest.fail(f"resident exited {rc}; stopped={stopped!r}; stdout={stdout!r}; stderr={stderr!r}")
        terminal = _read_json(status_path)
        assert terminal["process_state"] == PROCESS_STOPPED
        assert "RESIDENT_PROCESS_START_FAILED" not in str(terminal.get("reason", ""))
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


def test_r1_real_process_is_single_instance_and_orderly_shutdown_is_durable(tmp_path) -> None:
    state_dir = tmp_path / "resident"
    status_path = state_dir / RESIDENT_STATUS_FILENAME
    journal_path = state_dir / RESIDENT_JOURNAL_FILENAME
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")

    first = subprocess.Popen(
        [
            sys.executable,
            "-m",
            MODULE,
            "--state-dir",
            str(state_dir),
            "--poll-ms",
            "40",
            "--lifetime-seconds",
            "30",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # Full Local Regression cold-starts the real Resident after a very large
        # Windows pytest session.  Exact RUNNING + lock-owner identity remains
        # mandatory; only the bounded startup latency envelope is widened so a
        # transient cold-start delay cannot masquerade as a lifecycle failure.
        running = wait_for_resident_running(
            state_dir,
            timeout_s=RESIDENT_COLD_START_TIMEOUT_S,
            poll_interval_s=0.025,
        )
        runtime_pid = int(running["process_id"])
        assert runtime_pid > 0
        # On Windows, a venv python.exe may be the CPython redirector launcher.
        # subprocess.Popen.pid can therefore identify that launcher while the
        # actual interpreter executing -m MODULE has a different PID. The
        # Resident process's own emitted/status identity is the product fact.
        startup_line = first.stdout.readline() if first.stdout is not None else ""
        startup = json.loads(startup_line)
        assert startup["ok"] is True
        assert int(startup["process_id"]) == runtime_pid
        assert Path(running["lock_owner_path"]) == (state_dir / RESIDENT_LOCK_OWNER_FILENAME).resolve()
        assert running["owns_exactly_one_resident_application_host"] is True
        assert running["direct_runner_authority"] is False
        assert running["direct_input_authority"] is False
        assert running["runtime_plan_generation_authority"] is False
        assert int(running["host"]["process_id"]) == runtime_pid
        assert running["host"]["durable_journal_enabled"] is True
        assert Path(running["host"]["durable_journal_path"]) == journal_path.resolve()

        second = subprocess.run(
            [
                sys.executable,
                "-m",
                MODULE,
                "--state-dir",
                str(state_dir),
                "--lifetime-seconds",
                "0.1",
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert second.returncode == EXIT_ALREADY_RUNNING
        assert "RESIDENT_PROCESS_ALREADY_RUNNING" in second.stderr
        assert first.poll() is None

        requested = subprocess.run(
            [
                sys.executable,
                "-m",
                MODULE,
                "--state-dir",
                str(state_dir),
                "--request-shutdown",
                "--wait-stopped",
                "--wait-timeout-s",
                "8",
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert requested.returncode == EXIT_OK
        assert "orderly shutdown confirmed" in requested.stdout

        assert first.wait(timeout=3) == EXIT_OK
        stopped = _wait_for(
            status_path,
            lambda payload: payload.get("process_state") == PROCESS_STOPPED,
        )
        assert stopped["host"]["state"] == "STOPPED"
        assert stopped["host"]["active_run_id"] == ""

        journal = ResidentRunJournalRepository(journal_path).read()
        assert int(journal["current_host"]["process_id"]) == runtime_pid
        assert journal["current_host"]["state"] == "STOPPED"
        assert journal["current_host"]["shutdown_confirmed"] is True
        assert journal.get("active_run", {}) in ({}, None)
    finally:
        if first.poll() is None:
            first.terminate()
            try:
                first.wait(timeout=3)
            except subprocess.TimeoutExpired:
                first.kill()
                first.wait(timeout=3)


def test_r1_product_process_source_has_no_runner_runtimeplan_input_or_business_authority() -> None:
    source_path = ROOT / "automation_studio" / "resident_product_process.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    imported_names: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                called_names.add(func.id)
            elif isinstance(func, ast.Attribute):
                called_names.add(func.attr)

    forbidden_modules = {
        "automation_studio.runtime_plan.runner",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.generic_input_product",
        "automation_studio.supervised_desktop_io",
    }
    assert not (imported_modules & forbidden_modules)
    assert "RuntimePlan" not in imported_names
    assert "InputService" not in imported_names
    assert "RuntimeServiceBundle" not in imported_names
    assert "run_canonical_product" not in called_names
    assert "run_compiled_blueprint_product" not in called_names
    assert "compile_saved_blueprint_product" not in called_names


def test_r1_launchers_use_project_venv_and_background_entry_is_windowless() -> None:
    foreground = (ROOT / "scripts" / "start_koyori_resident_keep_open.bat").read_text(encoding="utf-8")
    background = (ROOT / "scripts" / "start_koyori_resident_background.bat").read_text(encoding="utf-8")
    stop = (ROOT / "stop_koyori_resident.bat").read_text(encoding="utf-8")

    assert ".venv\\Scripts\\python.exe" in foreground
    assert ".venv\\Scripts\\pythonw.exe" in background
    assert "start \"\" \"%PYW%\" -m automation_studio.resident_product_process" in background
    assert ".venv\\Scripts\\python.exe" in background
    assert "--wait-running" in background
    assert "--wait-timeout-s 8" in background
    assert ".venv\\Scripts\\python.exe" in stop
    # R1 originally used the lifecycle shutdown-request file. R2 may upgrade
    # the user-facing stop launcher to authenticated local control, provided
    # shutdown remains orderly, bounded, and project-venv owned.
    legacy_shutdown = "--request-shutdown" in stop and "--wait-stopped" in stop
    control_shutdown = (
        "automation_studio.resident_local_control_cli" in stop
        and "shutdown --wait" in stop
    )
    assert legacy_shutdown or control_shutdown
    assert "--wait-timeout-s 10" in stop
    assert "taskkill" not in stop.lower()
    joined = foreground + background + stop
    assert "where python" not in joined.lower()
    assert "python -m" not in joined.lower().replace('"%py%" -m', '').replace('"%pyw%" -m', '')
