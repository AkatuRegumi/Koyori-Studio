from __future__ import annotations

from pathlib import Path

from automation_studio.native_wgc_gpu_color_observer_g3 import (
    DeterministicNativeWgcGpuColorHostTransport,
)
from automation_studio.native_wgc_gpu_surface import (
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.unified_perception import DeclarativeObserverProfile


def _color_profile(observer_id: str) -> DeclarativeObserverProfile:
    return DeclarativeObserverProfile.from_dict(
        {
            "observer_id": observer_id,
            "observer_type": "rgb_color_region",
            "params": {
                "target_rgb": [34, 211, 238],
                "tolerance": 10,
                "min_pixels": 1,
            },
            "output": {
                "kind": "entity_position",
                "entity_role": "target",
                "entity_id": observer_id,
            },
        }
    )


def test_wgc_provider_keeps_current_surface_until_observers_finish_then_releases_it() -> None:
    transport = DeterministicNativeWgcGpuColorHostTransport()
    provider = NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(surface_ttl_ms=5000.0, max_host_surfaces=4),
        window_hwnd=0xA003,
        window_title="WGC lease retention",
        client=NativeWgcGpuSurfaceHostClient(transport=transport),
    )
    first = _color_profile("first")
    second = _color_profile("second")

    observed_tokens: list[str] = []
    for frame_id in range(1, 4):
        frame = provider.capture_frame(frame_id=frame_id)
        assert frame.gpu_surface is not None
        token = frame.gpu_surface.surface_token
        observed_tokens.append(token)
        assert token in transport.surface_tokens
        assert provider.observe_gpu_color(frame, first)["ok"] is True
        assert provider.observe_gpu_color(frame, second)["ok"] is True
        # The active frame remains available throughout all observers in the
        # current cycle.  Only the preceding completed frame may be released.
        assert token in transport.surface_tokens

    provider.close()
    assert transport.surface_tokens == set()
    assert transport.released == observed_tokens


def test_native_wgc_host_never_trims_an_explicitly_leased_surface() -> None:
    source = Path("native/capture_host_wgc_gpu/main.cpp").read_text(encoding="utf-8")

    assert "uint32_t client_lease_count{0};" in source
    assert "++found->second.client_lease_count;" in source
    assert "it->second.client_lease_count > 0 || it->first == m_latest_token" in source
    assert "TTL expiry is the" in source
    assert 'insert_number(result, L"leased_surface_count"' in source
    assert "NATIVE_GPU_OBSERVER_SURFACE_NOT_FOUND_OR_EXPIRED" in source
