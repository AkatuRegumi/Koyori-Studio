from __future__ import annotations

import json
import argparse
import subprocess
import sys
import threading
import math
import zlib
from collections import deque
from copy import deepcopy
from functools import wraps
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic, perf_counter, get_clock_info
from typing import Any, Callable, Mapping

from .app_version import APP_VERSION
from .framebus_latest_only import FrameSnapshot as BusFrameSnapshot
from .framebus_latest_only import LatestOnlyFrameBus
from .gpu_frame_contract import validate_gpu_surface_for_frame
from .runtime_plan.capture_contract import (
    CaptureProviderTransientIdle,
    FrameSnapshot as HeadlessFrameSnapshot,
)
from .runtime_plan.headless_screen_capture import (
    ScreenMssHeadlessCaptureProvider,
    build_synthetic_screen_frame,
)


CAPTURE_BACKEND_V2_RUNTIME_SCHEMA = "capture_backend_v2_runtime_foundation_report_v0_1"
CAPTURE_BACKEND_V2_RUNTIME_CONTRACT = "capture_backend_v2_runtime_foundation_v0_1"
CAPTURE_BACKEND_V2_RUNTIME_ROUTE = "capture_backend_v2_runtime_session_latest_only_framelease"
CAPTURE_STAGE_DIAGNOSTICS_DETACHMENT_CONTRACT = (
    "capture_stage_external_diagnostics_product_essential_state_v0_1"
)
CAPTURE_BACKEND_V2_RUNTIME_JSON = "capture_backend_v2_runtime_foundation.json"
CAPTURE_BACKEND_V2_RUNTIME_TXT = "capture_backend_v2_runtime_foundation.txt"
CAPTURE_HOST_PROTOCOL = "capture_host_lifecycle_v0_1"
CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S = 3.0

_CAPTURE_HOST_SCRIPT = r'''
import json
import sys
for line in sys.stdin:
    try:
        message = json.loads(line)
    except Exception:
        print(json.dumps({"ok": False, "event": "invalid_message"}), flush=True)
        continue
    command = message.get("command")
    if command == "hello":
        print(json.dumps({"ok": True, "event": "hello_ack", "protocol": "capture_host_lifecycle_v0_1"}), flush=True)
    elif command == "ping":
        print(json.dumps({"ok": True, "event": "pong", "protocol": "capture_host_lifecycle_v0_1"}), flush=True)
    elif command == "stop":
        print(json.dumps({"ok": True, "event": "stopped"}), flush=True)
        break
    else:
        print(json.dumps({"ok": False, "event": "unknown_command"}), flush=True)
'''


@dataclass(frozen=True)
class CaptureBackendV2Config:
    backend_id: str = "capture_backend_v2_mss_fallback"
    backend_generation: int = 1
    max_age_ms: float = 250.0
    coordinate_space: str = "screen"
    region: tuple[int, int, int, int] | None = None
    provider_mode: str = "synthetic"
    allow_real_capture: bool = False
    allow_synthetic_fallback: bool = False
    track_source_liveness: bool = False
    max_source_stall_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.provider_mode not in {"synthetic", "mss", "injected"}:
            raise ValueError("provider_mode must be synthetic, mss, or injected")
        if float(self.max_age_ms) <= 0:
            raise ValueError("max_age_ms must be positive")
        if not math.isfinite(float(self.max_source_stall_ms)) or float(self.max_source_stall_ms) < 0:
            raise ValueError("max_source_stall_ms must be finite and non-negative")
        if self.provider_mode in {"mss", "injected"} and not self.allow_real_capture:
            raise ValueError(f"{self.provider_mode} provider requires explicit allow_real_capture=True")


@dataclass
class FrameLease:
    lease_id: str
    frame: BusFrameSnapshot
    acquired_at_monotonic: float
    released_at_monotonic: float | None = None
    release_reason: str = ""
    invalidated_at_monotonic: float | None = None
    invalidation_reason: str = ""
    resource_release_callback: Callable[[str], Mapping[str, Any] | bool | None] | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    resource_release_attempted: bool = False
    resource_release_terminal: bool = False
    resource_release_ok: bool = True
    resource_release_result: dict[str, Any] = field(default_factory=dict)
    resource_release_error: str = ""

    @property
    def released(self) -> bool:
        return self.released_at_monotonic is not None

    @property
    def invalidated(self) -> bool:
        return self.invalidated_at_monotonic is not None

    @property
    def valid(self) -> bool:
        return not self.released and not self.invalidated

    def _release_resource_once(self, reason: str) -> None:
        if self.resource_release_attempted or self.resource_release_callback is None:
            return
        self.resource_release_attempted = True
        try:
            raw_result = self.resource_release_callback(str(reason or "consumer_released"))
            if isinstance(raw_result, Mapping):
                result = dict(raw_result)
            elif isinstance(raw_result, bool):
                result = {
                    "ok": bool(raw_result),
                    "terminal": bool(raw_result),
                    "released": bool(raw_result),
                    "reason": "released" if raw_result else "resource_release_rejected",
                }
            else:
                result = {
                    "ok": True,
                    "terminal": True,
                    "released": False,
                    "reason": "resource_release_callback_completed",
                }
            terminal = bool(
                result.get("terminal", result.get("released", result.get("ok", False)))
            )
            ok = bool(result.get("ok", terminal)) and terminal
            self.resource_release_result = result
            self.resource_release_terminal = terminal
            self.resource_release_ok = ok
        except Exception as exc:
            self.resource_release_ok = False
            self.resource_release_terminal = False
            self.resource_release_error = f"{type(exc).__name__}: {exc}"

    def invalidate(self, reason: str = "generation_invalidated") -> bool:
        if self.released or self.invalidated:
            return False
        now = monotonic()
        self.invalidated_at_monotonic = now
        self.invalidation_reason = str(reason or "generation_invalidated")
        self.released_at_monotonic = now
        self.release_reason = self.invalidation_reason
        self._release_resource_once(self.release_reason)
        return True

    def release(self, reason: str = "consumer_released") -> bool:
        if self.released:
            return False
        self.released_at_monotonic = monotonic()
        self.release_reason = str(reason or "consumer_released")
        self._release_resource_once(self.release_reason)
        return True

    def __enter__(self) -> "FrameLease":
        if self.released:
            raise RuntimeError("cannot enter a released FrameLease")
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.release("context_exit")

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        current = monotonic() if now is None else float(now)
        manifest = {
            "lease_id": self.lease_id,
            "frame_id": int(self.frame.frame_id),
            "backend_id": self.frame.backend_id,
            "backend_generation": int(self.frame.backend_generation),
            "source_generation": int(self.frame.source_generation),
            "device_generation": int(self.frame.device_generation),
            "window_generation": int(self.frame.window_generation),
            "materialization_id": self.frame.materialization_id,
            "frame_age_ms": self.frame.frame_age_ms(now=current),
            "released": self.released,
            "invalidated": self.invalidated,
            "invalidation_reason": self.invalidation_reason,
            "release_reason": self.release_reason,
            "resource_release": {
                "callback_present": self.resource_release_callback is not None,
                "attempted": self.resource_release_attempted,
                "terminal": self.resource_release_terminal,
                "ok": self.resource_release_ok,
                "error": self.resource_release_error,
                "result": dict(self.resource_release_result),
            },
            "lease_duration_ms": (
                max(0.0, (float(self.released_at_monotonic) - self.acquired_at_monotonic) * 1000.0)
                if self.released_at_monotonic is not None
                else max(0.0, (current - self.acquired_at_monotonic) * 1000.0)
            ),
        }
        if self.frame.gpu_surface is not None:
            manifest.update(
                {
                    "representation_kind": self.frame.representation_kind,
                    "has_cpu_payload": bool(self.frame.payload),
                    "has_gpu_surface": True,
                    "gpu_surface": self.frame.gpu_surface.to_manifest(now=current),
                }
            )
        return manifest


@dataclass(frozen=True)
class CaptureEvent:
    ok: bool
    event: str
    reason: str = ""
    detail: str = ""
    frame_id: int | None = None
    backend_generation: int = 0
    device_generation: int = 0
    source_generation: int = 0
    window_generation: int = 0
    materialization_id: str = ""
    generation_change_reasons: tuple[str, ...] = field(default_factory=tuple)
    fallback_used: bool = False
    elapsed_ms: float = 0.0
    frame_manifest: dict[str, Any] = field(default_factory=dict)
    publish_result: dict[str, Any] = field(default_factory=dict)
    stage_timing_ms: dict[str, float] = field(default_factory=dict)
    capture_timestamp_facts: dict[str, Any] = field(default_factory=dict)
    capture_health: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "event": self.event,
            "reason": self.reason,
            "detail": self.detail,
            "frame_id": self.frame_id,
            "backend_generation": int(self.backend_generation),
            "device_generation": int(self.device_generation),
            "source_generation": int(self.source_generation),
            "window_generation": int(self.window_generation),
            "materialization_id": self.materialization_id,
            "generation_change_reasons": list(self.generation_change_reasons),
            "fallback_used": bool(self.fallback_used),
            "elapsed_ms": float(self.elapsed_ms),
            "frame_manifest": dict(self.frame_manifest),
            "publish_result": dict(self.publish_result),
            "stage_timing_ms": {str(key): float(value) for key, value in self.stage_timing_ms.items()},
            "capture_timestamp_facts": deepcopy(self.capture_timestamp_facts),
            "capture_health": dict(self.capture_health),
        }


def _source_frame_fingerprint(frame: HeadlessFrameSnapshot, *, check_content: bool):
    """A new callback number alone cannot prove that an opt-in pixel source moved."""
    metadata = frame.metadata
    sequence = metadata.get("source_sequence")
    source_id = str(sequence) if sequence not in (None, "") and not isinstance(sequence, bool) else None
    content = None
    if check_content:
        if frame.data:
            content = ("rgb", len(frame.data), zlib.crc32(frame.data))
        elif frame.gpu_surface is not None:
            # WGC and DXGI report host_frame_id in metadata. Without a host
            # number only the opaque surface and its producer fence are observable.
            surface = frame.gpu_surface
            revision = metadata.get("host_frame_id", (surface.surface_token, surface.sync.producer_value))
            content = ("gpu", surface.native_host_session_id, revision)
    return source_id, content


def _percentile_ms(samples: list[float], ratio: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, int(math.ceil(len(ordered) * ratio)) - 1))
    return float(ordered[index])


def _metadata_tuple(values: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(
        (str(key), json.dumps(value, sort_keys=True) if key == "execution_scope_geometry" else str(value))
        for key, value in values.items()
    ))


def _to_bus_frame(
    frame: HeadlessFrameSnapshot,
    *,
    backend_id: str,
    backend_generation: int,
    captured_at_monotonic: float,
    source_generation: int,
    device_generation: int,
    window_generation: int,
    materialization_id: str,
) -> BusFrameSnapshot:
    region = frame.region or (0, 0, int(frame.width), int(frame.height))
    return BusFrameSnapshot(
        frame_id=int(frame.frame_id),
        captured_at_monotonic=float(captured_at_monotonic),
        backend_id=backend_id,
        backend_generation=int(backend_generation),
        coordinate_space=str(frame.coordinate_space or "screen"),
        capture_region=tuple(int(value) for value in region),
        content_size=(int(frame.width), int(frame.height)),
        pixel_format=str(frame.pixel_format or "bgra8"),
        payload=bytes(frame.data or b""),
        metadata=_metadata_tuple(
            {
                "source": frame.source,
                "provider_id": frame.provider_id,
                "capture_backend_v2_runtime": CAPTURE_BACKEND_V2_RUNTIME_CONTRACT,
                **dict(frame.metadata or {}),
                "source_generation": int(source_generation),
                "backend_generation": int(backend_generation),
                "device_generation": int(device_generation),
                "window_generation": int(window_generation),
                "materialization_id": str(materialization_id or ""),
            }
        ),
        source_generation=int(source_generation),
        device_generation=int(device_generation),
        window_generation=int(window_generation),
        materialization_id=str(materialization_id or ""),
        gpu_surface=frame.gpu_surface,
    )


def _capture_serialized(method):
    @wraps(method)
    def owned(self, *args, **kwargs):
        with self._capture_condition:
            return method(self, *args, **kwargs)
    return owned


class CaptureBackendV2Session:
    """Small real runtime bridge for C0/C1 capture work.

    The session owns capture lifecycle, FrameBus publication, and FrameLease
    lifetime. Providers may expose immutable CPU bytes or a generation-bound
    opaque GPU surface descriptor; native resource ownership remains outside
    Python and outside the Runner.
    """

    def __init__(
        self,
        config: CaptureBackendV2Config,
        *,
        capture_provider: Callable[..., HeadlessFrameSnapshot] | None = None,
        fresh_capture_provider: Callable[..., HeadlessFrameSnapshot] | None = None,
        frame_resource_releaser: (
            Callable[[BusFrameSnapshot, str], Mapping[str, Any] | bool | None] | None
        ) = None,
        capture_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
        frame_data_plane_publisher: Callable[[BusFrameSnapshot], Mapping[str, Any]] | None = None,
        product_clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self._product_clock = product_clock
        self._frame_clock = product_clock or monotonic
        # One provider owner in either pull or continuous mode. Perception pins
        # a fresh frame from this same bus; it never competes with the producer.
        self._capture_condition = threading.Condition(threading.RLock())
        self._continuous_stop = threading.Event()
        self._continuous_worker: threading.Thread | None = None
        self._continuous_demands: dict[str, dict[str, Any]] = {}
        self._continuous_first_terminal: dict[str, Any] = {}
        self._continuous_last_guard: dict[str, Any] = {}
        self._continuous_history: deque[dict[str, Any]] = deque(maxlen=64)
        self._continuous_stop_request: dict[str, Any] = {}
        self._continuous_closing = False
        self._continuous_reason = "NO_CONTINUOUS_DEMAND"
        self._continuous_frames = 0
        self._continuous_bytes = 0
        self._continuous_idle = 0
        self._continuous_overruns = 0
        self._continuous_capture_ms = 0.0
        self._continuous_publish_ms = 0.0
        self._continuous_last_timestamp = 0.0
        self._continuous_first_timestamp = 0.0
        self._continuous_seen_timestamp: float | None = None
        self._continuous_seen_sequence: int | None = None
        self._continuous_first_timestamp_anomaly: dict[str, Any] = {}
        self._continuous_progress_at = 0.0
        self._monotonic_resolution_s = get_clock_info('monotonic').resolution
        self.status = "created"
        self.backend_generation = int(config.backend_generation)
        self.device_generation = 1
        self.window_generation = 0
        self.source_generation = 1
        self.materialization_id = ""
        self._accepted_source_signature: tuple[Any, ...] | None = None
        self._generation_transition_count = 0
        self._last_generation_change_reasons: list[str] = []
        self._rebase_signature_without_increment = False
        self._frame_id = 0
        self._active_leases: dict[str, FrameLease] = {}
        # Lease ids are monotonic across the session. Released/invalidated lease
        # records are retired immediately so a long-lived capture session never
        # retains historical FrameSnapshot CPU payloads through bookkeeping.
        self._lease_sequence = 0
        self._frame_resource_releaser = frame_resource_releaser
        self._lease_resource_keys: dict[str, str] = {}
        self._resource_lease_counts: dict[str, int] = {}
        self._resource_frames: dict[str, BusFrameSnapshot] = {}
        self._resource_release_attempt_count = 0
        self._resource_release_terminal_count = 0
        self._resource_release_failure_count = 0
        self._resource_release_retry_attempt_count = 0
        self._resource_release_recovered_count = 0
        self._resource_release_shutdown_sweep_count = 0
        self._resource_release_unconfirmed_shutdown_count = 0
        self._resource_release_quarantine: dict[str, dict[str, Any]] = {}
        self._last_resource_release_result: dict[str, Any] = {}
        self._lease_acquire_count = 0
        self._lease_release_count = 0
        self._lease_invalidation_count = 0
        self._transient_idle_count = 0
        self._capture_diagnostics_observer = capture_diagnostics_observer
        self._frame_data_plane_publisher = frame_data_plane_publisher
        self._frame_data_plane_publish_count = 0
        self._frame_data_plane_drop_count = 0
        self._latest_frame_data_plane: dict[str, Any] = {}
        self._event_count = 0
        self._event_success_count = 0
        self._event_failure_count = 0
        self._published_frame_count = 0
        self._rejected_frame_count = 0
        self._source_liveness_enabled = bool(
            config.track_source_liveness or float(config.max_source_stall_ms) > 0.0
        )
        self._max_source_stall_ms = max(0.0, float(config.max_source_stall_ms))
        self._delivered_frame_count = 0
        self._first_delivery_at: float | None = None
        self._distinct_source_frame_count = 0
        self._duplicate_source_frame_count = 0
        self._consecutive_duplicate_count = 0
        self._source_stall_rejection_count = 0
        self._last_source_fingerprint: tuple[str | None, Any] | None = None
        self._last_distinct_source_at_monotonic = 0.0
        self._recent_frame_ages_ms: deque[float] = deque(maxlen=512)
        self._real_capture_performed = False
        self._last_event_state: dict[str, Any] = {}
        self._external_diagnostics_emit_count = 0
        self._external_diagnostics_drop_count = 0
        self._provider = ScreenMssHeadlessCaptureProvider() if config.provider_mode == "mss" else None
        self._capture_provider = capture_provider
        self._fresh_capture_provider = fresh_capture_provider
        self._bus = self._new_bus()

    @property
    def capture_diagnostics_enabled(self) -> bool:
        return self._capture_diagnostics_observer is not None

    def _new_bus(self) -> LatestOnlyFrameBus:
        return LatestOnlyFrameBus(
            backend_id=self.config.backend_id,
            backend_generation=self.backend_generation,
            max_age_ms=float(self.config.max_age_ms),
            coordinate_space=self.config.coordinate_space,
            source_generation=self.source_generation,
            device_generation=self.device_generation,
            window_generation=self.window_generation,
            materialization_id=self.materialization_id,
        )

    @property
    def bus(self) -> LatestOnlyFrameBus:
        return self._bus

    def _prune_terminal_lease_records(self) -> None:
        """Drop released/invalidated lease bookkeeping and its frame references.

        FrameBus intentionally keeps only the latest frame. A terminal lease must
        not become a hidden historical frame store; otherwise long-lived Resident
        observation retains one full CPU frame per cycle even though
        ``active_lease_count`` reports zero.
        """

        terminal = [
            lease_id
            for lease_id, lease in self._active_leases.items()
            if lease.released or lease.invalidated
        ]
        for lease_id in terminal:
            self._active_leases.pop(lease_id, None)

    @property
    @_capture_serialized
    def active_lease_count(self) -> int:
        self._prune_terminal_lease_records()
        return len(self._active_leases)

    @property
    def lease_acquire_count(self) -> int:
        return int(self._lease_acquire_count)

    @property
    def lease_release_count(self) -> int:
        return int(self._lease_release_count)

    def _invalidate_active_leases(self, reason: str) -> None:
        for lease_id, lease in list(self._active_leases.items()):
            if lease.invalidate(reason):
                self._lease_invalidation_count += 1
            if lease.released or lease.invalidated:
                self._active_leases.pop(lease_id, None)

    @staticmethod
    def _frame_resource_key(frame: BusFrameSnapshot) -> str:
        surface = frame.gpu_surface
        if surface is None:
            return ""
        return (
            f"{surface.native_host_session_id}|{surface.surface_token}|"
            f"{int(surface.backend_generation)}|{int(surface.source_generation)}"
        )

    def _attempt_frame_resource_release(
        self,
        resource_key: str,
        reason: str,
        *,
        retry: bool = False,
    ) -> dict[str, Any]:
        frame = self._resource_frames.get(resource_key)
        if frame is None or self._frame_resource_releaser is None:
            self._resource_frames.pop(resource_key, None)
            self._resource_release_quarantine.pop(resource_key, None)
            return {
                "ok": True,
                "terminal": True,
                "released": False,
                "reason": "frame_resource_releaser_unavailable",
            }

        was_quarantined = resource_key in self._resource_release_quarantine
        self._resource_release_attempt_count += 1
        if retry:
            self._resource_release_retry_attempt_count += 1
        try:
            raw_result = self._frame_resource_releaser(frame, str(reason or "consumer_released"))
            if isinstance(raw_result, Mapping):
                result = dict(raw_result)
            elif isinstance(raw_result, bool):
                result = {
                    "ok": bool(raw_result),
                    "terminal": bool(raw_result),
                    "released": bool(raw_result),
                    "reason": "released" if raw_result else "resource_release_rejected",
                }
            else:
                result = {
                    "ok": True,
                    "terminal": True,
                    "released": False,
                    "reason": "frame_resource_releaser_completed",
                }
        except Exception as exc:
            result = {
                "ok": False,
                "terminal": False,
                "released": False,
                "reason": "frame_resource_release_exception",
                "error": f"{type(exc).__name__}: {exc}",
            }

        terminal = bool(result.get("terminal", result.get("released", result.get("ok", False))))
        result.setdefault("terminal", terminal)
        result.setdefault("ok", terminal)
        self._last_resource_release_result = dict(result)
        if terminal:
            self._resource_release_terminal_count += 1
            self._resource_frames.pop(resource_key, None)
            self._resource_lease_counts.pop(resource_key, None)
            self._resource_release_quarantine.pop(resource_key, None)
            if was_quarantined:
                self._resource_release_recovered_count += 1
        else:
            self._resource_release_failure_count += 1
            previous = dict(self._resource_release_quarantine.get(resource_key, {}) or {})
            self._resource_release_quarantine[resource_key] = {
                "attempts": int(previous.get("attempts", 0)) + 1,
                "first_reason": str(previous.get("first_reason", reason) or reason),
                "last_reason": str(reason or "consumer_released"),
                "last_result": dict(result),
            }
        return result

    def _retry_quarantined_frame_resources(self, reason: str) -> None:
        for resource_key in list(self._resource_release_quarantine):
            if int(self._resource_lease_counts.get(resource_key, 0)) > 0:
                continue
            self._attempt_frame_resource_release(resource_key, reason, retry=True)

    def _release_frame_resource_for_lease(self, lease_id: str, reason: str) -> dict[str, Any]:
        resource_key = self._lease_resource_keys.pop(str(lease_id), "")
        if not resource_key:
            return {
                "ok": True,
                "terminal": True,
                "released": False,
                "reason": "frame_has_no_external_resource",
            }
        remaining = max(0, int(self._resource_lease_counts.get(resource_key, 0)) - 1)
        if remaining > 0:
            self._resource_lease_counts[resource_key] = remaining
            return {
                "ok": True,
                "terminal": True,
                "released": False,
                "reason": "shared_frame_resource_still_leased",
                "remaining_lease_count": remaining,
            }
        self._resource_lease_counts.pop(resource_key, None)
        return self._attempt_frame_resource_release(resource_key, reason)

    def _source_signature(self, frame: HeadlessFrameSnapshot, *, backend_generation: int, device_generation: int, window_generation: int) -> tuple[Any, ...]:
        metadata = dict(frame.metadata or {})
        roi = tuple(metadata.get("source_roi_pixel_rect", frame.region or (0, 0, int(frame.width), int(frame.height))) or ())
        full_size = tuple(metadata.get("source_full_size", (int(frame.width), int(frame.height))) or ())
        return (
            int(backend_generation),
            int(device_generation),
            int(window_generation),
            tuple(int(value) for value in roi),
            tuple(int(value) for value in full_size),
            str(frame.coordinate_space or self.config.coordinate_space),
        )

    @staticmethod
    def _signature_change_reasons(previous: tuple[Any, ...], current: tuple[Any, ...]) -> list[str]:
        labels = (
            "backend_generation_changed",
            "device_generation_changed",
            "window_generation_changed",
            "normalized_roi_projection_changed",
            "content_size_changed",
            "coordinate_space_changed",
        )
        return [label for label, old, new in zip(labels, previous, current) if old != new]

    def _accept_frame_identity(self, frame: HeadlessFrameSnapshot) -> list[str]:
        metadata = dict(frame.metadata or {})
        provider_backend = int(metadata.get("backend_generation", self.backend_generation) or self.backend_generation)
        provider_device = int(metadata.get("device_generation", self.device_generation) or self.device_generation)
        provider_window = int(metadata.get("window_generation", self.window_generation) or self.window_generation)
        effective_backend = max(self.backend_generation, provider_backend)
        effective_device = max(self.device_generation, provider_device)
        effective_window = provider_window if provider_window > 0 else self.window_generation
        materialization_id = str(metadata.get("materialization_id", self.materialization_id) or self.materialization_id)
        signature = self._source_signature(
            frame,
            backend_generation=effective_backend,
            device_generation=effective_device,
            window_generation=effective_window,
        )
        reasons: list[str] = []
        if self._accepted_source_signature is None:
            self.backend_generation = effective_backend
            self.device_generation = effective_device
            self.window_generation = effective_window
            self.materialization_id = materialization_id
            self._accepted_source_signature = signature
            self._rebase_signature_without_increment = False
            self._bus = self._new_bus()
        elif signature != self._accepted_source_signature or materialization_id != self.materialization_id:
            reasons = self._signature_change_reasons(self._accepted_source_signature, signature)
            if materialization_id != self.materialization_id:
                reasons.append("materialization_identity_changed")
            invalidation_reason = (
                reasons[0]
                if len(reasons) == 1
                else "capture_source_generation_changed"
            )
            self._invalidate_active_leases(invalidation_reason)
            self.backend_generation = effective_backend
            self.device_generation = effective_device
            self.window_generation = effective_window
            self.materialization_id = materialization_id
            if self._rebase_signature_without_increment:
                self._rebase_signature_without_increment = False
            else:
                self.source_generation += 1
                self._generation_transition_count += 1
            self._accepted_source_signature = signature
            self._last_source_fingerprint = None
            self._bus = self._new_bus()
        self._last_generation_change_reasons = list(dict.fromkeys(reasons))
        return self._last_generation_change_reasons

    @_capture_serialized
    def validate_lease(self, lease: FrameLease, *, expected_manifest: dict[str, Any] | None = None) -> tuple[bool, str]:
        if lease.lease_id not in self._active_leases:
            return False, "lease_not_owned_by_session"
        if not lease.valid:
            return False, lease.invalidation_reason or lease.release_reason or "lease_not_active"
        frame = lease.frame
        expected = (
            self.materialization_id,
            self.source_generation,
            self.backend_generation,
            self.device_generation,
            self.window_generation,
        )
        actual = (
            frame.materialization_id,
            int(frame.source_generation),
            int(frame.backend_generation),
            int(frame.device_generation),
            int(frame.window_generation),
        )
        if actual != expected:
            return False, "capture_source_generation_mismatch"
        if frame.gpu_surface is not None:
            gpu_reason = validate_gpu_surface_for_frame(
                frame.gpu_surface,
                backend_id=frame.backend_id,
                backend_generation=frame.backend_generation,
                source_generation=frame.source_generation,
                device_generation=frame.device_generation,
                window_generation=frame.window_generation,
                materialization_id=frame.materialization_id,
                pixel_format=frame.pixel_format,
                content_size=frame.content_size,
                coordinate_space=frame.coordinate_space,
                capture_region=frame.capture_region,
            )
            if gpu_reason:
                return False, gpu_reason
        if expected_manifest is not None:
            manifest_tuple = (
                str(expected_manifest.get("materialization_id", "") or ""),
                int(expected_manifest.get("source_generation", 0) or 0),
                int(expected_manifest.get("backend_generation", 0) or 0),
                int(expected_manifest.get("device_generation", 0) or 0),
                int(expected_manifest.get("window_generation", 0) or 0),
            )
            if manifest_tuple != expected:
                return False, "capture_source_manifest_generation_mismatch"
        return True, "valid"

    def start(self) -> CaptureEvent:
        if self.status == "stopped":
            return self._record(CaptureEvent(False, "start_rejected", "session_already_stopped"))
        self.status = "running"
        return self._record(
            CaptureEvent(
                True,
                "session_started",
                backend_generation=self.backend_generation,
                device_generation=self.device_generation,
                source_generation=self.source_generation,
                window_generation=self.window_generation,
                materialization_id=self.materialization_id,
            )
        )

    def stop(self, reason: str = "session_stopped") -> CaptureEvent:
        self.stop_continuous(reason)
        with self._capture_condition:
            return self._stop_owned(reason)

    def _stop_owned(self, reason: str) -> CaptureEvent:
        self._invalidate_active_leases(reason)
        self._bus.discard_latest()
        self._resource_release_shutdown_sweep_count += 1
        self._retry_quarantined_frame_resources("shutdown_final_sweep")
        self._resource_release_unconfirmed_shutdown_count = len(self._resource_release_quarantine)
        self.status = "stopped"
        return self._record(
            CaptureEvent(
                True,
                "session_stopped",
                reason,
                backend_generation=self.backend_generation,
                device_generation=self.device_generation,
                source_generation=self.source_generation,
                window_generation=self.window_generation,
                materialization_id=self.materialization_id,
            )
        )

    @_capture_serialized
    def invalidate_source_generation(self, reason: str) -> None:
        self._invalidate_active_leases(reason)
        self.source_generation += 1
        self._generation_transition_count += 1
        self._accepted_source_signature = None
        self._last_source_fingerprint = None
        self._last_distinct_source_at_monotonic = 0.0
        self._consecutive_duplicate_count = 0
        self._bus = self._new_bus()

    def reset_device_generation(self, reason: str = "device_lost") -> CaptureEvent:
        self.stop_continuous(reason)
        with self._capture_condition:
            return self._reset_device_generation_owned(reason)

    def _reset_device_generation_owned(self, reason: str) -> CaptureEvent:
        if self.status == "stopped":
            return self._record(CaptureEvent(False, "device_reset_rejected", "session_stopped"))
        self._invalidate_active_leases("device_generation_reset")
        self.device_generation += 1
        self.backend_generation += 1
        self.source_generation += 1
        self._generation_transition_count += 1
        self._last_generation_change_reasons = ["backend_generation_changed", "device_generation_changed"]
        self._accepted_source_signature = None
        self._rebase_signature_without_increment = True
        self._last_source_fingerprint = None
        self._last_distinct_source_at_monotonic = 0.0
        self._consecutive_duplicate_count = 0
        self._bus = self._new_bus()
        self.status = "degraded"
        return self._record(
            CaptureEvent(
                True,
                "device_generation_reset",
                reason,
                backend_generation=self.backend_generation,
                device_generation=self.device_generation,
                source_generation=self.source_generation,
                window_generation=self.window_generation,
                materialization_id=self.materialization_id,
                generation_change_reasons=tuple(self._last_generation_change_reasons),
            )
        )

    def request_continuous(
        self, consumer_id: str, *, fps: float, duration_s: float,
        admission_guard: Callable[[], Mapping[str, Any]],
        on_revoke: Callable[[str], Any] | None = None,
        session_duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Finite, explicit demand on the existing injected provider/session.

        No queue or second provider is created. CPU frames have a 16 MiB bound;
        GPU-only surfaces require their existing native transport (not readback).
        Repeating a consumer request cannot extend its original expiry.
        """
        if (not consumer_id or len(consumer_id) > 128 or not callable(admission_guard)
                or not math.isfinite(fps) or not 1 <= fps <= 30
                or not math.isfinite(duration_s) or not 0 < duration_s <= 120):
            raise ValueError("CONTINUOUS_VISUAL_BUDGET_INVALID")
        with self._capture_condition:
            if session_duration_s is not None and (not math.isfinite(session_duration_s)
                    or not duration_s <= session_duration_s <= 3600):
                raise ValueError("CONTINUOUS_VISUAL_SESSION_BUDGET_INVALID")
            if self._continuous_closing or (self._continuous_worker and self._continuous_worker.is_alive()
                    and self._continuous_stop.is_set()):
                raise RuntimeError("CONTINUOUS_VISUAL_SCOPE_CLOSING")
            if (self.status != "running" or self.config.provider_mode != "injected"
                    or self.config.allow_synthetic_fallback
                    or self._frame_data_plane_publisher is None):
                raise RuntimeError("CONTINUOUS_VISUAL_SOURCE_UNAVAILABLE")
            latest = self._bus.latest()
            if latest is not None and latest.gpu_surface is not None:
                raise RuntimeError("CONTINUOUS_VISUAL_GPU_TRANSPORT_NOT_IMPLEMENTED")
            if latest is not None and latest.byte_size > 16 * 1024 * 1024:
                raise RuntimeError("CONTINUOUS_VISUAL_FRAME_BUDGET_EXCEEDED")
            if consumer_id not in self._continuous_demands:
                if len(self._continuous_demands) >= 4:
                    raise RuntimeError("CONTINUOUS_VISUAL_DEMAND_LIMIT")
                now = monotonic()
                self._continuous_demands[consumer_id] = {
                    "fps": float(fps), "created_at_monotonic": now,
                    "expires_at_monotonic": now + duration_s,
                    "session_deadline_monotonic": (now + session_duration_s
                        if session_duration_s is not None else None),
                    "renewals": 0,
                    "_renewal_guard": admission_guard if session_duration_s is not None else None,
                    "_guard": admission_guard, "_on_revoke": on_revoke,
                }
            if self._continuous_worker is None or not self._continuous_worker.is_alive():
                self._continuous_stop = threading.Event()
                self._continuous_stop_request = {}
                self._continuous_first_terminal = {}
                self._continuous_last_guard = {}
                self._continuous_history.clear()
                self._continuous_seen_timestamp = None
                self._continuous_seen_sequence = None
                self._continuous_first_timestamp_anomaly = {}
                self._continuous_progress_at = monotonic()
                self._continuous_reason = "CONTINUOUS_VISUAL_ACTIVE"
                self._continuous_worker = threading.Thread(
                    target=self._continuous_loop, name="canonical-capture-continuous", daemon=True,
                )
                self._continuous_worker.start()
            self._continuous_transition("request", consumer_id)
            self._capture_condition.notify_all()
            return self.continuous_snapshot()

    def renew_continuous(self, consumer_id: str, *, duration_s: float = 120) -> dict[str, Any]:
        """Explicit renewal of one previously admitted, bounded product session.

        Expired/revoked requests cannot be resurrected. The original source and
        health guard is revalidated under the same single capture lock.
        """
        if not math.isfinite(duration_s) or not 0 < duration_s <= 120:
            raise ValueError("CONTINUOUS_VISUAL_BUDGET_INVALID")
        with self._capture_condition:
            now = monotonic()
            demand = self._continuous_demands.get(consumer_id)
            if (not demand or self._continuous_stop.is_set()
                    or not demand.get("session_deadline_monotonic")
                    or now >= min(demand["expires_at_monotonic"], demand["session_deadline_monotonic"])):
                raise RuntimeError("CONTINUOUS_VISUAL_SESSION_EXPIRED_OR_REVOKED")
            decision = dict(demand["_renewal_guard"]() or {})
            self._continuous_last_guard = {"consumer_id": consumer_id, "operation": "renew",
                "at_monotonic": now, "decision": deepcopy(decision)}
            if decision.get("admitted") is not True:
                self._continuous_transition("renew_rejected", consumer_id, str(decision.get("reason", "CONTINUOUS_VISUAL_RENEWAL_REJECTED")))
                raise RuntimeError(str(decision.get("reason", "CONTINUOUS_VISUAL_RENEWAL_REJECTED")))
            demand["expires_at_monotonic"] = min(now + duration_s, demand["session_deadline_monotonic"])
            demand["renewals"] += 1
            demand["last_renewed_at_monotonic"] = now
            self._continuous_transition("renew", consumer_id)
            return self.continuous_snapshot()

    def _continuous_transition(self, operation: str, consumer_id: str = "", reason: str = "") -> None:
        demand = self._continuous_demands.get(consumer_id, {})
        self._continuous_history.append({"operation": operation, "consumer_id": consumer_id,
            "reason": reason, "at_monotonic": monotonic(), "demand": {
                k: v for k, v in demand.items() if not k.startswith("_")}})

    def _continuous_terminal(self, reason: str, operation: str, event: CaptureEvent | None = None) -> None:
        # Owner facts, captured before demand cleanup. Later UI unsubscribe or
        # low-frequency captures must not overwrite the first cause.
        if self._continuous_first_terminal:
            if (event is not None and event.reason == self._continuous_first_terminal["reason"]
                    and not self._continuous_first_terminal["capture_event"]):
                # Attach the rejected event from the SAME guard failure, without
                # replacing its earlier cause, operation or timestamp.
                self._continuous_first_terminal["capture_event"] = event.to_dict()
            return
        request = self._continuous_stop_request
        self._continuous_reason = request.get("reason", reason)
        self._continuous_first_terminal = {
            "owner": request.get("owner", "CaptureBackendV2Session"), "operation": request.get("operation", operation),
            "reason": self._continuous_reason, "at_monotonic": request.get("at_monotonic", monotonic()),
            "capture_event": event.to_dict() if event is not None else {},
            "last_capture_event": deepcopy(self._last_event_state),
            "guard": deepcopy(self._continuous_last_guard),
            "demands": {k: {f: v for f, v in d.items() if not f.startswith("_")}
                for k, d in self._continuous_demands.items()},
            "source": {"backend_generation": self.backend_generation, "device_generation": self.device_generation,
                "source_generation": self.source_generation, "window_generation": self.window_generation,
                "materialization_id": self.materialization_id},
        }

    def _check_continuous_guards(self, operation: str) -> dict[str, Any]:
        # Each admitted scope retains its own original guard. A departed
        # consumer cannot leave its guard installed on the remaining consumers.
        for consumer_id, demand in self._continuous_demands.items():
            try:
                decision = dict(demand["_guard"]() or {})
            except Exception as exc:
                self._continuous_last_guard = {"consumer_id": consumer_id, "operation": operation,
                    "at_monotonic": monotonic(), "decision": {"admitted": False,
                        "reason": f"CONTINUOUS_VISUAL_GUARD_FAILED:{type(exc).__name__}:{exc}"}}
                raise
            self._continuous_last_guard = {"consumer_id": consumer_id, "operation": operation,
                "at_monotonic": monotonic(), "decision": deepcopy(decision)}
            if decision.get("admitted") is not True:
                self._continuous_terminal(str(decision.get("reason", "CONTINUOUS_VISUAL_REVOKED")), "admission_guard")
                return decision
        return {"admitted": bool(self._continuous_demands)}

    def _remove_continuous_demand(self, consumer_id: str, operation: str, reason: str) -> None:
        demand = self._continuous_demands.get(consumer_id)
        if demand is None:
            return
        self._continuous_transition(operation, consumer_id, reason)
        self._continuous_demands.pop(consumer_id)
        callback = demand.get("_on_revoke")
        if callable(callback):
            callback(consumer_id)

    def release_continuous(self, consumer_id: str) -> dict[str, Any]:
        with self._capture_condition:
            consumer_id = str(consumer_id)
            if consumer_id not in self._continuous_demands:
                return self.continuous_snapshot()
            self._continuous_transition("release_requested", consumer_id)
            if len(self._continuous_demands) == 1:
                self._continuous_terminal("CONTINUOUS_VISUAL_RELEASED", "release_continuous")
                # Atomic with the empty-demand decision: a concurrent request
                # cannot be admitted and then cleared by this older release.
                self.signal_continuous_stop("CONTINUOUS_VISUAL_RELEASED")
            self._remove_continuous_demand(consumer_id, "release", "CONTINUOUS_VISUAL_RELEASED")
            empty = not self._continuous_demands
        if empty:
            self.stop_continuous("CONTINUOUS_VISUAL_RELEASED")
        return self.continuous_snapshot()

    def signal_continuous_stop(self, reason: str = "CONTINUOUS_VISUAL_STOP_REQUESTED", *,
                               requested_by: str = "CaptureBackendV2Session",
                               operation: str = "signal_continuous_stop") -> None:
        # Provider close may need to interrupt a blocked capture before joining.
        # Do not wait for the capture lock here. The existing worker commits
        # this first stop request before clearing its demands.
        if not self._continuous_stop.is_set():
            self._continuous_stop_request = {"owner": requested_by, "operation": operation, "reason": reason,
                "at_monotonic": monotonic()}
        self._continuous_closing = True
        self._continuous_stop.set()

    def stop_continuous(self, reason: str) -> None:
        self.signal_continuous_stop(reason, operation="stop_continuous")
        worker = self._continuous_worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2.0)
            if worker.is_alive():
                raise RuntimeError("CONTINUOUS_VISUAL_STOP_TIMEOUT")
        with self._capture_condition:
            if self._continuous_demands and not self._continuous_first_terminal:
                self._continuous_terminal(reason, "stop_continuous")
            for consumer in tuple(self._continuous_demands):
                self._remove_continuous_demand(consumer, "revoke", reason)
            self._continuous_closing = False
            self._capture_condition.notify_all()

    @_capture_serialized
    def continuous_snapshot(self) -> dict[str, Any]:
        provider_owner = getattr(self._capture_provider, "__self__", None)
        counters = getattr(provider_owner, "capture_counters", None)
        return {
            "active": bool(self._continuous_worker and self._continuous_worker.is_alive()
                           and self._continuous_demands and not self._continuous_stop.is_set()),
            "worker_alive": bool(self._continuous_worker and self._continuous_worker.is_alive()),
            "reason": self._continuous_reason, "demands": {
                k: {field: value for field, value in v.items() if not field.startswith("_")}
                for k, v in self._continuous_demands.items()},
            "first_terminal_cause": deepcopy(self._continuous_first_terminal),
            "last_guard": deepcopy(self._continuous_last_guard),
            "demand_history": deepcopy(list(self._continuous_history)),
            "first_timestamp_anomaly": deepcopy(self._continuous_first_timestamp_anomaly),
            "no_progress_timeout_s": CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S,
            "last_fresh_progress_at_monotonic": self._continuous_progress_at,
            "unique_frames": self._continuous_frames, "payload_bytes": self._continuous_bytes,
            "capture_total_ms": self._continuous_capture_ms,
            "shared_publish_total_ms": self._continuous_publish_ms,
            "idle_count": self._continuous_idle, "cadence_overruns": self._continuous_overruns,
            "last_captured_at_monotonic": self._continuous_last_timestamp,
            "first_captured_at_monotonic": self._continuous_first_timestamp,
            "capture_timestamp_fps": ((self._continuous_frames - 1) /
                (self._continuous_last_timestamp - self._continuous_first_timestamp)
                if self._continuous_last_timestamp > self._continuous_first_timestamp else None),
            "counters_scope": "capture_session_lifetime",
            "renewal_supported": True, "max_lease_duration_s": 120, "max_session_duration_s": 3600,
            "framebus_published": self._published_frame_count,
            "framebus_rejected": self._rejected_frame_count,
            "shared_published": self._frame_data_plane_publish_count,
            "shared_dropped": self._frame_data_plane_drop_count,
            "shared_latest": dict(self._latest_frame_data_plane),
            "active_frame_leases": len(self._active_leases),
            "max_frame_bytes": 16 * 1024 * 1024, "frame_queue_depth": 0,
            "provider_counters": dict(counters()) if callable(counters) else {"provider_counters_supported": False},
        }

    def _continuous_loop(self) -> None:
        try:
            while not self._continuous_stop.is_set():
                started = monotonic()
                with self._capture_condition:
                    expired = [k for k, v in self._continuous_demands.items()
                               if v["expires_at_monotonic"] <= started]
                    for consumer in expired:
                        self._continuous_transition("expired", consumer, "CONTINUOUS_VISUAL_EXPIRED")
                    if not self._continuous_demands:
                        self._continuous_terminal("CONTINUOUS_VISUAL_EXPIRED", "expire_demands")
                        break
                    if len(expired) == len(self._continuous_demands):
                        self._continuous_terminal("CONTINUOUS_VISUAL_EXPIRED", "expire_demands")
                        break
                    for consumer in expired:
                        self._remove_continuous_demand(consumer, "revoke", "CONTINUOUS_VISUAL_EXPIRED")
                    decision = self._check_continuous_guards("before_capture")
                    if decision.get("admitted") is not True:
                        self._continuous_terminal(str(decision.get("reason", "CONTINUOUS_VISUAL_REVOKED")), "admission_guard")
                        break
                    if monotonic() - self._continuous_progress_at >= CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S:
                        self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_NO_FRESH_PROGRESS",
                            capture_timestamp_facts=deepcopy(self._continuous_first_timestamp_anomaly)))
                        break
                    interval = 1.0 / max(v["fps"] for v in self._continuous_demands.values())
                    event = self._capture_once_owned(continuous=True)
                    self._capture_condition.notify_all()
                    if not event.ok:
                        self._continuous_terminal(event.reason or "CONTINUOUS_VISUAL_CAPTURE_FAILED", "capture", event)
                        break
                    if event.event == "capture_idle":
                        self._continuous_idle += 1
                elapsed = monotonic() - started
                if elapsed > interval:
                    self._continuous_overruns += 1
                # No catch-up burst and no duplication. Provider backpressure is
                # unchanged: each iteration requests exactly one fresh frame.
                self._continuous_stop.wait(max(0.0, interval - elapsed))
        except Exception as exc:
            with self._capture_condition:
                self._continuous_terminal(f"CONTINUOUS_VISUAL_FAILED:{type(exc).__name__}:{exc}", "worker_exception")
        finally:
            with self._capture_condition:
                if not self._continuous_first_terminal:
                    self._continuous_terminal("CONTINUOUS_VISUAL_WORKER_EXITED", "worker_exit")
                self._continuous_stop.set()
                consumers = tuple(self._continuous_demands)
                for consumer in consumers:
                    self._remove_continuous_demand(consumer, "revoke", self._continuous_reason)
                self._capture_condition.notify_all()

    def capture_and_acquire(self, *, require_fresh_frame: bool = False) -> tuple[CaptureEvent, FrameLease | None, str]:
        """Atomic fresh capture admission, preserving the observation boundary.

        During continuous demand wait for a capture *after* this request; an
        existing pre-action frame cannot satisfy a fresh perception barrier.
        """
        with self._capture_condition:
            if self._continuous_worker and self._continuous_worker.is_alive():
                requested_at = monotonic()
                deadline = requested_at + 2.0
                while self._continuous_worker.is_alive() and not self._continuous_stop.is_set():
                    frame = self._bus.latest()
                    if frame is not None and frame.captured_at_monotonic > requested_at:
                        lease, reason = self.acquire_latest()
                        return CaptureEvent(True, "frame_published", frame_id=frame.frame_id), lease, reason
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        # Bounded perception waits reuse the existing empty idle
                        # observation. No stale frame or FrameLease is returned.
                        decision = self._check_continuous_guards("perception_idle")
                        if decision.get("admitted") is not True:
                            return CaptureEvent(False, "capture_rejected", str(decision.get("reason"))), None, "continuous_revoked"
                        if monotonic() - self._continuous_progress_at >= CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S:
                            return CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_NO_FRESH_PROGRESS"), None, "timeout"
                        return CaptureEvent(True, "capture_idle", "CONTINUOUS_VISUAL_NO_NEW_FRAME"), None, "capture_idle"
                    self._capture_condition.wait(min(remaining, 0.05))
                return CaptureEvent(False, "capture_rejected", self._continuous_reason), None, "continuous_revoked"
            event = self.capture_once(require_fresh_frame=require_fresh_frame)
            if not event.ok or event.event == "capture_idle":
                return event, None, event.reason
            lease, reason = self.acquire_latest()
            return event, lease, reason

    @_capture_serialized
    def capture_once(self, *, require_fresh_frame: bool = False) -> CaptureEvent:
        if self._continuous_worker and self._continuous_worker.is_alive():
            return CaptureEvent(False, "capture_rejected", "continuous_owner_requires_frame_consumer")
        return self._capture_once_owned(require_fresh_frame=require_fresh_frame)

    def _continuous_frame_timestamp(self, frame: HeadlessFrameSnapshot, requested_at: float) -> tuple[float, dict[str, Any], str]:
        """Validate original provider facts; never synthesize or clamp a PTS.

        The typed field is primary. Metadata-only providers retain their existing
        numeric monotonic contract. Neither carrier grants source authorization.
        """
        metadata = dict(frame.metadata or {})
        typed = frame.captured_at_monotonic
        legacy = metadata.get("captured_at_monotonic")
        alias = metadata.get("source_frame_captured_at_monotonic")
        raw = typed if typed != 0.0 else legacy
        now = monotonic()
        def diagnostic(value):
            if isinstance(value, str): return value[:128]
            if isinstance(value, int) and abs(value) >= 2**64: return "integer_out_of_range"
            if value is None or isinstance(value, (bool, int)): return value
            if isinstance(value, float) and math.isfinite(value): return value
            return repr(value)[:128]
        def valid_time(value):
            return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
        facts = {"provider_capture_timestamp": diagnostic(typed), "metadata_capture_timestamp": diagnostic(legacy),
            "source_frame_capture_timestamp": diagnostic(alias), "source_sequence": diagnostic(metadata.get("source_sequence")),
            "timestamp_carrier": "FrameSnapshot.captured_at_monotonic" if typed != 0.0 else "metadata.captured_at_monotonic",
            "capture_request_started_at_monotonic": requested_at, "owner_read_at_monotonic": now,
            "normalized_capture_timestamp": float(raw) if valid_time(raw) else None,
            "previous_provider_timestamp": self._continuous_seen_timestamp,
            "previous_source_sequence": self._continuous_seen_sequence,
            "previous_published_timestamp": self._continuous_last_timestamp,
            "monotonic_clock_resolution_s": self._monotonic_resolution_s,
            "backend_generation": self.backend_generation, "source_generation": self.source_generation,
            "device_generation": self.device_generation, "window_generation": self.window_generation,
            "materialization_id": self.materialization_id, "non_new": False}
        if isinstance(typed, bool) or not valid_time(raw):
            return 0.0, facts, "CONTINUOUS_VISUAL_TIMESTAMP_INVALID"
        captured_at = float(raw)
        if ((legacy is not None and (not valid_time(legacy) or abs(float(legacy) - captured_at) > 1e-9))
                or (alias is not None and (not valid_time(alias) or abs(float(alias) - captured_at) > 1e-9))):
            return captured_at, facts, "CONTINUOUS_VISUAL_TIMESTAMP_FIELDS_MISMATCH"
        if captured_at > now:
            return captured_at, facts, "CONTINUOUS_VISUAL_TIMESTAMP_CLOCK_MISMATCH"
        if (self._continuous_seen_timestamp is not None and captured_at < self._continuous_seen_timestamp
                or captured_at < self._continuous_last_timestamp):
            return captured_at, facts, "CONTINUOUS_VISUAL_TIMESTAMP_REGRESSED"
        sequence = metadata.get("source_sequence")
        if sequence is not None:
            if (isinstance(sequence, bool) or not isinstance(sequence, (int, str))
                    or isinstance(sequence, str) and (len(sequence) > 20 or not sequence.isdigit())):
                return captured_at, facts, "CONTINUOUS_VISUAL_SOURCE_SEQUENCE_INVALID"
            sequence = int(sequence)
            if not 0 < sequence < 2**64:
                return captured_at, facts, "CONTINUOUS_VISUAL_SOURCE_SEQUENCE_INVALID"
        if self._continuous_seen_sequence is not None:
            if sequence is None:
                return captured_at, facts, "CONTINUOUS_VISUAL_SOURCE_SEQUENCE_MISSING"
            if sequence < self._continuous_seen_sequence:
                return captured_at, facts, "CONTINUOUS_VISUAL_SOURCE_SEQUENCE_REGRESSED"
            if sequence == self._continuous_seen_sequence and captured_at != self._continuous_seen_timestamp:
                return captured_at, facts, "CONTINUOUS_VISUAL_SOURCE_SEQUENCE_TIMESTAMP_MISMATCH"
        if self._continuous_seen_timestamp is None and now - captured_at >= CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S:
            return captured_at, facts, "CONTINUOUS_VISUAL_TIMESTAMP_STALE"
        facts["non_new"] = (captured_at == self._continuous_seen_timestamp
            or captured_at == self._continuous_last_timestamp)
        self._continuous_seen_timestamp = captured_at
        self._continuous_seen_sequence = sequence
        return captured_at, facts, ""

    def _capture_once_owned(self, *, continuous: bool = False, require_fresh_frame: bool = False) -> CaptureEvent:
        if self.status not in {"running", "degraded"}:
            return self._record(CaptureEvent(False, "capture_rejected", f"session_status={self.status}"))
        if self._resource_release_quarantine:
            self._retry_quarantined_frame_resources("pre_capture_retry")
            if self._resource_release_quarantine:
                return self._record(
                    CaptureEvent(
                        False,
                        "capture_rejected",
                        "frame_resource_release_pending",
                        detail=f"quarantined_resource_count={len(self._resource_release_quarantine)}",
                    )
                )
        diagnostics_enabled = self.capture_diagnostics_enabled
        started = perf_counter() if diagnostics_enabled or continuous else 0.0
        capture_started_monotonic = monotonic()
        stage_timing_ms: dict[str, float] = {}
        self._frame_id += 1
        provider_started = perf_counter() if diagnostics_enabled else 0.0
        fallback_used = False
        frame: HeadlessFrameSnapshot | None = None
        error = ""
        error_detail = ""
        if self.config.provider_mode == "synthetic":
            frame = build_synthetic_screen_frame(frame_id=self._frame_id, width=64, height=48)
        elif self.config.provider_mode == "injected":
            if self._capture_provider is None:
                error = "injected_capture_provider_unavailable"
            else:
                try:
                    provider = (self._fresh_capture_provider if require_fresh_frame and self._fresh_capture_provider is not None
                        else self._capture_provider)
                    frame = provider(frame_id=self._frame_id, region=self.config.region)
                    if not isinstance(frame, HeadlessFrameSnapshot):
                        raise TypeError(
                            "injected capture provider must return runtime_plan.capture_contract.FrameSnapshot"
                        )
                except CaptureProviderTransientIdle as exc:
                    self._transient_idle_count += 1
                    if diagnostics_enabled:
                        stage_timing_ms["capture_provider_total_ms"] = (
                            perf_counter() - provider_started
                        ) * 1000.0
                        stage_timing_ms.setdefault(
                            "capture_grab_ms",
                            stage_timing_ms["capture_provider_total_ms"],
                        )
                        stage_timing_ms.setdefault("pixel_format_convert_ms", 0.0)
                        stage_timing_ms.setdefault("roi_copy_ms", 0.0)
                    return self._record(
                        CaptureEvent(
                            True,
                            "capture_idle",
                            exc.reason,
                            detail=exc.detail,
                            capture_health=exc.capture_health,
                            frame_id=None,
                            backend_generation=self.backend_generation,
                            device_generation=self.device_generation,
                            source_generation=self.source_generation,
                            window_generation=self.window_generation,
                            materialization_id=self.materialization_id,
                            elapsed_ms=(
                                (perf_counter() - started) * 1000.0
                                if diagnostics_enabled
                                else 0.0
                            ),
                            stage_timing_ms=stage_timing_ms,
                        )
                    )
                except Exception as exc:
                    error = str(getattr(exc, "code", "") or f"{type(exc).__name__}: {exc}")
                    error_detail = str(getattr(exc, "detail", "") or str(exc) or "")
                    frame = None
            if frame is None and self.config.allow_synthetic_fallback:
                frame = build_synthetic_screen_frame(frame_id=self._frame_id, width=64, height=48)
                fallback_used = True
                self.status = "degraded"
        else:
            result = self._provider.capture_frame(region=self.config.region, frame_id=self._frame_id) if self._provider else None
            if result is not None and result.ok and result.frame is not None:
                frame = result.frame
            else:
                error = (result.error if result is not None else "mss_provider_unavailable") or "capture_failed"
                if self.config.allow_synthetic_fallback:
                    frame = build_synthetic_screen_frame(frame_id=self._frame_id, width=64, height=48)
                    fallback_used = True
                    self.status = "degraded"
        if diagnostics_enabled:
            stage_timing_ms["capture_provider_total_ms"] = (
                perf_counter() - provider_started
            ) * 1000.0
            if frame is not None:
                stage_timing_ms.update(
                    {
                        str(key): float(value)
                        for key, value in dict(
                            dict(frame.metadata or {}).get("capture_stage_timing_ms", {}) or {}
                        ).items()
                        if isinstance(value, (int, float))
                    }
                )
            stage_timing_ms.setdefault(
                "capture_grab_ms", stage_timing_ms["capture_provider_total_ms"]
            )
            stage_timing_ms.setdefault("pixel_format_convert_ms", 0.0)
            stage_timing_ms.setdefault("roi_copy_ms", 0.0)
        elif frame is not None and "capture_stage_timing_ms" in dict(frame.metadata or {}):
            essential_metadata = dict(frame.metadata or {})
            essential_metadata.pop("capture_stage_timing_ms", None)
            frame = replace(frame, metadata=essential_metadata)
        if frame is None:
            structured_source_fault = str(error).startswith("CAPTURE_SOURCE_")
            if structured_source_fault and self.status != "faulted":
                self._invalidate_active_leases(str(error))
                self.source_generation += 1
                self._generation_transition_count += 1
                self._last_generation_change_reasons = [str(error)]
                self._accepted_source_signature = None
                self._rebase_signature_without_increment = True
                self._bus = self._new_bus()
                self.status = "faulted"
            event = CaptureEvent(
                False,
                "capture_source_fault" if structured_source_fault else "capture_failed",
                error or "frame_unavailable",
                detail=error_detail,
                frame_id=self._frame_id,
                backend_generation=self.backend_generation,
                device_generation=self.device_generation,
                source_generation=self.source_generation,
                window_generation=self.window_generation,
                materialization_id=self.materialization_id,
                generation_change_reasons=tuple(self._last_generation_change_reasons),
                elapsed_ms=(
                    (perf_counter() - started) * 1000.0
                    if diagnostics_enabled
                    else 0.0
                ),
                stage_timing_ms=stage_timing_ms,
            )
            return self._record(event)
        generation_change_reasons = self._accept_frame_identity(frame)
        timestamp_fault = ""
        timestamp_facts: dict[str, Any] = {}
        if continuous:
            captured_at, timestamp_facts, timestamp_fault = self._continuous_frame_timestamp(frame, capture_started_monotonic)
        elif self._product_clock is not None:
            captured_at = frame.captured_at_monotonic
        else:
            typed_captured_at = frame.captured_at_monotonic
            legacy_captured_at = dict(frame.metadata or {}).get("captured_at_monotonic")
            provider_captured_at = (
                typed_captured_at
                if (
                    isinstance(typed_captured_at, (int, float))
                    and not isinstance(typed_captured_at, bool)
                    and math.isfinite(float(typed_captured_at))
                    and float(typed_captured_at) > 0.0
                )
                else legacy_captured_at
            )
            captured_at = (
                min(monotonic(), float(provider_captured_at))
                if (
                    isinstance(provider_captured_at, (int, float))
                    and not isinstance(provider_captured_at, bool)
                    and math.isfinite(float(provider_captured_at))
                    and float(provider_captured_at) > 0.0
                )
                else capture_started_monotonic
            )
        bus_convert_started = perf_counter() if diagnostics_enabled else 0.0
        self._delivered_frame_count += 1
        if self._first_delivery_at is None:
            self._first_delivery_at = self._frame_clock()
        liveness_meta: dict[str, Any] = {}
        source_stalled = False
        source_stall_age_ms = 0.0
        has_explicit_sequence = dict(frame.metadata or {}).get("source_sequence") not in (None, "")
        if self._source_liveness_enabled or has_explicit_sequence:
            fingerprint = _source_frame_fingerprint(frame, check_content=self._source_liveness_enabled)
            previous = self._last_source_fingerprint
            self._last_source_fingerprint = fingerprint
            if previous is None or not any(
                part is not None and part == old for part, old in zip(fingerprint, previous)
            ):
                self._last_distinct_source_at_monotonic = float(captured_at)
                self._distinct_source_frame_count += 1
                self._consecutive_duplicate_count = 0
                source_content_changed = True
            else:
                self._duplicate_source_frame_count += 1
                self._consecutive_duplicate_count += 1
                source_content_changed = False
            if self._last_distinct_source_at_monotonic > 0.0:
                source_stall_age_ms = max(
                    0.0, (self._frame_clock() - self._last_distinct_source_at_monotonic) * 1000.0
                )
            if not source_content_changed and self._max_source_stall_ms > 0.0:
                # Preserve honest source timestamp when capture returns repeated
                # copies of an unchanged source frame under GPU/render stall.
                captured_at = float(self._last_distinct_source_at_monotonic)
                if source_stall_age_ms > self._max_source_stall_ms:
                    source_stalled = True
            liveness_meta = {
                "source_content_changed": "true" if source_content_changed else "false",
                "consecutive_duplicate_frames": int(self._consecutive_duplicate_count),
                "distinct_source_frames": int(self._distinct_source_frame_count),
                "duplicate_source_frames": int(self._duplicate_source_frame_count),
                "source_stall_age_ms": round(source_stall_age_ms, 3),
                "source_frame_stalled": "true" if source_stalled else "false",
            }
            frame = replace(frame, metadata={**dict(frame.metadata or {}), **liveness_meta})
        bus_frame = _to_bus_frame(
            frame,
            backend_id=self.config.backend_id,
            backend_generation=self.backend_generation,
            captured_at_monotonic=captured_at,
            source_generation=self.source_generation,
            device_generation=self.device_generation,
            window_generation=self.window_generation,
            materialization_id=self.materialization_id,
        )
        if bus_frame.gpu_surface is not None and (source_stalled or continuous):
            # No lease will be issued for a rejected delivery. A shared
            # surface remains owned by its outstanding consumer leases.
            resource_key = self._frame_resource_key(bus_frame)
            if resource_key not in self._resource_lease_counts:
                self._resource_frames[resource_key] = bus_frame
                reason = "source_frame_stalled" if source_stalled else "continuous_gpu_transport_unavailable"
                self._attempt_frame_resource_release(resource_key, reason)
        if source_stalled:
            self._source_stall_rejection_count += 1
            self._rejected_frame_count += 1
            self._bus.discard_latest()
            stalled_manifest = bus_frame.manifest(now=self._frame_clock())
            return self._record(
                CaptureEvent(
                    False,
                    "frame_rejected",
                    "source_frame_stalled",
                    detail=(
                        f"source_stall_age_ms={source_stall_age_ms:.2f} "
                        f"exceeds max_source_stall_ms={self._max_source_stall_ms:.2f} "
                        f"(consecutive_duplicates={self._consecutive_duplicate_count})"
                    ),
                    frame_id=bus_frame.frame_id,
                    backend_generation=self.backend_generation,
                    device_generation=self.device_generation,
                    source_generation=self.source_generation,
                    window_generation=self.window_generation,
                    materialization_id=self.materialization_id,
                    generation_change_reasons=tuple(generation_change_reasons),
                    fallback_used=fallback_used,
                    elapsed_ms=(
                        (perf_counter() - started) * 1000.0
                        if diagnostics_enabled
                        else 0.0
                    ),
                    frame_manifest=stalled_manifest,
                    capture_health=dict(frame.metadata.get("capture_health", {})),
                    stage_timing_ms=stage_timing_ms,
                )
            )
        if continuous:
            if bus_frame.gpu_surface is not None:
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_GPU_TRANSPORT_NOT_IMPLEMENTED"))
            if generation_change_reasons:
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_SOURCE_CHANGED"))
            if self._continuous_stop.is_set():
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_SCOPE_ENDED"))
            if not any(v["expires_at_monotonic"] > monotonic() for v in self._continuous_demands.values()):
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_EXPIRED"))
            decision = self._check_continuous_guards("after_capture")
            if decision.get("admitted") is not True:
                return self._record(CaptureEvent(False, "capture_rejected", str(decision.get("reason", "CONTINUOUS_VISUAL_REVOKED"))))
            if len(bus_frame.payload) > 16 * 1024 * 1024:
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_CPU_PAYLOAD_REQUIRED"))
            if timestamp_fault:
                if not self._continuous_first_timestamp_anomaly:
                    self._continuous_first_timestamp_anomaly = {"reason": timestamp_fault, **timestamp_facts}
                return self._record(CaptureEvent(False, "capture_rejected", timestamp_fault,
                    capture_timestamp_facts=timestamp_facts))
            if monotonic() - self._continuous_progress_at >= CONTINUOUS_VISUAL_NO_PROGRESS_TIMEOUT_S:
                return self._record(CaptureEvent(False, "capture_rejected", "CONTINUOUS_VISUAL_NO_FRESH_PROGRESS",
                    capture_timestamp_facts=timestamp_facts))
            if timestamp_facts["non_new"]:
                if not self._continuous_first_timestamp_anomaly:
                    self._continuous_first_timestamp_anomaly = {"reason": "CONTINUOUS_VISUAL_TIMESTAMP_NOT_NEW", **timestamp_facts}
                return self._record(CaptureEvent(True, "capture_idle", "CONTINUOUS_VISUAL_TIMESTAMP_NOT_NEW",
                    capture_timestamp_facts=timestamp_facts))
            bus_frame = replace(bus_frame, continuous_visual=True)
            self._continuous_capture_ms += (perf_counter() - started) * 1000.0
        if diagnostics_enabled:
            stage_timing_ms["framebus_snapshot_build_ms"] = (
                perf_counter() - bus_convert_started
            ) * 1000.0
        publish_started = perf_counter() if diagnostics_enabled or continuous else 0.0
        publish_now = self._frame_clock()
        published = self._bus.publish(bus_frame, now=publish_now)
        if published.accepted:
            self._recent_frame_ages_ms.append(bus_frame.frame_age_ms(now=publish_now))
        if diagnostics_enabled:
            stage_timing_ms["framebus_publish_ms"] = (
                perf_counter() - publish_started
            ) * 1000.0
        frame_manifest = bus_frame.manifest(now=self._frame_clock())
        if published.accepted and self._frame_data_plane_publisher is not None:
            try:
                plane_result = self._frame_data_plane_publisher(bus_frame)
                if isinstance(plane_result, Mapping):
                    plane_payload = dict(plane_result)
                    self._latest_frame_data_plane = {"frame_id": int(bus_frame.frame_id), **plane_payload}
                    if plane_payload.get("accepted") is True:
                        for key in (
                            "payload_ref",
                            "payload_transport",
                            "payload_byte_size",
                        ):
                            value = plane_payload.get(key)
                            if value not in (None, ""):
                                frame_manifest[key] = value
                        self._frame_data_plane_publish_count += 1
                    else:
                        self._frame_data_plane_drop_count += 1
                else:
                    self._latest_frame_data_plane = {"frame_id": int(bus_frame.frame_id),
                        "accepted": False, "reason": "DATA_PLANE_PUBLISH_RESULT_INVALID"}
                    self._frame_data_plane_drop_count += 1
            except Exception as exc:
                # The presentation data plane is non-authoritative. A failed
                # pixel projection must not turn an accepted capture into a
                # capture/runtime failure.
                self._latest_frame_data_plane = {"frame_id": int(bus_frame.frame_id),
                    "accepted": False, "reason": f"{type(exc).__name__}:{exc}"}
                self._frame_data_plane_drop_count += 1
        event = CaptureEvent(
            bool(published.accepted),
            "frame_published" if published.accepted else "frame_rejected",
            "" if published.accepted else published.reason,
            frame_id=bus_frame.frame_id,
            backend_generation=self.backend_generation,
            device_generation=self.device_generation,
            source_generation=self.source_generation,
            window_generation=self.window_generation,
            materialization_id=self.materialization_id,
            generation_change_reasons=tuple(generation_change_reasons),
            fallback_used=fallback_used,
            elapsed_ms=(
                (perf_counter() - started) * 1000.0
                if diagnostics_enabled
                else 0.0
            ),
            frame_manifest=frame_manifest,
            capture_health=dict(frame.metadata.get("capture_health", {})),
            publish_result=published.to_dict(),
            stage_timing_ms=stage_timing_ms,
        )
        if continuous and published.accepted:
            if self._continuous_frames == 0:
                self._continuous_first_timestamp = captured_at
            self._continuous_frames += 1
            self._continuous_bytes += len(bus_frame.payload)
            self._continuous_last_timestamp = captured_at
            self._continuous_progress_at = monotonic()
            self._continuous_publish_ms += (perf_counter() - publish_started) * 1000.0
        return self._record(event)

    @_capture_serialized
    def frame_delivery_metrics(self, *, now: float | None = None) -> dict[str, Any]:
        """Return bounded factual accounting of delivered vs distinct source frames."""
        current = self._frame_clock() if now is None else float(now)
        samples = list(self._recent_frame_ages_ms)
        delivered = int(self._delivered_frame_count)
        duplicates = int(self._duplicate_source_frame_count)
        elapsed = current - self._first_delivery_at if self._first_delivery_at is not None else 0.0
        stall_age_ms = (
            max(0.0, (current - self._last_distinct_source_at_monotonic) * 1000.0)
            if self._last_distinct_source_at_monotonic > 0.0
            else 0.0
        )
        return {
            "source_liveness_enabled": bool(self._source_liveness_enabled),
            "max_source_stall_ms": float(self._max_source_stall_ms),
            "delivered_frames": delivered,
            # The first delivery establishes the baseline, not an elapsed interval.
            "delivery_fps": (delivered - 1) / elapsed if elapsed > 0 else 0.0,
            "distinct_source_fps": (max(0, self._distinct_source_frame_count - 1) / elapsed
                                    if elapsed > 0 else 0.0),
            "distinct_source_frames": int(self._distinct_source_frame_count),
            "duplicate_source_frames": duplicates,
            "duplicate_ratio": (float(duplicates) / float(delivered)) if delivered > 0 else 0.0,
            "consecutive_duplicate_frames": int(self._consecutive_duplicate_count),
            "source_stall_rejections": int(self._source_stall_rejection_count),
            "source_stall_age_ms": round(stall_age_ms, 3),
            "last_distinct_source_at_monotonic": float(self._last_distinct_source_at_monotonic),
            "frame_age_sample_count": len(samples),
            "frame_age_p50_ms": round(_percentile_ms(samples, 0.50), 3),
            "frame_age_p95_ms": round(_percentile_ms(samples, 0.95), 3),
            "frame_age_max_ms": round(max(samples) if samples else 0.0, 3),
        }

    @_capture_serialized
    def frame_data_plane_projection(self, frame_id: int) -> dict[str, Any]:
        projection = dict(self._latest_frame_data_plane)
        if int(projection.get("frame_id", -1) or -1) != int(frame_id):
            return {}
        return projection

    @_capture_serialized
    def acquire_latest(self) -> tuple[FrameLease | None, str]:
        self._prune_terminal_lease_records()
        if self._resource_release_quarantine:
            self._retry_quarantined_frame_resources("pre_acquire_retry")
            if self._resource_release_quarantine:
                return None, "frame_resource_release_pending"
        if self.status not in {"running", "degraded"}:
            return None, f"session_status={self.status}"
        frame = self._bus.latest()
        if frame is None:
            return None, "no_latest_frame"
        age_ms = frame.frame_age_ms(now=self._frame_clock())
        if self._max_source_stall_ms and age_ms > self._max_source_stall_ms:
            return None, "source_frame_stalled"
        if age_ms > float(self.config.max_age_ms):
            return None, "latest_frame_expired"
        self._lease_sequence += 1
        lease_id = f"lease_{self.backend_generation}_{frame.frame_id}_{self._lease_sequence}"
        resource_key = self._frame_resource_key(frame)
        release_callback = None
        if resource_key and self._frame_resource_releaser is not None:
            self._lease_resource_keys[lease_id] = resource_key
            self._resource_lease_counts[resource_key] = (
                int(self._resource_lease_counts.get(resource_key, 0)) + 1
            )
            self._resource_frames[resource_key] = frame
            release_callback = lambda reason, lease_id=lease_id: self._release_frame_resource_for_lease(
                lease_id,
                reason,
            )
        lease = FrameLease(
            lease_id,
            frame,
            monotonic(),
            resource_release_callback=release_callback,
        )
        self._active_leases[lease_id] = lease
        self._lease_acquire_count += 1
        return lease, "acquired"

    @_capture_serialized
    def release_lease(self, lease_id: str, reason: str = "consumer_released") -> bool:
        key = str(lease_id)
        lease = self._active_leases.get(key)
        released = bool(lease is not None and lease.release(reason))
        if released:
            self._lease_release_count += 1
        if lease is not None and (lease.released or lease.invalidated):
            # Terminal leases no longer own product state. Retire the record so
            # its FrameSnapshot (and potentially multi-megabyte CPU payload) is
            # not retained for the lifetime of a Resident process.
            self._active_leases.pop(key, None)
        return released

    def _record(self, event: CaptureEvent) -> CaptureEvent:
        self._event_count += 1
        if event.ok:
            self._event_success_count += 1
        else:
            self._event_failure_count += 1
        if event.event == "frame_published":
            self._published_frame_count += 1
            provider_id = str(
                dict(event.frame_manifest.get("metadata", {}) or {}).get("provider_id", "")
                or ""
            )
            if provider_id not in {"", "synthetic_screen"}:
                self._real_capture_performed = True
        elif event.event == "frame_rejected":
            self._rejected_frame_count += 1
        self._last_event_state = {
            "ok": bool(event.ok),
            "event": str(event.event or ""),
            "reason": str(event.reason or ""),
            "detail": str(event.detail or ""),
            "frame_id": event.frame_id,
            "backend_generation": int(event.backend_generation),
            "device_generation": int(event.device_generation),
            "source_generation": int(event.source_generation),
            "window_generation": int(event.window_generation),
            "materialization_id": str(event.materialization_id or ""),
            "generation_change_reasons": list(event.generation_change_reasons),
            "fallback_used": bool(event.fallback_used),
        }
        if not event.ok and threading.current_thread() is self._continuous_worker:
            self._continuous_terminal(event.reason or "CONTINUOUS_VISUAL_CAPTURE_FAILED", "capture", event)

        observer = self._capture_diagnostics_observer
        if observer is not None:
            try:
                accepted = observer(event.to_dict())
                if accepted is False:
                    self._external_diagnostics_drop_count += 1
                else:
                    self._external_diagnostics_emit_count += 1
            except Exception:
                # Diagnostic consumers are deliberately non-authoritative.
                self._external_diagnostics_drop_count += 1
            return replace(event, stage_timing_ms={})
        return event

    @_capture_serialized
    def summary(self) -> dict[str, Any]:
        bus_stats = self._bus.stats(now=self._frame_clock())
        latest = bus_stats["latest_manifest"] or {}
        native_gpu_surface_present = bool(
            latest.get("has_gpu_surface") and latest["metadata"].get("native_gpu_surface") == "True"
        )
        return {
            "schema_version": CAPTURE_BACKEND_V2_RUNTIME_SCHEMA,
            "contract": CAPTURE_BACKEND_V2_RUNTIME_CONTRACT,
            "route": CAPTURE_BACKEND_V2_RUNTIME_ROUTE,
            "app_version": APP_VERSION,
            "status": self.status,
            "provider_mode": self.config.provider_mode,
            "backend_id": self.config.backend_id,
            "backend_generation": self.backend_generation,
            "device_generation": self.device_generation,
            "source_generation": self.source_generation,
            "window_generation": self.window_generation,
            "materialization_id": self.materialization_id,
            "generation_transition_count": self._generation_transition_count,
            "last_generation_change_reasons": list(self._last_generation_change_reasons),
            "frame_id": self._frame_id,
            "active_lease_count": self.active_lease_count,
            "retained_lease_record_count": len(self._active_leases),
            "retained_lease_payload_bytes": sum(len(lease.frame.payload) for lease in self._active_leases.values()),
            "lease_acquire_count": self._lease_acquire_count,
            "lease_release_count": self._lease_release_count,
            "lease_invalidation_count": self._lease_invalidation_count,
            "frame_resource_release": {
                "contract": "framelease_bound_external_frame_resource_release_v0_1",
                "enabled": self._frame_resource_releaser is not None,
                "attempt_count": self._resource_release_attempt_count,
                "terminal_count": self._resource_release_terminal_count,
                "failure_count": self._resource_release_failure_count,
                "tracked_resource_count": len(self._resource_frames),
                "tracked_resource_lease_count": sum(self._resource_lease_counts.values()),
                "last_result": dict(self._last_resource_release_result),
            },
            "frame_resource_release_health": {
                "contract": "frame_resource_failed_release_quarantine_retry_final_sweep_v0_1",
                "quarantined_resource_count": len(self._resource_release_quarantine),
                "retry_attempt_count": self._resource_release_retry_attempt_count,
                "recovered_after_failure_count": self._resource_release_recovered_count,
                "shutdown_sweep_count": self._resource_release_shutdown_sweep_count,
                "shutdown_unconfirmed_resource_count": self._resource_release_unconfirmed_shutdown_count,
                "release_attested": not self._resource_release_quarantine,
                "new_capture_fail_closed_while_unconfirmed": True,
                "ownership_disappears_on_release_failure": False,
            },
            "transient_idle_count": self._transient_idle_count,
            "bus_stats": bus_stats,
            "event_count": int(self._event_count),
            "event_success_count": int(self._event_success_count),
            "event_failure_count": int(self._event_failure_count),
            "published_frame_count": int(self._published_frame_count),
            "rejected_frame_count": int(self._rejected_frame_count),
            "frame_data_plane": {
                "publisher_registered": self._frame_data_plane_publisher is not None,
                "publish_count": int(self._frame_data_plane_publish_count),
                "drop_count": int(self._frame_data_plane_drop_count),
                "latest": dict(self._latest_frame_data_plane),
                "frame_queue_depth": 0,
                "image_encoding": False,
                "temporary_file_transport": False,
            },
            "last_event": dict(self._last_event_state),
            "events": [],
            "event_history_detached": True,
            "capture_stage_timing": {
                "contract": CAPTURE_STAGE_DIAGNOSTICS_DETACHMENT_CONTRACT,
                "detail_level": "essential",
                "diagnostics_only": True,
                "behavior_authority": False,
                "product_semantics_unchanged": True,
                "internal_stage_telemetry_enabled": False,
                "internal_raw_record_count": 0,
                "internal_percentile_updates": 0,
                "external_observer_registered": self.capture_diagnostics_enabled,
                "external_observer_emit_count": int(self._external_diagnostics_emit_count),
                "external_observer_dropped_count": int(self._external_diagnostics_drop_count),
            },
            "real_capture_allowed": self.config.allow_real_capture,
            "real_capture_performed": bool(self._real_capture_performed),
            "injected_capture_provider": bool(self.config.provider_mode == "injected"),
            "native_host_started": native_gpu_surface_present,
            # CaptureBackendV2Session does not own the host transport and must
            # not claim that the IPC channel remains open after provider close.
            "ipc_channel_open": False,
            "wgc_backend_enabled": bool(
                native_gpu_surface_present
                and str(self.config.backend_id) == "native_wgc_gpu_surface"
            ),
            "dxgi_backend_enabled": bool(
                native_gpu_surface_present
                and str(self.config.backend_id) == "native_dxgi_gpu_surface"
            ),
            # Python/FrameBus retain only the opaque descriptor. NativeHost is
            # the sole owner of the Direct3D resource lifetime.
            "gpu_resource_held": False,
            "opaque_gpu_surface_descriptor_present": native_gpu_surface_present,
            "native_gpu_resource_owner": "native_host" if native_gpu_surface_present else "",
            "runner_hotpath_wired": False,
            "real_input": False,
            "continuous_real_input": False,
        }


class CaptureHostLifecycle:
    """Explicitly gated host lifecycle/IPC foundation for Capture Backend v2."""

    def __init__(self, *, allow_process_start: bool = False) -> None:
        self.allow_process_start = bool(allow_process_start)
        self.process: subprocess.Popen[str] | None = None
        self.status = "created"
        self.events: list[dict[str, Any]] = []

    @property
    def started(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> dict[str, Any]:
        if not self.allow_process_start:
            return self._record({"ok": False, "event": "start_blocked", "reason": "explicit_process_start_required"})
        if self.started:
            return self._record({"ok": True, "event": "already_started"})
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-c", _CAPTURE_HOST_SCRIPT],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                creationflags=flags,
            )
            self.status = "starting"
            hello = self.command("hello")
            if not hello.get("ok"):
                self.stop("hello_failed")
                return self._record({"ok": False, "event": "start_failed", "reason": "hello_failed", "hello": hello})
            self.status = "running"
            return self._record({"ok": True, "event": "host_started", "protocol": hello.get("protocol", CAPTURE_HOST_PROTOCOL)})
        except Exception as exc:
            self.process = None
            self.status = "failed"
            return self._record({"ok": False, "event": "start_failed", "reason": str(exc)})

    def command(self, command: str) -> dict[str, Any]:
        process = self.process
        if process is None or process.poll() is not None or process.stdin is None or process.stdout is None:
            return self._record({"ok": False, "event": "command_rejected", "reason": "host_not_running", "command": command})
        try:
            process.stdin.write(json.dumps({"command": str(command)}) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
            response = json.loads(line) if line else {"ok": False, "event": "host_eof"}
            response["command"] = str(command)
            return self._record(response)
        except Exception as exc:
            return self._record({"ok": False, "event": "command_failed", "reason": str(exc), "command": command})

    def stop(self, reason: str = "operator_stop") -> dict[str, Any]:
        process = self.process
        if process is None:
            self.status = "stopped"
            return self._record({"ok": True, "event": "host_stopped", "reason": "not_started"})
        response = self.command("stop")
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
        self.process = None
        self.status = "stopped"
        return self._record({"ok": bool(response.get("ok")) and process.returncode == 0, "event": "host_stopped", "reason": reason, "exit_code": process.returncode})

    def _record(self, event: dict[str, Any]) -> dict[str, Any]:
        self.events.append(dict(event))
        return event

    def summary(self) -> dict[str, Any]:
        return {
            "protocol": CAPTURE_HOST_PROTOCOL,
            "allow_process_start": self.allow_process_start,
            "status": self.status,
            "started": self.started,
            "ipc_channel_open": self.started,
            "events": list(self.events),
            "capture_performed": False,
            "wgc_backend_enabled": False,
            "dxgi_backend_enabled": False,
            "framelease_acquired": False,
            "real_input": False,
            "continuous_real_input": False,
        }


def run_capture_host_lifecycle_self_test() -> dict[str, Any]:
    blocked = CaptureHostLifecycle().start()
    host = CaptureHostLifecycle(allow_process_start=True)
    started = host.start()
    ping = host.command("ping")
    stopped = host.stop("self_test_complete")
    summary = host.summary()
    gates = {
        "default_start_blocked": blocked.get("event") == "start_blocked",
        "host_started": started.get("event") == "host_started",
        "hello_protocol_matches": started.get("protocol") == CAPTURE_HOST_PROTOCOL,
        "ping_ack": ping.get("ok") is True and ping.get("event") == "pong",
        "host_stopped_cleanly": stopped.get("ok") is True and stopped.get("exit_code") == 0,
        "ipc_closed": summary["ipc_channel_open"] is False and summary["started"] is False,
        "capture_still_disabled": summary["capture_performed"] is False,
        "gpu_backends_still_disabled": summary["wgc_backend_enabled"] is False and summary["dxgi_backend_enabled"] is False,
        "input_still_disabled": summary["real_input"] is False and summary["continuous_real_input"] is False,
    }
    return {
        "schema_version": CAPTURE_BACKEND_V2_RUNTIME_SCHEMA,
        "contract": CAPTURE_BACKEND_V2_RUNTIME_CONTRACT,
        "app_version": APP_VERSION,
        "host_lifecycle_self_test": True,
        "host_summary": summary,
        "blocked_start": blocked,
        "started": started,
        "ping": ping,
        "stopped": stopped,
        "gates": gates,
        "passed": all(gates.values()),
        "native_host_started": False,
        "ipc_channel_open": False,
        "wgc_backend_enabled": False,
        "dxgi_backend_enabled": False,
        "framelease_acquired": False,
        "real_input": False,
        "continuous_real_input": False,
    }


def run_capture_backend_v2_runtime_self_test() -> dict[str, Any]:
    session = CaptureBackendV2Session(CaptureBackendV2Config())
    started = session.start()
    captures = [session.capture_once() for _ in range(3)]
    leases: list[dict[str, Any]] = []
    lease, acquire_reason = session.acquire_latest()
    if lease is not None:
        leases.append(lease.to_dict())
        lease.release("self_test_release")
        leases.append(lease.to_dict())
    reset = session.reset_device_generation()
    post_reset = session.capture_once()
    before_stop_storage = session.summary()["bus_stats"]["storage_size"]
    stopped = session.stop()
    summary = session.summary()
    gates = {
        "session_started": started.ok and started.event == "session_started",
        "three_frames_published": sum(item.ok for item in captures) == 3,
        "latest_only_storage": before_stop_storage == 1,
        "terminal_frame_discarded": summary["bus_stats"]["storage_size"] == 0,
        "frame_lease_acquired": acquire_reason == "acquired" and bool(leases),
        "frame_lease_released": bool(leases) and leases[-1]["released"] is True,
        "device_generation_incremented": reset.ok and summary["device_generation"] == 2,
        "post_reset_frame_published": post_reset.ok and post_reset.backend_generation == 2,
        "session_stopped": stopped.ok and summary["status"] == "stopped",
        "native_capture_disabled": summary["native_host_started"] is False and summary["ipc_channel_open"] is False,
        "gpu_capture_disabled": summary["wgc_backend_enabled"] is False and summary["dxgi_backend_enabled"] is False,
        "input_disabled": summary["real_input"] is False and summary["continuous_real_input"] is False,
    }
    return {
        **summary,
        "self_test": True,
        "captures": [item.to_dict() for item in captures],
        "leases": leases,
        "acquire_reason": acquire_reason,
        "device_reset": reset.to_dict(),
        "stop_event": stopped.to_dict(),
        "gates": gates,
        "passed": sum(1 for value in gates.values() if value) == len(gates),
    }


def run_capture_backend_v2_runtime_probe(
    *,
    frames: int = 3,
    region: tuple[int, int, int, int] | None = None,
    allow_real_capture: bool = False,
    allow_synthetic_fallback: bool = False,
) -> dict[str, Any]:
    """Run an explicit C0 probe; real screen capture is opt-in and input-free."""
    config = CaptureBackendV2Config(
        provider_mode="mss" if allow_real_capture else "synthetic",
        region=region,
        allow_real_capture=bool(allow_real_capture),
        allow_synthetic_fallback=bool(allow_synthetic_fallback),
    )
    session = CaptureBackendV2Session(config)
    session.start()
    events = [session.capture_once() for _ in range(max(1, min(60, int(frames))))]
    lease, acquire_reason = session.acquire_latest()
    lease_record = lease.to_dict() if lease is not None else {}
    if lease is not None:
        lease.release("probe_complete")
        lease_record = lease.to_dict()
    session.stop("probe_complete")
    payload = session.summary()
    payload.update(
        {
            "probe": True,
            "requested_frames": len(events),
            "capture_events": [event.to_dict() for event in events],
            "acquire_reason": acquire_reason,
            "probe_lease": lease_record,
            "probe_ok": bool(events) and all(event.ok for event in events),
        }
    )
    return payload


def validate_capture_backend_v2_runtime(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != CAPTURE_BACKEND_V2_RUNTIME_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != CAPTURE_BACKEND_V2_RUNTIME_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("passed") is not True:
        errors.append("self_test_not_passed")
    for key in ("native_host_started", "ipc_channel_open", "wgc_backend_enabled", "dxgi_backend_enabled", "gpu_resource_held", "runner_hotpath_wired", "real_input", "continuous_real_input"):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    gates = payload.get("gates")
    if not isinstance(gates, dict) or not gates or not all(value is True for value in gates.values()):
        errors.append("gates_not_clean")
    return not errors, errors


def render_capture_backend_v2_runtime(payload: dict[str, Any]) -> str:
    gates = payload.get("gates") or {}
    return "\n".join(
        [
            "Capture Backend v2 Runtime Foundation",
            f"Version: {payload.get('app_version', APP_VERSION)}",
            f"Contract: {payload.get('contract')}",
            f"Status: {payload.get('status')}",
            f"Provider: {payload.get('provider_mode')}",
            f"Frames published: {payload.get('bus_stats', {}).get('accepted_count', 0)}",
            f"Device generation: {payload.get('device_generation')}",
            f"Active leases: {payload.get('active_lease_count')}",
            f"Gates: {sum(1 for value in gates.values() if value)}/{len(gates)}",
            f"Passed: {payload.get('passed')}",
            "NativeHost/WGC/DXGI/Runner/real input remain disabled.",
            "",
        ]
    )


def write_capture_backend_v2_runtime(payload: dict[str, Any], output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / CAPTURE_BACKEND_V2_RUNTIME_JSON
    text_path = out / CAPTURE_BACKEND_V2_RUNTIME_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_capture_backend_v2_runtime(payload), encoding="utf-8")
    return json_path, text_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automation Studio Capture Backend v2 C0 runtime probe")
    parser.add_argument("--real-capture", action="store_true", help="explicitly opt into MSS screen capture")
    parser.add_argument("--allow-synthetic-fallback", action="store_true")
    parser.add_argument("--frames", type=int, default=3)
    parser.add_argument("--region", default="", help="x,y,w,h; only used with --real-capture")
    parser.add_argument("--output-dir", default="runs/latest/capture_backend_v2_runtime")
    parser.add_argument("--host-lifecycle-self-test", action="store_true")
    args = parser.parse_args()
    if args.host_lifecycle_self_test:
        result = run_capture_host_lifecycle_self_test()
        ok = bool(result.get("passed"))
    elif args.real_capture:
        region = None
        if args.region:
            parts = tuple(int(item.strip()) for item in args.region.split(","))
            if len(parts) != 4:
                raise SystemExit("--region must be x,y,w,h")
            region = parts
        result = run_capture_backend_v2_runtime_probe(
            frames=args.frames,
            region=region,
            allow_real_capture=True,
            allow_synthetic_fallback=bool(args.allow_synthetic_fallback),
        )
        ok = bool(result.get("probe_ok"))
    else:
        result = run_capture_backend_v2_runtime_self_test()
        ok = validate_capture_backend_v2_runtime(result)[0]
    write_capture_backend_v2_runtime(result, args.output_dir)
    print(render_capture_backend_v2_runtime(result), end="")
    raise SystemExit(0 if ok else 1)
