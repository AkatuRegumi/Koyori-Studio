"""Opt-in Windows capture/Observer proof. No Blueprint, Runner or input is invoked.

Targets must already be opened and uniquely bound. This is capture acceptance,
not evidence of a real action, Strategy Memory learning or S1 LIVE PASS.
"""
import json
import os
import time

import pytest

from automation_studio.capture_source_registry import resolve_window_target
from automation_studio.native_wgc_gpu_surface import NativeWgcGpuSurfaceProfile, NativeWgcGpuSurfaceProvider
from automation_studio.services.window_service import WindowService
from automation_studio.unified_perception import ObserverRuntimeRegistry, UnifiedPerceptionSceneSource

REGRESSION_META = {
    "tiers": ("focused",), "area": "native_wgc_static_observation", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


@pytest.mark.skipif(os.name != "nt" or not os.environ.get("KOYORI_WGC_STATIC_HOST"),
                    reason="explicit Windows no-input capture opt-in required")
@pytest.mark.parametrize("family,title", [
    ("text", "Koyori static text capture diagnostic"),
    ("arena", "Automation Studio Phase 10 Live Strategy Arena"),
])
def test_real_static_window_produces_new_observations_without_input(tmp_path, family, title):
    binding = {"title_match": {"mode": "exact", "value": title}, "process_executable": "python.exe"}
    window_service = WindowService()
    window = resolve_window_target(window_service, binding)
    provider = NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(host_executable=os.environ["KOYORI_WGC_STATIC_HOST"],
            first_frame_timeout_ms=5000, max_frame_wait_ms=160, command_timeout_ms=6500,
            surface_ttl_ms=5000),
        window_hwnd=window.hwnd, window_title=window.title,
    )
    source = UnifiedPerceptionSceneSource(
        profile={"source_id": "static-observation", "coordinate_space": "window_client",
            "frame_max_age_ms": 1200, "event_ttl_ms": 1200, "state_ttl_ms": 1200,
            "observers": [{"observer_id": "presence", "observer_type": "rgb_color_region",
                "params": {"target_rgb": [120, 255, 160], "tolerance": 5, "min_pixels": 4},
                "output": {"kind": "presence_flag", "scene_path": "facts.ready"}}]},
        capture_provider=provider.capture_frame, frame_resource_releaser=provider.release_frame_resource,
        backend_id="native_wgc_gpu_surface", run_id="capture-only:" + family,
        observer_registry=ObserverRuntimeRegistry(gpu_color_dispatcher=provider.observe_gpu_color),
    )
    rows = []
    try:
        for index in range(3):
            if index:
                time.sleep(1.3)  # Older than the unchanged 1200ms evidence TTL.
            current = resolve_window_target(window_service, binding)
            assert (current.hwnd, current.process_id) == (window.hwnd, window.process_id)
            requested = time.monotonic()
            scene = source.observe_scene_state()
            manifest = scene["perception"]["frame_manifest"]
            rows.append({"request_monotonic": requested, "scene": scene})
            assert requested < manifest["captured_at_monotonic"] <= time.monotonic()
            assert scene["facts"]["ready"] is False
            assert manifest["representation_kind"] == "gpu_surface"
            assert manifest["has_cpu_payload"] is False
            assert source.capture_session.active_lease_count == 0
        manifests = [row["scene"]["perception"]["frame_manifest"] for row in rows]
        assert len({m["frame_id"] for m in manifests}) == 3
        assert len({(m["source_generation"], m["device_generation"], m["window_generation"]) for m in manifests}) == 1
    finally:
        source.close()
        provider.close()
        (tmp_path / "windows-capture-only-evidence.json").write_text(json.dumps({
            "evidence_level": "WINDOWS_REAL_CAPTURE_NO_INPUT", "family": family,
            "window_hwnd": window.hwnd, "window_pid": window.process_id,
            "observations": rows, "provider": provider.summary(),
            "input_authorized": False, "blueprint_executed": False,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
