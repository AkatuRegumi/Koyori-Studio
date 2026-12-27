from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.capture_backend_product import CaptureSourceProviderAdapter
from automation_studio.native_wgc_gpu_color_observer_g3 import (
    DeterministicNativeWgcGpuColorHostTransport,
    G3_REDUCTION_BYTES,
    run_g3_foundation,
)
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES,
    NativeWgcGpuSurfaceError,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry


def _provider(transport=None) -> NativeWgcGpuSurfaceProvider:  # type: ignore[no-untyped-def]
    transport = transport or DeterministicNativeWgcGpuColorHostTransport()
    return NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(surface_ttl_ms=5000.0),
        window_hwnd=0xA003,
        window_title="G3 test",
        client=NativeWgcGpuSurfaceHostClient(transport=transport),
    )


def _color_profile() -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "cyan",
            "observer_type": "rgb_color_region",
            "params": {"target_rgb": [34, 211, 238], "tolerance": 20, "min_pixels": 300},
            "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "cyan"},
        }
    )


def _coverage_profile() -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "coverage",
            "observer_type": "rgb_region_coverage",
            "params": {
                "target_rgb": [34, 211, 238],
                "tolerance": 20,
                "sample_region": {"x": 10, "y": 20, "width": 100, "height": 50},
            },
            "output": {
                "kind": "scalar_measurement",
                "scene_path": "measurements.coverage",
                "measurement_unit": "ratio",
            },
        }
    )


def test_g3_saved_blueprint_closes_gpu_observer_to_existing_scene_state() -> None:
    report = run_g3_foundation(self_test=True)
    assert report["ok"] is True
    assert all(report["checks"].values())
    product = report["product"]
    assert product["result_readback_bytes"] == 2 * G3_REDUCTION_BYTES
    assert [item["observer_type"] for item in product["observations"]] == [
        "rgb_color_region",
        "rgb_region_coverage",
    ]
    assert product["observer_registry"]["gpu_dispatch_count"] == 2
    assert product["provider"]["gpu_observer_dispatch_count"] == 2
    assert product["provider"]["gpu_observer_result_readback_bytes"] == 72
    assert product["latest_manifest"]["has_cpu_payload"] is False
    assert product["host_closed"] is True
    alternate = report["alternate_product"]
    assert alternate["run_ok"] is True
    assert all(item["target_rgb"] == [244, 114, 182] for item in alternate["observations"])
    assert all(item["region"] == [72, 42, 576, 336] for item in alternate["observations"])


def test_g3_partial_capture_roi_is_translated_to_native_gpu_region() -> None:
    transport = DeterministicNativeWgcGpuColorHostTransport()
    provider = _provider(transport)
    adapter = CaptureSourceProviderAdapter(
        provider,
        compiled_source={
            "coordinate_space": "window_client",
            "normalized_roi": {"unit": "normalized", "x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5},
        },
        compiled_window_binding={},
        resolved_window=None,
        materialization_id="g3-partial-roi",
    )
    frame = adapter.capture_frame(frame_id=1)
    assert frame.data == b""
    assert frame.metadata["gpu_native_roi_pixel_rect"] == [72, 42, 360, 210]

    color = adapter.observe_gpu_color(frame, _color_profile())
    assert "timing_ms" not in color
    assert transport.observations[-1]["region"] == [72, 42, 360, 210]
    assert color["logical_roi_origin"] == [72, 42]
    assert color["bbox_x"] == 88
    assert color["bbox_y"] == 108

    coverage = adapter.observe_gpu_color(frame, _coverage_profile())
    assert transport.observations[-1]["region"] == [82, 62, 100, 50]
    assert coverage["native_region"] == [82, 62, 100, 50]
    assert coverage["whole_frame_cpu_readback"] is False
    assert "timing_ms" not in coverage

    timed = adapter.observe_gpu_color(
        frame, _color_profile(), collect_timing=True
    )
    assert timed["timing_ms"]["gpu_setup_ms"] == pytest.approx(0.04)
    assert timed["timing_ms"]["gpu_host_roundtrip_ms"] >= 0.0
    adapter.close()


def test_g3_gpu_only_registry_fails_closed_without_dispatcher_or_for_unsupported_type() -> None:
    provider = _provider()
    frame = provider.capture_frame(frame_id=1)
    with pytest.raises(ValueError, match="GPU_OBSERVER_RUNTIME_UNAVAILABLE"):
        ObserverRuntimeRegistry().observe(frame, _color_profile())

    patch_profile = DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "patch",
            "observer_type": "rgb_patch_template",
            "params": {
                "template_rgb": [[[34, 211, 238]]],
                "minimum_similarity": 0.9,
                "anchor_tolerance": 10,
            },
            "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "patch"},
        }
    )
    registry = ObserverRuntimeRegistry(gpu_color_dispatcher=lambda *_args: {"ok": True})
    with pytest.raises(ValueError, match="GPU_OBSERVER_TYPE_UNSUPPORTED"):
        registry.observe(frame, patch_profile)
    provider.close()


class _MissingCoverageCapabilityTransport(DeterministicNativeWgcGpuColorHostTransport):
    def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
        response = super().request(payload, timeout_ms=timeout_ms)
        if str(payload.get("command", "")) == "hello":
            response["capabilities"]["gpu_region_coverage_observer"] = False
        return response


class _OversizedReadbackTransport(DeterministicNativeWgcGpuColorHostTransport):
    def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
        response = super().request(payload, timeout_ms=timeout_ms)
        if str(payload.get("command", "")) == "observe_color_region" and response.get("ok") is True:
            response["result_readback_bytes"] = NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES + 4
        return response


def test_g3_capabilities_and_fixed_readback_budget_fail_closed() -> None:
    provider = _provider(_MissingCoverageCapabilityTransport())
    frame = provider.capture_frame(frame_id=1)
    with pytest.raises(NativeWgcGpuSurfaceError) as capability_error:
        provider.observe_gpu_color(frame, _coverage_profile())
    assert capability_error.value.code == "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH"
    provider.close()

    provider = _provider(_OversizedReadbackTransport())
    frame = provider.capture_frame(frame_id=1)
    with pytest.raises(NativeWgcGpuSurfaceError) as readback_error:
        provider.observe_gpu_color(frame, _color_profile())
    assert readback_error.value.code == "NATIVE_GPU_OBSERVER_READBACK_BUDGET_MISMATCH"
    provider.close()


def test_g3_native_source_uses_compute_roi_and_only_fixed_buffer_readback() -> None:
    source = Path("native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")
    core = Path("native/gpu_observer_core/gpu_color_observer_core.cpp").read_text(encoding="utf-8")
    cmake = Path("native/capture_host_wgc_gpu/CMakeLists.txt").read_text(encoding="utf-8")
    assert "Texture2D<float4> SourceTexture" in core
    assert "RWStructuredBuffer<uint> Reduction" in core
    assert "m_context->Dispatch(" in core
    assert "kReductionElementCount = 9" in Path("native/gpu_observer_core/gpu_color_observer_core.hpp").read_text(encoding="utf-8")
    assert "kReductionReadbackBytes" in core
    assert "result_staging_desc.ByteWidth = kReductionReadbackBytes" in core
    assert "result_staging_desc.Usage = D3D11_USAGE_STAGING" in core
    assert "result_staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ" in core
    assert "result_staging_buffer.get(), 0, D3D11_MAP_READ" in core
    assert "Texture2D<float4> SourceTexture" not in source
    assert "gpu_observer_core/gpu_color_observer_core.cpp" in cmake
    assert "convert_to_bgr" not in core
    assert "tobytes" not in core
    assert 'insert_number(result, L"shared_handle"' not in source
    assert 'insert_string(result, L"shared_handle"' not in source
    assert 'insert_bool(result, L"whole_frame_cpu_readback", false)' in source
    assert "m_gpu_observer->initialize();\n        m_item = create_item_for_window" in source
    assert "d3dcompiler" in cmake.lower()


@pytest.mark.parametrize("complete,samples,negative", [(True, 12, True), (False, 12, False), (True, 0, False)])
def test_gpu_presence_negative_requires_completed_sampled_observation(complete, samples, negative):
    profile = DeclarativeObserverProfile.from_dict({
        "observer_id": "presence", "observer_type": "rgb_color_region",
        "params": {"target_rgb": [20, 200, 100], "min_pixels": 1},
        "output": {"kind": "presence_flag", "scene_path": "facts.ready"},
    })
    result = ObserverRuntimeRegistry._result_from_gpu_payload(profile, {
        "matched": False, "sample_count": samples, "component_extraction_complete": complete,
    })
    assert result.authoritative_negative is negative
    if negative:
        assert result.negative_confidence == 1.0
