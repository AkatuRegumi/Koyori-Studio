from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

from dataclasses import dataclass
from time import perf_counter
from typing import Any

import numpy as np

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider

MSS_VIRTUAL_DESKTOP_PROVIDER_ID = "mss_virtual_desktop"
MSS_VIRTUAL_DESKTOP_CAPTURE_CONTRACT = "mss_virtual_desktop_capture_product_v0_1"


@dataclass
class MssVirtualDesktopCaptureProvider:
    """Product adapter for the full virtual desktop MSS capture source.

    The lower-level screen provider returns BGRA bytes inside a result envelope.
    This adapter exposes the normal product capture interface and converts the
    frame to RGB while retaining the virtual-desktop screen origin.
    """

    mss_provider: Any | None = None

    provider_id = MSS_VIRTUAL_DESKTOP_PROVIDER_ID
    worker_safe = True

    def __post_init__(self) -> None:
        if self.mss_provider is None:
            self.mss_provider = ScreenMssHeadlessCaptureProvider()
        self._capture_count = 0
        self._closed = False
        self._last_region: tuple[int, int, int, int] | None = None

    @staticmethod
    @observe_background_work('mss_virtual_desktop_capture._bgra_to_rgb', counter='pixel_conversion_calls')
    def _bgra_to_rgb(frame: FrameSnapshot) -> bytes:
        pixel_format = str(frame.pixel_format or "").lower()
        payload = frame.data if isinstance(frame.data, bytes) else bytes(frame.data)
        if pixel_format in {"rgb", "rgb8", "rgb24"}:
            return payload
        if pixel_format not in {"bgra", "bgra8", "b8g8r8a8_unorm"}:
            raise RuntimeError(f"unsupported virtual-desktop pixel format: {frame.pixel_format}")
        width = int(frame.width)
        height = int(frame.height)
        expected = width * height * 4
        if len(payload) < expected:
            raise RuntimeError("virtual-desktop BGRA payload is truncated")
        # NumPy performs the channel shuffle in native code.  The result is a
        # tightly packed immutable RGB payload with the exact historical byte
        # order; no provider, FrameBus or observer semantics are changed.
        bgra = np.frombuffer(payload, dtype=np.uint8, count=expected).reshape(height, width, 4)
        rgb = np.empty((height, width, 3), dtype=np.uint8)
        rgb[:, :, 0] = bgra[:, :, 2]
        rgb[:, :, 1] = bgra[:, :, 1]
        rgb[:, :, 2] = bgra[:, :, 0]
        return rgb.tobytes(order="C")

    @observe_background_work('mss_virtual_desktop_capture.capture_frame', counter='capture_calls')
    def capture_frame(self, *, frame_id: int, region: Any = None, monitor_index: int | None = None) -> FrameSnapshot:
        if self._closed:
            raise RuntimeError("virtual desktop capture provider is closed")
        if region not in (None, (), []):
            raise ValueError("virtual desktop product provider captures the canonical full desktop; use CaptureSource ROI")
        provider_started = perf_counter()
        result = self.mss_provider.capture_frame(
            region=None, frame_id=int(frame_id),
            **({"monitor_index": monitor_index} if monitor_index is not None else {}),
        )
        provider_capture_ms = (perf_counter() - provider_started) * 1000.0
        if getattr(result, "ok", False) is not True or getattr(result, "frame", None) is None:
            detail = str(getattr(result, "error", "") or getattr(result, "import_error", "") or "virtual desktop capture failed")
            raise RuntimeError(detail)
        frame = result.frame
        convert_started = perf_counter()
        rgb = self._bgra_to_rgb(frame)
        pixel_format_convert_ms = (perf_counter() - convert_started) * 1000.0
        metadata = dict(frame.metadata or {})
        capture_stage_timing_ms = dict(metadata.get("capture_stage_timing_ms", {}) or {})
        capture_stage_timing_ms.update(
            {
                "capture_provider_ms": provider_capture_ms,
                "pixel_format_convert_ms": pixel_format_convert_ms,
            }
        )
        metadata.update(
            {
                "mss_virtual_desktop_capture_contract": MSS_VIRTUAL_DESKTOP_CAPTURE_CONTRACT,
                "backend_generation": int(metadata.get("backend_generation", 1) or 1),
                "device_generation": int(metadata.get("device_generation", 1) or 1),
                "window_generation": 0,
                "full_virtual_desktop": not monitor_index,
                "no_window_binding": True,
                "automatic_backend_selection": False,
                "fallback_used": False,
                "pixel_format_convert_backend": "numpy_channel_shuffle",
                "capture_stage_timing_ms": capture_stage_timing_ms,
            }
        )
        self._capture_count += 1
        self._last_region = tuple(int(value) for value in frame.region)
        return FrameSnapshot(
            width=int(frame.width),
            height=int(frame.height),
            pixel_format="RGB",
            data=rgb,
            bytes_per_line=int(frame.width) * 3,
            frame_id=int(frame.frame_id),
            timestamp=str(frame.timestamp),
            source="mss_virtual_desktop",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=tuple(int(value) for value in frame.region),
            metadata=metadata,
            captured_at_monotonic=frame.captured_at_monotonic,
        )

    def scope_geometry(self, monitor_index: int) -> dict[str, Any]:
        return self.mss_provider.scope_geometry(monitor_index)

    def close(self, reason: str = "virtual_desktop_capture_complete") -> None:
        self._closed = True

    def summary(self) -> dict[str, Any]:
        return {
            "contract": MSS_VIRTUAL_DESKTOP_CAPTURE_CONTRACT,
            "provider_id": self.provider_id,
            "capture_count": self._capture_count,
            "last_region": list(self._last_region) if self._last_region is not None else None,
            "closed": self._closed,
            "full_virtual_desktop": True,
            "coordinate_space": "screen",
            "window_binding_required": False,
            "automatic_backend_selection": False,
            "fallback_used": False,
        }


def create_explicit_mss_virtual_desktop_provider(*, mss_provider: Any | None = None) -> MssVirtualDesktopCaptureProvider:
    return MssVirtualDesktopCaptureProvider(mss_provider=mss_provider)


__all__ = [
    "MSS_VIRTUAL_DESKTOP_PROVIDER_ID",
    "MSS_VIRTUAL_DESKTOP_CAPTURE_CONTRACT",
    "MssVirtualDesktopCaptureProvider",
    "create_explicit_mss_virtual_desktop_provider",
]
