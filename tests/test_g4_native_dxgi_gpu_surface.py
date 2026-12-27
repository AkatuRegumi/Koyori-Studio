from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from automation_studio.capture_backend_product import SUPPORTED_CAPTURE_PROVIDER_IDS
from automation_studio.capture_source_registry import CaptureSourceRegistry
from automation_studio.gpu_frame_contract import frame_representation_kind
from automation_studio.io_transport_resources import CaptureProviderRegistry
from automation_studio.native_dxgi_gpu_surface import (
    NATIVE_DXGI_GPU_CAPTURE_CONTRACT,
    NATIVE_DXGI_GPU_HOST_PROTOCOL,
    NATIVE_DXGI_GPU_PROVIDER_ID,
    NativeDxgiGpuSurfaceError,
    NativeDxgiGpuSurfaceHostClient,
    NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.native_dxgi_gpu_surface_g4 import (
    DeterministicNativeDxgiGpuHostTransport,
    G4_BLUEPRINT,
    G4_PARTIAL_BLUEPRINT,
    run_g4_foundation,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2


def test_g4_deterministic_two_saved_blueprint_gate_passes() -> None:
    report = run_g4_foundation(self_test=True)
    assert report["ok"] is True
    assert all(report["checks"].values())
    assert report["capability_state"]["native_dxgi_output_duplication_provider_live"] is True
    assert report["capability_state"]["input_semantics_changed"] is False


def test_native_dxgi_profile_is_bounded_and_gpu_only() -> None:
    profile = NativeDxgiGpuSurfaceProfile.from_settings({"output_index": 2})
    assert profile.output_index == 2
    assert profile.require_gpu_only is True
    with pytest.raises(ValueError):
        NativeDxgiGpuSurfaceProfile.from_settings({"output_index": -1})
    with pytest.raises(ValueError):
        NativeDxgiGpuSurfaceProfile.from_settings({"require_gpu_only": False})


def test_native_dxgi_host_client_requires_full_capability_contract() -> None:
    transport = DeterministicNativeDxgiGpuHostTransport()
    client = NativeDxgiGpuSurfaceHostClient(transport)
    hello = client.hello()
    assert hello["protocol"] == NATIVE_DXGI_GPU_HOST_PROTOCOL
    outputs = client.list_outputs()
    assert outputs[0]["output_index"] == 0
    assert outputs[0]["left"] == -1920


class _BrokenCapabilityTransport(DeterministicNativeDxgiGpuHostTransport):
    def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
        response = super().request(payload, timeout_ms=timeout_ms)
        if payload.get("command") == "hello":
            response["capabilities"]["dirty_rects"] = False
        return response


def test_native_dxgi_host_client_fails_closed_on_capability_mismatch() -> None:
    client = NativeDxgiGpuSurfaceHostClient(_BrokenCapabilityTransport())
    with pytest.raises(NativeDxgiGpuSurfaceError) as exc:
        client.hello()
    assert exc.value.code == "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH"


def test_native_dxgi_provider_publishes_gpu_only_screen_frame_and_releases() -> None:
    transport = DeterministicNativeDxgiGpuHostTransport()
    client = NativeDxgiGpuSurfaceHostClient(transport)
    provider = NativeDxgiGpuSurfaceProvider(
        profile=NativeDxgiGpuSurfaceProfile(),
        client=client,
    )
    frame = provider.capture_frame(frame_id=9)
    assert frame.provider_id == NATIVE_DXGI_GPU_PROVIDER_ID
    assert frame.coordinate_space == "screen"
    assert frame.region == (-1920, 0, 1920, 1080)
    assert frame.data == b""
    assert frame.gpu_surface is not None
    assert frame.gpu_surface.backend_id == NATIVE_DXGI_GPU_PROVIDER_ID
    assert frame.gpu_surface.capture_region == frame.region
    assert frame_representation_kind(cpu_payload=frame.data, gpu_surface=frame.gpu_surface) == "gpu_surface"
    assert frame.metadata["dirty_rect_count"] == 3
    assert frame.metadata["move_rect_count"] == 1
    assert frame.metadata["whole_frame_cpu_readback"] is False
    provider.close()
    assert transport.closed is True
    assert len(transport.released) == 1


def test_native_dxgi_provider_rejects_cpu_readback_claim() -> None:
    class CpuReadbackTransport(DeterministicNativeDxgiGpuHostTransport):
        def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
            response = super().request(payload, timeout_ms=timeout_ms)
            if payload.get("command") == "next_frame":
                response["cpu_payload_present"] = True
            return response

    provider = NativeDxgiGpuSurfaceProvider(
        profile=NativeDxgiGpuSurfaceProfile(),
        client=NativeDxgiGpuSurfaceHostClient(CpuReadbackTransport()),
    )
    with pytest.raises(NativeDxgiGpuSurfaceError) as exc:
        provider.capture_frame(frame_id=1)
    assert exc.value.code == "NATIVE_DXGI_GPU_CPU_READBACK_FORBIDDEN"
    provider.close()


def test_g4_blueprints_use_virtual_desktop_capture_source_without_window_binding() -> None:
    for path in (Path(G4_BLUEPRINT), Path(G4_PARTIAL_BLUEPRINT)):
        project = load_blueprint_v2(path)
        registry = CaptureSourceRegistry.from_project(project)
        source = registry.resolve_source("capture_source:g4_native_dxgi_output")
        assert source.source_kind == "virtual_desktop"
        assert source.window_binding_id == ""
        assert source.coordinate_space == "screen"
        compiled, binding = registry.compile_binding(
            capture_source_id=source.source_id,
            backend_id=NATIVE_DXGI_GPU_PROVIDER_ID,
        )
        assert compiled["source_kind"] == "virtual_desktop"
        assert binding == {}


def test_native_dxgi_provider_is_in_formal_product_registries() -> None:
    assert NATIVE_DXGI_GPU_PROVIDER_ID in SUPPORTED_CAPTURE_PROVIDER_IDS
    descriptors = {item["provider_id"]: item for item in CaptureProviderRegistry.default().available()}
    descriptor = descriptors[NATIVE_DXGI_GPU_PROVIDER_ID]
    assert descriptor["source_kinds"] == ["display", "virtual_desktop"]
    assert descriptor["coordinate_spaces"] == ["screen"]
    assert descriptor["requires_window"] is False


def test_native_dxgi_source_is_real_gpu_only_and_uses_shared_observer_core() -> None:
    source = Path("native/capture_host_dxgi_gpu/main.cpp").read_text(encoding="utf-8")
    assert "DuplicateOutput" in source
    assert "AcquireNextFrame" in source
    assert "ReleaseFrame" in source
    assert "GetFrameDirtyRects" in source
    assert "GetFrameMoveRects" in source
    assert "collect_frame_metadata(record, info.TotalMetadataBufferSize);" in source
    assert "if (total_metadata_buffer_size == 0)" in source
    assert "std::vector<uint8_t> metadata(total_metadata_buffer_size);" in source
    assert "GetFrameDirtyRects(0, nullptr" not in source
    assert "GetFrameMoveRects(0, nullptr" not in source
    assert "D3D11_RESOURCE_MISC_SHARED_KEYEDMUTEX" in source
    assert "D3D11_USAGE_STAGING" not in source
    assert "D3D11_CPU_ACCESS_READ" not in source
    assert "Map(" not in source
    assert "gpu_color_region_observer" in source
    assert "backend_neutral_gpu_observer" in source
    assert "Texture2D<float4> SourceTexture" not in source
    assert "gpu_observer_core/gpu_color_observer_core.hpp" in source
    # Native DXGI must carry the same JSON bool parser contract used by the
    # observer command path. A missing helper compiles on neither clean MSVC nor
    # CMake builds and was previously masked by source-only focused tests.
    assert "bool get_bool(JsonObject const& object, wchar_t const* key, bool fallback = false)" in source
    assert "object.GetNamedBoolean(key)" in source
    assert "SendInput" not in source


def test_native_dxgi_json_getters_used_by_host_are_defined() -> None:
    source = Path("native/capture_host_dxgi_gpu/main.cpp").read_text(encoding="utf-8")
    getter_calls = set(re.findall(r"\b(get_[A-Za-z0-9_]+)\s*\(", source))
    getter_defs = set(
        re.findall(
            r"\b(?:bool|double|std::string|JsonObject|JsonArray|[A-Za-z_:<>]+)\s+"
            r"(get_[A-Za-z0-9_]+)\s*\(",
            source,
        )
    )
    assert getter_calls <= getter_defs


def test_native_dxgi_build_and_run_scripts_force_clean_target_build() -> None:
    build = Path("scripts/build_native_dxgi_gpu_surface_host_keep_open.bat").read_bytes()
    run = Path("scripts/run_g4_native_dxgi_gpu_surface_keep_open.bat").read_bytes()
    assert not build.startswith(b"\xef\xbb\xbf")
    assert not run.startswith(b"\xef\xbb\xbf")
    build_text = build.decode("ascii")
    run_text = run.decode("ascii")
    assert "--clean-first" in build_text
    assert "--target \"!TARGET!\"" in build_text
    assert "if exist \"!HOST!\" del /q \"!HOST!\"" in build_text
    assert "--real-output --check" in run_text
    assert "[OK] G4 real native DXGI GPU surface validation passed." in run_text


def test_native_dxgi_contract_is_distinct_from_wgc() -> None:
    assert NATIVE_DXGI_GPU_CAPTURE_CONTRACT.startswith("native_dxgi_output_duplication")
    assert "wgc" not in NATIVE_DXGI_GPU_HOST_PROTOCOL
