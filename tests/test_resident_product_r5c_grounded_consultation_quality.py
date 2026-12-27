from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.resident_environment_context import ResidentDetachedVisualFrame
from automation_studio.resident_foreground_context import ResidentForegroundContextService
from automation_studio.resident_local_control import (
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_REGISTER_AUX_SURFACE,
    CONTROL_UNREGISTER_AUX_SURFACE,
    ResidentLocalControlServer,
)
from automation_studio.resident_consultation import (
    ResidentConsultationProviderHost,
    ResidentConsultationProviderRegistry,
    ResidentConsultationService,
)
from automation_studio.resident_visual_context import ResidentVisualContextService, crop_rgb_screen_region
from automation_studio.services.window_service import RectInfo, WindowInfo


class _SequenceWindowService:
    is_windows = True
    def __init__(self, windows: list[WindowInfo | None]):
        self.windows = list(windows)
        self.index = 0
    def foreground_window(self):
        if not self.windows:
            return None
        idx = min(self.index, len(self.windows) - 1)
        self.index += 1
        return self.windows[idx]


def _window(hwnd: int, title: str, pid: int, rect: tuple[int, int, int, int]) -> WindowInfo:
    left, top, right, bottom = rect
    return WindowInfo(
        hwnd=hwnd,
        title=title,
        rect=RectInfo(left, top, right, bottom),
        client_rect=RectInfo(left + 10, top + 30, right - 10, bottom - 10),
        class_name="TestWindow",
        dpi=96,
        process_id=pid,
        process_executable=f"C:/app/{title}.exe",
    )


def test_r5c_foreground_service_keeps_recent_external_target_when_aux_surface_takes_focus() -> None:
    external = _window(101, "Game", 2001, (100, 100, 900, 700))
    conversation = _window(202, "Conversation", 3001, (300, 200, 800, 650))
    clock = {"now": 1000}
    service = ResidentForegroundContextService(
        window_service=_SequenceWindowService([external, conversation]),
        now_ms=lambda: clock["now"],
        sample_interval_ms=1000,
        target_retention_ms=15000,
    )
    first = service.sample_once()
    assert first["hwnd"] == 101
    service.register_auxiliary_surface(surface_id="conversation", hwnd=202, process_id=3001, role="conversation")
    clock["now"] = 1200
    service.sample_once()
    snapshot = service.snapshot()
    assert snapshot["current"]["hwnd"] == 202
    assert snapshot["current_is_registered_auxiliary"] is True
    assert snapshot["target"]["hwnd"] == 101
    assert snapshot["target"]["title"] == "Game"
    assert snapshot["target_reason"] == "RECENT_EXTERNAL_BEFORE_AUXILIARY_SURFACE"
    assert snapshot["capture_authority"] is False
    assert snapshot["durable_hwnd"] is False


def test_r5c_crop_rgb_uses_screen_space_with_virtual_desktop_origin() -> None:
    width, height = 32, 24
    # Pixel R encodes x and G encodes y for easy crop validation.
    data = bytearray()
    for y in range(height):
        for x in range(width):
            data.extend([x, y, 0])
    cw, ch, crop, screen, frame = crop_rgb_screen_region(
        width,
        height,
        bytes(data),
        capture_region=(-16, -8, width, height),
        region_screen={"left": -8, "top": -4, "right": 8, "bottom": 12},
    )
    assert (cw, ch) == (16, 16)
    assert screen == {"left": -8, "top": -4, "right": 8, "bottom": 12, "width": 16, "height": 16}
    assert frame["left"] == 8 and frame["top"] == 4
    assert crop[:3] == bytes([8, 4, 0])
    assert crop[-3:] == bytes([23, 19, 0])


class _FrameHost:
    def __init__(self):
        self.calls = 0
    def detach_environment_visual_frame(self, *, refresh_observation: bool):
        self.calls += 1
        width, height = 100, 80
        return ResidentDetachedVisualFrame(
            schema="resident_detached_visual_frame_v0_1",
            contract="test",
            ok=True,
            reason="VISUAL_FRAME_OK",
            observation_session_id="obs.1",
            detached_at_ms=1000,
            frame_manifest={
                "frame_id": self.calls,
                "backend_id": "mss_virtual_desktop",
                "content_size": [width, height],
                "capture_region": [0, 0, width, height],
                "coordinate_space": "screen",
                "pixel_format": "RGB",
                "frame_age_ms": 5.0,
            },
            payload=bytes([10, 20, 30] * width * height),
        )


class _Context:
    def current(self, *, refresh_observation=False):
        return {"sample": {"sample_id": "s", "sampled_at_ms": 1, "projection": {}, "observation": {}, "environment": {}, "attention_session": {}}}
    def recent(self, *, limit: int, since_ms: int):
        return {"samples": []}


class _Foreground:
    def snapshot(self, *, refresh=False):
        return {
            "target_reason": "CURRENT_EXTERNAL_FOREGROUND",
            "target": {
                "hwnd": 101,
                "title": "Game",
                "process_id": 2001,
                "target_region_screen": {"left": 20, "top": 10, "right": 80, "bottom": 70, "width": 60, "height": 60},
                "sampled_at_ms": 1000,
                "age_ms": 0,
                "fresh": True,
            },
        }
    def health(self):
        return self.snapshot()


def test_r5c_visual_evidence_set_has_foreground_crop_plus_full_from_one_detached_frame(tmp_path: Path) -> None:
    host = _FrameHost()
    service = ResidentVisualContextService(host, _Context(), state_dir=tmp_path, foreground_context_service=_Foreground())
    result = service.materialize_evidence_set(refresh_observation=True)
    assert result["ok"] is True
    assert host.calls == 1
    assert result["single_detached_source_frame"] is True
    artifacts = result["artifacts"]
    assert [item["role"] for item in artifacts] == ["foreground_window", "desktop_full"]
    assert artifacts[0]["width"] == 60 and artifacts[0]["height"] == 60
    assert artifacts[1]["width"] == 100 and artifacts[1]["height"] == 80
    assert artifacts[0]["source_frame_manifest"]["frame_id"] == artifacts[1]["source_frame_manifest"]["frame_id"]
    assert result["artifact"]["artifact_id"] == artifacts[0]["artifact_id"]
    assert result["second_capture_producer"] is False


class _FakeHost:
    def health(self):
        return _Payload({"state": "IDLE", "process_id": 1, "host_id": "h", "host_epoch": "e", "canonical_safety": {"state": "SAFE"}})
    def snapshot(self, _run_id): return None

class _FakeInbox:
    def health(self): return _Payload({"processing_request": False})
    def recent(self): return []

class _Payload:
    def __init__(self, payload): self.payload = payload
    def to_dict(self): return dict(self.payload)

class _ForegroundControl:
    def __init__(self): self.registered = {}
    def snapshot(self, *, refresh=False): return {"target": {"title": "Editor"}, "target_reason": "CURRENT_EXTERNAL_FOREGROUND"}
    def health(self): return self.snapshot()
    def register_auxiliary_surface(self, *, surface_id, hwnd, process_id=0, role=""):
        self.registered[surface_id] = hwnd
        return {"surface_id": surface_id, "hwnd": hwnd, "process_id": process_id, "role": role}
    def unregister_auxiliary_surface(self, surface_id): return self.registered.pop(surface_id, None) is not None


def test_r5c_local_control_exposes_typed_foreground_and_aux_surface_registration(tmp_path: Path) -> None:
    fg = _ForegroundControl()
    server = ResidentLocalControlServer(_FakeHost(), _FakeInbox(), state_dir=tmp_path, request_process_stop=lambda _r: None, started_at_ms=1, foreground_context_service=fg)
    endpoint = server.start()
    from automation_studio.resident_local_control import ResidentLocalControlClient
    client = ResidentLocalControlClient(tmp_path)
    try:
        assert client.request(CONTROL_FOREGROUND_CONTEXT, {"refresh": True})["result"]["target"]["title"] == "Editor"
        client.request(CONTROL_REGISTER_AUX_SURFACE, {"surface_id": "surface.1", "hwnd": 123, "process_id": 456, "role": "conversation"})
        assert fg.registered["surface.1"] == 123
        response = client.request(CONTROL_UNREGISTER_AUX_SURFACE, {"surface_id": "surface.1"})
        assert response["result"]["unregistered"] is True
    finally:
        server.close()


def _registry(worker: Path) -> ResidentConsultationProviderRegistry:
    return ResidentConsultationProviderRegistry.from_dict({
        "schema": "resident_consultation_provider_registry_v0_1",
        "default": {"provider_id": "test.local", "model_id": "vision.fake"},
        "providers": [{
            "provider_id": "test.local", "model_id": "vision.fake",
            "worker_argv": [sys.executable, str(worker)], "settings": {}, "env_allowlist": [],
            "working_directory": str(ROOT), "termination_grace_ms": 50, "max_output_bytes": 1048576,
        }],
    })


class _GroundedVisual:
    def __init__(self, state_dir: Path):
        self.root = state_dir / "visual_context"; self.root.mkdir(parents=True, exist_ok=True)
    def consultation_context(self, **kwargs):
        from automation_studio.resident_visual_context import encode_rgb_png
        artifacts=[]
        now=int(time.time()*1000)
        for role, size, color in [("foreground_window", (20, 20), [1,2,3]), ("desktop_full", (40,30), [4,5,6])]:
            png=encode_rgb_png(size[0], size[1], bytes(color*size[0]*size[1]))
            path=self.root/f"resident.visual.{role}.png"; path.write_bytes(png)
            artifacts.append({"artifact_id":f"resident.visual.{role}","path":str(path),"mime_type":"image/png","width":size[0],"height":size[1],"byte_size":len(png),"sha256":hashlib.sha256(png).hexdigest(),"created_at_ms":now,"expires_at_ms":now+60000,"ephemeral":True,"role":role,"source_region_screen":{},"source_frame_manifest":{"frame_id":7}})
        return {"current":{},"recent":[],"foreground":{"target":{"title":"Game","process_id":1,"target_region_screen":{"left":0,"top":0,"right":20,"bottom":20},"fresh":True},"target_reason":"CURRENT_EXTERNAL_FOREGROUND"},"visual":{"artifact":artifacts[0],"artifacts":artifacts,"single_detached_source_frame":True,"ok":True}}


def test_r5c_provider_receives_multiscale_evidence_and_returns_grounded_fields(tmp_path: Path) -> None:
    worker=tmp_path/'worker.py'
    worker.write_text(
        'import json,sys\n'
        'e=json.loads(sys.stdin.buffer.read().decode("utf-8"));r=e["request"];a=e["visual_artifacts"]\n'
        'assert len(a)==2 and a[0]["role"]=="foreground_window" and a[1]["role"]=="desktop_full"\n'
        'o={"schema":"resident_consultation_provider_result_v0_1","ok":True,"provider_id":e["provider_id"],"model_id":e["model_id"],"request_id":r["request_id"],"answer":"grounded","observations":["direct"],"inferences":["inferred"],"uncertainty":"small text","needs_clarification":True,"requested_evidence":["focus_zoom"],"evidence_used":["foreground_window","desktop_full"],"finish_reason":"stop","tool_call_count":0,"direct_execution":False,"side_effect_performed":False,"error_code":"","detail":""}\n'
        'sys.stdout.write(json.dumps(o))\n', encoding='utf-8')
    state=tmp_path/'resident'
    providers=ResidentConsultationProviderHost(_registry(worker), project_root=ROOT, state_dir=state)
    service=ResidentConsultationService(_GroundedVisual(state), providers)
    result=service.consult(user_text='这个报错是什么', timeout_ms=3000)
    assert result['answer']=='grounded'
    assert result['observations']==['direct']
    assert result['inferences']==['inferred']
    assert result['requested_evidence']==['focus_zoom']
    assert result['visual_evidence_roles']==['foreground_window','desktop_full']
    assert result['foreground_target']['title']=='Game'
    assert result['model_execution_authority'] is False


def test_r5c_ollama_worker_requires_observed_vs_inferred_and_multiscale_images() -> None:
    source=(ROOT/'provider_workers'/'ollama_resident_consultation_worker.py').read_text(encoding='utf-8')
    assert 'visual_artifacts' in source
    assert 'evidence_manifest' in source
    assert '"images": encoded_images' in source
    assert '"inferences"' in source
    assert '"requested_evidence"' in source
    assert 'Separate direct visual observations from inferences' in source
    assert 'subprocess' not in source


def test_r5c_conversation_registers_its_auxiliary_hwnd_and_displays_grounding_target() -> None:
    source=(ROOT/'automation_studio'/'resident_conversation_window.py').read_text(encoding='utf-8')
    assert 'CONTROL_REGISTER_AUX_SURFACE' in source
    assert 'int(window.winId())' in source
    assert 'CONTROL_UNREGISTER_AUX_SURFACE' in source
    assert 'visual_evidence_roles' in source
    assert 'foreground_target' in source
    assert 'CONTROL_RUN_COMMAND' not in source


def test_r5c_product_process_wires_transient_foreground_service_and_closes_it_before_canonical_shutdown() -> None:
    source=(ROOT/'automation_studio'/'resident_product_process.py').read_text(encoding='utf-8')
    assert 'ResidentForegroundContextService' in source
    assert 'self._foreground_context_service.start()' in source
    assert 'foreground_context_service=self._foreground_context_service' in source
    assert 'self._foreground_context_service.close(timeout_s=remaining())' in source
    assert 'runtime_plan.runner' not in source


def test_r5c_foreground_contract_is_readonly_and_not_durable() -> None:
    from automation_studio.resident_foreground_context import RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'readonly' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'no_capture' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'no_runner' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'no_runtimeplan' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'no_input' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
    assert 'no_shell' in RESIDENT_FOREGROUND_CONTEXT_CONTRACT
