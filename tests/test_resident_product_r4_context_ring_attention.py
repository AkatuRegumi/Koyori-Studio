from __future__ import annotations

import ast
import json
from pathlib import Path
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_context_ring import (
    RESIDENT_CONTEXT_RING_SCHEMA,
    ResidentContextRing,
    ResidentContextSample,
    ResidentContextService,
)
from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.resident_local_control import (
    CONTROL_ATTENTION_BEGIN,
    CONTROL_ATTENTION_END,
    CONTROL_CONTEXT_CURRENT,
    CONTROL_CONTEXT_RECENT,
    CONTROL_SHUTDOWN,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, wait_for_resident_running, wait_for_resident_stopped
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan


CONTEXT_BLUEPRINT = ROOT / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
MODULE = "automation_studio.resident_product_process"


class _Payload:
    def __init__(self, payload: Mapping[str, Any]):
        self.payload = dict(payload)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.payload)


class _FakeInbox:
    def __init__(self) -> None:
        self.items: list[Any] = []

    def health(self) -> _Payload:
        return _Payload({"processing_request": False, "history_count": len(self.items), "request_queue_enabled": False, "runtime_plan_queue_enabled": False})

    def recent(self):
        return tuple(self.items)


class _FakeHost:
    def __init__(self) -> None:
        self.observation_count = 0
        self.observe_calls = 0
        self.last_observation: dict[str, Any] = {}

    def health(self) -> _Payload:
        return _Payload({
            "host_id": "host.r4",
            "host_epoch": "epoch.r4",
            "process_id": 44,
            "state": "IDLE",
            "accepting_submissions": True,
            "active_run_id": "",
            "run_thread_alive": False,
            "last_error": "",
            "canonical_safety": {"state": "SAFE", "quarantined": False, "unique_runner": True, "second_runner": False},
            "resident_observation": self.environment_snapshot().to_dict(),
        })

    def environment_snapshot(self) -> _Payload:
        return _Payload({
            "configured_mode": "LOW_FREQUENCY",
            "effective_mode": "LOW_FREQUENCY",
            "source_blueprint_path": str(CONTEXT_BLUEPRINT),
            "low_frequency_interval_ms": 1000,
            "active_task": False,
            "observation_thread_alive": True,
            "active_observation_session_id": "obs.r4",
            "observation_generation": self.observation_count,
            "observation_count": self.observation_count,
            "last_observation": dict(self.last_observation),
            "last_error": "",
            "closed": False,
            "direct_input_enabled": False,
            "runner_enabled": False,
            "runtime_resume_enabled": False,
            "durable_live_capture_state": False,
        })

    def observe_environment_once(self) -> _Payload:
        self.observe_calls += 1
        self.observation_count += 1
        self.last_observation = {
            "schema_version": "scene_state_v0_1",
            "frame_id": str(self.observation_count),
            "fresh": True,
            "coordinate_space": "screen",
            "perception": {
                "observation_mode": "frame_probe_only",
                "frame_manifest": {
                    "frame_id": str(self.observation_count),
                    "width": 1920,
                    "height": 1080,
                    "coordinate_space": "screen",
                    "frame_age_ms": 0.2,
                },
            },
        }
        return _Payload({"ok": True, "reason": "OBSERVATION_LOW_FREQUENCY_RUNNING", "scene_state": dict(self.last_observation)})

    def snapshot(self, _run_id: str):
        return None


class _FakeMssProvider:
    def capture_frame(self, *, region=None, frame_id=1):
        width, height = 8, 6
        bgra = bytes([0, 32, 255, 255] * width * height)
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bgra,
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            timestamp="2026-08-09T00:00:00.000+00:00",
            source="r4_fake_mss",
            provider_id="screen_mss_headless",
            coordinate_space="screen",
            region=(0, 0, width, height),
            metadata={},
        )
        return SimpleNamespace(ok=True, frame=frame, error="", import_error="")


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


def _cleanup_process(process: subprocess.Popen[str], state_dir: Path) -> None:
    if process.poll() is not None:
        return
    try:
        ResidentLocalControlClient(state_dir, timeout_s=1.0).request(CONTROL_SHUTDOWN, {"reason": "r4.test.cleanup"})
        wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        process.wait(timeout=3)
    except Exception:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def test_r4_context_blueprint_is_normal_saved_blueprint_and_compiles_frame_probe_virtual_desktop() -> None:
    project = load_blueprint_v2(CONTEXT_BLUEPRINT)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry(), source_path=CONTEXT_BLUEPRINT)
    scene_nodes = [node for node in plan.nodes if node.op == "scene_state_source"]
    assert len(scene_nodes) == 1
    params = dict(scene_nodes[0].params)
    assert params["compiled_capture_source"]["source_kind"] == "virtual_desktop"
    assert params["compiled_capture_source"]["coordinate_space"] == "screen"
    assert params["compiled_capture_transport"]["provider_id"] == "mss_virtual_desktop"
    assert params["perception_profile"]["observation_mode"] == "frame_probe_only"
    assert params["perception_profile"]["observers"] == []


def test_r4_context_blueprint_materializes_through_existing_phase15e_capture_boundary_without_real_display() -> None:
    context = ResidentEnvironmentContext(mss_capture_provider=_FakeMssProvider())
    context.configure(mode=OBSERVATION_MODE_ON_DEMAND, source_blueprint_path=CONTEXT_BLUEPRINT)
    result = context.observe_once()
    assert result.ok is True, result.to_dict()
    assert result.scene_state["fresh"] is True
    assert result.scene_state["coordinate_space"] == "screen"
    manifest = result.scene_state["perception"]["frame_manifest"]
    assert manifest["content_size"] == [8, 6]
    assert manifest["capture_region"] == [0, 0, 8, 6]
    assert result.session_summary["real_input"] is False
    assert result.session_summary["provider_business_orchestration"] is False
    context.close()


def test_r4_context_ring_is_bounded_detached_and_deduplicates_same_fact_revision() -> None:
    now = [1000]
    ring = ResidentContextRing(max_samples=2, retention_ms=100, now_ms=lambda: now[0])
    first = ResidentContextSample("a", 1000, {"state": "IDLE"}, {}, {}, signature="same")
    second = ResidentContextSample("b", 1001, {"state": "IDLE"}, {}, {}, signature="same")
    assert ring.append(first).sample_id == "a"
    assert ring.append(second).sample_id == "a"
    assert ring.summary()["sample_count"] == 1
    ring.append(ResidentContextSample("c", 1010, {"state": "OBSERVING"}, {}, {}, signature="c"))
    ring.append(ResidentContextSample("d", 1020, {"state": "RUNNING"}, {}, {}, signature="d"))
    assert [item.sample_id for item in ring.recent(limit=10)] == ["c", "d"]
    payload = ring.latest().to_dict()
    assert payload["raw_pixel_payload_persisted"] is False
    assert payload["framelease_persisted"] is False
    assert payload["runtime_plan_persisted"] is False
    assert payload["runner_persisted"] is False
    assert payload["input_ownership_persisted"] is False


def test_r4_context_service_samples_existing_environment_only_and_attention_refresh_uses_same_host_api() -> None:
    host = _FakeHost()
    inbox = _FakeInbox()
    service = ResidentContextService(host, inbox, sample_interval_ms=10000)
    service.start()
    assert service.health()["second_capture_producer"] is False
    initial = service.current(refresh_observation=False)
    assert initial["schema"] == RESIDENT_CONTEXT_RING_SCHEMA
    assert host.observe_calls == 0

    attention = service.begin_attention(reason="user asked to inspect current screen", focus="current desktop", duration_ms=5000)
    assert attention.active is True
    assert host.observe_calls == 1
    current = service.current(refresh_observation=False)
    sample = current["sample"]
    assert sample["observation"]["frame_id"] == "1"
    assert sample["attention_session"]["session_id"] == attention.session_id
    assert sample["raw_pixel_payload_persisted"] is False
    ended = service.end_attention(reason="done")
    assert ended is not None and ended.active is False
    service.close()


def test_r4_real_resident_exposes_context_and_attention_over_same_authenticated_control_plane(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
        current = client.request(CONTROL_CONTEXT_CURRENT, {"refresh_observation": False})
        assert current["ok"] is True
        assert current["result"]["sample"]["projection"]["process_id"] == running["process_id"]
        assert current["result"]["second_capture_producer"] is False
        assert current["result"]["raw_pixel_payload_persisted"] is False

        begin = client.request(CONTROL_ATTENTION_BEGIN, {"reason": "r4 real IPC", "focus": "desktop", "duration_ms": 5000})
        assert begin["ok"] is True
        session_id = begin["result"]["session"]["session_id"]
        assert session_id.startswith("resident.attention.")
        recent = client.request(CONTROL_CONTEXT_RECENT, {"limit": 10, "since_ms": 0})
        assert recent["ok"] is True
        assert recent["result"]["ring"]["sample_count"] >= 1
        assert recent["result"]["attention"]["session_id"] == session_id
        end = client.request(CONTROL_ATTENTION_END, {"reason": "r4 test done"})
        assert end["ok"] is True and end["result"]["ended"] is True
    finally:
        _cleanup_process(process, state_dir)


def test_r4_start_launchers_enable_formal_low_frequency_desktop_context_by_default() -> None:
    for name in ("start_koyori_resident_background.bat", "start_koyori_resident_keep_open.bat"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "--observation-mode LOW_FREQUENCY" in text
        assert "koyori_resident_virtual_desktop_context.blueprint_v2.json" in text
        assert "--observation-interval-ms 1000" in text
        assert ".venv\\Scripts\\python" in text


def test_r4_local_control_source_has_no_runner_runtimeplan_input_or_shell_imports() -> None:
    for name in ("resident_context_ring.py", "resident_local_control.py", "resident_product_process.py"):
        tree = ast.parse((ROOT / "automation_studio" / name).read_text(encoding="utf-8"))
        imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
        joined = "\n".join(imports)
        assert "runtime_plan.runner" not in joined
        assert "input_service" not in joined
        assert "subprocess" not in joined if name == "resident_context_ring.py" else True


def test_r4_context_contract_explicitly_refuses_raw_pixel_and_live_execution_persistence() -> None:
    source = (ROOT / "automation_studio" / "resident_context_ring.py").read_text(encoding="utf-8")
    for token in (
        "raw_pixel_payload_persisted",
        "live_capture_state_persisted",
        "framelease_persisted",
        "runtime_plan_persisted",
        "runner_persisted",
        "input_ownership_persisted",
        "second_capture_producer",
    ):
        assert token in source


def _run_ctl_cli(state_dir: Path, *args: str) -> dict[str, Any]:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "automation_studio.resident_local_control_cli",
            "--state-dir",
            str(state_dir),
            *args,
        ],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 0, f"stdout={completed.stdout}\nstderr={completed.stderr}"
    payload = json.loads(completed.stdout)
    assert payload["ok"] is True, payload
    return payload


def test_r4_cli_routes_context_attention_and_configure_observation_to_typed_control_operations(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    process = _start_process(state_dir)
    try:
        wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)

        current = _run_ctl_cli(state_dir, "context")
        assert current["operation"] == CONTROL_CONTEXT_CURRENT

        recent = _run_ctl_cli(state_dir, "context-recent", "--limit", "5")
        assert recent["operation"] == CONTROL_CONTEXT_RECENT

        attention = _run_ctl_cli(state_dir, "attention", "r4 cli route", "--focus", "desktop", "--duration-ms", "5000")
        assert attention["operation"] == CONTROL_ATTENTION_BEGIN

        attention_end = _run_ctl_cli(state_dir, "attention-end", "--reason", "r4 cli route done")
        assert attention_end["operation"] == CONTROL_ATTENTION_END

        configured = _run_ctl_cli(state_dir, "configure-observation", "DISABLED")
        assert configured["operation"] == "configure_observation"
    finally:
        _cleanup_process(process, state_dir)
