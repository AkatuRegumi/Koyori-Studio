from __future__ import annotations

from typing import Any, Mapping
import time

import pytest

from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_HOST_PROTOCOL,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "native_wgc_lightweight_liveness_recovery",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _StallUntilSessionRestartTransport:
    def __init__(self) -> None:
        self.start_count = 0
        self.session_id = ""
        self.frame_id = 0
        self.released: list[str] = []
        self.tokens: set[str] = set()
        self.commands: list[str] = []

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        del timeout_ms
        command = str(payload.get("command", "") or "")
        request_id = str(payload.get("request_id", "") or "deterministic-request")
        self.commands.append(command)
        base = {
            "request_id": request_id,
            "ok": True,
            "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
        }
        if command == "hello":
            return {
                **base,
                "capabilities": {
                    "wgc_window": True,
                    "gpu_surface": True,
                    "whole_frame_cpu_readback": False,
                    "opaque_surface_tokens": True,
                    "producer_accounting_status_only": True,
                },
            }
        if command == "start_window":
            self.start_count += 1
            self.session_id = f"session:{self.start_count}"
            self.frame_id = 0
            self.tokens.clear()
            return {
                **base,
                "host_session_id": self.session_id,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "adapter_luid": "00000000:00000001",
                "whole_frame_cpu_readback": False,
                "gpu_to_gpu_copy_only": True,
            }
        if command == "next_frame":
            # Session one publishes a single frame and then returns only the
            # timeout already observed by normal capture calls. Session two
            # publishes normally.
            if self.start_count == 1 and self.frame_id >= 1:
                return {
                    **base,
                    "ok": False,
                    "error_code": "NATIVE_WGC_GPU_FRAME_TIMEOUT",
                    "error": "producer frame id did not advance",
                }
            self.frame_id += 1
            token = f"{self.session_id}:surface:{self.frame_id}"
            self.tokens.add(token)
            return {
                **base,
                "host_session_id": self.session_id,
                "frame_id": self.frame_id,
                "surface_token": token,
                "sync_token": f"{self.session_id}:sync:{self.frame_id}",
                "sync_kind": "keyed_mutex",
                "producer_sync_value": 1,
                "consumer_sync_value": 1,
                "sync_max_wait_ms": 25.0,
                "width": 320,
                "height": 180,
                "pixel_format": "B8G8R8A8_UNORM",
                "coordinate_space": "window_client",
                "frame_age_ms": 2.0,
                "captured_at_monotonic": time.monotonic() - 0.002,
                "remaining_ttl_ms": 4998.0,
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "adapter_luid": "00000000:00000001",
                "cpu_payload_present": False,
                "whole_frame_cpu_readback": False,
                "gpu_to_gpu_copy_only": True,
                "frame_arrived_to_publish_ms": 0.2,
                "gpu_copy_submit_ms": 0.1,
            }
        if command == "release_surface":
            token = str(payload.get("surface_token", "") or "")
            released = token in self.tokens
            if released:
                self.tokens.remove(token)
                self.released.append(token)
            return {**base, "released": released}
        if command == "stop_session":
            self.tokens.clear()
            return {**base, "stopped": True}
        if command == "shutdown":
            self.tokens.clear()
            return {**base, "shutdown": True}
        return {**base, "ok": False, "error_code": "UNKNOWN", "error": command}

    def close(self) -> None:
        self.tokens.clear()


def _provider(transport: _StallUntilSessionRestartTransport) -> NativeWgcGpuSurfaceProvider:
    return NativeWgcGpuSurfaceProvider(
        profile=NativeWgcGpuSurfaceProfile(
            first_frame_timeout_ms=10.0,
            max_frame_wait_ms=1.0,
            command_timeout_ms=50.0,
            surface_ttl_ms=5000.0,
            liveness_recovery_enabled=True,
            liveness_recovery_min_consecutive_idle_count=2,
            liveness_recovery_min_stall_ms=0.0,
            liveness_recovery_max_session_restarts=1,
            liveness_recovery_cooldown_ms=0.0,
        ),
        window_hwnd=123,
        client=NativeWgcGpuSurfaceHostClient(transport=transport),
    )


def test_static_no_new_frame_preserves_session_even_when_legacy_recovery_profile_is_enabled() -> None:
    transport = _StallUntilSessionRestartTransport()
    provider = _provider(transport)

    first = provider.capture_frame(frame_id=1)
    with pytest.raises(CaptureProviderTransientIdle):
        provider.capture_frame(frame_id=2)
    with pytest.raises(CaptureProviderTransientIdle):
        provider.capture_frame(frame_id=3)

    assert first.metadata["host_frame_id"] == 1
    assert first.metadata["source_generation"] == 1
    assert transport.start_count == 1
    assert "status" not in transport.commands

    liveness = provider.summary()["capture_liveness"]
    assert liveness["session_restart_attempt_count"] == 0
    assert liveness["session_restart_count"] == 0
    assert liveness["host_rebuild_attempt_count"] == 0
    assert liveness["host_rebuild_count"] == 0
    assert liveness["timeout_recovery_authority"] is False
    assert liveness["healthy_static_idle_preserves_session"] is True
    assert provider.summary()["healthy_static_idle_preserved_count"] == 2
    provider.close()


def test_capture_backend_keeps_generation_and_live_lease_during_static_idle() -> None:
    transport = _StallUntilSessionRestartTransport()
    provider = _provider(transport)
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="native_wgc_gpu_surface",
            max_age_ms=1800.0,
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
            allow_synthetic_fallback=False,
        ),
        capture_provider=provider.capture_frame,
    )
    session.start()
    assert session.capture_once().event == "frame_published"
    first_lease, reason = session.acquire_latest()
    assert first_lease is not None, reason

    assert session.capture_once().event == "capture_idle"
    assert session.capture_once().event == "capture_idle"
    summary = session.summary()
    assert summary["source_generation"] == 1
    assert summary["backend_generation"] == 1
    assert summary["window_generation"] == 1
    assert summary["generation_transition_count"] == 0
    assert first_lease.valid is True
    first_lease.release("test_complete")
    session.stop()
    provider.close()


def test_recovery_profile_defaults_are_disabled_and_bounded() -> None:
    profile = NativeWgcGpuSurfaceProfile.from_settings({})
    assert profile.liveness_recovery_enabled is False
    assert profile.liveness_recovery_min_consecutive_idle_count == 3
    assert profile.liveness_recovery_min_stall_ms == 1800.0
    assert profile.liveness_recovery_max_session_restarts == 1
    assert profile.liveness_recovery_cooldown_ms == 5000.0
    assert profile.liveness_host_recovery_enabled is False
    assert profile.liveness_post_restart_probation_max_success_frames == 12
    assert profile.liveness_post_restart_probation_ms == 30000.0
    assert profile.liveness_host_recovery_max_rebuilds == 1
    assert profile.liveness_host_recovery_cooldown_ms == 5000.0
