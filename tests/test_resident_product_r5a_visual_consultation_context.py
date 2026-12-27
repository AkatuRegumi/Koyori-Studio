from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_LOW_FREQUENCY,
    ResidentEnvironmentContext,
)
from automation_studio.resident_local_control import (
    CONTROL_CONSULTATION_CONTEXT,
    CONTROL_VISUAL_CURRENT,
    ResidentLocalControlServer,
)
from automation_studio.resident_product_process import (
    RESIDENT_AUXILIARY_SHUTDOWN_TIMEOUT_S,
    ResidentProductProcess,
)
from automation_studio.resident_visual_context import (
    RESIDENT_CONSULTATION_CONTEXT_SCHEMA,
    RESIDENT_VISUAL_CONTEXT_SCHEMA,
    ResidentVisualArtifactStore,
    ResidentVisualContextService,
    encode_rgb_png,
    project_context_sample_for_consultation,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot

CONTEXT_BLUEPRINT = ROOT / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"


class _Payload:
    def __init__(self, payload: Mapping[str, Any]):
        self.payload = dict(payload)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.payload)


class _CountingMssProvider:
    def __init__(self) -> None:
        self.capture_count = 0

    def capture_frame(self, *, region=None, frame_id=1):
        self.capture_count += 1
        width, height = 8, 6
        # BGRA red-ish source. Existing capture product converts this to RGB.
        bgra = bytes([0, 32, 255, 255] * width * height)
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bgra,
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            timestamp="2026-08-09T00:00:00.000+00:00",
            source="r5a_fake_mss",
            provider_id="screen_mss_headless",
            coordinate_space="screen",
            region=(0, 0, width, height),
            metadata={},
        )
        return SimpleNamespace(ok=True, frame=frame, error="", import_error="")


class _Detached:
    def __init__(self, payload: bytes, manifest: Mapping[str, Any], *, ok: bool = True, reason: str = "VISUAL_FRAME_OK") -> None:
        self.payload = payload
        self.frame_manifest = dict(manifest)
        self.ok = ok
        self.reason = reason
        self.observation_session_id = "obs.r5a"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "observation_session_id": self.observation_session_id,
            "frame_manifest": dict(self.frame_manifest),
            "payload_byte_size": len(self.payload),
            "payload_exposed_in_mapping": False,
            "second_capture_producer": False,
            "framelease_escaped": False,
        }


class _FakeContextService:
    def __init__(self) -> None:
        self.sample = {
            "sample_id": "resident.context.r5a",
            "sampled_at_ms": 1234,
            "projection": {
                "state": "OBSERVING",
                "canonical_safety_state": "SAFE",
                "quarantined": False,
                "observation_mode": "LOW_FREQUENCY",
                "why": {"code": "RESIDENT_OBSERVATION_ACTIVE", "summary": "observing", "source": "environment", "model_generated": False},
                "intent": {"code": "MAINTAIN_ENVIRONMENT_CONTEXT", "summary": "maintain context", "source": "environment", "model_generated": False},
                "action": {"code": "READ_ONLY_OBSERVATION", "summary": "observe", "source": "environment", "model_generated": False},
            },
            "environment": {
                "configured_mode": "LOW_FREQUENCY",
                "effective_mode": "LOW_FREQUENCY",
                "observation_generation": 1,
                "observation_count": 9,
                "observation_thread_alive": True,
                "last_error": "",
            },
            "observation": {
                "frame_id": "9",
                "fresh": True,
                "observed_at_ms": 1200,
                "expires_at_ms": 6200,
                "coordinate_space": "screen",
                "facts": {"window": {"title": "Example"}},
                "measurements": {},
                "entities": [],
                "ui": {"menu_open": False},
                "navigation": {},
                "perception": {
                    "frame_manifest": {
                        "frame_id": 9,
                        "backend_id": "mss_virtual_desktop",
                        "content_size": [8, 6],
                        "capture_region": [0, 0, 8, 6],
                        "pixel_format": "RGB",
                        "byte_size": 144,
                        "frame_age_ms": 8.0,
                        "metadata": {"huge": "must not be projected"},
                    }
                },
            },
            "attention_session": {"session_id": "resident.attention.r5a", "active": True, "reason": "看看", "focus": "desktop", "expires_at_ms": 9999},
        }

    def current(self, *, refresh_observation: bool = False):
        return {"sample": dict(self.sample)}

    def recent(self, *, limit: int = 6, since_ms: int = 0):
        return {"samples": [dict(self.sample)]}


class _FakeVisualHost:
    def __init__(self) -> None:
        self.calls = 0

    def detach_environment_visual_frame(self, *, refresh_observation: bool = True):
        self.calls += 1
        width, height = 8, 6
        payload = bytes([255, 32, 0] * width * height)
        return _Detached(
            payload,
            {
                "frame_id": self.calls,
                "backend_id": "mss_virtual_desktop",
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "materialization_id": "resident:r5a",
                "coordinate_space": "screen",
                "capture_region": [0, 0, width, height],
                "content_size": [width, height],
                "pixel_format": "RGB",
                "byte_size": len(payload),
                "frame_age_ms": 1.0,
            },
        )


class _FakeHostForControl:
    pass


class _FakeInboxForControl:
    pass


class _FakeVisualServiceForControl:
    def health(self):
        return {"schema": RESIDENT_VISUAL_CONTEXT_SCHEMA, "model_invoked": False}

    def materialize_current(self, *, refresh_observation: bool = True):
        return {
            "schema": RESIDENT_VISUAL_CONTEXT_SCHEMA,
            "ok": True,
            "reason": "VISUAL_CONTEXT_OK",
            "artifact": {"artifact_id": "resident.visual.cli", "path": "fake.png", "mime_type": "image/png"},
            "second_capture_producer": False,
            "model_invoked": False,
        }

    def consultation_context(self, *, user_text: str = "", recent_limit: int = 6, include_visual: bool = True, refresh_visual: bool = True):
        return {
            "schema": RESIDENT_CONSULTATION_CONTEXT_SCHEMA,
            "user_text": user_text,
            "provider_ready": True,
            "visual": {"ok": True, "artifact": {}},
            "model_invoked": False,
            "model_authority": False,
            "second_capture_producer": False,
        }


def _wait_until(predicate, timeout_s: float = 2.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("timeout")


def _run_ctl_cli(state_dir: Path, *args: str) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, "-m", "automation_studio.resident_local_control_cli", "--state-dir", str(state_dir), *args],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 0, f"stdout={completed.stdout}\nstderr={completed.stderr}"
    return json.loads(completed.stdout)


def test_r5a_stdlib_png_encoder_emits_valid_rgb_png_header_and_dimensions() -> None:
    width, height = 3, 2
    png = encode_rgb_png(width, height, bytes([255, 0, 0] * width * height))
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert png[12:16] == b"IHDR"
    decoded_width, decoded_height = struct.unpack(">II", png[16:24])
    assert (decoded_width, decoded_height) == (width, height)
    assert b"IEND" in png


def test_r5a_environment_detaches_rgb_from_existing_low_frequency_session_and_releases_lease() -> None:
    provider = _CountingMssProvider()
    context = ResidentEnvironmentContext(mss_capture_provider=provider)
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=CONTEXT_BLUEPRINT,
        low_frequency_interval_ms=1000,
    )
    try:
        _wait_until(lambda: context.snapshot().observation_count >= 1)
        before = provider.capture_count
        result = context.detach_visual_frame(refresh_observation=True)
        assert result.ok is True, result.to_dict()
        assert result.reason == "VISUAL_FRAME_OK"
        assert result.frame_manifest["pixel_format"] == "RGB"
        assert result.frame_manifest["content_size"] == [8, 6]
        assert len(result.payload) == 8 * 6 * 3
        assert provider.capture_count == before + 1
        assert result.to_dict()["framelease_escaped"] is False
        assert result.to_dict()["second_capture_producer"] is False
        # The product capture session should have balanced consumer leases after detachment.
        runtime = context._session
        capture_session = runtime.scene_source.capture_session
        summary = capture_session.summary()
        assert summary["active_lease_count"] == 0
        assert summary["retained_lease_record_count"] == 0
        assert summary["retained_lease_payload_bytes"] == 0
        assert summary["lease_acquire_count"] == summary["lease_release_count"]
    finally:
        context.close()


def test_r5a_environment_atomically_pairs_fresh_scene_and_detached_frame_identity() -> None:
    provider = _CountingMssProvider()
    context = ResidentEnvironmentContext(mss_capture_provider=provider)
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=CONTEXT_BLUEPRINT,
        low_frequency_interval_ms=250,
    )
    try:
        _wait_until(lambda: context.snapshot().observation_count >= 1)
        observation, detached = context.observe_fresh_with_detached_visual_frame()
        assert observation.ok is True, observation.to_dict()
        assert detached.ok is True, detached.to_dict()
        scene_manifest = observation.scene_state["perception"]["frame_manifest"]
        assert str(observation.scene_state["frame_id"]) == str(detached.frame_manifest["frame_id"])
        for key in (
            "materialization_id",
            "source_generation",
            "backend_generation",
            "device_generation",
            "window_generation",
            "coordinate_space",
        ):
            assert str(scene_manifest[key]) == str(detached.frame_manifest[key])
        assert observation.session_summary["paired_detached_visual_requested"] is True
        assert observation.session_summary["second_capture_producer"] is False
        assert detached.to_dict()["framelease_escaped"] is False
    finally:
        context.close()


def test_r5a_artifact_store_is_ephemeral_bounded_and_never_returns_raw_pixels(tmp_path: Path) -> None:
    width, height = 4, 3
    raw = bytes([1, 2, 3] * width * height)
    frame = _Detached(raw, {"content_size": [width, height], "pixel_format": "RGB", "frame_id": 1})
    store = ResidentVisualArtifactStore(tmp_path / "visual", max_count=2, retention_ms=60_000)
    first = store.create(frame)
    second = store.create(frame)
    third = store.create(frame)
    summary = store.summary()
    assert summary["artifact_count"] == 2
    assert not Path(first.path).exists()
    assert Path(second.path).exists() and Path(third.path).exists()
    payload = third.to_dict()
    assert payload["raw_pixel_payload_in_control_response"] is False
    assert payload["framelease_persisted"] is False
    assert payload["durable_memory"] is False
    assert payload["ephemeral"] is True
    store.close()
    assert not Path(second.path).exists() and not Path(third.path).exists()


def test_r5a_visual_service_builds_bounded_consultation_projection_and_artifact(tmp_path: Path) -> None:
    host = _FakeVisualHost()
    context = _FakeContextService()
    service = ResidentVisualContextService(host, context, state_dir=tmp_path)
    try:
        result = service.consultation_context(user_text="你看看现在这个", recent_limit=6, include_visual=True)
        assert result["schema"] == RESIDENT_CONSULTATION_CONTEXT_SCHEMA
        assert result["provider_ready"] is True
        assert result["model_invoked"] is False
        assert result["model_authority"] is False
        assert result["second_capture_producer"] is False
        assert result["visual"]["ok"] is True
        artifact = result["visual"]["artifact"]
        assert Path(artifact["path"]).exists()
        assert artifact["mime_type"] == "image/png"
        assert artifact["raw_pixel_payload_in_control_response"] is False
        current = result["current"]
        assert current["resident"]["state"] == "OBSERVING"
        assert current["frame"]["content_size"] == [8, 6]
        assert "metadata" not in current["frame"]
        assert current["raw_pixel_payload_in_projection"] is False
        assert len(json.dumps(result, ensure_ascii=False).encode("utf-8")) < 128_000
    finally:
        service.close()


def test_r5a_projection_bounds_scene_and_excludes_full_frame_metadata() -> None:
    context = _FakeContextService()
    projected = project_context_sample_for_consultation(context.sample)
    assert projected["scene"]["fresh"] is True
    assert projected["frame"]["backend_id"] == "mss_virtual_desktop"
    assert "metadata" not in projected["frame"]
    assert projected["raw_pixel_payload_in_projection"] is False
    assert projected["resident"]["why"]["model_generated"] is False


def test_r5a_cli_routes_visual_and_consultation_over_existing_authenticated_control(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    server = ResidentLocalControlServer(
        _FakeHostForControl(),
        _FakeInboxForControl(),
        state_dir=state_dir,
        request_process_stop=lambda _reason: None,
        started_at_ms=123,
        visual_context_service=_FakeVisualServiceForControl(),
    )
    server.start()
    try:
        visual = _run_ctl_cli(state_dir, "visual", "--no-refresh")
        assert visual["operation"] == CONTROL_VISUAL_CURRENT
        assert visual["result"]["model_invoked"] is False

        consultation = _run_ctl_cli(state_dir, "consult-context", "你看看现在这个", "--no-visual")
        assert consultation["operation"] == CONTROL_CONSULTATION_CONTEXT
        assert consultation["result"]["user_text"] == "你看看现在这个"
        assert consultation["result"]["model_invoked"] is False
    finally:
        server.close()


def test_r5a_visual_module_has_no_capture_producer_runner_runtimeplan_input_shell_or_model_import() -> None:
    names = (
        "resident_visual_context.py",
        "resident_environment_context.py",
        "resident_local_control.py",
        "resident_product_process.py",
    )
    for name in names:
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
        if name == "resident_visual_context.py":
            assert "mss" not in joined.lower()
            assert "wgc" not in joined.lower()
            assert "ollama" not in joined.lower()
            assert "openai" not in joined.lower()


def test_r5a_product_process_wires_one_visual_context_service_into_existing_control_plane() -> None:
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "ResidentVisualContextService(" in source
    assert "visual_context_service=self._visual_context_service" in source
    assert "visual_context_artifact_boundary_materialized" in source
    assert "self._visual_context_service.close()" in source

def test_r5a_auxiliary_shutdown_remaining_budget_never_exceeds_caller_budget_under_float_rounding(
    tmp_path: Path, monkeypatch
) -> None:
    class _Control:
        def __init__(self) -> None:
            self.timeout = None
            self.drain_timeout = None
            self.stopping = False

        def begin_shutdown(self) -> None:
            self.stopping = True

        def drain_mutations(self, *, timeout: float) -> bool:
            self.drain_timeout = timeout
            return True

        def close(self, *, timeout: float = 2.0) -> None:
            self.timeout = timeout

    # Around this monotonic-clock magnitude, (now + 0.06) - now rounds a few
    # tens of picoseconds above 0.06 on binary64.  The product contract is
    # nevertheless strict: an auxiliary close allowance must never exceed the
    # original aggregate shutdown budget.
    monotonic_values = iter((1_000_000.0, 1_000_000.0, 1_000_000.0))
    monkeypatch.setattr(
        "automation_studio.resident_product_process.time.monotonic",
        lambda: next(monotonic_values),
    )

    process = ResidentProductProcess(state_dir=tmp_path / "resident")
    control = _Control()
    process._control_server = control

    budget = 0.06
    warnings = process._close_auxiliary_services(timeout_s=budget)

    assert warnings == ()
    assert control.timeout is not None
    assert 0.0 <= control.timeout <= budget
    assert control.timeout == budget


def test_r5a_auxiliary_shutdown_is_bounded_best_effort_and_cannot_block_canonical_host_shutdown(tmp_path: Path) -> None:
    class _Control:
        def __init__(self) -> None:
            self.timeout = None
            self.drain_timeout = None
            self.stopping = False
        def begin_shutdown(self) -> None:
            self.stopping = True
        def drain_mutations(self, *, timeout: float) -> bool:
            self.drain_timeout = timeout
            return True
        def close(self, *, timeout: float = 2.0) -> None:
            self.timeout = timeout
            time.sleep(min(0.04, max(0.0, timeout)))

    class _Context:
        def __init__(self) -> None:
            self.timeout = None
        def close(self, *, timeout_s: float = 2.0) -> None:
            self.timeout = timeout_s
            time.sleep(min(0.04, max(0.0, timeout_s)))

    class _Visual:
        def close(self) -> None:
            raise RuntimeError("synthetic visual cleanup failure")

    process = ResidentProductProcess(state_dir=tmp_path / "resident")
    control = _Control()
    context = _Context()
    process._control_server = control
    process._context_service = context
    process._visual_context_service = _Visual()

    budget = 0.06
    started = time.monotonic()
    warnings = process._close_auxiliary_services(timeout_s=budget)
    elapsed = time.monotonic() - started

    assert control.timeout is not None and 0.0 <= control.timeout <= budget
    assert context.timeout is not None and 0.0 <= context.timeout < control.timeout
    assert elapsed < 0.12
    assert any(item.startswith("visual:RuntimeError:") for item in warnings)
    assert RESIDENT_AUXILIARY_SHUTDOWN_TIMEOUT_S <= 0.5

