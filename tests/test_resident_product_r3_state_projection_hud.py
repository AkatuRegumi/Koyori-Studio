from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_hud_presenter import offline_hud_view, present_resident_state
from automation_studio.resident_local_control import (
    CONTROL_HEALTH,
    CONTROL_STATE_PROJECTION,
    RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
    ResidentLocalControlClient,
    ResidentLocalControlServer,
)
from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
    EXIT_OK,
    PROCESS_STOPPED,
    wait_for_resident_running,
    wait_for_resident_stopped,
)
from automation_studio.resident_state_projection import (
    RESIDENT_STATE_PROJECTION_SCHEMA,
    STATE_IDLE,
    STATE_OBSERVING,
    STATE_PAUSED,
    STATE_QUARANTINED,
    STATE_RUNNING,
    STATE_SHUTTING_DOWN,
    STATE_THINKING,
    project_resident_state,
)

MODULE = "automation_studio.resident_product_process"


def _host(**changes):
    payload = {
        "host_id": "host.r3",
        "host_epoch": "epoch.r3",
        "process_id": 1234,
        "state": "IDLE",
        "accepting_submissions": True,
        "active_run_id": "",
        "run_thread_alive": False,
        "last_error": "",
        "canonical_safety": {
            "state": "SAFE",
            "quarantined": False,
            "reason": "",
            "unique_runner": True,
            "second_runner": False,
        },
        "resident_observation": {
            "configured_mode": "DISABLED",
            "effective_mode": "DISABLED",
            "observation_thread_alive": False,
            "observation_count": 0,
            "observation_generation": 0,
            "source_blueprint_path": "",
            "last_error": "",
            "direct_input_enabled": False,
        },
    }
    payload.update(changes)
    return payload


def _inbox(**changes):
    payload = {
        "history_count": 0,
        "processing_request": False,
        "request_queue_enabled": False,
        "runtime_plan_queue_enabled": False,
    }
    payload.update(changes)
    return payload


def _run(*, lifecycle="running", event="node_started", detail="", node_id="node.1"):
    return {
        "run_id": "run.r3",
        "source_blueprint_path": "C:/tmp/demo.blueprint_v2.json",
        "project_name": "R3 Demo",
        "lifecycle_state": lifecycle,
        "latest_events": [
            {
                "event": event,
                "phase": "runner",
                "state": lifecycle,
                "detail": detail,
                "node_id": node_id,
                "tick_index": 3,
            }
        ],
    }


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


def _shutdown_process(process: subprocess.Popen[str], state_dir: Path) -> None:
    if process.poll() is not None:
        return
    try:
        ResidentLocalControlClient(state_dir, timeout_s=1.0).request("shutdown", {"reason": "r3.test.cleanup"})
        wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        process.wait(timeout=3)
    except Exception:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def test_r3_idle_projection_is_deterministic_read_only_and_not_model_generated() -> None:
    first = project_resident_state(host_health=_host(), inbox_health=_inbox(), now_ms=100)
    second = project_resident_state(host_health=_host(), inbox_health=_inbox(), now_ms=200)
    assert first.state == STATE_IDLE
    assert first.why.code == "NO_ACTIVE_REQUEST_OR_RUN"
    assert first.intent.code == "AWAIT_TYPED_REQUEST"
    assert first.action.code == "IDLE_NO_EXECUTION"
    assert first.revision_signature == second.revision_signature
    payload = first.to_dict()
    assert payload["schema"] == RESIDENT_STATE_PROJECTION_SCHEMA
    assert payload["model_generated_explanation"] is False
    assert payload["projection_only"] is True
    assert payload["direct_runner_authority"] is False
    assert payload["direct_input_authority"] is False
    assert payload["runtime_plan_generation_authority"] is False
    assert payload["shell_authority"] is False


def test_r3_observing_projection_uses_environment_facts_and_keeps_input_false() -> None:
    observation = {
        "configured_mode": "LOW_FREQUENCY",
        "effective_mode": "LOW_FREQUENCY",
        "observation_thread_alive": True,
        "observation_count": 8,
        "observation_generation": 8,
        "active_observation_session_id": "obs.8",
        "source_blueprint_path": "C:/tmp/desktop_context.blueprint_v2.json",
        "last_error": "",
        "direct_input_enabled": False,
    }
    result = project_resident_state(
        host_health=_host(resident_observation=observation),
        inbox_health=_inbox(),
        now_ms=100,
    )
    assert result.state == STATE_OBSERVING
    assert result.why.code == "RESIDENT_OBSERVATION_ACTIVE"
    assert result.intent.code == "MAINTAIN_ENVIRONMENT_CONTEXT"
    assert result.action.code == "READ_ONLY_OBSERVATION"
    assert result.observation_count == 8
    assert result.action.facts["direct_input_enabled"] is False


def test_r3_request_materialization_projects_thinking_before_idle_or_observation() -> None:
    result = project_resident_state(
        host_health=_host(
            resident_observation={
                **_host()["resident_observation"],
                "configured_mode": "LOW_FREQUENCY",
                "effective_mode": "LOW_FREQUENCY",
                "observation_thread_alive": True,
            }
        ),
        inbox_health=_inbox(processing_request=True),
        now_ms=100,
    )
    assert result.state == STATE_THINKING
    assert result.why.code == "REQUEST_MATERIALIZATION_ACTIVE"
    assert result.intent.code == "MATERIALIZE_TYPED_REQUEST"


def test_r3_active_run_projects_request_intent_and_latest_canonical_action() -> None:
    host = _host(state="RUNNING", active_run_id="run.r3", run_thread_alive=True)
    recent = [
        {
            "request_id": "request.r3",
            "kind": "natural_language_goal",
            "run_id": "run.r3",
            "authored_blueprint_path": "C:/tmp/authored.blueprint_v2.json",
        }
    ]
    result = project_resident_state(
        host_health=host,
        inbox_health=_inbox(history_count=1),
        recent_submissions=recent,
        active_run=_run(event="dispatch_completed", detail="verified", node_id="node.target"),
        now_ms=100,
    )
    assert result.state == STATE_RUNNING
    assert result.active_request_id == "request.r3"
    assert result.active_request_kind == "natural_language_goal"
    assert result.intent.code == "COMPLETE_NATURAL_LANGUAGE_REQUEST"
    assert result.action.code == "LATEST_CANONICAL_RUN_FACT"
    assert result.action.facts["event"] == "dispatch_completed"
    assert result.action.facts["node_id"] == "node.target"


def test_r3_paused_and_quarantine_precedence_are_fail_closed() -> None:
    paused = project_resident_state(
        host_health=_host(state="RUNNING", active_run_id="run.r3", run_thread_alive=True),
        inbox_health=_inbox(),
        active_run=_run(lifecycle="paused", event="pause_wait"),
        now_ms=100,
    )
    assert paused.state == STATE_PAUSED
    assert paused.action.code == "WAITING_WHILE_PAUSED"

    quarantined = project_resident_state(
        host_health=_host(
            state="QUARANTINED",
            active_run_id="run.r3",
            canonical_safety={
                "state": "QUARANTINED",
                "quarantined": True,
                "reason": "TERMINAL_INPUT_RELEASE_UNCONFIRMED",
                "run_id": "run.r3",
            },
        ),
        inbox_health=_inbox(processing_request=True),
        active_run=_run(),
        now_ms=100,
    )
    assert quarantined.state == STATE_QUARANTINED
    assert quarantined.why.code == "CANONICAL_SAFETY_QUARANTINED"
    assert "TERMINAL_INPUT_RELEASE_UNCONFIRMED" in quarantined.why.detail
    assert quarantined.intent.code == "PRESERVE_SAFETY"


def test_r3_shutdown_projection_overrides_background_observation() -> None:
    result = project_resident_state(
        host_health=_host(
            state="SHUTTING_DOWN",
            resident_observation={
                **_host()["resident_observation"],
                "configured_mode": "LOW_FREQUENCY",
                "effective_mode": "LOW_FREQUENCY",
                "observation_thread_alive": True,
            },
        ),
        inbox_health=_inbox(),
        now_ms=100,
    )
    assert result.state == STATE_SHUTTING_DOWN
    assert result.intent.code == "ORDERLY_SHUTDOWN"


def test_r3_control_operation_projects_existing_host_and_inbox_without_mutation(tmp_path: Path) -> None:
    calls: list[str] = []

    class FakeHost:
        def health(self):
            calls.append("host.health")
            return SimpleNamespace(to_dict=lambda: _host())

        def snapshot(self, _run_id: str):
            calls.append("host.snapshot")
            raise AssertionError("idle projection must not request a run snapshot")

    class FakeInbox:
        def health(self):
            calls.append("inbox.health")
            return SimpleNamespace(to_dict=lambda: _inbox())

        def recent(self):
            calls.append("inbox.recent")
            return ()

    server = ResidentLocalControlServer(
        FakeHost(),  # type: ignore[arg-type]
        FakeInbox(),  # type: ignore[arg-type]
        state_dir=tmp_path,
        request_process_stop=lambda _reason: calls.append("stop"),
        started_at_ms=1,
        now_ms=lambda: 111,
    )
    endpoint = server.start()
    try:
        request = {
            "schema": RESIDENT_LOCAL_CONTROL_REQUEST_SCHEMA,
            "request_id": "r3.state",
            "token": endpoint.token,
            "operation": CONTROL_STATE_PROJECTION,
            "payload": {},
        }
        response = server.handle_message((json.dumps(request) + "\n").encode("utf-8"))
        assert response.ok is True
        assert response.result["state"] == STATE_IDLE
        assert calls == ["host.health", "inbox.health", "inbox.recent"]
    finally:
        server.close()


def test_r3_real_resident_ipc_state_projection_reuses_same_process_and_host(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        client = ResidentLocalControlClient(state_dir)
        health = client.request(CONTROL_HEALTH)
        state = client.request(CONTROL_STATE_PROJECTION)
        assert health["ok"] is True
        assert state["ok"] is True
        assert state["result"]["state"] == STATE_IDLE
        assert state["result"]["process_id"] == running["process_id"]
        assert state["result"]["host_id"] == running["host"]["host_id"]
        assert state["result"]["direct_runner_authority"] is False
        assert state["result"]["model_generated_explanation"] is False
    finally:
        _shutdown_process(process, state_dir)


def test_r3_cli_state_reads_live_projection_without_creating_second_host(tmp_path: Path) -> None:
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
                "state",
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
        assert payload["result"]["host_id"] == running["host"]["host_id"]
        second_health = ResidentLocalControlClient(state_dir).request(CONTROL_HEALTH)["result"]
        assert second_health["process_id"] == running["process_id"]
        assert second_health["host"]["host_id"] == running["host"]["host_id"]
    finally:
        _shutdown_process(process, state_dir)


def test_r3_hud_presenter_is_deterministic_localization_of_fact_codes_only() -> None:
    projection = project_resident_state(host_health=_host(), inbox_health=_inbox(), now_ms=1).to_dict()
    view = present_resident_state(projection)
    assert view.connected is True
    assert view.state == STATE_IDLE
    assert view.state_label == "待机"
    assert "当前没有" in view.why
    assert "等待" in view.intent
    assert "输入" in view.action
    offline = offline_hud_view()
    assert offline.connected is False
    assert offline.state == "OFFLINE"
    assert "未连接" in offline.state_label


def test_r3_hud_presenter_surfaces_manual_learning_without_semantic_authority() -> None:
    projection = project_resident_state(host_health=_host(), inbox_health=_inbox(), now_ms=1).to_dict()
    view = present_resident_state(
        projection,
        {
            "armed": True,
            "session_id": "desktop.manual.1",
            "mode": "manual_supervised",
            "state": "ACTIVE",
            "provenance": {"demonstration_intent": "open_panel"},
            "orchestration": {
                "human_demonstration_recording": {"active": True}
            },
        },
    )
    assert view.state == "LEARNING"
    assert view.state_label == "学习中"
    assert "手动学习" in view.why
    assert view.intent == "open_panel"
    assert "记录" in view.action
    assert "desktop.manual.1" in view.detail


def test_r3_hud_and_projection_sources_have_no_execution_or_freeform_model_authority() -> None:
    projection_path = ROOT / "automation_studio" / "resident_state_projection.py"
    hud_path = ROOT / "automation_studio" / "resident_status_hud.py"
    for source_path in (projection_path, hud_path):
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        called: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(str(node.module or ""))
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    called.add(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    called.add(node.func.attr)
        assert not any(name.startswith("automation_studio.runtime_plan.runner") for name in imported)
        assert not any(name.startswith("automation_studio.blueprint_runtime_product") for name in imported)
        assert not any(name.startswith("automation_studio.generic_input_product") for name in imported)
        assert "subprocess" not in imported
        assert "run_canonical_product" not in called
        assert "materialize_runtime_plan" not in called
        assert "Popen" not in called
        assert "system" not in called

    hud_source = hud_path.read_text(encoding="utf-8")
    assert "CONTROL_STATE_PROJECTION" in hud_source
    assert "CONTROL_LEARNING_STATUS" in hud_source
    assert '"refresh": False' in hud_source
    assert "close_button.clicked.connect(app.quit)" in hud_source
    assert "WindowTransparentForInput" in hud_source
    assert "CONTROL_RUN_COMMAND" not in hud_source
    assert "CONTROL_SUBMIT_SAVED_BLUEPRINT" not in hud_source
    assert "CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL" not in hud_source
    assert "model_generated" in projection_path.read_text(encoding="utf-8")


def test_r3_hud_launchers_are_read_only_surface_and_use_project_venv() -> None:
    background = (ROOT / "scripts" / "start_koyori_resident_hud_background.bat").read_text(encoding="utf-8")
    foreground = (ROOT / "scripts" / "start_koyori_resident_hud_keep_open.bat").read_text(encoding="utf-8")
    stop = (ROOT / "scripts" / "stop_koyori_resident_hud.bat").read_text(encoding="utf-8")
    for text in (background, foreground, stop):
        assert ".venv\\Scripts\\python" in text
        assert "runtime_plan" not in text.lower()
        assert "runner" not in text.lower()
    assert "resident_status_hud" in background
    assert "--request-stop" in stop
