from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.resident_local_control import (
    CONTROL_AUTH_FAILED,
    CONTROL_HEALTH,
    CONTROL_OBSERVE_FRESH_ONCE,
    CONTROL_INVALID_PAYLOAD,
    CONTROL_OK,
    CONTROL_RECENT_REQUESTS,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_RUN_COMMAND,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_SHUTDOWN,
    CONTROL_SUBMIT_SAVED_BLUEPRINT,
    CONTROL_UNKNOWN_OPERATION,
    RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME,
    RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
    EXIT_OK,
    PROCESS_STOPPED,
    RESIDENT_STATUS_FILENAME,
    wait_for_resident_running,
    wait_for_resident_stopped,
)

ROOT = Path(__file__).resolve().parents[1]
MODULE = "automation_studio.resident_product_process"
PROJECT = ROOT / V4254_MINIMAL_PROJECT


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _start_process(state_dir: Path) -> subprocess.Popen[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            MODULE,
            "--state-dir",
            str(state_dir),
            "--poll-ms",
            "30",
            "--lifetime-seconds",
            "40",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _shutdown_process(process: subprocess.Popen[str], state_dir: Path) -> None:
    if process.poll() is None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
            client.request(CONTROL_SHUTDOWN, {"reason": "test_cleanup"})
            wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
            process.wait(timeout=3)
            return
        except Exception:
            pass
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def _wait_run_terminal(client: ResidentLocalControlClient, run_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        response = client.request(CONTROL_RUN_SNAPSHOT, {"run_id": run_id})
        assert response["ok"] is True
        last = dict(response["result"])
        if last.get("found") and last.get("run", {}).get("terminal") is True:
            return last
        if last.get("found") and last.get("run", {}).get("lifecycle_state") in {"CANCELLED", "SUCCEEDED", "FAILED"}:
            return last
        time.sleep(0.025)
    raise AssertionError(f"run did not become terminal: {last!r}")


def test_r2_real_process_publishes_authenticated_loopback_control_without_leaking_token(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        status = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        assert status["local_control_plane_materialized"] is True
        assert status["control_endpoint"]["host"] == "127.0.0.1"
        assert status["control_endpoint"]["loopback_only"] is True
        assert status["control_endpoint"]["token_required"] is True
        assert "token" not in status["control_endpoint"]
        endpoint_path = state_dir / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME
        endpoint = _read_json(endpoint_path)
        assert endpoint["host"] == "127.0.0.1"
        assert endpoint["process_id"] == status["process_id"]
        assert endpoint["started_at_ms"] == status["started_at_ms"]
        assert isinstance(endpoint["token"], str) and len(endpoint["token"]) >= 32

        client = ResidentLocalControlClient(state_dir)
        response = client.request(CONTROL_HEALTH)
        assert response["ok"] is True
        assert response["reason"] == CONTROL_OK
        result = response["result"]
        assert result["process_id"] == status["process_id"]
        assert result["host"]["host_id"] == status["host"]["host_id"]
        assert result["inbox"]["request_queue_enabled"] is False
        assert response["direct_runner_authority"] is False
        assert response["direct_input_authority"] is False
        assert response["runtime_plan_generation_authority"] is False
        assert response["shell_authority"] is False
    finally:
        _shutdown_process(process, state_dir)


def test_r2_authentication_and_operation_allowlist_fail_closed(tmp_path: Path) -> None:
    class FakeHost:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {"state": "IDLE"})

    class FakeInbox:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {"processing_request": False})

    server = ResidentLocalControlServer(
        FakeHost(),  # type: ignore[arg-type]
        FakeInbox(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=123,
    )
    endpoint = server.start()
    try:
        wrong = {
            "schema": RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
            "request_id": "auth.bad",
            "token": "definitely-wrong",
            "operation": CONTROL_HEALTH,
            "payload": {},
        }
        response = server.handle_message(json.dumps(wrong).encode("utf-8"))
        assert response.ok is False
        assert response.reason == CONTROL_AUTH_FAILED

        unknown = dict(wrong)
        unknown["request_id"] = "op.bad"
        unknown["token"] = endpoint.token
        unknown["operation"] = "execute_shell"
        response = server.handle_message(json.dumps(unknown).encode("utf-8"))
        assert response.ok is False
        assert response.reason == CONTROL_UNKNOWN_OPERATION
    finally:
        server.close()


def test_r2_fresh_observation_control_delegates_to_existing_fresh_host_only(tmp_path: Path) -> None:
    calls: list[str] = []

    class FakeHost:
        def observe_environment_once(self):
            calls.append("cached")
            return SimpleNamespace(to_dict=lambda: {"ok": True, "reason": "CACHED"})

        def observe_environment_fresh_once(self):
            calls.append("fresh")
            return SimpleNamespace(
                to_dict=lambda: {
                    "ok": True,
                    "reason": "OBSERVATION_FRESH_CYCLE_OK",
                    "scene_state": {"fresh": True, "frame_id": "fresh.control"},
                }
            )

        def health(self):
            return SimpleNamespace(to_dict=lambda: {"state": "IDLE"})

    class FakeInbox:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {})

    server = ResidentLocalControlServer(
        FakeHost(),  # type: ignore[arg-type]
        FakeInbox(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )
    endpoint = server.start()
    try:
        request = {
            "schema": RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
            "request_id": "observe.fresh",
            "token": endpoint.token,
            "operation": CONTROL_OBSERVE_FRESH_ONCE,
            "payload": {},
        }
        response = server.handle_message(json.dumps(request).encode("utf-8"))
        assert response.ok is True
        assert response.result["reason"] == "OBSERVATION_FRESH_CYCLE_OK"
        assert response.result["scene_state"]["frame_id"] == "fresh.control"
        assert calls == ["fresh"]
    finally:
        server.close()


def test_r2_saved_blueprint_submission_crosses_ipc_into_existing_inbox_and_unique_canonical_run(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        client = ResidentLocalControlClient(state_dir)
        response = client.request(
            CONTROL_SUBMIT_SAVED_BLUEPRINT,
            {
                "project_path": str(PROJECT),
                "request_id": "r2.saved.request",
                "run": {
                    "execution_mode": "dry_run",
                    "skip_wait": True,
                    "max_steps": 32,
                    "requested_run_id": "r2.saved.run",
                    "source_surface": "resident_r2_control_test",
                },
            },
        )
        assert response["ok"] is True
        submission = response["result"]
        assert submission["accepted"] is True
        assert submission["run_id"] == "r2.saved.run"
        assert submission["queued"] is False
        assert submission["runtime_plan_persisted"] is False
        assert submission["direct_input_authority"] is False

        request_snapshot = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": "r2.saved.request"})
        assert request_snapshot["ok"] is True
        assert request_snapshot["result"]["found"] is True
        assert request_snapshot["result"]["submission"]["run_id"] == "r2.saved.run"

        recent = client.request(CONTROL_RECENT_REQUESTS, {"limit": 5})
        assert recent["ok"] is True
        assert [item["request_id"] for item in recent["result"]["submissions"]] == ["r2.saved.request"]

        run = _wait_run_terminal(client, "r2.saved.run")
        assert run["found"] is True
        assert run["run"]["run_id"] == "r2.saved.run"
        health = client.request(CONTROL_HEALTH)["result"]
        assert health["host"]["canonical_safety"]["unique_runner"] is True
        assert health["host"]["canonical_safety"]["second_runner"] is False
    finally:
        _shutdown_process(process, state_dir)


def test_r2_run_command_is_exact_allowlist_and_delegates_only_to_host_command(tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []

    class FakeHost:
        def command(self, run_id: str, command: str, *, reason: str = ""):
            calls.append((run_id, command, reason))
            return SimpleNamespace(to_dict=lambda: {"accepted": True, "run_id": run_id, "command": command})

        def health(self):
            return SimpleNamespace(to_dict=lambda: {"state": "RUNNING"})

    class FakeInbox:
        def health(self):
            return SimpleNamespace(to_dict=lambda: {})

    server = ResidentLocalControlServer(
        FakeHost(),  # type: ignore[arg-type]
        FakeInbox(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
    )
    endpoint = server.start()
    try:
        good = {
            "schema": RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
            "request_id": "command.good",
            "token": endpoint.token,
            "operation": CONTROL_RUN_COMMAND,
            "payload": {"run_id": "run.1", "command": "pause", "reason": "operator"},
        }
        response = server.handle_message(json.dumps(good).encode("utf-8"))
        assert response.ok is True
        assert calls == [("run.1", "pause", "operator")]

        bad = dict(good)
        bad["request_id"] = "command.bad"
        bad["payload"] = {"run_id": "run.1", "command": "run_python", "reason": ""}
        response = server.handle_message(json.dumps(bad).encode("utf-8"))
        assert response.ok is False
        assert response.reason == CONTROL_INVALID_PAYLOAD
        assert calls == [("run.1", "pause", "operator")]
    finally:
        server.close()


def test_r2_shutdown_over_control_plane_is_acknowledged_then_canonically_stops_and_removes_endpoint(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        client = ResidentLocalControlClient(state_dir)
        response = client.request(CONTROL_SHUTDOWN, {"reason": "r2.orderly.test"})
        assert response["ok"] is True
        assert response["result"]["shutdown_requested"] is True
        stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        assert stopped["process_state"] == PROCESS_STOPPED
        assert stopped["host"]["state"] == "STOPPED"
        assert stopped["process_id"] == running["process_id"]
        assert process.wait(timeout=3) == EXIT_OK
        assert not (state_dir / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME).exists()
    finally:
        _shutdown_process(process, state_dir)


def test_r2_stale_endpoint_file_has_no_authority_after_process_exit(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        endpoint_path = state_dir / RESIDENT_LOCAL_CONTROL_ENDPOINT_FILENAME
        stale = _read_json(endpoint_path)
        client = ResidentLocalControlClient(state_dir)
        client.request(CONTROL_SHUTDOWN, {"reason": "r2.stale.endpoint.test"})
        wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        process.wait(timeout=3)
        assert not endpoint_path.exists()
        endpoint_path.write_text(json.dumps(stale), encoding="utf-8")
        try:
            client.request(CONTROL_HEALTH)
        except (ConnectionRefusedError, TimeoutError, OSError):
            pass
        else:
            raise AssertionError("stale endpoint metadata unexpectedly gained live control authority")
    finally:
        _shutdown_process(process, state_dir)



def test_r2_cli_health_uses_live_control_endpoint_without_creating_another_host(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "automation_studio.resident_local_control_cli",
                "--state-dir",
                str(state_dir),
                "health",
            ],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=8,
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["ok"] is True
        assert payload["result"]["process_id"] == running["process_id"]
        assert payload["result"]["host"]["host_id"] == running["host"]["host_id"]
    finally:
        _shutdown_process(process, state_dir)

def test_r2_control_source_has_no_runner_runtimeplan_input_shell_or_arbitrary_execution_authority() -> None:
    source_path = ROOT / "automation_studio" / "resident_local_control.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)

    forbidden_modules = {
        "automation_studio.runtime_plan.runner",
        "automation_studio.runtime_plan.contract",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.generic_input_product",
        "automation_studio.supervised_desktop_io",
        "subprocess",
    }
    assert imported_modules.isdisjoint(forbidden_modules)
    assert {"eval", "exec", "system", "popen", "run_canonical_product"}.isdisjoint(called_names)
    assert "Runner(" not in source
    assert "RuntimePlan(" not in source


def test_r2_cli_is_transport_only_and_does_not_import_resident_host_inbox_or_runner() -> None:
    source = (ROOT / "automation_studio" / "resident_local_control_cli.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = {
        str(node.module or "")
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert "automation_studio.resident_application_host" not in imported_modules
    assert "automation_studio.resident_request_inbox" not in imported_modules
    assert "automation_studio.runtime_plan.runner" not in imported_modules
    assert "subprocess" not in source
    assert "os.system" not in source
