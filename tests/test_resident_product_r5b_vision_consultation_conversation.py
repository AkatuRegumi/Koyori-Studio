from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_consultation import (
    CONSULTATION_BUSY,
    RESIDENT_CONSULTATION_CONTRACT,
    ResidentConsultationProviderHost,
    ResidentConsultationProviderRegistry,
    ResidentConsultationService,
)
from automation_studio.resident_local_control import (
    CONTROL_CONSULT,
    CONTROL_CONSULTATION_HEALTH,
    ResidentLocalControlServer,
)
from automation_studio.resident_state_projection import STATE_THINKING, project_resident_state
from automation_studio.resident_visual_context import encode_rgb_png


class _FakeHost:
    def health(self):
        return _Payload({"process_id": os.getpid(), "host_id": "host", "host_epoch": "epoch", "state": "IDLE", "active_run_id": "", "canonical_safety": {"state": "SAFE", "quarantined": False}, "resident_observation": {"configured_mode": "LOW_FREQUENCY", "effective_mode": "LOW_FREQUENCY", "observation_count": 3, "observation_thread_alive": True}})

    def snapshot(self, _run_id: str):
        return None


class _FakeInbox:
    def health(self):
        return _Payload({"processing_request": False, "request_queue_enabled": False, "history_count": 0})

    def recent(self):
        return []


class _Payload:
    def __init__(self, payload: Mapping[str, Any]):
        self.payload = dict(payload)
    def to_dict(self):
        return dict(self.payload)


class _FakeConsultServiceForControl:
    def health(self):
        return {"schema": "resident_consultation_service_v0_1", "active": False, "provider_id": "fake", "model_id": "vision"}
    def consult(self, **kwargs):
        return {"schema": "resident_consultation_response_v0_1", "ok": True, "reason": "CONSULTATION_OK", "answer": "我看到了测试画面。", "provider_id": kwargs.get("provider_id") or "fake", "model_id": kwargs.get("model_id") or "vision", "model_execution_authority": False}


class _FakeVisualService:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.visual_dir = state_dir / "visual_context"
        self.visual_dir.mkdir(parents=True, exist_ok=True)
        self.counter = 0

    def consultation_context(self, *, user_text: str, recent_limit: int, include_visual: bool, refresh_visual: bool):
        self.counter += 1
        png = encode_rgb_png(4, 3, bytes([20, 40, 60] * 12))
        path = self.visual_dir / f"resident.visual.fake{self.counter}.png"
        path.write_bytes(png)
        now = int(time.time() * 1000)
        artifact = {
            "artifact_id": f"resident.visual.fake{self.counter}",
            "path": str(path),
            "mime_type": "image/png",
            "width": 4,
            "height": 3,
            "byte_size": len(png),
            "sha256": hashlib.sha256(png).hexdigest(),
            "created_at_ms": now,
            "expires_at_ms": now + 60000,
            "ephemeral": True,
            "source_observation_session_id": "obs.fake",
            "source_frame_manifest": {"frame_id": self.counter, "backend_id": "fake", "content_size": [4, 3]},
        }
        current = {
            "resident": {"state": "OBSERVING", "why": {"code": "RESIDENT_OBSERVATION_ACTIVE"}, "intent": {"code": "MAINTAIN_ENVIRONMENT_CONTEXT"}, "action": {"code": "READ_ONLY_OBSERVATION"}},
            "environment": {"effective_mode": "LOW_FREQUENCY", "observation_count": self.counter},
            "scene": {"fresh": True, "frame_id": str(self.counter), "facts": {}, "entities": [], "ui": {}},
            "frame": {"frame_id": self.counter, "backend_id": "fake", "content_size": [4, 3]},
        }
        return {"user_text": user_text, "current": current, "recent": [current], "visual": {"artifact": artifact, "ok": True}, "model_invoked": False}


def _registry(worker: Path, *, model: str = "vision.fake", settings: Mapping[str, Any] | None = None) -> ResidentConsultationProviderRegistry:
    return ResidentConsultationProviderRegistry.from_dict({
        "schema": "resident_consultation_provider_registry_v0_1",
        "default": {"provider_id": "test.local", "model_id": model},
        "providers": [{
            "provider_id": "test.local",
            "model_id": model,
            "worker_argv": [sys.executable, str(worker)],
            "settings": dict(settings or {}),
            "env_allowlist": [],
            "working_directory": str(ROOT),
            "termination_grace_ms": 50,
            "max_output_bytes": 1048576,
        }],
    })


def _worker(path: Path, *, sleep_s: float = 0.0) -> Path:
    code = f'''import json, sys, time\nenv=json.loads(sys.stdin.buffer.read().decode("utf-8"))\ntime.sleep({sleep_s})\nreq=env["request"]\nart=env["visual_artifact"]\nassert env["authority"]["direct_execution"] is False\nassert art["mime_type"]=="image/png"\nout={{"schema":"resident_consultation_provider_result_v0_1","ok":True,"provider_id":env["provider_id"],"model_id":env["model_id"],"request_id":req["request_id"],"answer":"fake vision answer","observations":["fake observation"],"uncertainty":"","needs_clarification":False,"finish_reason":"stop","tool_call_count":0,"direct_execution":False,"side_effect_performed":False,"error_code":"","detail":""}}\nsys.stdout.write(json.dumps(out,ensure_ascii=False))\n'''
    path.write_text(code, encoding="utf-8")
    return path


def _host(tmp_path: Path, worker: Path) -> ResidentConsultationProviderHost:
    return ResidentConsultationProviderHost(_registry(worker), project_root=ROOT, state_dir=tmp_path / "resident", registry_path=str(tmp_path / "registry.json"))


def _run_cli(state_dir: Path, *args: str, timeout: int = 15) -> dict[str, Any]:
    completed = subprocess.run([sys.executable, "-m", "automation_studio.resident_local_control_cli", "--state-dir", str(state_dir), *args], cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    assert completed.returncode == 0, f"stdout={completed.stdout}\nstderr={completed.stderr}"
    return json.loads(completed.stdout)


def test_r5b_provider_host_exact_registry_identity_and_advisory_result(tmp_path: Path) -> None:
    worker = _worker(tmp_path / "worker.py")
    state_dir = tmp_path / "resident"
    service = ResidentConsultationService(_FakeVisualService(state_dir), _host(tmp_path, worker))
    result = service.consult(user_text="你看看现在这个", locale="zh-CN")
    assert result["ok"] is True
    assert result["answer"] == "fake vision answer"
    assert result["provider_id"] == "test.local"
    assert result["model_id"] == "vision.fake"
    assert result["direct_input_authority"] is False
    assert result["direct_runner_authority"] is False
    assert result["model_execution_authority"] is False
    assert result["visual_artifact_id"].startswith("resident.visual.fake")
    health = service.health()
    assert health["hidden_queue"] is False
    assert health["provider_host"]["active_worker_count"] == 0


def test_r5b_rejects_unregistered_provider_identity(tmp_path: Path) -> None:
    worker = _worker(tmp_path / "worker.py")
    service = ResidentConsultationService(_FakeVisualService(tmp_path / "resident"), _host(tmp_path, worker))
    try:
        service.consult(user_text="hello", provider_id="unknown", model_id="unknown", timeout_ms=2000)
    except RuntimeError as exc:
        assert "CONSULTATION_PROVIDER_UNAVAILABLE" in str(exc)
    else:
        raise AssertionError("unregistered provider identity was admitted")


def test_r5b_single_consultation_no_hidden_queue(tmp_path: Path) -> None:
    worker = _worker(tmp_path / "slow.py", sleep_s=1.2)
    service = ResidentConsultationService(_FakeVisualService(tmp_path / "resident"), _host(tmp_path, worker))
    outcome: list[Any] = []
    thread = threading.Thread(target=lambda: outcome.append(service.consult(user_text="看看屏幕 first", timeout_ms=5000)))
    thread.start()
    deadline = time.monotonic() + 2.0
    while not service.health()["active"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.health()["active"] is True
    try:
        service.consult(user_text="看看屏幕 second", timeout_ms=5000)
    except RuntimeError as exc:
        assert CONSULTATION_BUSY in str(exc)
    else:
        raise AssertionError("second consultation should fail closed instead of queueing")
    thread.join(timeout=4)
    assert outcome and outcome[0]["ok"] is True


def test_r5b_state_projection_shows_bounded_consultation_as_thinking() -> None:
    result = project_resident_state(
        host_health={"process_id": 1, "host_id": "h", "host_epoch": "e", "state": "IDLE", "active_run_id": "", "canonical_safety": {"state": "SAFE", "quarantined": False}, "resident_observation": {"effective_mode": "LOW_FREQUENCY", "observation_thread_alive": True, "observation_count": 5}},
        inbox_health={"processing_request": False, "request_queue_enabled": False},
        consultation_health={"active": True, "active_request_id": "resident.consult.1", "active_user_text": "你看看现在这个", "stage": "WAITING_FOR_PROVIDER", "provider_id": "test.local", "model_id": "vision.fake"},
        now_ms=100,
    ).to_dict()
    assert result["state"] == STATE_THINKING
    assert result["why"]["code"] == "USER_CONSULTATION_ACTIVE"
    assert result["intent"]["code"] == "ANSWER_FROM_FRESH_CONTEXT"
    assert result["action"]["code"] == "WAITING_FOR_PROVIDER"
    assert result["model_generated_explanation"] is False


def test_r5b_cli_routes_consult_and_health_over_existing_control(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    server = ResidentLocalControlServer(_FakeHost(), _FakeInbox(), state_dir=state_dir, request_process_stop=lambda _r: None, started_at_ms=1, consultation_service=_FakeConsultServiceForControl())
    server.start()
    try:
        health = _run_cli(state_dir, "consult-health")
        assert health["operation"] == CONTROL_CONSULTATION_HEALTH
        consult = _run_cli(state_dir, "consult", "你看看现在这个", "--timeout-ms", "2000")
        assert consult["operation"] == CONTROL_CONSULT
        assert consult["result"]["answer"] == "我看到了测试画面。"
        assert consult["result"]["model_execution_authority"] is False
    finally:
        server.close()


def test_r5b_default_registry_is_local_ollama_gemma3_and_has_no_api_key() -> None:
    payload = json.loads((ROOT / "config" / "resident_consultation_provider_registry.json").read_text(encoding="utf-8"))
    registry = ResidentConsultationProviderRegistry.from_dict(payload)
    assert registry.default_provider_id == "ollama.local"
    assert registry.default_model_id == "gemma3:12b"
    spec = registry.specs[0]
    assert spec.settings["api_base_url"] == "http://127.0.0.1:11434"
    text = json.dumps(payload, ensure_ascii=False).lower()
    assert "api_key" not in text
    assert "openai" not in text


def test_r5b_ollama_worker_exposes_no_tools_or_execution_protocol() -> None:
    source = (ROOT / "provider_workers" / "ollama_resident_consultation_worker.py").read_text(encoding="utf-8")
    assert '"images": [image_b64]' in source
    assert '"tool_call_count": 0' in source
    assert '"direct_execution": False' in source
    assert '"side_effect_performed": False' in source
    assert "subprocess" not in source
    assert "os.system" not in source


def test_r5b_conversation_surface_uses_only_consult_control_and_process_local_history() -> None:
    source = (ROOT / "automation_studio" / "resident_conversation_window.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
    joined = "\n".join(imports)
    assert "runtime_plan.runner" not in joined
    assert "input_service" not in joined
    assert "subprocess" not in joined
    assert "CONTROL_CONSULT" in source
    assert "CONTROL_RUN_COMMAND" not in source
    assert "CONTROL_SUBMIT_NATURAL_LANGUAGE_GOAL" not in source
    assert '"conversation_history_durable": False' in source


def test_r5b_product_process_wires_consultation_service_without_second_runner() -> None:
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "ResidentConsultationProviderHost.create_default(" in source
    assert "ResidentConsultationService(" in source
    assert "consultation_service=self._consultation_service" in source
    assert "vision_consultation_boundary_materialized" in source
    assert "self._consultation_service.close(timeout_s=remaining())" in source
    assert "runtime_plan.runner" not in source


def test_r5b_contract_declares_advisory_only_no_execution() -> None:
    assert "no_execution" in RESIDENT_CONSULTATION_CONTRACT
    assert "no_runner" in RESIDENT_CONSULTATION_CONTRACT
    assert "no_runtimeplan" in RESIDENT_CONSULTATION_CONTRACT
    assert "no_input" in RESIDENT_CONSULTATION_CONTRACT
    assert "no_shell" in RESIDENT_CONSULTATION_CONTRACT
    assert "no_hidden_queue" in RESIDENT_CONSULTATION_CONTRACT


def test_r5b_provider_timeout_is_bounded_and_leaves_zero_worker_residue(tmp_path: Path) -> None:
    worker = _worker(tmp_path / "timeout.py", sleep_s=2.0)
    service = ResidentConsultationService(_FakeVisualService(tmp_path / "resident"), _host(tmp_path, worker))
    started = time.monotonic()
    try:
        service.consult(user_text="timeout please", timeout_ms=1000)
    except TimeoutError as exc:
        assert "CONSULTATION_PROVIDER_TIMEOUT" in str(exc)
    else:
        raise AssertionError("timeout provider unexpectedly completed")
    assert time.monotonic() - started < 2.0
    health = service.health()
    assert health["active"] is False
    assert health["provider_host"]["active_worker_count"] == 0
    assert health["provider_host"]["timeout_count"] == 1


def test_r5b_provider_result_with_tool_authority_is_rejected(tmp_path: Path) -> None:
    worker = tmp_path / "bad_worker.py"
    worker.write_text(
        'import json,sys\n'
        'e=json.loads(sys.stdin.buffer.read().decode("utf-8"));r=e["request"]\n'
        'o={"schema":"resident_consultation_provider_result_v0_1","ok":True,"provider_id":e["provider_id"],"model_id":e["model_id"],"request_id":r["request_id"],"answer":"bad","observations":[],"uncertainty":"","needs_clarification":False,"finish_reason":"stop","tool_call_count":1,"direct_execution":False,"side_effect_performed":False,"error_code":"","detail":""}\n'
        'sys.stdout.write(json.dumps(o))\n',
        encoding="utf-8",
    )
    service = ResidentConsultationService(_FakeVisualService(tmp_path / "resident"), _host(tmp_path, worker))
    try:
        service.consult(user_text="reject tools", timeout_ms=2000)
    except ValueError as exc:
        assert "AUTHORITY_VIOLATION" in str(exc)
    else:
        raise AssertionError("tool-bearing provider result was admitted")
