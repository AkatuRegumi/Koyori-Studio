from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

import sys
import atexit
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Mapping

from automation_studio.runtime_plan.capture_contract import (
    CaptureProviderTransientIdle,
    FrameSnapshot,
)
from automation_studio.services.window_service import WindowInfo, WindowService

WGC_CAPTURE_PROFILE_SCHEMA = "explicit_wgc_window_capture_profile_v0_1"
WGC_CAPTURE_CONTRACT = "explicit_wgc_window_raw_pixels_no_fallback_v0_1"
WGC_PROVIDER_ID = "wgc_window"
WGC_PACKAGE_NAME = "windows-capture"
WGC_PACKAGE_VERSION = "2.0.0"
WGC_CLOSE_TIMEOUT_SECONDS = 3.0
WGC_CLOSE_QUIET_PERIOD_SECONDS = 0.05
WGC_CLOSE_POLL_SECONDS = 0.01
WGC_TIMING_RETENTION_CAPACITY = 4096

_process_mta_lock = threading.Lock()
_process_mta_cookie = None
_process_mta_api = None


def _retain_process_mta() -> None:
    """Match the SDK's process-cached WinRT factories, not capture-thread life.

    The observed native crash dereferenced a vtable in unloaded WinTypes.dll.
    A process-owned COM usage reference prevents last-worker MTA teardown
    between fully stopped native sessions. It owns no frame/capture thread.
    """
    global _process_mta_cookie, _process_mta_api
    with _process_mta_lock:
        if _process_mta_cookie is not None:
            return
        import ctypes
        api = ctypes.WinDLL("ole32", use_last_error=True)
        api.CoIncrementMTAUsage.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        api.CoIncrementMTAUsage.restype = ctypes.c_long
        api.CoDecrementMTAUsage.argtypes = [ctypes.c_void_p]
        api.CoDecrementMTAUsage.restype = ctypes.c_long
        cookie = ctypes.c_void_p()
        hr = api.CoIncrementMTAUsage(ctypes.byref(cookie))
        if hr < 0:
            raise RuntimeError(f"WGC_PROCESS_MTA_INIT_FAILED: HRESULT=0x{hr & 0xffffffff:08X}")
        _process_mta_api, _process_mta_cookie = api, cookie
        atexit.register(_release_process_mta)


def _release_process_mta() -> None:
    global _process_mta_cookie
    with _process_mta_lock:
        cookie, _process_mta_cookie = _process_mta_cookie, None
        if cookie is not None:
            _process_mta_api.CoDecrementMTAUsage(cookie)


class _BoundedTimingSeries:
    """Bounded recent raw timings plus exact lifetime aggregates.

    Raw samples are retained only for a fixed recent window so a Resident/WGC
    session cannot grow memory linearly with frame count. Lifetime count/sum/
    min/max stay exact; percentiles are explicitly recent-window statistics.
    """

    __slots__ = (
        "capacity",
        "_recent",
        "_count",
        "_sum",
        "_min",
        "_max",
        "_lock",
    )

    def __init__(self, capacity: int = WGC_TIMING_RETENTION_CAPACITY) -> None:
        resolved = max(32, int(capacity))
        self.capacity = resolved
        self._recent: deque[float] = deque(maxlen=resolved)
        self._count = 0
        self._sum = 0.0
        self._min: float | None = None
        self._max: float | None = None
        self._lock = threading.Lock()

    def append(self, value: float) -> None:
        sample = float(value)
        with self._lock:
            self._recent.append(sample)
            self._count += 1
            self._sum += sample
            self._min = sample if self._min is None else min(self._min, sample)
            self._max = sample if self._max is None else max(self._max, sample)

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._count = 0
            self._sum = 0.0
            self._min = None
            self._max = None

    def snapshot(self) -> tuple[list[float], int, float, float | None, float | None]:
        with self._lock:
            return (
                list(self._recent),
                int(self._count),
                float(self._sum),
                self._min,
                self._max,
            )

    def __len__(self) -> int:
        with self._lock:
            return len(self._recent)


@dataclass(frozen=True)
class ExplicitWgcCaptureProfile:
    provider_id: str = WGC_PROVIDER_ID
    enabled: bool = False
    allow_real_capture: bool = False
    allow_fallback: bool = False
    cursor_capture: bool = False
    draw_border: bool = False
    first_frame_timeout_ms: int = 5000
    max_frame_wait_ms: int = 250
    require_fresh_frame: bool = False
    schema_version: str = WGC_CAPTURE_PROFILE_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "ExplicitWgcCaptureProfile":
        data = dict(value or {})
        profile = cls(
            provider_id=str(data.get("provider_id", WGC_PROVIDER_ID) or WGC_PROVIDER_ID),
            enabled=bool(data.get("enabled", False)),
            allow_real_capture=bool(data.get("allow_real_capture", False)),
            allow_fallback=bool(data.get("allow_fallback", False)),
            cursor_capture=bool(data.get("cursor_capture", False)),
            draw_border=bool(data.get("draw_border", False)),
            first_frame_timeout_ms=max(100, int(data.get("first_frame_timeout_ms", 5000) or 5000)),
            max_frame_wait_ms=max(1, int(data.get("max_frame_wait_ms", 250) or 250)),
            require_fresh_frame=bool(data.get("require_fresh_frame", False)),
            schema_version=str(data.get("schema_version", WGC_CAPTURE_PROFILE_SCHEMA) or WGC_CAPTURE_PROFILE_SCHEMA),
        )
        profile.validate()
        return profile

    def validate(self) -> None:
        if self.schema_version != WGC_CAPTURE_PROFILE_SCHEMA:
            raise ValueError(f"unsupported WGC capture profile schema: {self.schema_version}")
        if self.provider_id != WGC_PROVIDER_ID:
            raise ValueError(f"unsupported explicit capture provider_id: {self.provider_id}")
        if self.allow_fallback:
            raise ValueError("explicit WGC capture forbids fallback")
        if self.enabled and not self.allow_real_capture:
            raise ValueError("enabled WGC capture requires allow_real_capture=true")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "provider_id": self.provider_id,
            "enabled": self.enabled,
            "allow_real_capture": self.allow_real_capture,
            "allow_fallback": self.allow_fallback,
            "cursor_capture": self.cursor_capture,
            "draw_border": self.draw_border,
            "first_frame_timeout_ms": self.first_frame_timeout_ms,
            "max_frame_wait_ms": self.max_frame_wait_ms,
            "require_fresh_frame": self.require_fresh_frame,
        }


@dataclass(frozen=True)
class _RawWgcFrame:
    width: int
    height: int
    rgb: bytes
    source_sequence: int
    request_generation: int
    captured_at_monotonic: float
    conversion_stage_timing_ms: tuple[tuple[str, float], ...] = ()
    system_relative_time_100ns: int = 0


class WgcWindowCaptureProvider:
    """Explicit, read-only WGC window provider.

    It only returns raw RGB pixels. It has no DetectionEvent, SceneState,
    RuntimePlan, Runner, input, fallback, or backend-selection authority.
    """

    def __init__(
        self,
        window_title: str = "",
        *,
        profile: ExplicitWgcCaptureProfile | Mapping[str, Any],
        window_hwnd: int | None = None,
        coordinate_space: str = "window_client",
        window_service: WindowService | None = None,
        windows_capture_module: Any | None = None,
    ) -> None:
        self.window_title = str(window_title or "")
        self._target_hwnd = int(window_hwnd) if window_hwnd is not None else None
        if not self.window_title and self._target_hwnd is None:
            raise ValueError("explicit WGC capture requires a WindowBinding title or HWND")
        self.coordinate_space = str(coordinate_space or "window_client")
        self.profile = profile if isinstance(profile, ExplicitWgcCaptureProfile) else ExplicitWgcCaptureProfile.from_dict(profile)
        if not self.profile.enabled:
            raise ValueError("explicit WGC capture profile is disabled")
        self.window_service = window_service or WindowService()
        self._module = windows_capture_module
        self._condition = threading.Condition()
        self._capture_request_lock = threading.Lock()
        self._capture: Any | None = None
        # ``_capture_session_control`` is the externally controllable handle
        # returned by windows-capture ``start_free_threaded()``. The callback
        # control stored in ``_capture_control`` is only a per-callback stop flag
        # on windows-capture 2.0.0 and must not be treated as the session owner.
        self._capture_session_control: Any | None = None
        self._capture_control: Any | None = None
        self._capture_thread: Any | None = None
        self._external_capture_control_retained = False
        self._control_stop_requested = False
        self._control_is_finished: bool | None = None
        self._control_wait_completed = False
        self._session_finished_observed = False
        self._callbacks_after_session_finished = 0
        self._active_callback_count = 0
        self._quiescent = False
        self._latest: _RawWgcFrame | None = None
        self._started = False
        self._closed = False
        self._close_reason = ""
        self._error = ""
        self._source_sequence = 0
        self._callback_count = 0
        self._converted_count = 0
        self._capture_count = 0
        self._returned_count = 0
        self._last_returned_source_sequence = 0
        self._dropped_before_copy_count = 0
        self._dropped_before_conversion_count = 0
        self._latest_replacement_count = 0
        self._converted_but_request_invalidated_count = 0
        self._normalization_failure_count = 0
        self._converted_bytes = 0
        self._conversion_in_progress = False
        self._request_generation = 0
        self._pending_request_generation = 0
        self._claimed_request_generation = 0
        self._completed_request_generation = 0
        self._pending_request_deadline_monotonic = 0.0
        self._pending_request_created_monotonic = 0.0
        self._pending_request_qpc = 0.0
        self._pending_request_require_fresh_frame = False
        self._pending_request_window_generation = 0
        self._pending_request_backend_generation = 0
        self._completed_request_ready_monotonic = 0.0
        self._max_pending_request_count = 0
        self._backend_generation = 1
        self._conversion_ms_samples = _BoundedTimingSeries()
        self._native_surface_to_cpu_array_ms_samples = _BoundedTimingSeries()
        self._rgb_export_ms_samples = _BoundedTimingSeries()
        self._client_normalization_ms_samples = _BoundedTimingSeries()
        self._capture_frame_total_ms_samples = _BoundedTimingSeries()
        self._callback_to_ready_ms_samples = _BoundedTimingSeries()
        self._consumer_wait_ms_samples = _BoundedTimingSeries()
        self._last_return_error = ""
        self._last_normalization: dict[str, Any] = {}
        self._last_normalized_size: tuple[int, int] | None = None
        self._last_pixel_conversion_mode = ""
        self._vectorized_conversion_count = 0
        self._scalar_conversion_count = 0
        self._closing = False
        self._close_completed = False
        self._callbacks_rejected_during_close_count = 0
        self._post_close_callback_count = 0
        self._last_callback_monotonic = 0.0
        self._capture_thread_joined = False
        self._capture_thread_alive_after_close: bool | None = None
        self._close_wait_ms = 0.0
        self._close_error = ""
        self._hwnd: int | None = None
        self._window_rect: tuple[int, int, int, int] | None = None
        self._client_rect: tuple[int, int, int, int] | None = None
        self._extended_frame_rect: tuple[int, int, int, int] | None = None
        self._window_dpi: int = 96
        self._window_generation: int = 0
        self._geometry_fingerprint: tuple[Any, ...] | None = None
        self._geometry_change_count: int = 0

    @staticmethod
    def _timing_summary(values: _BoundedTimingSeries) -> dict[str, Any]:
        recent, lifetime_count, lifetime_sum, lifetime_min, lifetime_max = values.snapshot()
        ordered = sorted(float(item) for item in recent)
        if not ordered:
            return {
                "count": 0,
                "min_ms": None,
                "max_ms": None,
                "mean_ms": None,
                "p50_ms": None,
                "p95_ms": None,
                "p99_ms": None,
                "retained_count": 0,
                "retention_capacity": values.capacity,
                "retention_bounded": True,
                "percentile_scope": "recent_window",
            }

        def percentile(fraction: float) -> float:
            index = max(0, min(len(ordered) - 1, int(round((len(ordered) - 1) * fraction))))
            return ordered[index]

        return {
            "count": lifetime_count,
            "min_ms": lifetime_min,
            "max_ms": lifetime_max,
            "mean_ms": lifetime_sum / lifetime_count,
            "p50_ms": percentile(0.50),
            "p95_ms": percentile(0.95),
            "p99_ms": percentile(0.99),
            "retained_count": len(ordered),
            "retention_capacity": values.capacity,
            "retention_bounded": True,
            "percentile_scope": "recent_window",
        }

    @staticmethod
    def _load_module() -> Any:
        try:
            import windows_capture  # type: ignore
        except Exception as exc:
            raise RuntimeError(
                f"{WGC_PACKAGE_NAME}=={WGC_PACKAGE_VERSION} is required for explicit WGC capture: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        _retain_process_mta()
        return windows_capture

    def _resolve_window(self) -> WindowInfo:
        # Resolve the WindowBinding once, then refresh live geometry by HWND on
        # every capture cycle. The adapter never chooses a different target.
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
                binding_label = f"HWND=0x{self._target_hwnd:X}"
            else:
                matches = [item for item in windows if item.title == self.window_title]
                binding_label = self.window_title
            if len(matches) != 1:
                raise RuntimeError(f"explicit WGC target window match count must be 1, got {len(matches)}: {binding_label}")
            info = matches[0]

        if info.client_rect is None or info.client_rect.width <= 0 or info.client_rect.height <= 0:
            raise RuntimeError("explicit WGC target client rect unavailable")
        if self._hwnd is not None and int(info.hwnd) != self._hwnd:
            raise RuntimeError("explicit WGC target HWND changed")

        self.window_title = str(info.title or self.window_title)
        window_rect = info.rect.to_xywh()
        client_rect = info.client_rect.to_xywh()
        extended = info.extended_frame_rect.to_xywh() if info.extended_frame_rect is not None else None
        dpi = max(1, int(info.dpi or 96))
        fingerprint = (
            int(info.hwnd),
            info.rect.to_tuple(),
            info.client_rect.to_tuple(),
            info.extended_frame_rect.to_tuple() if info.extended_frame_rect is not None else None,
            dpi,
        )
        if self._geometry_fingerprint is None:
            self._window_generation = 1
        elif fingerprint != self._geometry_fingerprint:
            self._window_generation += 1
            self._geometry_change_count += 1
        self._geometry_fingerprint = fingerprint
        self._hwnd = int(info.hwnd)
        self._window_rect = window_rect
        self._client_rect = client_rect
        self._extended_frame_rect = extended
        self._window_dpi = dpi
        return info

    @staticmethod
    def _array_shape(value: Any) -> tuple[int, ...]:
        raw = getattr(value, "shape", ())
        return tuple(int(item) for item in raw) if raw else ()

    @staticmethod
    def _array_bytes(value: Any) -> bytes:
        if hasattr(value, "tobytes"):
            return bytes(value.tobytes())
        if hasattr(value, "to_bytes"):
            return bytes(value.to_bytes())
        return bytes(value)

    @classmethod
    def _bgr_like_array_to_rgb_bytes(
        cls,
        value: Any,
        *,
        width: int,
        height: int,
        channels: int,
    ) -> tuple[bytes, str]:
        """Convert a numpy-like BGR/BGRA image without a Python pixel loop.

        windows-capture exposes numpy-backed frame buffers on the real Python
        path. Channel slicing and ``copy().tobytes()`` execute in the array
        implementation instead of monopolising the Python GIL for every pixel.
        Lightweight test doubles and non-array compatibility objects retain the
        bounded scalar fallback below.
        """
        expected = int(width) * int(height) * int(channels)
        rgb_expected = int(width) * int(height) * 3

        try:
            # ``[..., :3]`` drops alpha for BGRA; ``[..., ::-1]`` changes
            # BGR ordering to RGB. A copy makes negative-stride views contiguous
            # before exporting bytes. This intentionally avoids importing numpy
            # in the capture adapter: any numpy-compatible array can provide the
            # operation, while the scalar path remains available.
            view = value[..., :3][..., ::-1]
            if hasattr(view, "copy"):
                view = view.copy()
            raw_rgb = cls._array_bytes(view)
            if len(raw_rgb) == rgb_expected:
                return raw_rgb, "vectorized_array_channel_reorder"
        except Exception:
            # Compatibility objects used by older package shapes or focused test
            # doubles may not support multidimensional slicing. Fall through to
            # the exact scalar conversion rather than broadening the contract.
            pass

        raw = cls._array_bytes(value)
        if len(raw) != expected:
            raise RuntimeError(
                f"WGC array payload size mismatch: expected={expected} actual={len(raw)}"
            )
        rgb = bytearray(rgb_expected)
        target = 0
        for source in range(0, expected, channels):
            rgb[target] = raw[source + 2]
            rgb[target + 1] = raw[source + 1]
            rgb[target + 2] = raw[source]
            target += 3
        return bytes(rgb), "scalar_compatibility_channel_reorder"

    @classmethod
    def _frame_to_rgb_with_timing(
        cls, frame: Any
    ) -> tuple[int, int, bytes, str, dict[str, float]]:
        """Expose the current WGC CPU materialization boundary precisely.

        The windows-capture Python package does not expose GPU readback and BGR
        conversion as separate operations. ``native_surface_to_cpu_array_ms``
        therefore measures the combined native-frame-to-CPU-array boundary,
        while ``rgb_export_ms`` measures CPU channel reorder and byte export.
        """
        timing: dict[str, float] = {}

        if hasattr(frame, "convert_to_bgr"):
            surface_started = time.perf_counter_ns()
            converted = frame.convert_to_bgr()
            buffer = getattr(converted, "frame_buffer", None)
            shape = cls._array_shape(buffer)
            timing["native_surface_to_cpu_array_ms"] = max(
                0.0, (time.perf_counter_ns() - surface_started) / 1_000_000.0
            )
            if len(shape) == 3 and shape[2] == 3:
                height, width, _channels = shape
                export_started = time.perf_counter_ns()
                rgb, mode = cls._bgr_like_array_to_rgb_bytes(
                    buffer, width=width, height=height, channels=3
                )
                timing["rgb_export_ms"] = max(
                    0.0, (time.perf_counter_ns() - export_started) / 1_000_000.0
                )
                timing["pixel_format_convert_ms"] = (
                    timing["native_surface_to_cpu_array_ms"] + timing["rgb_export_ms"]
                )
                return width, height, rgb, mode, timing

        if hasattr(frame, "to_numpy"):
            surface_started = time.perf_counter_ns()
            array = frame.to_numpy(copy=True)
            shape = cls._array_shape(array)
            timing["native_surface_to_cpu_array_ms"] = max(
                0.0, (time.perf_counter_ns() - surface_started) / 1_000_000.0
            )
            if len(shape) == 3 and shape[2] in {3, 4}:
                height, width, channels = shape
                export_started = time.perf_counter_ns()
                rgb, mode = cls._bgr_like_array_to_rgb_bytes(
                    array, width=width, height=height, channels=channels
                )
                timing["rgb_export_ms"] = max(
                    0.0, (time.perf_counter_ns() - export_started) / 1_000_000.0
                )
                timing["pixel_format_convert_ms"] = (
                    timing["native_surface_to_cpu_array_ms"] + timing["rgb_export_ms"]
                )
                return width, height, rgb, mode, timing

        raise RuntimeError("WGC frame exposes no supported raw pixel conversion API")

    @classmethod
    def _frame_to_rgb(cls, frame: Any) -> tuple[int, int, bytes, str]:
        width, height, rgb, mode, _timing = cls._frame_to_rgb_with_timing(frame)
        return width, height, rgb, mode

    @staticmethod
    def _crop_rgb(rgb: bytes, width: int, height: int, *, x: int, y: int, crop_width: int, crop_height: int) -> bytes:
        if x < 0 or y < 0 or crop_width <= 0 or crop_height <= 0:
            raise RuntimeError("invalid WGC client crop geometry")
        if x + crop_width > width or y + crop_height > height:
            raise RuntimeError(
                f"WGC client crop exceeds frame: frame={width}x{height} crop={x},{y},{crop_width},{crop_height}"
            )
        if x == 0 and y == 0 and crop_width == width and crop_height == height:
            return rgb
        stride = width * 3
        row_bytes = crop_width * 3
        output = bytearray(crop_height * row_bytes)
        target = 0
        for row in range(y, y + crop_height):
            start = row * stride + x * 3
            output[target : target + row_bytes] = rgb[start : start + row_bytes]
            target += row_bytes
        return bytes(output)

    @staticmethod
    def _crop_fits(*, frame_width: int, frame_height: int, x: int, y: int, width: int, height: int) -> bool:
        return (
            x >= 0
            and y >= 0
            and width > 0
            and height > 0
            and x + width <= frame_width
            and y + height <= frame_height
        )

    @staticmethod
    def _resize_rgb_nearest(
        rgb: bytes,
        width: int,
        height: int,
        *,
        target_width: int,
        target_height: int,
    ) -> bytes:
        if width <= 0 or height <= 0 or target_width <= 0 or target_height <= 0:
            raise RuntimeError("invalid WGC resize geometry")
        if len(rgb) != width * height * 3:
            raise RuntimeError("WGC resize payload size mismatch")
        if width == target_width and height == target_height:
            return rgb
        output = bytearray(target_width * target_height * 3)
        target = 0
        for target_y in range(target_height):
            source_y = min(height - 1, (target_y * height) // target_height)
            source_row = source_y * width * 3
            for target_x in range(target_width):
                source_x = min(width - 1, (target_x * width) // target_width)
                source = source_row + source_x * 3
                output[target : target + 3] = rgb[source : source + 3]
                target += 3
        return bytes(output)

    def _normalize_client_area(self, raw: _RawWgcFrame, info: WindowInfo) -> tuple[int, int, bytes, dict[str, Any]]:
        """Map one exact-window WGC surface into the live window-client space.

        The authoritative target size is resolved from WindowService for this
        capture cycle. No Blueprint fixture width/height is consulted. WGC may
        expose either the client surface or the DWM-visible framed surface; the
        latter is cropped with live client offsets. Uniform DPI scaling is
        normalized only after that mapping. Unrelated surfaces fail closed.
        """
        client = info.client_rect
        assert client is not None
        client_width, client_height = client.width, client.height
        window = info.rect
        extended = info.extended_frame_rect
        dpi = max(1, int(info.dpi or 96))
        dpi_scale = dpi / 96.0

        common = {
            "capture_target": "window_client",
            "coordinate_space": self.coordinate_space,
            "window_generation": int(self._window_generation),
            "dpi": dpi,
            "dpi_scale": dpi_scale,
            "raw_surface_size": [raw.width, raw.height],
            "wgc_raw_surface_size": [raw.width, raw.height],
            "live_window_rect": list(window.to_tuple()),
            "live_client_rect": list(client.to_tuple()),
            "live_extended_frame_rect": list(extended.to_tuple()) if extended is not None else None,
            "win32_window_size": [window.width, window.height],
            "win32_client_size": [client_width, client_height],
            "win32_client_offset": [client.left - window.left, client.top - window.top],
        }

        def finish(
            width: int,
            height: int,
            rgb: bytes,
            *,
            mode: str,
            crop_rect: tuple[int, int, int, int],
            scale: tuple[float, float] = (1.0, 1.0),
            geometry_source: str,
            resampled: bool = False,
            warning: str = "",
        ) -> tuple[int, int, bytes, dict[str, Any]]:
            metadata = {
                **common,
                "client_crop_mode": mode,
                "geometry_source": geometry_source,
                "crop_rect": list(crop_rect),
                "client_crop": list(crop_rect),
                "scale": [float(scale[0]), float(scale[1])],
                "geometry_scale": [float(scale[0]), float(scale[1])],
                "normalized_size": [int(width), int(height)],
                "normalized_client_size": [int(width), int(height)],
                "resampled": bool(resampled),
                "geometry_mismatch_tolerated": bool(resampled or warning),
            }
            if warning:
                metadata["geometry_warning"] = warning
            self._last_normalization = dict(metadata)
            self._last_normalized_size = (int(width), int(height))
            return int(width), int(height), rgb, metadata

        if raw.width == client_width and raw.height == client_height:
            return finish(
                raw.width, raw.height, raw.rgb,
                mode="already_live_client_sized",
                crop_rect=(0, 0, raw.width, raw.height),
                geometry_source="live_client_rect",
            )

        # Some WGC implementations expose the client surface directly in
        # physical pixels while WindowService reports a logical client rect.
        # Check this before framed-surface mapping only when the scale is
        # meaningfully different from 1.0; tiny differences belong to the
        # bounded rounding branch below.
        client_scale_x = raw.width / float(client_width)
        client_scale_y = raw.height / float(client_height)
        client_scale_tolerance = max(0.02, 2.0 / max(1.0, float(min(raw.width, raw.height))))
        meaningful_client_scale = abs(client_scale_x - 1.0) >= 0.02 or abs(client_scale_y - 1.0) >= 0.02
        if (
            meaningful_client_scale
            and abs(client_scale_x - client_scale_y) <= client_scale_tolerance
            and 0.5 <= client_scale_x <= 4.0
            and 0.5 <= client_scale_y <= 4.0
        ):
            normalized = self._resize_rgb_nearest(
                raw.rgb, raw.width, raw.height,
                target_width=client_width, target_height=client_height,
            )
            return finish(
                client_width, client_height, normalized,
                mode="dpi_scaled_client_surface_resampled",
                crop_rect=(0, 0, raw.width, raw.height),
                scale=(client_scale_x, client_scale_y),
                geometry_source="live_client_rect",
                resampled=True,
                warning="wgc_surface_uniformly_scaled_from_live_client",
            )

        # Prefer the DWM-visible frame because WGC normally captures this
        # surface, while GetWindowRect may include invisible resize borders.
        frame_rect = extended if extended is not None else window
        frame_source = "dwm_extended_frame_bounds" if extended is not None else "get_window_rect"
        if frame_rect.width > 0 and frame_rect.height > 0:
            frame_scale_x = raw.width / float(frame_rect.width)
            frame_scale_y = raw.height / float(frame_rect.height)
            scale_tolerance = max(0.02, 2.0 / max(1.0, float(min(raw.width, raw.height))))
            uniform_frame_scale = abs(frame_scale_x - frame_scale_y) <= scale_tolerance
            plausible_frame_scale = 0.5 <= frame_scale_x <= 4.0 and 0.5 <= frame_scale_y <= 4.0

            # ClientToScreen and DWM bounds normally share screen coordinates.
            # This directly handles the observed 762x292 WGC surface for a
            # 776x299 GetWindowRect and 760x260 client area.
            client_x_on_frame = client.left - frame_rect.left
            client_y_on_frame = client.top - frame_rect.top
            mapped_x = int(round(client_x_on_frame * frame_scale_x))
            mapped_y = int(round(client_y_on_frame * frame_scale_y))
            mapped_width = int(round(client_width * frame_scale_x))
            mapped_height = int(round(client_height * frame_scale_y))

            if uniform_frame_scale and plausible_frame_scale and self._crop_fits(
                frame_width=raw.width,
                frame_height=raw.height,
                x=mapped_x,
                y=mapped_y,
                width=mapped_width,
                height=mapped_height,
            ):
                cropped = self._crop_rgb(
                    raw.rgb, raw.width, raw.height,
                    x=mapped_x, y=mapped_y,
                    crop_width=mapped_width, crop_height=mapped_height,
                )
                meaningful_scale = abs(frame_scale_x - 1.0) >= 0.02 or abs(frame_scale_y - 1.0) >= 0.02
                if meaningful_scale or mapped_width != client_width or mapped_height != client_height:
                    cropped = self._resize_rgb_nearest(
                        cropped, mapped_width, mapped_height,
                        target_width=client_width, target_height=client_height,
                    )
                    mode = (
                        "dpi_scaled_visible_frame_to_live_client_crop_resampled"
                        if extended is not None
                        else "dpi_scaled_window_to_client_rect"
                    )
                    resampled = True
                else:
                    mode = "visible_frame_to_live_client_crop"
                    resampled = False
                return finish(
                    client_width, client_height, cropped,
                    mode=mode,
                    crop_rect=(mapped_x, mapped_y, mapped_width, mapped_height),
                    scale=(frame_scale_x, frame_scale_y),
                    geometry_source=frame_source,
                    resampled=resampled,
                )

            # Fallback for environments where GetWindowRect carries invisible
            # borders but DWM coordinates are unavailable or virtualized. Use
            # the live non-client margins, subtract DWM-visible trims, and map
            # only when the resulting crop is bounded.
            if extended is not None:
                left_margin = client.left - window.left
                top_margin = client.top - window.top
                right_margin = window.right - client.right
                bottom_margin = window.bottom - client.bottom
                trim_left = extended.left - window.left
                trim_top = extended.top - window.top
                trim_right = window.right - extended.right
                trim_bottom = window.bottom - extended.bottom
                visible_left = max(0, left_margin - trim_left)
                visible_top = max(0, top_margin - trim_top)
                visible_right = max(0, right_margin - trim_right)
                visible_bottom = max(0, bottom_margin - trim_bottom)
                crop_x = int(round(visible_left * frame_scale_x))
                crop_y = int(round(visible_top * frame_scale_y))
                crop_width = raw.width - crop_x - int(round(visible_right * frame_scale_x))
                crop_height = raw.height - crop_y - int(round(visible_bottom * frame_scale_y))
                if uniform_frame_scale and plausible_frame_scale and self._crop_fits(
                    frame_width=raw.width, frame_height=raw.height,
                    x=crop_x, y=crop_y, width=crop_width, height=crop_height,
                ) and abs(crop_width - int(round(client_width * frame_scale_x))) <= 3 and abs(crop_height - int(round(client_height * frame_scale_y))) <= 3:
                    cropped = self._crop_rgb(
                        raw.rgb, raw.width, raw.height,
                        x=crop_x, y=crop_y, crop_width=crop_width, crop_height=crop_height,
                    )
                    if crop_width != client_width or crop_height != client_height:
                        cropped = self._resize_rgb_nearest(
                            cropped, crop_width, crop_height,
                            target_width=client_width, target_height=client_height,
                        )
                    return finish(
                        client_width, client_height, cropped,
                        mode="visible_nonclient_margin_crop_resampled" if (crop_width, crop_height) != (client_width, client_height) else "visible_nonclient_margin_crop",
                        crop_rect=(crop_x, crop_y, crop_width, crop_height),
                        scale=(frame_scale_x, frame_scale_y),
                        geometry_source="dwm_visible_margin_reconciliation",
                        resampled=(crop_width, crop_height) != (client_width, client_height),
                        warning="client_offsets_reconciled_against_invisible_window_borders",
                    )

        # Only tiny rounding/invisible-border residuals may be normalized as a
        # last resort. This is based on the current live client geometry, never
        # a saved fixture size.
        delta_width = abs(raw.width - client_width)
        delta_height = abs(raw.height - client_height)
        client_aspect = client_width / float(client_height)
        raw_aspect = raw.width / float(raw.height)
        aspect_error = abs((raw_aspect / client_aspect) - 1.0) if client_aspect > 0 else 1.0
        residual_limit_w = max(3, int(round(client_width * 0.02)))
        residual_limit_h = max(3, int(round(client_height * 0.02)))
        if delta_width <= residual_limit_w and delta_height <= residual_limit_h and aspect_error <= 0.03:
            normalized = self._resize_rgb_nearest(
                raw.rgb, raw.width, raw.height,
                target_width=client_width, target_height=client_height,
            )
            return finish(
                client_width, client_height, normalized,
                mode="bounded_client_surface_resampled",
                crop_rect=(0, 0, raw.width, raw.height),
                scale=(client_scale_x, client_scale_y),
                geometry_source="live_client_rect",
                resampled=True,
                warning="small_live_geometry_rounding_resampled",
            )

        area_ratio = (raw.width * raw.height) / float(max(1, client_width * client_height))
        raise RuntimeError(
            "WGC capture-item surface does not match the live target window client area: "
            f"raw={raw.width}x{raw.height} client={client_width}x{client_height} "
            f"window={window.width}x{window.height} "
            f"extended={(str(extended.width) + 'x' + str(extended.height)) if extended is not None else 'unavailable'} "
            f"dpi={dpi} aspect_error={aspect_error:.4f} area_ratio={area_ratio:.4f}; "
            "refusing oversized or unrelated surface"
        )

    def _on_frame_arrived(self, frame: Any, capture_control: Any) -> None:
        """Track callback lifetime around the payload-processing implementation."""
        with self._condition:
            self._active_callback_count += 1
            if self._session_finished_observed:
                self._callbacks_after_session_finished += 1
        try:
            self._on_frame_arrived_impl(frame, capture_control)
        finally:
            with self._condition:
                self._active_callback_count = max(0, self._active_callback_count - 1)
                # Callback completion is a lifecycle wake-up only when a close
                # barrier may actually be waiting for the final active callback.
                # During ordinary capture, superseded/completed-request callback
                # floods must remain notify-free or they recreate the wake/lock
                # storm fixed by hotfix4.
                if (
                    self._active_callback_count == 0
                    and (
                        self._closing
                        or self._closed
                        or self._session_finished_observed
                    )
                ):
                    self._condition.notify_all()

    def _on_frame_arrived_impl(self, frame: Any, capture_control: Any) -> None:
        # Demand-driven backpressure: an expensive WGC frame extraction/channel
        # conversion is allowed only when one product consumer is waiting for a
        # frame. Superseded callbacks are rejected before touching the WGC frame
        # surface. The provider maintains at most one outstanding request and
        # never exposes Runner/Observer/Blueprint semantics to this callback.
        reject_after_close = False
        with self._condition:
            self._capture_control = capture_control
            self._callback_count += 1
            self._last_callback_monotonic = time.monotonic()
            if self._close_completed:
                # A callback after close returned is a lifecycle failure. Reject
                # it without touching frame payload or released provider state.
                self._post_close_callback_count += 1
                reject_after_close = True
            elif self._closing or self._closed:
                # During bounded shutdown, reject the callback before any WGC
                # frame extraction. Its own InternalCaptureControl belongs to
                # this callback and is the only safe stop signal for the
                # blocking-start compatibility path.
                self._callbacks_rejected_during_close_count += 1
                reject_after_close = True
            request_generation = int(self._pending_request_generation)

        if reject_after_close:
            try:
                capture_control.stop()
            except Exception:
                pass
            return

        with self._condition:
            request_generation = int(self._pending_request_generation)
            if request_generation <= 0:
                # Idle callbacks carry no completion state. Do not notify the
                # waiting condition here: high-frequency WGC callbacks can
                # otherwise create a wake/lock storm that delays the actual
                # consumer after its requested frame is already ready.
                self._dropped_before_copy_count += 1
                self._dropped_before_conversion_count += 1
                return
            if (
                self._conversion_in_progress
                or self._claimed_request_generation == request_generation
                or self._completed_request_generation == request_generation
            ):
                # A request is already claimed or completed. This callback is
                # superseded and must be dropped without another notify_all();
                # only the callback that publishes the requested generation
                # wakes the consumer.
                self._dropped_before_copy_count += 1
                self._dropped_before_conversion_count += 1
                return

            request_deadline = float(self._pending_request_deadline_monotonic)
            request_created = float(self._pending_request_created_monotonic)
            request_window_generation = int(self._pending_request_window_generation)
            request_backend_generation = int(self._pending_request_backend_generation)
            require_fresh_frame = self._pending_request_require_fresh_frame
            self._claimed_request_generation = request_generation
            self._conversion_in_progress = True

        conversion_started = time.perf_counter_ns()
        try:
            system_relative_time = int(frame.timespan)
            sample_qpc = system_relative_time / 10_000_000.0
            monotonic_now = time.monotonic()
            qpc_now = time.perf_counter()
            if system_relative_time <= 0:
                raise RuntimeError("WGC_FRAME_SYSTEM_RELATIVE_TIME_REQUIRED")
            if require_fresh_frame and sample_qpc <= self._pending_request_qpc:
                with self._condition:
                    self._conversion_in_progress = False
                    self._claimed_request_generation = 0
                return
            # SDK producer QPC mapped conservatively to the product clock.
            # Ordinary streaming also preserves capture time, never callback time.
            captured_at = (monotonic_now - (qpc_now - sample_qpc)
                           - time.get_clock_info("monotonic").resolution)
            if captured_at <= 0 or captured_at > monotonic_now:
                raise RuntimeError("WGC_FRAME_SYSTEM_RELATIVE_TIME_INVALID")
            width, height, rgb, conversion_mode, conversion_stage_timing = (
                self._frame_to_rgb_with_timing(frame)
            )
            now = time.monotonic()
            conversion_ms = max(0.0, (time.perf_counter_ns() - conversion_started) / 1_000_000.0)
            with self._condition:
                self._converted_count += 1
                self._converted_bytes += len(rgb)
                self._conversion_ms_samples.append(conversion_ms)
                self._native_surface_to_cpu_array_ms_samples.append(
                    float(conversion_stage_timing.get("native_surface_to_cpu_array_ms", 0.0))
                )
                self._rgb_export_ms_samples.append(
                    float(conversion_stage_timing.get("rgb_export_ms", 0.0))
                )
                self._last_pixel_conversion_mode = conversion_mode
                if conversion_mode == "vectorized_array_channel_reorder":
                    self._vectorized_conversion_count += 1
                else:
                    self._scalar_conversion_count += 1

                request_still_valid = (
                    not self._closed
                    and not self._error
                    and self._pending_request_generation == request_generation
                    and self._claimed_request_generation == request_generation
                    and self._completed_request_generation != request_generation
                    and time.monotonic() <= request_deadline
                    and self._window_generation == request_window_generation
                    and self._backend_generation == request_backend_generation
                )
                if request_still_valid:
                    self._source_sequence += 1
                    self._latest = _RawWgcFrame(
                        width,
                        height,
                        rgb,
                        self._source_sequence,
                        request_generation,
                        captured_at,
                        tuple(
                            sorted(
                                (str(key), float(value))
                                for key, value in conversion_stage_timing.items()
                            )
                        ),
                        system_relative_time,
                    )
                    self._completed_request_generation = request_generation
                    self._completed_request_ready_monotonic = now
                    self._capture_count += 1
                    self._callback_to_ready_ms_samples.append(
                        max(0.0, (now - request_created) * 1000.0)
                    )
                else:
                    self._converted_but_request_invalidated_count += 1

                self._conversion_in_progress = False
                if self._claimed_request_generation == request_generation:
                    self._claimed_request_generation = 0
                self._condition.notify_all()
        except Exception as exc:
            with self._condition:
                self._conversion_in_progress = False
                if self._claimed_request_generation == request_generation:
                    self._claimed_request_generation = 0
                self._error = f"{type(exc).__name__}: {exc}"
                self._condition.notify_all()
            try:
                capture_control.stop()
            except Exception:
                pass

    def _on_closed(self) -> None:
        with self._condition:
            self._closed = True
            if not self._close_reason:
                self._close_reason = "capture_item_closed"
            self._condition.notify_all()

    def start(self) -> None:
        if self._started:
            return
        if not sys.platform.startswith("win") and self._module is None:
            raise RuntimeError("explicit WGC capture requires Windows")
        target_info = self._resolve_window()
        module = self._module or self._load_module()
        capture = module.WindowsCapture(
            cursor_capture=bool(self.profile.cursor_capture),
            draw_border=bool(self.profile.draw_border),
            monitor_index=None,
            # The installed SDK's window_name is a substring match. A formal
            # WindowTarget must reach WGC as its exact HWND, not a title query.
            # Unsupported SDKs fail here; never retry with a broader title.
            window_name=None,
            window_hwnd=int(target_info.hwnd),
        )

        @capture.event
        def on_frame_arrived(frame: Any, capture_control: Any) -> None:
            if self._capture is not capture and not self._close_completed:
                capture_control.stop()
                return
            self._on_frame_arrived(frame, capture_control)

        @capture.event
        def on_closed() -> None:
            if self._capture is capture and not self._closing:
                self._on_closed()

        self._capture = capture
        self._started = True
        self._quiescent = False
        self._control_wait_completed = False
        # windows-capture 2.0.0 exposes a real external lifecycle handle from
        # start_free_threaded(): CaptureControl.stop/is_finished/wait. Prefer it
        # whenever available. Saving InternalCaptureControl from a completed
        # callback cannot reliably stop the native session because that object
        # only owns the current callback's transient stop flag.
        if hasattr(capture, "start_free_threaded"):
            handle = capture.start_free_threaded()
            self._capture_session_control = handle
            self._external_capture_control_retained = all(
                hasattr(handle, name) for name in ("stop", "is_finished", "wait")
            )
            # Focused compatibility doubles may return a joinable thread-like
            # handle rather than the real CaptureControl. Preserve that narrow
            # shape without changing the real lifecycle path.
            if hasattr(handle, "join"):
                self._capture_thread = handle
        elif hasattr(capture, "start"):
            def _capture_worker() -> None:
                try:
                    capture.start()
                except Exception as exc:
                    with self._condition:
                        if not self._closing:
                            self._error = f"{type(exc).__name__}: {exc}"
                        self._condition.notify_all()

            thread = threading.Thread(
                target=_capture_worker,
                name="automation-studio-explicit-wgc-capture",
                daemon=True,
            )
            self._capture_thread = thread
            thread.start()
        else:
            self._started = False
            raise RuntimeError("windows-capture exposes neither start_free_threaded() nor start()")

    @observe_background_work('wgc_window_capture.capture_frame', counter='capture_calls')
    def capture_frame(self, *, frame_id: int, region: Any = None,
                      require_fresh_frame: bool = False) -> FrameSnapshot:
        # Keep the existing one-request contract across native sample teardown.
        if not self._capture_request_lock.acquire(blocking=False):
            raise RuntimeError("explicit WGC supports at most one outstanding capture request")
        try:
            return self._capture_requested_frame(frame_id=frame_id, region=region,
                require_fresh_frame=require_fresh_frame or self.profile.require_fresh_frame)
        finally:
            self._capture_request_lock.release()

    def _capture_requested_frame(self, *, frame_id: int, region: Any = None,
                                 require_fresh_frame: bool = False) -> FrameSnapshot:
        capture_frame_started = time.perf_counter_ns()
        if region not in (None, (), []):
            raise ValueError("explicit WGC window provider does not accept a screen ROI override")
        info = self._resolve_window()
        with self._condition:
            if self._error:
                raise RuntimeError(f"explicit WGC capture failed: {self._error}")
            if self._closed:
                raise RuntimeError(f"explicit WGC capture closed: {self._close_reason}")
            if self._pending_request_generation > 0:
                raise RuntimeError(
                    "explicit WGC supports at most one outstanding capture request"
                )
        if self._started and self._session_finished(self._capture_session_control) is True:
            raise RuntimeError("WGC_CAPTURE_SESSION_TERMINATED")
        request_created = time.monotonic()
        timeout_ms = (self.profile.first_frame_timeout_ms if not self._started
                      else self.profile.max_frame_wait_ms)
        request_deadline = request_created + timeout_ms / 1000.0
        with self._condition:
            if self._closed:
                raise RuntimeError(f"explicit WGC capture closed: {self._close_reason}")
            self._request_generation += 1
            request_generation = self._request_generation
            self._pending_request_generation = request_generation
            self._pending_request_deadline_monotonic = request_deadline
            self._pending_request_created_monotonic = request_created
            self._pending_request_qpc = time.perf_counter()
            self._pending_request_require_fresh_frame = require_fresh_frame
            self._pending_request_window_generation = int(self._window_generation)
            self._pending_request_backend_generation = int(self._backend_generation)
            self._max_pending_request_count = max(self._max_pending_request_count, 1)
            self._condition.notify_all()

        reopen_needed = False
        if require_fresh_frame and self._started:
            # Active game windows already emit WGC callbacks at 30-280Hz. Probe the
            # running session briefly for a post-request frame before paying a full
            # WGC session teardown/restart (which static windows still require).
            probe_s = min(0.035, max(0.010, timeout_ms / 1000.0))
            probe_deadline = min(request_deadline, request_created + probe_s)
            with self._condition:
                while (
                    not self._error
                    and not self._closed
                    and self._completed_request_generation != request_generation
                ):
                    remaining = probe_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(timeout=min(remaining, 0.015))
                if (
                    not self._error
                    and not self._closed
                    and self._completed_request_generation != request_generation
                ):
                    if self._pending_request_generation == request_generation:
                        self._pending_request_generation = 0
                    reopen_needed = True

        if reopen_needed:
            self._stop_capture_session("fresh_sample_boundary", final=False)
            if not self._quiescent:
                raise RuntimeError(f"WGC_SAMPLE_SESSION_NOT_QUIESCENT: {self._close_error}")
            request_created = time.monotonic()
            timeout_ms = self.profile.first_frame_timeout_ms
            request_deadline = request_created + timeout_ms / 1000.0
            with self._condition:
                if self._closed:
                    raise RuntimeError(f"explicit WGC capture closed: {self._close_reason}")
                self._pending_request_generation = request_generation
                self._pending_request_deadline_monotonic = request_deadline
                self._pending_request_created_monotonic = request_created
                self._pending_request_qpc = time.perf_counter()
                self._pending_request_require_fresh_frame = require_fresh_frame
                self._pending_request_window_generation = int(self._window_generation)
                self._pending_request_backend_generation = int(self._backend_generation)
                self._condition.notify_all()

        if not self._started:
            try:
                self.start()
            except Exception:
                with self._condition:
                    if self._pending_request_generation == request_generation:
                        self._pending_request_generation = 0
                    self._condition.notify_all()
                raise

        with self._condition:
            while (
                not self._error
                and not self._closed
                and self._completed_request_generation != request_generation
            ):
                remaining = request_deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(timeout=min(remaining, 0.05))

            if self._error:
                if self._pending_request_generation == request_generation:
                    self._pending_request_generation = 0
                raise RuntimeError(f"explicit WGC capture failed: {self._error}")
            if self._closed:
                if self._pending_request_generation == request_generation:
                    self._pending_request_generation = 0
                raise RuntimeError(f"explicit WGC capture closed: {self._close_reason}")

            raw = self._latest
            if (
                self._completed_request_generation != request_generation
                or raw is None
                or raw.request_generation != request_generation
            ):
                if self._pending_request_generation == request_generation:
                    self._pending_request_generation = 0
                self._condition.notify_all()
                detail = (
                    "explicit WGC demand-driven frame timeout: "
                    f"request_generation={request_generation} "
                    f"completed_request_generation={self._completed_request_generation} "
                    f"timeout_ms={timeout_ms}"
                )
                session_finished = self._session_finished(self._capture_session_control)
                if session_finished is True:
                    raise RuntimeError("WGC_CAPTURE_SESSION_TERMINATED")
                if self._returned_count > 0 and not require_fresh_frame:
                    # WGC is content-driven. During a static frame, game loading
                    # transition, or short black-screen swapchain gap there may
                    # be no newer callback. A running handle alone cannot prove
                    # capture health. Preserve the session and let the canonical
                    # CaptureBackendV2 idle path publish a no-evidence SceneState
                    # instead of killing Resident LOW_FREQUENCY observation.
                    raise CaptureProviderTransientIdle(
                        "capture_provider_no_new_frame",
                        detail,
                        provider_id=WGC_PROVIDER_ID,
                        wait_timeout_ms=timeout_ms,
                        capture_health={"status": "UNKNOWN", "fresh_capture": False,
                            "session_running": not session_finished if session_finished is not None else None,
                            "request_generation": request_generation, "visual_change": "UNKNOWN"},
                    )
                raise RuntimeError(detail)

            ready_at = float(self._completed_request_ready_monotonic)
            if self._pending_request_generation == request_generation:
                self._pending_request_generation = 0
            self._consumer_wait_ms_samples.append(
                max(0.0, (ready_at - request_created) * 1000.0)
            )
            self._condition.notify_all()

        if raw is None:
            raise RuntimeError("explicit WGC latest frame unavailable")

        normalization_started = time.perf_counter_ns()
        try:
            width, height, rgb, crop_metadata = self._normalize_client_area(raw, info)
        except Exception as exc:
            self._normalization_failure_count += 1
            self._last_return_error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            with self._condition:
                self._last_returned_source_sequence = max(
                    self._last_returned_source_sequence, raw.source_sequence
                )
                self._condition.notify_all()
        normalization_ms = max(
            0.0, (time.perf_counter_ns() - normalization_started) / 1_000_000.0
        )
        capture_frame_total_ms = max(
            0.0, (time.perf_counter_ns() - capture_frame_started) / 1_000_000.0
        )
        self._client_normalization_ms_samples.append(normalization_ms)
        self._capture_frame_total_ms_samples.append(capture_frame_total_ms)
        raw_stage_timing = dict(raw.conversion_stage_timing_ms)
        callback_wait_ms = max(0.0, (ready_at - request_created) * 1000.0)
        capture_stage_timing_ms = {
            "wgc_callback_wait_ms": callback_wait_ms,
            "wgc_native_surface_to_cpu_array_ms": float(
                raw_stage_timing.get("native_surface_to_cpu_array_ms", 0.0)
            ),
            "wgc_rgb_export_ms": float(raw_stage_timing.get("rgb_export_ms", 0.0)),
            "wgc_client_normalization_ms": normalization_ms,
            "pixel_format_convert_ms": float(
                raw_stage_timing.get("pixel_format_convert_ms", 0.0)
            ),
            "capture_grab_ms": callback_wait_ms,
            "capture_provider_total_ms": capture_frame_total_ms,
        }
        self._last_return_error = ""
        self._returned_count += 1
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format="RGB",
            data=rgb,
            bytes_per_line=width * 3,
            frame_id=int(frame_id),
            source="windows_graphics_capture_window",
            provider_id=WGC_PROVIDER_ID,
            coordinate_space=self.coordinate_space,
            region=(0, 0, width, height),
            captured_at_monotonic=float(raw.captured_at_monotonic or 0.0),
            metadata={
                "contract": WGC_CAPTURE_CONTRACT,
                "provider_id": WGC_PROVIDER_ID,
                "package": WGC_PACKAGE_NAME,
                "package_version": WGC_PACKAGE_VERSION,
                "window_title": str(info.title or self.window_title),
                "hwnd": int(info.hwnd),
                "capture_target_selection": "exact_hwnd",
                "window_generation": int(self._window_generation),
                "source_sequence": raw.source_sequence,
                "source_frame_captured_at_monotonic": raw.captured_at_monotonic,
                "captured_at_monotonic": raw.captured_at_monotonic,
                "system_relative_time_100ns": raw.system_relative_time_100ns,
                "capture_time_lower_bound": True,
                "sample_request_generation": request_generation,
                "capture_health": {"status": "SAMPLED",
                    "fresh_capture": raw.system_relative_time_100ns / 10_000_000.0 > self._pending_request_qpc,
                    "request_generation": request_generation,
                    "source_sequence": raw.source_sequence, "visual_change": "UNKNOWN",
                    "clock_basis": "WGC.SystemRelativeTime_QPC_to_monotonic_lower_bound"},
                "capture_stage_timing_ms": capture_stage_timing_ms,
                "wgc_cpu_materialization_boundary": (
                    "native_surface_to_cpu_array_includes_package_readback_and_bgr_conversion"
                ),
                "gpu_readback_separately_observable": False,
                "real_capture": True,
                "readonly_capture": True,
                "raw_pixels_only": True,
                "no_detection_event_injection": True,
                "no_resolved_evidence_injection": True,
                "no_scene_state_injection": True,
                "no_input": True,
                "fallback_used": False,
                **crop_metadata,
            },
        )

    @staticmethod
    def _request_stop(control: Any | None) -> str:
        if control is None or not hasattr(control, "stop"):
            return ""
        try:
            control.stop()
            return ""
        except Exception as exc:
            return f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _session_finished(control: Any | None) -> bool | None:
        if control is None or not hasattr(control, "is_finished"):
            return None
        try:
            return bool(control.is_finished())
        except Exception:
            return None

    def close(self, reason: str = "provider_closed") -> None:
        self._stop_capture_session(reason, final=True)

    def _stop_capture_session(self, reason: str, *, final: bool) -> None:
        """Boundedly stop the native capture session and quiesce callbacks.

        The real windows-capture 2.0.0 lifecycle is owned by the CaptureControl
        returned from ``start_free_threaded``. The per-callback
        InternalCaptureControl remains a compatibility stop signal only.
        """
        close_started_ns = time.perf_counter_ns()
        close_deadline = time.monotonic() + WGC_CLOSE_TIMEOUT_SECONDS
        with self._condition:
            if self._close_completed or (not final and self._closed):
                return
            stopped_backend_generation = self._backend_generation
            self._close_reason = str(reason or "provider_closed")
            self._closing = True
            self._closed = True
            if final:
                self._backend_generation += 1
            self._pending_request_generation = 0
            self._pending_request_deadline_monotonic = 0.0
            self._pending_request_created_monotonic = 0.0
            self._pending_request_window_generation = 0
            self._pending_request_backend_generation = 0
            session_control = self._capture_session_control
            callback_control = self._capture_control
            thread = self._capture_thread
            self._condition.notify_all()

        session_stop_error = self._request_stop(session_control)
        self._control_stop_requested = bool(
            session_control is not None and hasattr(session_control, "stop") and not session_stop_error
        )
        callback_stop_error = (
            self._request_stop(callback_control) if callback_control is not session_control else ""
        )
        stop_errors = [item for item in (session_stop_error, callback_stop_error) if item]

        session_finished = self._session_finished(session_control)
        while session_finished is False and time.monotonic() < close_deadline:
            time.sleep(WGC_CLOSE_POLL_SECONDS)
            session_finished = self._session_finished(session_control)

        self._control_is_finished = session_finished
        if session_finished is True:
            with self._condition:
                self._session_finished_observed = True

        # ``wait()`` is intentionally invoked only after ``is_finished()`` has
        # returned True and always outside the Provider lock. The real
        # windows-capture CaptureControl wait is then a completion barrier, not
        # an unbounded shutdown request.
        if session_finished is True and session_control is not None and hasattr(session_control, "wait"):
            try:
                session_control.wait()
                self._control_wait_completed = True
            except Exception as exc:
                stop_errors.append(f"{type(exc).__name__}: {exc}")

        thread_joined: bool | None = None
        thread_alive: bool | None = None
        if thread is not None and hasattr(thread, "join"):
            try:
                thread.join(timeout=max(0.0, close_deadline - time.monotonic()))
                if hasattr(thread, "is_alive"):
                    thread_alive = bool(thread.is_alive())
                    thread_joined = not thread_alive
                else:
                    # A compatibility join handle that returned within the
                    # bounded deadline is considered joined.
                    thread_alive = False
                    thread_joined = True
            except Exception as exc:
                stop_errors.append(f"{type(exc).__name__}: {exc}")
                thread_joined = False
                thread_alive = None

        # The native CaptureControl is itself the capture-thread lifecycle
        # authority. A finished session is equivalent to a joined capture loop.
        if session_finished is not None:
            session_joined = session_finished is True
            if thread_joined is None:
                thread_joined = session_joined
                thread_alive = not session_joined
            else:
                thread_joined = bool(thread_joined and session_joined)
                thread_alive = not thread_joined

        # Wait for any conversion that had already claimed a request, then
        # require a short quiet period so callbacks queued before stop are safely
        # rejected during close rather than appearing after close returned.
        quiet = False
        while time.monotonic() < close_deadline:
            with self._condition:
                conversion_idle = not self._conversion_in_progress
                callbacks_idle = self._active_callback_count == 0
                last_callback = self._last_callback_monotonic
            now = time.monotonic()
            callback_quiet = last_callback <= 0.0 or (now - last_callback) >= WGC_CLOSE_QUIET_PERIOD_SECONDS
            if conversion_idle and callbacks_idle and callback_quiet:
                quiet = True
                break
            time.sleep(WGC_CLOSE_POLL_SECONDS)

        with self._condition:
            if not final and self._backend_generation != stopped_backend_generation:
                # A final close acquired authority while this sample stopped.
                # Its closed state must not be revoked by sample recycling.
                self._condition.notify_all()
                return
            self._pending_request_generation = 0
            self._claimed_request_generation = 0
            self._pending_request_deadline_monotonic = 0.0
            self._latest = None
            if thread_joined is None:
                # A provider that was never started has no live capture thread.
                thread_joined = not self._started
                thread_alive = False if not self._started else None
            close_ok = bool(
                thread_joined is True
                and thread_alive is False
                and (
                    not self._external_capture_control_retained
                    or (
                        self._control_stop_requested
                        and self._control_is_finished is True
                        and self._control_wait_completed
                    )
                )
                and quiet
                and self._active_callback_count == 0
                and self._callbacks_after_session_finished == 0
                and self._post_close_callback_count == 0
                and not self._conversion_in_progress
                and self._pending_request_generation == 0
            )
            if stop_errors:
                self._close_error = "; ".join(stop_errors)
            elif not close_ok:
                self._close_error = (
                    "bounded WGC close did not quiesce: "
                    f"thread_joined={thread_joined} thread_alive={thread_alive} "
                    f"conversion_in_progress={self._conversion_in_progress} quiet={quiet}"
                )
            else:
                self._close_error = ""
            self._capture_thread_joined = bool(thread_joined)
            self._capture_thread_alive_after_close = bool(thread_alive) if thread_alive is not None else None
            self._close_completed = close_ok if final else False
            self._quiescent = close_ok
            self._started = False if close_ok else self._started
            self._close_wait_ms = max(
                0.0, (time.perf_counter_ns() - close_started_ns) / 1_000_000.0
            )
            if close_ok:
                self._capture = None
                self._capture_session_control = None
                self._capture_control = None
                self._capture_thread = None
                if not final:
                    self._closed = False
                    self._closing = False
                    self._session_finished_observed = False
                    self._close_reason = ""
            self._condition.notify_all()

    def capture_counters(self) -> dict[str, Any]:
        """O(1) counters for authorized continuous-demand diagnostics, no history."""
        return {
            "provider_id": WGC_PROVIDER_ID, "source_sequence": self._source_sequence,
            "callbacks": self._callback_count,
            "converted": self._converted_count, "returned": self._returned_count,
            "dropped_before_copy": self._dropped_before_copy_count,
            "conversion_in_progress": bool(self._conversion_in_progress),
        }

    def summary(self) -> dict[str, Any]:
        converted_count = int(self._converted_count)
        returned_count = int(self._returned_count)
        published_not_returned = max(0, int(self._capture_count) - returned_count)
        wasted_conversion_count = (
            int(self._converted_but_request_invalidated_count)
            + int(self._normalization_failure_count)
            + published_not_returned
        )
        conversion_to_return_ratio = (
            converted_count / returned_count if returned_count > 0 else None
        )
        return {
            "schema_version": WGC_CAPTURE_PROFILE_SCHEMA,
            "contract": WGC_CAPTURE_CONTRACT,
            "provider_id": WGC_PROVIDER_ID,
            "window_title": self.window_title,
            "target_hwnd": self._target_hwnd,
            "hwnd": self._hwnd,
            "coordinate_space": self.coordinate_space,
            "window_generation": self._window_generation,
            "geometry_change_count": self._geometry_change_count,
            "window_rect": list(self._window_rect) if self._window_rect is not None else None,
            "client_rect": list(self._client_rect) if self._client_rect is not None else None,
            "extended_frame_rect": list(self._extended_frame_rect) if self._extended_frame_rect is not None else None,
            "dpi": self._window_dpi,
            "dpi_scale": self._window_dpi / 96.0,
            "started": self._started,
            "closed": self._closed,
            "callback_count": self._callback_count,
            "converted_count": converted_count,
            "capture_count": self._capture_count,
            "returned_count": returned_count,
            "source_sequence": self._source_sequence,
            "last_returned_source_sequence": self._last_returned_source_sequence,
            "dropped_before_copy_count": self._dropped_before_copy_count,
            "dropped_before_conversion_count": self._dropped_before_conversion_count,
            "latest_replacement_count": self._latest_replacement_count,
            "wasted_conversion_count": wasted_conversion_count,
            "converted_but_request_invalidated_count": self._converted_but_request_invalidated_count,
            "normalization_failure_count": self._normalization_failure_count,
            "converted_bytes": self._converted_bytes,
            "conversion_to_return_ratio": conversion_to_return_ratio,
            "pending_request_count": 1 if self._pending_request_generation > 0 else 0,
            "max_pending_request_count": self._max_pending_request_count,
            "pending_request_generation": self._pending_request_generation,
            "claimed_request_generation": self._claimed_request_generation,
            "completed_request_generation": self._completed_request_generation,
            "backend_generation": self._backend_generation,
            "conversion_ms": self._timing_summary(self._conversion_ms_samples),
            "native_surface_to_cpu_array_ms": self._timing_summary(
                self._native_surface_to_cpu_array_ms_samples
            ),
            "rgb_export_ms": self._timing_summary(self._rgb_export_ms_samples),
            "client_normalization_ms": self._timing_summary(
                self._client_normalization_ms_samples
            ),
            "capture_frame_total_ms": self._timing_summary(
                self._capture_frame_total_ms_samples
            ),
            "gpu_readback_separately_observable": False,
            "callback_to_ready_ms": self._timing_summary(self._callback_to_ready_ms_samples),
            "consumer_wait_ms": self._timing_summary(self._consumer_wait_ms_samples),
            "last_return_error": self._last_return_error,
            "last_normalization": dict(self._last_normalization),
            "last_normalized_size": list(self._last_normalized_size) if self._last_normalized_size is not None else None,
            "last_pixel_conversion_mode": self._last_pixel_conversion_mode,
            "vectorized_conversion_count": self._vectorized_conversion_count,
            "scalar_conversion_count": self._scalar_conversion_count,
            "closing": self._closing,
            "close_completed": self._close_completed,
            "external_capture_control_retained": self._external_capture_control_retained,
            "control_stop_requested": self._control_stop_requested,
            "control_is_finished": self._control_is_finished,
            "control_wait_completed": self._control_wait_completed,
            "callbacks_after_session_finished": self._callbacks_after_session_finished,
            "active_callback_count": self._active_callback_count,
            "callbacks_rejected_during_close_count": self._callbacks_rejected_during_close_count,
            "post_close_callback_count": self._post_close_callback_count,
            "capture_thread_joined": self._capture_thread_joined,
            "capture_thread_alive_after_close": self._capture_thread_alive_after_close,
            "conversion_in_progress": self._conversion_in_progress,
            "close_wait_ms": self._close_wait_ms,
            "close_error": self._close_error,
            "quiescent": self._quiescent,
            "require_fresh_frame": self.profile.require_fresh_frame,
            "max_frame_wait_ms": self.profile.max_frame_wait_ms,
            "real_capture": self._capture_count > 0,
            "raw_pixels_only": True,
            "fallback_allowed": False,
            "fallback_used": False,
            "real_input": False,
            "model_inference": False,
            "dxgi_backend": False,
            "error": self._error,
        }


def create_explicit_wgc_provider(
    perception_profile: Any,
    *,
    window_title: str = "",
    window_hwnd: int | None = None,
    window_service: WindowService | None = None,
    windows_capture_module: Any | None = None,
) -> WgcWindowCaptureProvider:
    capture_backend = getattr(perception_profile, "capture_backend", None)
    if capture_backend is None and isinstance(perception_profile, Mapping):
        capture_backend = perception_profile.get("capture_backend", {})
    profile = ExplicitWgcCaptureProfile.from_dict(capture_backend or {})
    coordinate_space = getattr(perception_profile, "coordinate_space", None)
    if coordinate_space is None and isinstance(perception_profile, Mapping):
        coordinate_space = perception_profile.get("coordinate_space", "window_client")
    return WgcWindowCaptureProvider(
        window_title,
        profile=profile,
        window_hwnd=window_hwnd,
        coordinate_space=str(coordinate_space or "window_client"),
        window_service=window_service,
        windows_capture_module=windows_capture_module,
    )


__all__ = [
    "ExplicitWgcCaptureProfile",
    "WGC_CAPTURE_CONTRACT",
    "WGC_CAPTURE_PROFILE_SCHEMA",
    "WGC_PACKAGE_NAME",
    "WGC_PACKAGE_VERSION",
    "WGC_PROVIDER_ID",
    "WgcWindowCaptureProvider",
    "create_explicit_wgc_provider",
]
