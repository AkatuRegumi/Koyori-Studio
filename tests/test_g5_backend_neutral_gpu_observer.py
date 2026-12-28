from __future__ import annotations

from tests.support.source_contracts import runner_source_text

import json
from pathlib import Path

from automation_studio.capture_backend_product import CaptureSourceProviderAdapter
from automation_studio.native_dxgi_gpu_surface import (
    NativeDxgiGpuSurfaceHostClient,
    NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_COLOR_OBSERVER_CONTRACT,
    NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
)
from automation_studio.native_gpu_observer_g5 import (
    DeterministicNativeDxgiGpuObserverHostTransport,
    G5_DXGI_BLUEPRINT,
    G5_WGC_BLUEPRINT,
    run_g5_foundation,
)
from automation_studio.unified_perception import DeclarativeObserverProfile


def _observers(path: str) -> list[dict]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    scene = next(node for node in payload["nodes"] if node["id"] == "scene")
    profile_id = scene["params"]["observer_profile_id"]
    resource = next(
        item for item in payload["resources"]
        if item["resource_type"] == "observer_profile"
        and item["value"].get("profile_id", item["id"]) == profile_id
    )
    return resource["value"]["observers"]


def _color_profile() -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "g5_test_color",
            "observer_type": "rgb_color_region",
            "params": {"target_rgb": [34, 211, 238], "tolerance": 20, "min_pixels": 300},
            "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "g5_target"},
        }
    )


def test_g5_two_backends_close_same_saved_observer_contract() -> None:
    report = run_g5_foundation(self_test=True)
    assert report["ok"] is True
    assert all(report["checks"].values())
    assert all(report["wgc_checks"].values())
    assert all(report["dxgi_checks"].values())
    assert report["wgc_product"]["result_readback_bytes"] == 2 * NATIVE_GPU_REDUCTION_READBACK_BYTES
    assert report["dxgi_product"]["result_readback_bytes"] == 2 * NATIVE_GPU_REDUCTION_READBACK_BYTES
    assert report["capability_state"]["runner_hotpath_changed"] is False
    assert report["capability_state"]["input_semantics_changed"] is False


def test_g5_blueprints_keep_observer_profile_identical_and_backend_in_resources() -> None:
    assert _observers(G5_WGC_BLUEPRINT) == _observers(G5_DXGI_BLUEPRINT)
    wgc = json.loads(Path(G5_WGC_BLUEPRINT).read_text(encoding="utf-8"))
    dxgi = json.loads(Path(G5_DXGI_BLUEPRINT).read_text(encoding="utf-8"))
    wgc_resources = {item["resource_type"]: item["value"] for item in wgc["resources"] if item["resource_type"] in {"capture_source", "capture_transport"}}
    dxgi_resources = {item["resource_type"]: item["value"] for item in dxgi["resources"] if item["resource_type"] in {"capture_source", "capture_transport"}}
    assert wgc_resources["capture_transport"]["provider_id"] == "native_wgc_gpu_surface"
    assert dxgi_resources["capture_transport"]["provider_id"] == "native_dxgi_gpu_surface"
    assert wgc_resources["capture_source"]["source_kind"] == "window_client"
    assert dxgi_resources["capture_source"]["source_kind"] == "virtual_desktop"
    assert wgc["meta"]["resource_node_path"] is True
    assert dxgi["meta"]["resource_node_path"] is True
    assert wgc["meta"]["observer_profile_resource"] is True
    assert dxgi["meta"]["observer_profile_resource"] is True
    assert any(node["spec"] == "resource.capture_source" for node in wgc["nodes"])
    assert any(node["spec"] == "resource.capture_source" for node in dxgi["nodes"])
    assert next(node for node in wgc["nodes"] if node["id"] == "scene")["params"]["perception_profile"] == {}
    assert next(node for node in dxgi["nodes"] if node["id"] == "scene")["params"]["perception_profile"] == {}


def test_g5_dxgi_negative_desktop_origin_stays_out_of_native_texture_roi() -> None:
    transport = DeterministicNativeDxgiGpuObserverHostTransport(left=-1920, top=0, width=1920, height=1080)
    provider = NativeDxgiGpuSurfaceProvider(
        profile=NativeDxgiGpuSurfaceProfile(surface_ttl_ms=5000.0),
        client=NativeDxgiGpuSurfaceHostClient(transport),
    )
    adapter = CaptureSourceProviderAdapter(
        provider,
        compiled_source={
            "coordinate_space": "screen",
            "normalized_roi": {"unit": "normalized", "x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5},
        },
        compiled_window_binding={},
        resolved_window=None,
        materialization_id="g5-dxgi-partial-roi",
    )
    frame = adapter.capture_frame(frame_id=1)
    assert frame.region == (-1728, 108, 960, 540)
    assert frame.metadata["gpu_native_roi_pixel_rect"] == [192, 108, 960, 540]
    result = adapter.observe_gpu_color(frame, _color_profile())
    assert transport.observations[-1]["region"] == [192, 108, 960, 540]
    assert result["logical_roi_origin"] == [-1728, 108]
    assert result["native_roi_origin"] == [192, 108]
    assert result["bbox_x"] >= 0
    assert result["bbox_y"] >= 0
    assert result["coordinate_projection"] == "native_texture_to_capture_source_local"
    adapter.close()


def test_g5_native_hosts_use_one_shared_observer_core_without_algorithm_copy() -> None:
    core = Path("native/gpu_observer_core/gpu_color_observer_core.cpp").read_text(encoding="utf-8")
    header = Path("native/gpu_observer_core/gpu_color_observer_core.hpp").read_text(encoding="utf-8")
    wgc = Path("native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")
    dxgi = Path("native/capture_host_dxgi_gpu/main.cpp").read_text(encoding="utf-8")
    wgc_cmake = Path("native/capture_host_wgc_gpu/CMakeLists.txt").read_text(encoding="utf-8")
    dxgi_cmake = Path("native/capture_host_dxgi_gpu/CMakeLists.txt").read_text(encoding="utf-8")
    assert "Texture2D<float4> SourceTexture" in core
    assert "RWStructuredBuffer<uint> Reduction" in core
    assert "kReductionElementCount = 9" in header
    assert "kReductionReadbackBytes" in core
    assert "Texture2D<float4> SourceTexture" not in wgc
    assert "Texture2D<float4> SourceTexture" not in dxgi
    assert "gpu_observer_core/gpu_color_observer_core.cpp" in wgc_cmake
    assert "gpu_observer_core/gpu_color_observer_core.cpp" in dxgi_cmake
    assert NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT in header
    assert "automation_studio::gpu_observer::kCoreContract" in wgc
    assert "automation_studio::gpu_observer::kCoreContract" in dxgi
    assert "SendInput" not in core + wgc + dxgi
    assert "D3D11_CPU_ACCESS_READ" not in wgc + dxgi


def test_g5_contract_is_backend_neutral_and_runner_has_no_backend_branch() -> None:
    assert NATIVE_GPU_COLOR_OBSERVER_CONTRACT == "native_gpu_color_region_scalar_reduction_v0_2"
    assert NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT == "native_gpu_color_observer_core_v0_2"
    runner = runner_source_text()
    assert "native_wgc_gpu_surface" not in runner
    assert "native_dxgi_gpu_surface" not in runner
    assert "g5_backend_neutral" not in runner.lower()


def test_g5_run_script_clean_builds_both_hosts_and_runs_real_live_gate() -> None:
    run = Path("scripts/run_g5_backend_neutral_gpu_observer_keep_open.bat").read_bytes()
    assert not run.startswith(b"\xef\xbb\xbf")
    text = run.decode("ascii")
    assert "build_native_wgc_gpu_surface_host_keep_open.bat" in text
    assert "build_native_dxgi_gpu_surface_host_keep_open.bat" in text
    assert "--self-test --check" in text
    assert "--real-live --check" in text
    assert "[OK] G5 backend-neutral GPU observer live product validation passed." in text
