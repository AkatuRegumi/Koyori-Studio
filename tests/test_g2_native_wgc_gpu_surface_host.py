from __future__ import annotations

from pathlib import Path
import time

import pytest

from automation_studio.capture_backend_product import CaptureSourceProviderAdapter
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_PROVIDER_ID,
    NativeWgcGpuSurfaceError,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.native_wgc_gpu_surface_g2 import (
    DeterministicNativeWgcGpuHostTransport,
    run_g2_foundation,
)
from automation_studio.unified_perception import (
    FRAME_PROBE_ONLY_MODE,
    OBSERVER_SCENE_MODE,
    UnifiedPerceptionProfile,
)


class _CpuReadbackTransport(DeterministicNativeWgcGpuHostTransport):
    def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
        response = super().request(payload, timeout_ms=timeout_ms)
        if str(payload.get("command", "")) == "next_frame":
            response["cpu_payload_present"] = True
        return response


class _BadCapabilityTransport(DeterministicNativeWgcGpuHostTransport):
    def request(self, payload, *, timeout_ms):  # type: ignore[no-untyped-def]
        response = super().request(payload, timeout_ms=timeout_ms)
        if str(payload.get("command", "")) == "hello":
            response["capabilities"]["whole_frame_cpu_readback"] = True
        return response


def _provider(transport=None) -> NativeWgcGpuSurfaceProvider:  # type: ignore[no-untyped-def]
    transport = transport or DeterministicNativeWgcGpuHostTransport()
    return NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(),
        window_hwnd=0xA001,
        window_title="G2 test",
        client=NativeWgcGpuSurfaceHostClient(transport=transport),
    )


def test_g2_saved_blueprint_uses_canonical_gpu_only_framelease_path() -> None:
    report = run_g2_foundation(self_test=True)
    assert report["ok"] is True
    assert all(report["checks"].values())
    product = report["product"]
    latest = product["latest_manifest"]
    gpu = product["gpu_surface"]
    assert latest["representation_kind"] == "gpu_surface"
    assert latest["has_cpu_payload"] is False
    assert latest["has_gpu_surface"] is True
    assert latest["byte_size"] == 0
    assert gpu["opaque_token_only"] is True
    assert gpu["native_pointer_exposed"] is False
    assert gpu["python_owns_gpu_resource"] is False
    assert product["commands"][:3] == ["hello", "start_window", "next_frame"]
    assert "release_surface" in product["commands"]
    assert product["commands"][-2:] == ["stop_session", "shutdown"]


def test_g2_frame_probe_only_is_explicit_and_normal_empty_observer_profiles_still_fail() -> None:
    with pytest.raises(ValueError, match="requires at least one enabled observer"):
        UnifiedPerceptionProfile.from_dict({"observers": []})

    profile = UnifiedPerceptionProfile.from_dict(
        {
            "schema_version": "unified_perception_profile_v0_2",
            "source_id": "frame-probe",
            "observation_mode": FRAME_PROBE_ONLY_MODE,
            "observers": [],
        }
    )
    assert profile.observation_mode == FRAME_PROBE_ONLY_MODE
    assert profile.observers == ()
    assert profile.to_dict()["observation_mode"] == FRAME_PROBE_ONLY_MODE

    with pytest.raises(ValueError, match="must not define enabled observers"):
        UnifiedPerceptionProfile.from_dict(
            {
                "observation_mode": FRAME_PROBE_ONLY_MODE,
                "observers": [
                    {
                        "observer_id": "illegal-in-probe",
                        "observer_type": "rgb_color_region",
                        "params": {"target_rgb": [1, 2, 3]},
                        "output": {"kind": "entity_position", "entity_role": "entity", "entity_id": "x"},
                    }
                ],
            }
        )

    assert OBSERVER_SCENE_MODE != FRAME_PROBE_ONLY_MODE


def test_g2_native_provider_emits_no_cpu_payload_and_releases_opaque_surface() -> None:
    transport = DeterministicNativeWgcGpuHostTransport()
    provider = _provider(transport)
    frame = provider.capture_frame(frame_id=7)
    assert frame.provider_id == NATIVE_WGC_GPU_PROVIDER_ID
    assert frame.data == b""
    assert frame.gpu_surface is not None
    assert frame.metadata["whole_frame_cpu_readback"] is False
    assert frame.metadata["cpu_payload_present"] is False
    assert frame.metadata["native_pointer_exposed"] is False
    assert frame.gpu_surface.surface_token
    assert "0x" not in frame.gpu_surface.surface_token.lower()
    provider.close()
    assert transport.closed is True
    assert len(transport.released) == 1


def test_native_provider_preserves_sample_qpc_instead_of_response_time():
    class DelayedSample(DeterministicNativeWgcGpuHostTransport):
        captured = time.monotonic() - 3.0

        def request(self, payload, *, timeout_ms):
            result = super().request(payload, timeout_ms=timeout_ms)
            if payload.get("command") == "next_frame":
                result["captured_at_monotonic"] = self.captured
                result["frame_age_ms"] = 0  # Response timing cannot refresh the sample.
            return result

    transport = DelayedSample()
    provider = _provider(transport)
    try:
        frame = provider.capture_frame(frame_id=1)
        assert frame.captured_at_monotonic == transport.captured
        assert frame.metadata["captured_at_monotonic"] == transport.captured
    finally:
        provider.close()


def test_g2_host_capability_and_cpu_readback_claims_fail_closed() -> None:
    bad_client = NativeWgcGpuSurfaceHostClient(transport=_BadCapabilityTransport())
    with pytest.raises(NativeWgcGpuSurfaceError) as capability_error:
        bad_client.hello()
    assert capability_error.value.code == "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH"
    bad_client.close()

    provider = _provider(_CpuReadbackTransport())
    with pytest.raises(NativeWgcGpuSurfaceError) as readback_error:
        provider.capture_frame(frame_id=1)
    assert readback_error.value.code == "NATIVE_CAPTURE_HOST_CPU_READBACK_FORBIDDEN"
    provider.close()


def test_g2_gpu_only_partial_roi_is_a_logical_view_without_cpu_crop() -> None:
    provider = _provider()
    adapter = CaptureSourceProviderAdapter(
        provider,
        compiled_source={
            "coordinate_space": "window_client",
            "normalized_roi": {"unit": "normalized", "x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5},
        },
        compiled_window_binding={},
        resolved_window=None,
        materialization_id="g2-partial-roi-test",
    )
    frame = adapter.capture_frame(frame_id=1)
    assert frame.data == b""
    assert frame.gpu_surface is not None
    assert frame.metadata["gpu_native_roi_preprocess_required"] is True
    assert frame.metadata["gpu_native_roi_pixel_rect"] == [32, 18, 160, 90]
    assert frame.metadata["roi_copy_elided"] is True
    adapter.close()


def test_g2_native_host_source_is_gpu_copy_only_and_serializes_no_native_handle() -> None:
    source = Path("native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")
    assert "Direct3D11CaptureFramePool::CreateFreeThreaded" in source
    assert "CopyResource(record.texture.get(), source)" in source
    assert "D3D11_USAGE_DEFAULT" in source
    # G3 may stage only the fixed 36-byte reduction buffer. The captured
    # texture itself must remain a DEFAULT GPU resource with no CPU access.
    assert "target_desc.Usage = D3D11_USAGE_DEFAULT" in source
    assert "target_desc.CPUAccessFlags = 0" in source
    core = Path("native/gpu_observer_core/gpu_color_observer_core.cpp").read_text(encoding="utf-8")
    assert "kReductionReadbackBytes" in core
    assert "result_staging_desc.Usage = D3D11_USAGE_STAGING" in core
    assert "result_staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ" in core
    assert "Texture2D<float4> SourceTexture" not in source
    assert "D3D11_TEXTURE2D_DESC staging" not in source
    assert "convert_to_bgr" not in source
    assert "tobytes" not in source
    assert 'insert_bool(result, L"whole_frame_cpu_readback", false)' in source
    assert 'insert_string(result, L"surface_token", frame.surface_token)' in source
    assert 'insert_number(result, L"shared_handle"' not in source
    assert 'insert_string(result, L"shared_handle"' not in source
    assert "runtime_plan/runner.py" not in source
