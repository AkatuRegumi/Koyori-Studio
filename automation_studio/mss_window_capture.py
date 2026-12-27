from __future__ import annotations

import hashlib
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Mapping

import numpy as np

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.services.window_service import WindowInfo, WindowService

MSS_CAPTURE_PROFILE_SCHEMA = "explicit_mss_window_client_capture_profile_v0_1"
MSS_CAPTURE_CONTRACT = "explicit_mss_window_client_raw_pixels_no_fallback_v0_1"
MSS_PROVIDER_ID = "mss_window_client"


@dataclass(frozen=True)
class ExplicitMssWindowCaptureProfile:
    provider_id: str = MSS_PROVIDER_ID
    enabled: bool = False
    allow_real_capture: bool = False
    allow_fallback: bool = False
    schema_version: str = MSS_CAPTURE_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "ExplicitMssWindowCaptureProfile":
        data = dict(value or {})
        profile = cls(
            provider_id=str(data.get("provider_id", MSS_PROVIDER_ID) or MSS_PROVIDER_ID),
            enabled=bool(data.get("enabled", False)),
            allow_real_capture=bool(data.get("allow_real_capture", False)),
            allow_fallback=bool(data.get("allow_fallback", False)),
            schema_version=str(data.get("schema_version", MSS_CAPTURE_PROFILE_SCHEMA) or MSS_CAPTURE_PROFILE_SCHEMA),
        )
        profile.validate()
        return profile

    def validate(self) -> None:
        if self.schema_version != MSS_CAPTURE_PROFILE_SCHEMA:
            raise ValueError(f"unsupported MSS capture profile schema: {self.schema_version}")
        if self.provider_id != MSS_PROVIDER_ID:
            raise ValueError(f"unsupported explicit capture provider_id: {self.provider_id}")
        if self.allow_fallback:
            raise ValueError("explicit MSS window capture forbids fallback")
        if self.enabled and not self.allow_real_capture:
            raise ValueError("enabled MSS capture requires allow_real_capture=true")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "provider_id": self.provider_id,
            "enabled": self.enabled,
            "allow_real_capture": self.allow_real_capture,
            "allow_fallback": self.allow_fallback,
        }


class MssWindowClientCaptureProvider:
    """Explicit read-only MSS provider for one WindowBinding client area.

    The provider resolves the bound HWND and live client geometry on every cycle,
    returns raw RGB pixels only, and has no backend-selection, fallback, semantic,
    Runner, or input authority.
    """

    def __init__(
        self,
        window_title: str = "",
        *,
        profile: ExplicitMssWindowCaptureProfile | Mapping[str, Any],
        window_hwnd: int | None = None,
        coordinate_space: str = "window_client",
        window_service: WindowService | None = None,
        mss_provider: ScreenMssHeadlessCaptureProvider | None = None,
    ) -> None:
        self.window_title = str(window_title or "")
        self._target_hwnd = int(window_hwnd) if window_hwnd is not None else None
        if not self.window_title and self._target_hwnd is None:
            raise ValueError("explicit MSS capture requires a WindowBinding title or HWND")
        self.coordinate_space = str(coordinate_space or "window_client")
        self.profile = profile if isinstance(profile, ExplicitMssWindowCaptureProfile) else ExplicitMssWindowCaptureProfile.from_dict(profile)
        if not self.profile.enabled:
            raise ValueError("explicit MSS capture profile is disabled")
        self.window_service = window_service or WindowService()
        self.mss_provider = mss_provider or ScreenMssHeadlessCaptureProvider()
        self._hwnd: int | None = None
        self._window_rect: tuple[int, int, int, int] | None = None
        self._client_rect: tuple[int, int, int, int] | None = None
        self._extended_frame_rect: tuple[int, int, int, int] | None = None
        self._window_dpi = 96
        self._window_generation = 0
        self._backend_generation = 1
        self._geometry_fingerprint: tuple[Any, ...] | None = None
        self._geometry_change_count = 0
        self._capture_count = 0
        self._returned_count = 0
        self._pixel_change_count = 0
        self._frame_hashes: list[str] = []
        self._last_hash = ""
        self._closed = False
        self._close_reason = ""
        self._last_error = ""

    def _resolve_window(self) -> WindowInfo:
        info: WindowInfo | None = None
        if self._hwnd is not None and hasattr(self.window_service, "window_info"):
            try:
                info = self.window_service.window_info(self._hwnd)
            except Exception:
                info = None
        if info is None:
            windows = list(self.window_service.list_windows(include_noise=True))
            if self._target_hwnd is not None:
                matches = [item for item in windows if int(item.hwnd) == self._target_hwnd]
                label = f"HWND=0x{self._target_hwnd:X}"
            else:
                matches = [item for item in windows if item.title == self.window_title]
                label = self.window_title
            if len(matches) != 1:
                raise RuntimeError(f"explicit MSS target window match count must be 1, got {len(matches)}: {label}")
            info = matches[0]
        if info.client_rect is None or info.client_rect.width <= 0 or info.client_rect.height <= 0:
            raise RuntimeError("explicit MSS target client rect unavailable")
        if self._hwnd is not None and int(info.hwnd) != self._hwnd:
            raise RuntimeError("explicit MSS target HWND changed")
        fingerprint = (
            int(info.hwnd),
            info.rect.to_tuple(),
            info.client_rect.to_tuple(),
            info.extended_frame_rect.to_tuple() if info.extended_frame_rect is not None else None,
            int(info.dpi or 96),
        )
        if self._geometry_fingerprint is None:
            self._window_generation = 1
        elif fingerprint != self._geometry_fingerprint:
            self._window_generation += 1
            self._geometry_change_count += 1
        self._geometry_fingerprint = fingerprint
        self._hwnd = int(info.hwnd)
        self.window_title = str(info.title or self.window_title)
        self._window_rect = info.rect.to_xywh()
        self._client_rect = info.client_rect.to_xywh()
        self._extended_frame_rect = info.extended_frame_rect.to_xywh() if info.extended_frame_rect is not None else None
        self._window_dpi = max(1, int(info.dpi or 96))
        return info

    @staticmethod
    def _to_rgb(frame: FrameSnapshot) -> tuple[bytes, str]:
        fmt = str(frame.pixel_format or "").strip().lower()
        payload = frame.data if isinstance(frame.data, bytes) else bytes(frame.data)
        width, height = int(frame.width), int(frame.height)
        if fmt in {"rgb", "rgb8", "rgb24"}:
            expected = width * height * 3
            if len(payload) != expected:
                raise RuntimeError(f"MSS RGB payload size mismatch: expected={expected} actual={len(payload)}")
            return payload, str(frame.pixel_format)
        if fmt not in {"bgra", "bgra8", "bgra32"}:
            raise RuntimeError(f"unsupported MSS capture pixel format: {frame.pixel_format}")
        expected = width * height * 4
        if len(payload) != expected:
            raise RuntimeError(f"MSS BGRA payload size mismatch: expected={expected} actual={len(payload)}")
        # Keep the existing immutable RGB contract while moving the expensive
        # per-pixel channel shuffle out of Python and into NumPy's native loop.
        bgra = np.frombuffer(payload, dtype=np.uint8, count=expected).reshape(height, width, 4)
        rgb = np.empty((height, width, 3), dtype=np.uint8)
        rgb[:, :, 0] = bgra[:, :, 2]
        rgb[:, :, 1] = bgra[:, :, 1]
        rgb[:, :, 2] = bgra[:, :, 0]
        return rgb.tobytes(order="C"), str(frame.pixel_format)

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        if self._closed:
            raise RuntimeError(f"explicit MSS capture closed: {self._close_reason}")
        if region not in (None, (), []):
            raise ValueError("explicit MSS window provider does not accept an ROI override")
        resolve_started = perf_counter()
        info = self._resolve_window()
        window_resolve_ms = (perf_counter() - resolve_started) * 1000.0
        rect = info.client_rect.to_xywh() if info.client_rect is not None else None
        if rect is None:
            raise RuntimeError("explicit MSS client rect unavailable")
        try:
            provider_started = perf_counter()
            result = self.mss_provider.capture_frame(region=rect, frame_id=int(frame_id))
            provider_capture_ms = (perf_counter() - provider_started) * 1000.0
            if not result.ok or result.frame is None or not result.captured:
                raise RuntimeError(result.error or "explicit MSS client capture failed")
            frame = result.frame
            convert_started = perf_counter()
            rgb, source_format = self._to_rgb(frame)
            pixel_format_convert_ms = (perf_counter() - convert_started) * 1000.0
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise
        hash_started = perf_counter()
        digest = hashlib.sha256(rgb).hexdigest()
        frame_hash_ms = (perf_counter() - hash_started) * 1000.0
        if self._last_hash and digest != self._last_hash:
            self._pixel_change_count += 1
        self._last_hash = digest
        self._frame_hashes.append(digest)
        self._frame_hashes = self._frame_hashes[-16:]
        self._capture_count += 1
        self._returned_count += 1
        self._last_error = ""
        capture_stage_timing_ms = dict(dict(frame.metadata or {}).get("capture_stage_timing_ms", {}) or {})
        capture_stage_timing_ms.update(
            {
                "window_resolve_ms": window_resolve_ms,
                "capture_provider_ms": provider_capture_ms,
                "pixel_format_convert_ms": pixel_format_convert_ms,
                "capture_frame_hash_ms": frame_hash_ms,
            }
        )
        return FrameSnapshot(
            width=int(frame.width),
            height=int(frame.height),
            pixel_format="RGB",
            data=rgb,
            bytes_per_line=int(frame.width) * 3,
            frame_id=int(frame.frame_id),
            timestamp=str(frame.timestamp),
            source="mss_window_client",
            provider_id=MSS_PROVIDER_ID,
            coordinate_space=self.coordinate_space,
            region=(0, 0, int(frame.width), int(frame.height)),
            captured_at_monotonic=float(
                getattr(frame, "captured_at_monotonic", 0.0) or 0.0
            ),
            metadata={
                **dict(frame.metadata or {}),
                "contract": MSS_CAPTURE_CONTRACT,
                "provider_id": MSS_PROVIDER_ID,
                "window_title": self.window_title,
                "hwnd": int(info.hwnd),
                "window_generation": int(self._window_generation),
                "backend_generation": int(self._backend_generation),
                "window_rect": list(self._window_rect) if self._window_rect is not None else None,
                "client_rect": list(self._client_rect) if self._client_rect is not None else None,
                "extended_frame_rect": list(self._extended_frame_rect) if self._extended_frame_rect is not None else None,
                "dpi": self._window_dpi,
                "dpi_scale": self._window_dpi / 96.0,
                "raw_surface_size": [int(frame.width), int(frame.height)],
                "normalized_size": [int(frame.width), int(frame.height)],
                "crop_rect": [0, 0, int(frame.width), int(frame.height)],
                "scale": [1.0, 1.0],
                "geometry_source": "live_client_rect",
                "real_capture": True,
                "readonly_capture": True,
                "raw_pixels_only": True,
                "fallback_used": False,
                "no_detection_event_injection": True,
                "no_resolved_evidence_injection": True,
                "no_scene_state_injection": True,
                "no_input": True,
                "source_pixel_format": source_format,
                "pixel_format_convert_backend": "numpy_channel_shuffle",
                "normalized_pixel_format": "RGB",
                "capture_stage_timing_ms": capture_stage_timing_ms,
            },
        )

    def close(self, reason: str = "provider_closed") -> None:
        self._closed = True
        self._close_reason = str(reason or "provider_closed")

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": MSS_CAPTURE_PROFILE_SCHEMA,
            "contract": MSS_CAPTURE_CONTRACT,
            "provider_id": MSS_PROVIDER_ID,
            "window_title": self.window_title,
            "target_hwnd": self._target_hwnd,
            "hwnd": self._hwnd,
            "coordinate_space": self.coordinate_space,
            "window_generation": self._window_generation,
            "backend_generation": self._backend_generation,
            "geometry_change_count": self._geometry_change_count,
            "window_rect": list(self._window_rect) if self._window_rect is not None else None,
            "client_rect": list(self._client_rect) if self._client_rect is not None else None,
            "extended_frame_rect": list(self._extended_frame_rect) if self._extended_frame_rect is not None else None,
            "dpi": self._window_dpi,
            "dpi_scale": self._window_dpi / 96.0,
            "capture_count": self._capture_count,
            "returned_count": self._returned_count,
            "pixel_change_count": self._pixel_change_count,
            "distinct_recent_frame_hashes": len(set(self._frame_hashes)),
            "real_capture": self._capture_count > 0,
            "raw_pixels_only": True,
            "fallback_allowed": False,
            "fallback_used": False,
            "real_input": False,
            "closed": self._closed,
            "close_reason": self._close_reason,
            "last_error": self._last_error,
        }


def create_explicit_mss_provider(
    perception_profile: Any,
    *,
    window_title: str = "",
    window_hwnd: int | None = None,
    window_service: WindowService | None = None,
    mss_provider: ScreenMssHeadlessCaptureProvider | None = None,
) -> MssWindowClientCaptureProvider:
    capture_backend = getattr(perception_profile, "capture_backend", None)
    if capture_backend is None and isinstance(perception_profile, Mapping):
        capture_backend = perception_profile.get("capture_backend", {})
    profile = ExplicitMssWindowCaptureProfile.from_dict(capture_backend or {})
    coordinate_space = getattr(perception_profile, "coordinate_space", None)
    if coordinate_space is None and isinstance(perception_profile, Mapping):
        coordinate_space = perception_profile.get("coordinate_space", "window_client")
    return MssWindowClientCaptureProvider(
        window_title,
        profile=profile,
        window_hwnd=window_hwnd,
        coordinate_space=str(coordinate_space or "window_client"),
        window_service=window_service,
        mss_provider=mss_provider,
    )


__all__ = [
    "ExplicitMssWindowCaptureProfile",
    "MSS_CAPTURE_CONTRACT",
    "MSS_CAPTURE_PROFILE_SCHEMA",
    "MSS_PROVIDER_ID",
    "MssWindowClientCaptureProvider",
    "create_explicit_mss_provider",
]
