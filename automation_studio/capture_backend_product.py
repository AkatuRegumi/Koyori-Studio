from __future__ import annotations

import ast
from dataclasses import dataclass, replace
from functools import partial
from time import perf_counter
from typing import Any, Callable, Mapping

from automation_studio.capture_activity_profile import classify_capture_activity
from automation_studio.capture_source_registry import (
    CaptureSourceContractError,
    NormalizedRoi,
    resolve_window_target,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    ResolvedRuntimeWindowLease,
)

from automation_studio.io_transport_resources import (
    CaptureProviderRegistry,
    CaptureTransportResource,
)

from automation_studio.mss_window_capture import (
    MSS_PROVIDER_ID,
    create_explicit_mss_provider,
)
from automation_studio.mss_virtual_desktop_capture import (
    MSS_VIRTUAL_DESKTOP_PROVIDER_ID,
    create_explicit_mss_virtual_desktop_provider,
)
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_PROVIDER_ID,
    NATIVE_WGC_GPU_PROFILE_SCHEMA,
    create_native_wgc_gpu_surface_provider,
)
from automation_studio.native_dxgi_gpu_surface import (
    NATIVE_DXGI_GPU_PROVIDER_ID,
    NATIVE_DXGI_GPU_PROFILE_SCHEMA,
    create_native_dxgi_gpu_surface_provider,
)
from automation_studio.scene_context_classifier import SceneContextClassifierProfile
from automation_studio.unified_perception import (
    CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT,
    EvidenceFusionProfile,
    EvidenceResolutionProfile,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)
from automation_studio.wgc_window_capture import (
    WGC_PROVIDER_ID,
    create_explicit_wgc_provider,
)

CAPTURE_BACKEND_PRODUCT_CONTRACT = "explicit_capture_backend_product_binding_v0_1"
CAPTURE_SOURCE_GENERATION_CONTRACT = "capture_source_run_scoped_generation_fault_shared_frame_v0_1"
CAPTURE_SOURCE_WINDOW_UNAVAILABLE = "CAPTURE_SOURCE_WINDOW_UNAVAILABLE"
CAPTURE_SOURCE_TARGET_DESTROYED = "CAPTURE_SOURCE_TARGET_DESTROYED"
CAPTURE_SOURCE_ROI_INVALID_AFTER_REPROJECT = "CAPTURE_SOURCE_ROI_INVALID_AFTER_REPROJECT"
CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED = "CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED"
CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID = "CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID"
SUPPORTED_CAPTURE_PROVIDER_IDS = (
    MSS_PROVIDER_ID,
    WGC_PROVIDER_ID,
    NATIVE_WGC_GPU_PROVIDER_ID,
    NATIVE_DXGI_GPU_PROVIDER_ID,
    MSS_VIRTUAL_DESKTOP_PROVIDER_ID,
)


@dataclass(frozen=True)
class ExplicitCaptureBackendBinding:
    provider_id: str
    enabled: bool
    allow_real_capture: bool
    allow_fallback: bool
    window_title: str
    window_hwnd: int | None
    coordinate_space: str
    raw: dict[str, Any]

    @classmethod
    def from_profile(
        cls,
        perception: UnifiedPerceptionProfile | Mapping[str, Any],
        *,
        resolved_window_title: str | None = None,
        resolved_window_hwnd: int | None = None,
    ) -> "ExplicitCaptureBackendBinding":
        if isinstance(perception, UnifiedPerceptionProfile):
            capture_backend = dict(perception.capture_backend or {})
            default_coordinate_space = perception.observation_coordinate_space or perception.coordinate_space
        else:
            capture_backend = dict(perception.get("capture_backend", {}) or {})
            default_coordinate_space = str(perception.get("observation_coordinate_space") or perception.get("coordinate_space", "window_client") or "window_client")
        window_binding = capture_backend.get("window_binding", {})
        if window_binding in (None, ""):
            window_binding = {}
        if not isinstance(window_binding, Mapping):
            raise TypeError("capture_backend.window_binding must be an object")
        raw_hwnd = window_binding.get("hwnd", capture_backend.get("window_hwnd"))
        binding = cls(
            provider_id=str(capture_backend.get("provider_id", "") or ""),
            enabled=bool(capture_backend.get("enabled", False)),
            allow_real_capture=bool(capture_backend.get("allow_real_capture", False)),
            allow_fallback=bool(capture_backend.get("allow_fallback", False)),
            window_title=(str(resolved_window_title) if resolved_window_title is not None else str(window_binding.get("title", capture_backend.get("window_title", "")) or "")),
            window_hwnd=(int(resolved_window_hwnd) if resolved_window_hwnd is not None else (int(raw_hwnd) if raw_hwnd not in (None, "") else None)),
            coordinate_space=str(capture_backend.get("coordinate_space", default_coordinate_space) or default_coordinate_space),
            raw=capture_backend,
        )
        binding.validate()
        return binding

    @classmethod
    def from_transport(
        cls,
        transport: CaptureTransportResource,
        *,
        coordinate_space: str,
        resolved_window_title: str = "",
        resolved_window_hwnd: int | None = None,
    ) -> "ExplicitCaptureBackendBinding":
        binding = cls(
            provider_id=transport.provider_id,
            enabled=transport.enabled,
            allow_real_capture=transport.allow_real_capture,
            allow_fallback=transport.fallback_policy != "none",
            window_title=str(resolved_window_title or ""),
            window_hwnd=(int(resolved_window_hwnd) if resolved_window_hwnd not in (None, "") else None),
            coordinate_space=str(coordinate_space or ""),
            raw=transport.to_compiled_dict(),
        )
        binding.validate()
        return binding

    def validate(self) -> None:
        if not self.enabled:
            raise ValueError("explicit capture backend binding must be enabled")
        if self.provider_id not in SUPPORTED_CAPTURE_PROVIDER_IDS:
            raise ValueError(f"unsupported explicit capture provider_id: {self.provider_id}")
        if not self.allow_real_capture:
            raise ValueError("enabled capture backend requires allow_real_capture=true")
        if self.allow_fallback:
            raise ValueError("explicit capture backend product binding forbids fallback")
        desktop_provider_ids = {MSS_VIRTUAL_DESKTOP_PROVIDER_ID, NATIVE_DXGI_GPU_PROVIDER_ID}
        if self.provider_id not in desktop_provider_ids and not self.window_title and self.window_hwnd is None:
            raise ValueError("window capture backend requires a WindowBinding title or HWND")
        if self.provider_id in desktop_provider_ids and self.coordinate_space != "screen":
            raise ValueError("virtual desktop capture requires coordinate_space=screen")
        if not self.coordinate_space:
            raise ValueError("explicit capture backend requires coordinate_space")

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": CAPTURE_BACKEND_PRODUCT_CONTRACT,
            "provider_id": self.provider_id,
            "enabled": self.enabled,
            "allow_real_capture": self.allow_real_capture,
            "allow_fallback": self.allow_fallback,
            "window_binding": {"title": self.window_title, "hwnd": self.window_hwnd},
            "coordinate_space": self.coordinate_space,
        }


class CaptureSourceProviderAdapter:
    """Backend-neutral CaptureSource wrapper applying one canonical normalized ROI."""

    def __init__(
        self,
        provider: Any,
        *,
        compiled_source: Mapping[str, Any],
        compiled_window_binding: Mapping[str, Any],
        resolved_window: Any,
        resolved_window_lease: ResolvedRuntimeWindowLease | None = None,
        window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
        window_service: Any | None = None,
        materialization_id: str = "",
        capture_diagnostics_enabled: bool = False,
    ) -> None:
        self.provider = provider
        self.desktop_handoff = None
        self.compiled_source = dict(compiled_source or {})
        self.compiled_window_binding = dict(compiled_window_binding or {})
        self.resolved_window = resolved_window
        self.resolved_window_lease = resolved_window_lease
        self.window_target_lease_validator = window_target_lease_validator
        self.window_service = window_service
        self.materialization_id = str(materialization_id or "")
        self.roi = NormalizedRoi.from_value(self.compiled_source.get("normalized_roi"))
        self._scope_monitor_index = (
            int(self.compiled_source.get("monitor_index", 0))
            if self.compiled_source.get("execution_scope") else None
        )
        self._scope_geometry_reader = None
        self._initial_scope_geometry = None
        if self._scope_monitor_index is not None:
            if self.provider_id == NATIVE_DXGI_GPU_PROVIDER_ID and not callable(getattr(self.provider, "scope_geometry", None)):
                from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
                self._scope_geometry_reader = ScreenMssHeadlessCaptureProvider().scope_geometry
            else:
                self._scope_geometry_reader = self.provider.scope_geometry
            self._initial_scope_geometry = self._scope_geometry_reader(self._scope_monitor_index)
        self._closed = False
        self._capture_count = 0
        self._source_generation = 1
        self._last_source_signature: tuple[Any, ...] | None = None
        self._generation_transition_count = 0
        self._last_generation_change_reasons: list[str] = []
        self._last_pixel_roi: list[int] | None = None
        self._last_source_full_size: tuple[int, int] | None = None
        self._gpu_observer_dispatch_count = 0
        self._fast_target_validation_count = 0
        self._full_target_validation_count = 0
        self._last_target_health: dict[str, Any] = {}
        self._capture_diagnostics_enabled = bool(capture_diagnostics_enabled)

    @property
    def provider_id(self) -> str:
        return str(getattr(self.provider, "provider_id", "") or "")

    def current_scope_geometry(self) -> dict[str, Any]:
        geometry = self._scope_geometry_reader(self._scope_monitor_index)
        if geometry != self._initial_scope_geometry:
            raise RuntimeError("EXECUTION_SCOPE_TOPOLOGY_CHANGED")
        return geometry

    def advance_target_generation(self) -> None:
        self._source_generation += 1

    def _validate_live_target(self) -> None:
        if self.resolved_window_lease is not None and callable(self.window_target_lease_validator):
            try:
                current = self.window_target_lease_validator(self.resolved_window_lease)
            except ProductWindowTargetError as exc:
                raise CaptureSourceContractError(
                    CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID,
                    f"{exc.code}: {exc.detail}",
                ) from exc
            if current is not None:
                self.resolved_window = current
        if self.resolved_window is None or self.window_service is None:
            return
        hwnd = int(getattr(self.resolved_window, "hwnd", 0) or 0)

        # Prefer the exact minimal Win32 health probe.  It preserves the same
        # fail-closed facts as the historical full WindowInfo refresh without
        # resolving title/class/DWM/DPI/process identity on every frame.
        health_probe = getattr(self.window_service, "capture_target_health", None)
        if callable(health_probe):
            raw_health = health_probe(hwnd)
            health = dict(raw_health or {}) if isinstance(raw_health, Mapping) else {}
            if bool(health.get("supported", False)):
                self._fast_target_validation_count += 1
                self._last_target_health = {
                    "mode": "minimal_live_health",
                    "hwnd": hwnd,
                    "exists": bool(health.get("exists", False)),
                    "minimized": bool(health.get("minimized", False)),
                    "client_width": int(health.get("client_width", 0) or 0),
                    "client_height": int(health.get("client_height", 0) or 0),
                }
                if not self._last_target_health["exists"]:
                    raise CaptureSourceContractError(CAPTURE_SOURCE_TARGET_DESTROYED, f"bound HWND {hwnd} no longer exists; same-run rebind is forbidden")
                if self._last_target_health["minimized"]:
                    raise CaptureSourceContractError(CAPTURE_SOURCE_WINDOW_UNAVAILABLE, f"bound HWND {hwnd} is minimized; same-run restore polling is forbidden")
                if self._last_target_health["client_width"] <= 0 or self._last_target_health["client_height"] <= 0:
                    raise CaptureSourceContractError(CAPTURE_SOURCE_WINDOW_UNAVAILABLE, f"bound HWND {hwnd} has unusable client geometry")
                return

        lookup = getattr(self.window_service, "window_info", None)
        if not callable(lookup):
            return
        self._full_target_validation_count += 1
        current = lookup(hwnd)
        if current is None:
            raise CaptureSourceContractError(CAPTURE_SOURCE_TARGET_DESTROYED, f"bound HWND {hwnd} no longer exists; same-run rebind is forbidden")
        minimized = getattr(self.window_service, "is_window_minimized", None)
        is_minimized = callable(minimized) and bool(minimized(hwnd))
        if is_minimized:
            raise CaptureSourceContractError(CAPTURE_SOURCE_WINDOW_UNAVAILABLE, f"bound HWND {hwnd} is minimized; same-run restore polling is forbidden")
        client = getattr(current, "client_rect", None)
        width = int(getattr(client, "width", 0) or 0) if client is not None else 0
        height = int(getattr(client, "height", 0) or 0) if client is not None else 0
        self._last_target_health = {
            "mode": "full_window_info_fallback",
            "hwnd": hwnd,
            "exists": True,
            "minimized": bool(is_minimized),
            "client_width": width,
            "client_height": height,
        }
        if width <= 0 or height <= 0:
            raise CaptureSourceContractError(CAPTURE_SOURCE_WINDOW_UNAVAILABLE, f"bound HWND {hwnd} has unusable client geometry")

    @staticmethod
    def _generation_reasons(previous: tuple[Any, ...], current: tuple[Any, ...]) -> list[str]:
        labels = (
            "backend_generation_changed",
            "device_generation_changed",
            "window_generation_changed",
            "normalized_roi_projection_changed",
            "content_size_changed",
            "coordinate_space_changed",
        )
        return [label for label, old, new in zip(labels, previous, current) if old != new]

    @staticmethod
    def _crop_rgb(frame: FrameSnapshot, rect: tuple[int, int, int, int]) -> bytes:
        left, top, width, height = rect
        if str(frame.pixel_format or "").upper() != "RGB":
            raise RuntimeError("CaptureSource normalized ROI requires RGB provider output")
        source_width = int(frame.width)
        row_bytes = int(frame.bytes_per_line or source_width * 3)
        try:
            payload = memoryview(frame.data)
        except TypeError:
            payload = memoryview(bytes(frame.data))
        result = bytearray(width * height * 3)
        dst = 0
        for row in range(top, top + height):
            start = row * row_bytes + left * 3
            end = start + width * 3
            result[dst:dst + width * 3] = payload[start:end]
            dst += width * 3
        return bytes(result)

    @staticmethod
    def _can_reuse_full_rgb_payload(frame: FrameSnapshot, rect: tuple[int, int, int, int]) -> bool:
        return bool(
            rect == (0, 0, int(frame.width), int(frame.height))
            and str(frame.pixel_format or "").upper() == "RGB"
            and int(frame.bytes_per_line or int(frame.width) * 3) == int(frame.width) * 3
            and isinstance(frame.data, bytes)
            and len(frame.data) == int(frame.width) * int(frame.height) * 3
        )

    def capture_frame(self, *, frame_id: int, region: Any = None,
                      require_fresh_frame: bool = False) -> FrameSnapshot:
        if self._closed:
            raise RuntimeError("CaptureSource provider adapter is closed")
        if region not in (None, (), []):
            raise ValueError("CaptureSource provider owns canonical ROI; runtime override is forbidden")
        diagnostics_enabled = self._capture_diagnostics_enabled
        target_validate_started = perf_counter() if diagnostics_enabled else 0.0
        self._validate_live_target()
        target_validate_ms = (
            (perf_counter() - target_validate_started) * 1000.0
            if diagnostics_enabled
            else 0.0
        )
        provider_started = perf_counter() if diagnostics_enabled else 0.0
        target_context = self.desktop_handoff.observation_context() if self.desktop_handoff is not None else {}
        capture_options = {"require_fresh_frame": True} if require_fresh_frame else {}
        if self._scope_monitor_index is not None and self.provider_id == MSS_VIRTUAL_DESKTOP_PROVIDER_ID:
            capture_options["monitor_index"] = self._scope_monitor_index
        native_scope = self._scope_monitor_index is not None and self.provider_id == NATIVE_DXGI_GPU_PROVIDER_ID
        if native_scope:
            capture_options["scope_display"] = self.current_scope_geometry()["displays"][0]
        frame = self.provider.capture_frame(frame_id=int(frame_id), region=None, **capture_options)
        if target_context:
            if self.desktop_handoff.observation_context() != target_context:
                raise RuntimeError("DESKTOP_HANDOFF_TARGET_CHANGED_DURING_CAPTURE")
            if frame.captured_at_monotonic < self.desktop_handoff.active["committed_at"]:
                raise RuntimeError("DESKTOP_HANDOFF_PREVIOUS_FRAME")
            frame = replace(frame, metadata={**frame.metadata, **target_context})
        if self._scope_monitor_index is not None:
            geometry = frame.metadata.get("execution_scope_geometry")
            if native_scope:
                geometry = self.current_scope_geometry()
                frame = replace(frame, metadata={**frame.metadata, "execution_scope_geometry": geometry})
            if geometry != self._initial_scope_geometry:
                raise RuntimeError("EXECUTION_SCOPE_TOPOLOGY_CHANGED")
        provider_capture_ms = (
            (perf_counter() - provider_started) * 1000.0
            if diagnostics_enabled
            else 0.0
        )
        try:
            pixel_roi = self.roi.pixel_rect(int(frame.width), int(frame.height))
        except Exception as exc:
            raise CaptureSourceContractError(CAPTURE_SOURCE_ROI_INVALID_AFTER_REPROJECT, str(exc)) from exc
        roi_copy_started = perf_counter() if diagnostics_enabled else 0.0
        full_frame_rect = (0, 0, int(frame.width), int(frame.height))
        gpu_only = frame.gpu_surface is not None and not bool(frame.data)
        if gpu_only:
            # G3 keeps the native texture whole and publishes a logical ROI view.
            # The host-owned GPU observer receives the exact native pixel ROI;
            # no CPU crop or whole-frame readback is introduced.
            roi_copy_elided = True
            rgb = b""
        else:
            roi_copy_elided = self._can_reuse_full_rgb_payload(frame, pixel_roi)
            rgb = frame.data if roi_copy_elided else self._crop_rgb(frame, pixel_roi)
        roi_copy_ms = (
            (perf_counter() - roi_copy_started) * 1000.0
            if diagnostics_enabled
            else 0.0
        )
        left, top, width, height = pixel_roi
        frame_region = tuple(int(value) for value in (frame.region or (0, 0, int(frame.width), int(frame.height))))
        origin_x = int(frame_region[0]) if len(frame_region) >= 2 else 0
        origin_y = int(frame_region[1]) if len(frame_region) >= 2 else 0
        projected_region = (origin_x + left, origin_y + top, width, height)
        metadata = dict(frame.metadata or {})
        # The hot path must not call provider.summary(): WGC summaries sort
        # growing timing histories and copy diagnostic state.  Generation is a
        # frame identity fact, so resolve it from the frame/surface first and
        # only fall back to O(1) provider identity fields.
        provider_client = getattr(self.provider, "client", None)
        gpu_surface_identity = frame.gpu_surface
        backend_generation = int(
            metadata.get(
                "backend_generation",
                getattr(
                    gpu_surface_identity,
                    "backend_generation",
                    getattr(self.provider, "backend_generation", getattr(provider_client, "backend_generation", 1)),
                ),
            )
            or 1
        )
        # Use the CaptureBackendV2 initial generation for CPU frames without a device token.
        device_generation = int(
            metadata.get(
                "device_generation",
                getattr(
                    gpu_surface_identity,
                    "device_generation",
                    getattr(self.provider, "device_generation", getattr(provider_client, "device_generation", 1)),
                ),
            )
            or 1
        )
        provider_window_generation = int(
            metadata.get(
                "window_generation",
                getattr(
                    gpu_surface_identity,
                    "window_generation",
                    getattr(self.provider, "window_generation", getattr(provider_client, "window_generation", 1)),
                ),
            )
            or 1
        )
        product_binding_generation = int(
            getattr(self.resolved_window_lease, "binding_generation", 0) or 0
        )
        product_window_generation = int(
            getattr(self.resolved_window_lease, "window_generation", 0) or 0
        )
        window_generation = (
            product_window_generation if self.resolved_window_lease is not None else provider_window_generation
        )
        coordinate_space = str(self.compiled_source.get("coordinate_space", frame.coordinate_space) or frame.coordinate_space)
        source_signature = (
            backend_generation,
            device_generation,
            (provider_window_generation, product_binding_generation, product_window_generation),
            tuple(int(value) for value in pixel_roi),
            (int(frame.width), int(frame.height)),
            coordinate_space,
        )
        generation_change_reasons: list[str] = []
        if self._last_source_signature is None:
            self._last_source_signature = source_signature
        elif source_signature != self._last_source_signature:
            generation_change_reasons = self._generation_reasons(self._last_source_signature, source_signature)
            self._source_generation += 1
            self._generation_transition_count += 1
            self._last_source_signature = source_signature
        self._last_generation_change_reasons = generation_change_reasons
        gpu_surface = frame.gpu_surface
        if gpu_surface is not None:
            gpu_surface = replace(
                gpu_surface,
                backend_id=str(frame.provider_id or self.provider_id),
                backend_generation=backend_generation,
                source_generation=self._source_generation,
                device_generation=device_generation,
                window_generation=window_generation,
                materialization_id=self.materialization_id,
                pixel_format=str(frame.pixel_format or gpu_surface.pixel_format),
                width=width,
                height=height,
                coordinate_space=coordinate_space,
                capture_region=projected_region,
            )
            gpu_surface.validate()
        capture_stage_timing_ms: dict[str, float] = {}
        if diagnostics_enabled:
            capture_stage_timing_ms = {
                str(key): float(value)
                for key, value in dict(
                    metadata.get("capture_stage_timing_ms", {}) or {}
                ).items()
                if isinstance(value, (int, float))
            }
            capture_stage_timing_ms.update(
                {
                    "capture_source_target_validate_ms": target_validate_ms,
                    "capture_source_provider_ms": provider_capture_ms,
                    "roi_copy_ms": roi_copy_ms,
                }
            )
        else:
            metadata.pop("capture_stage_timing_ms", None)
        metadata.update({
            "capture_source_contract": "generic_capture_source_resource_v0_2",
            "captured_window_hwnd": int(getattr(self.resolved_window, "hwnd", 0) or 0),
            "capture_source_id": self.compiled_source.get("source_id"),
            "capture_source_kind": self.compiled_source.get("source_kind"),
            "window_binding_id": self.compiled_source.get("window_binding_id"),
            "window_target_role": self.compiled_source.get("target_role", ""),
            "product_window_target_profile_id": getattr(self.resolved_window_lease, "profile_id", ""),
            "product_window_target_lease_id": getattr(self.resolved_window_lease, "lease_id", ""),
            "product_binding_generation": product_binding_generation,
            "product_window_generation": product_window_generation,
            "provider_window_generation": provider_window_generation,
            "product_window_target_authority_consumed": self.resolved_window_lease is not None,
            "source_generation": self._source_generation,
            "source_generation_contract": CAPTURE_SOURCE_GENERATION_CONTRACT,
            "source_generation_change_reasons": list(generation_change_reasons),
            "source_generation_transition": bool(generation_change_reasons),
            "materialization_id": self.materialization_id,
            "backend_generation": backend_generation,
            "device_generation": device_generation,
            "window_generation": window_generation,
            "normalized_roi": self.roi.to_dict(),
            "source_full_size": [int(frame.width), int(frame.height)],
            "gpu_native_roi_preprocess_required": bool(gpu_only),
            "gpu_native_roi_pixel_rect": [left, top, width, height] if gpu_only else [],
            "source_roi_pixel_rect": [left, top, width, height],
            "source_roi_coordinate_rect": list(projected_region),
            "roi_copy_elided": bool(roi_copy_elided),
            "roi_payload_identity_reused": bool(roi_copy_elided and bool(frame.data) and rgb is frame.data),
            "saved_hwnd_used_as_permanent_identity": False,
            "runtime_resolved_hwnd": int(getattr(self.resolved_window, "hwnd", 0) or 0),
            "focused_runtime_injection": False,
            "fallback_used": False,
            "no_input": True,
        })
        if diagnostics_enabled:
            metadata["capture_stage_timing_ms"] = capture_stage_timing_ms
        if gpu_surface is not None:
            metadata.update({
                "gpu_surface_identity_reused": True,
                "whole_frame_cpu_readback": bool(metadata.get("whole_frame_cpu_readback", False)),
            })
        self._capture_count += 1
        self._last_pixel_roi = [left, top, width, height]
        self._last_source_full_size = (int(frame.width), int(frame.height))
        if target_context:
            self.desktop_handoff.last_observation = (frame.captured_at_monotonic, target_context)
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format=(str(frame.pixel_format) if gpu_surface is not None else "RGB"),
            data=rgb,
            bytes_per_line=(0 if gpu_surface is not None else width * 3),
            frame_id=int(frame.frame_id),
            timestamp=str(frame.timestamp),
            source=str(frame.source),
            provider_id=str(frame.provider_id),
            coordinate_space=coordinate_space,
            region=projected_region,
            metadata=metadata,
            gpu_surface=gpu_surface,
            captured_at_monotonic=getattr(frame, "captured_at_monotonic", 0.0),
        )

    def observe_gpu_color(
        self, frame: Any, profile: Any, *, collect_timing: bool = False
    ) -> dict[str, Any]:
        dispatcher = getattr(self.provider, "observe_gpu_color", None)
        if not callable(dispatcher):
            raise RuntimeError("GPU_OBSERVER_RUNTIME_UNAVAILABLE: provider has no native GPU observer")

        # Canonical coordinates and native texture coordinates are deliberately
        # separate facts.  WGC commonly has a zero-based texture origin while
        # DXGI surfaces may project into a virtual-desktop space with negative
        # screen coordinates.  The CaptureSource resource owns the canonical
        # ROI; metadata preserves the exact texture-local ROI used for GPU
        # dispatch so provider identity never leaks into the observer node.
        frame_roi = getattr(frame, "capture_region", None)
        if frame_roi is None:
            frame_roi = getattr(frame, "region", None)
        if not isinstance(frame_roi, (list, tuple)) or len(frame_roi) != 4:
            raise RuntimeError("GPU_OBSERVER_CAPTURE_SOURCE_ROI_UNAVAILABLE")
        canonical_left, canonical_top, roi_width, roi_height = (
            int(value) for value in frame_roi
        )
        if roi_width <= 0 or roi_height <= 0:
            raise RuntimeError("GPU_OBSERVER_CAPTURE_SOURCE_ROI_INVALID")

        raw_metadata = getattr(frame, "metadata", {}) or {}
        if isinstance(raw_metadata, Mapping):
            metadata = dict(raw_metadata)
        else:
            metadata = dict(raw_metadata)
        native_roi_value: Any = metadata.get("gpu_native_roi_pixel_rect")
        if isinstance(native_roi_value, str):
            try:
                native_roi_value = ast.literal_eval(native_roi_value)
            except (ValueError, SyntaxError):
                native_roi_value = None
        if not isinstance(native_roi_value, (list, tuple)) or len(native_roi_value) != 4:
            # Compatibility for providers predating explicit native ROI metadata.
            # This is valid only when canonical and texture origins are identical.
            native_roi_value = (canonical_left, canonical_top, roi_width, roi_height)
        native_left, native_top, native_width, native_height = (
            int(value) for value in native_roi_value
        )
        if native_width != roi_width or native_height != roi_height:
            raise RuntimeError("GPU_OBSERVER_NATIVE_ROI_SIZE_MISMATCH")

        observer_type = str(getattr(profile, "observer_type", "") or "")
        params = dict(getattr(profile, "params", {}) or {})
        sample = params.get("sample_region") if observer_type == "rgb_region_coverage" else params.get("search_region")
        if sample:
            local_left = max(0, min(roi_width, int(sample.get("x", 0) or 0)))
            local_top = max(0, min(roi_height, int(sample.get("y", 0) or 0)))
            local_right = max(
                local_left,
                min(roi_width, local_left + int(sample.get("width", 1) or 1)),
            )
            local_bottom = max(
                local_top,
                min(roi_height, local_top + int(sample.get("height", 1) or 1)),
            )
            native_region = (
                native_left + local_left,
                native_top + local_top,
                local_right - local_left,
                local_bottom - local_top,
            )
        else:
            native_region = (native_left, native_top, roi_width, roi_height)

        result = dict(dispatcher(
            frame, profile, native_region=native_region, collect_timing=collect_timing
        ) or {})
        if bool(result.get("point_present", False)):
            result["point_x"] = float(result.get("point_x", 0.0) or 0.0) - native_left
            result["point_y"] = float(result.get("point_y", 0.0) or 0.0) - native_top
        if bool(result.get("bbox_present", False)):
            result["bbox_x"] = int(result.get("bbox_x", 0) or 0) - native_left
            result["bbox_y"] = int(result.get("bbox_y", 0) or 0) - native_top
        result["logical_roi_origin"] = [canonical_left, canonical_top]
        result["native_roi_origin"] = [native_left, native_top]
        result["native_region"] = list(native_region)
        result["gpu_roi_executed"] = True
        result["coordinate_projection"] = "native_texture_to_capture_source_local"
        self._gpu_observer_dispatch_count += 1
        return result

    def observe_gpu_color_batch(
        self, frame: Any, profiles: list[Any], *, collect_timing: bool = False
    ) -> list[dict[str, Any]]:
        dispatcher = getattr(self.provider, "observe_gpu_color_batch", None)
        if not callable(dispatcher):
            return [
                self.observe_gpu_color(frame, profile, collect_timing=collect_timing)
                for profile in profiles
            ]

        frame_roi = getattr(frame, "capture_region", None)
        if frame_roi is None:
            frame_roi = getattr(frame, "region", None)
        if not isinstance(frame_roi, (list, tuple)) or len(frame_roi) != 4:
            raise RuntimeError("GPU_OBSERVER_CAPTURE_SOURCE_ROI_UNAVAILABLE")
        canonical_left, canonical_top, roi_width, roi_height = (int(value) for value in frame_roi)
        if roi_width <= 0 or roi_height <= 0:
            raise RuntimeError("GPU_OBSERVER_CAPTURE_SOURCE_ROI_INVALID")
        raw_metadata = getattr(frame, "metadata", {}) or {}
        metadata = dict(raw_metadata) if isinstance(raw_metadata, Mapping) else dict(raw_metadata)
        native_roi_value: Any = metadata.get("gpu_native_roi_pixel_rect")
        if isinstance(native_roi_value, str):
            try:
                native_roi_value = ast.literal_eval(native_roi_value)
            except (ValueError, SyntaxError):
                native_roi_value = None
        if not isinstance(native_roi_value, (list, tuple)) or len(native_roi_value) != 4:
            native_roi_value = (canonical_left, canonical_top, roi_width, roi_height)
        native_left, native_top, native_width, native_height = (int(value) for value in native_roi_value)
        if native_width != roi_width or native_height != roi_height:
            raise RuntimeError("GPU_OBSERVER_NATIVE_ROI_SIZE_MISMATCH")

        profile_regions: list[tuple[Any, tuple[int, int, int, int]]] = []
        for profile in profiles:
            observer_type = str(getattr(profile, "observer_type", "") or "")
            params = dict(getattr(profile, "params", {}) or {})
            sample = params.get("sample_region") if observer_type == "rgb_region_coverage" else params.get("search_region")
            if sample:
                local_left = max(0, min(roi_width, int(sample.get("x", 0) or 0)))
                local_top = max(0, min(roi_height, int(sample.get("y", 0) or 0)))
                local_right = max(local_left, min(roi_width, local_left + int(sample.get("width", 1) or 1)))
                local_bottom = max(local_top, min(roi_height, local_top + int(sample.get("height", 1) or 1)))
                native_region = (native_left + local_left, native_top + local_top, local_right - local_left, local_bottom - local_top)
            else:
                native_region = (native_left, native_top, roi_width, roi_height)
            profile_regions.append((profile, native_region))

        results = [
            dict(item or {})
            for item in dispatcher(
                frame, profile_regions, collect_timing=collect_timing
            )
        ]
        if len(results) != len(profiles):
            raise RuntimeError("GPU_OBSERVER_BATCH_RESULT_COUNT_MISMATCH")
        for result in results:
            if bool(result.get("point_present", False)):
                result["point_x"] = float(result.get("point_x", 0.0) or 0.0) - native_left
                result["point_y"] = float(result.get("point_y", 0.0) or 0.0) - native_top
            if bool(result.get("bbox_present", False)):
                result["bbox_x"] = int(result.get("bbox_x", 0) or 0) - native_left
                result["bbox_y"] = int(result.get("bbox_y", 0) or 0) - native_top
            for instance in list(result.get("instances", []) or []):
                if not isinstance(instance, dict):
                    continue
                instance["point_x"] = float(instance.get("point_x", 0.0) or 0.0) - native_left
                instance["point_y"] = float(instance.get("point_y", 0.0) or 0.0) - native_top
                instance["bbox_x"] = int(instance.get("bbox_x", 0) or 0) - native_left
                instance["bbox_y"] = int(instance.get("bbox_y", 0) or 0) - native_top
            result["logical_roi_origin"] = [canonical_left, canonical_top]
            result["native_roi_origin"] = [native_left, native_top]
            result["gpu_roi_executed"] = True
            result["coordinate_projection"] = "native_texture_to_capture_source_local"
        self._gpu_observer_dispatch_count += len(results)
        return results

    def release_frame_resource(self, frame: Any, reason: str) -> dict[str, Any]:
        releaser = getattr(self.provider, "release_frame_resource", None)
        if not callable(releaser):
            return {
                "ok": False,
                "terminal": False,
                "released": False,
                "reason": "capture_provider_frame_resource_releaser_unavailable",
            }
        result = releaser(frame, reason)
        if isinstance(result, Mapping):
            return dict(result)
        if isinstance(result, bool):
            return {
                "ok": bool(result),
                "terminal": bool(result),
                "released": bool(result),
                "reason": "released" if result else "capture_provider_release_rejected",
            }
        return {
            "ok": True,
            "terminal": True,
            "released": False,
            "reason": "capture_provider_release_completed",
        }

    def close(self, reason: str = "capture_source_product_run_complete") -> None:
        if self._closed:
            return
        close = getattr(self.provider, "close", None)
        if callable(close):
            close(reason)
        self._closed = True

    def capture_counters(self) -> dict[str, Any]:
        read = getattr(self.provider, "capture_counters", None)
        return dict(read()) if callable(read) else {"provider_counters_supported": False}

    def summary(self) -> dict[str, Any]:
        provider_summary = getattr(self.provider, "summary", None)
        result = dict(provider_summary() if callable(provider_summary) else {})
        result.update({
            "capture_source_id": self.compiled_source.get("source_id"),
            "source_kind": self.compiled_source.get("source_kind"),
            "window_binding_id": self.compiled_source.get("window_binding_id"),
            "window_target_role": self.compiled_source.get("target_role", ""),
            "product_window_target_profile_id": getattr(self.resolved_window_lease, "profile_id", ""),
            "product_window_target_lease_id": getattr(self.resolved_window_lease, "lease_id", ""),
            "product_binding_generation": int(getattr(self.resolved_window_lease, "binding_generation", 0) or 0),
            "product_window_generation": int(getattr(self.resolved_window_lease, "window_generation", 0) or 0),
            "product_window_target_authority_consumed": self.resolved_window_lease is not None,
            "normalized_roi": self.roi.to_dict(),
            "last_pixel_roi": self._last_pixel_roi,
            "source_generation": self._source_generation,
            "source_generation_contract": CAPTURE_SOURCE_GENERATION_CONTRACT,
            "source_generation_transition_count": self._generation_transition_count,
            "last_generation_change_reasons": list(self._last_generation_change_reasons),
            "materialization_id": self.materialization_id,
            "capture_source_capture_count": self._capture_count,
            **({"execution_scope_geometry": self._initial_scope_geometry}
               if self._initial_scope_geometry is not None else {}),
            "gpu_native_roi_preprocess_live": self._gpu_observer_dispatch_count > 0,
            "gpu_observer_dispatch_count": self._gpu_observer_dispatch_count,
            "fast_target_validation_count": self._fast_target_validation_count,
            "full_target_validation_count": self._full_target_validation_count,
            "last_target_health": dict(self._last_target_health),
            "saved_hwnd_used_as_permanent_identity": False,
            "runtime_resolved_hwnd": int(getattr(self.resolved_window, "hwnd", 0) or 0),
            "focused_runtime_injection": False,
            "capture_stage_diagnostics_enabled": self._capture_diagnostics_enabled,
        })
        return result


@dataclass
class CaptureBackendProductRuntime:
    binding: ExplicitCaptureBackendBinding | None
    transport: CaptureTransportResource | None
    provider: Any
    scene_source: UnifiedPerceptionSceneSource
    closed: bool = False

    @property
    def scene_state_provider(self) -> Any:
        return self.scene_source.provider

    @property
    def observation_barrier_awaiter(self) -> Any:
        return self.scene_source.await_fresh_observation

    @property
    def latest_scene_state_peek(self) -> Any:
        return self.scene_source.peek_latest_scene_state

    @property
    def scene_state_prefetcher(self) -> Any:
        return self.scene_source.retain_latest_scene_state_for_next_provider

    def close(self, reason: str = "capture_backend_product_run_complete") -> None:
        if self.closed:
            return
        session = self.scene_source.capture_session
        if session is None:
            self.scene_source.close()
            self.closed = True
            return
        continuous = session.continuous_snapshot()["worker_alive"]
        session.signal_continuous_stop()
        try:
            if not continuous:
                self.scene_source.close()
            # Close the same provider first to interrupt pending FrameArrived
            # waits. Joining the session then proves capture is quiescent.
            close = getattr(self.provider, "close", None)
            if callable(close):
                close(reason)
        finally:
            if continuous:
                self.scene_source.close()
            self.closed = True

    def materialization_fact(self, *, resident_low_frequency: bool = False) -> dict[str, Any]:
        """Return bounded read-only capture identity without calling provider.summary().

        This is safe to project before the Runner starts.  It contains only
        already-materialized canonical binding/transport/source facts and does
        not pull timing histories or mutate capture/provider state.
        """

        if self.scene_source.capture_session is None:
            return {"contract":CAPTURE_BACKEND_PRODUCT_CONTRACT,"source_kind":"structured",
                "capture_materialized":False,"binding":{},"capture_transport":{},"capture_source":{},
                "scene_state_provider":"canonical_unified_perception_provider","materialized":True,
                "real_input":False,"fallback":False,"closed":self.closed}
        source = dict(getattr(self.provider, "compiled_source", {}) or {})
        runtime_lease = getattr(self.provider, "resolved_window_lease", None)
        activity = classify_capture_activity(
            binding=self.binding.to_dict(),
            transport=self.transport.to_compiled_dict(),
            source=source,
            resident_low_frequency=bool(resident_low_frequency),
            runtime_materialized=True,
        )
        return {
            "contract": CAPTURE_BACKEND_PRODUCT_CONTRACT,
            "binding": self.binding.to_dict(),
            "capture_transport": self.transport.to_compiled_dict(),
            "capture_source": source,
            "capture_activity": activity.to_dict(),
            "scene_state_consumer_contract": CANONICAL_GAMEPLAY_SCENE_STATE_CONSUMER_CONTRACT,
            "scene_state_provider": "canonical_unified_perception_provider",
            "toy_scene_state_new_consumer_authority": False,
            "product_window_target_role": str(source.get("target_role", "") or ""),
            "product_window_target_lease": (
                runtime_lease.to_dict() if isinstance(runtime_lease, ResolvedRuntimeWindowLease) else {}
            ),
            "product_window_target_authority_consumed": isinstance(runtime_lease, ResolvedRuntimeWindowLease),
            "closed": bool(self.closed),
            "materialized": True,
            "automatic_backend_selection": False,
            "fallback": False,
            "real_input": False,
            "provider_business_orchestration": False,
            "projection_only": True,
        }

    def summary(self) -> dict[str, Any]:
        provider_summary = getattr(self.provider, "summary", None)
        result = self.materialization_fact()
        result.update({
            "provider": dict(provider_summary() if callable(provider_summary) else {}),
            "perception": self.scene_source.diagnostics(),
            "closed": self.closed,
            "projection_only": False,
        })
        return result


def _scene_source_materialization_config(node: Any, *, shared_capture: bool = False) -> tuple[Any, ...]:
    params = dict(getattr(node, "params", {}) or {})
    if shared_capture:
        profile = dict(params.get("perception_profile") or {})
        profile.pop("observers", None)
        params["perception_profile"] = profile
    return tuple(
        params.get(key)
        for key in (
            "compiled_capture_source",
            "compiled_capture_transport",
            "compiled_window_binding",
            "perception_profile",
            "evidence_resolution_profile",
            "evidence_fusion_profile",
            "temporal_scene_profile",
            "scene_context_classifier_profile",
        )
    )


def _capture_scene_nodes(plan: Any) -> list[Any]:
    matches = []
    for node in list(getattr(plan, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)) or str(getattr(node, "op", "")) != "scene_state_source":
            continue
        params = dict(getattr(node, "params", {}) or {})
        compiled_transport = dict(params.get("compiled_capture_transport", {}) or {})
        perception = dict(params.get("perception_profile", {}) or {})
        capture_backend = dict(perception.get("capture_backend", {}) or {})
        structured = any(o.get('enabled',True) and o.get('observer_type') in {'structured_state_memory','structured_state_file'} for o in perception.get('observers',[]))
        if structured or bool(compiled_transport.get("enabled", False)) or bool(capture_backend.get("enabled", False)):
            matches.append(node)
    return matches


def _single_capture_scene_node(plan: Any, *, scene_nodes: list[Any] | None = None) -> Any | None:
    matches = _capture_scene_nodes(plan) if scene_nodes is None else scene_nodes
    if not matches:
        return None
    if len(matches) != 1:
        if all(_scene_source_materialization_config(node) == _scene_source_materialization_config(matches[0])
               for node in matches[1:]):
            return matches[0]
        # Imported visual steps can share their physical capture while retaining
        # the observers attached to each compiled SceneStateSource.
        instances = {item.instance_path for item in getattr(plan, "capability_definitions", ())}
        first_config = _scene_source_materialization_config(matches[0], shared_capture=True)
        if (scene_nodes is None or not instances or not matches[0].params.get("compiled_capture_transport")
                or any(node.provenance.get("instance_path") not in instances
                       or node.params.get("scene_context_classifier_profile")
                       or _scene_source_materialization_config(node, shared_capture=True) != first_config
                       for node in matches)):
            raise ValueError(f"capture backend product path requires exactly one enabled scene source, got {len(matches)}")
    return matches[0]


def create_product_capture_provider(
    perception: UnifiedPerceptionProfile,
    *,
    transport: CaptureTransportResource | None = None,
    binding: ExplicitCaptureBackendBinding | None = None,
    source_kind: str = "",
    coordinate_space: str = "",
    provider_registry: CaptureProviderRegistry | None = None,
    window_service: Any | None = None,
    windows_capture_module: Any | None = None,
    mss_provider: Any | None = None,
) -> Any:
    # New canonical calls pass the exact compiled transport. The optional
    # legacy construction keeps old focused source proofs loadable while still
    # resolving through the same registry rather than a provider if/elif.
    legacy_call = transport is None
    transport = transport or CaptureTransportResource.from_legacy_capture_backend(perception.capture_backend)
    binding = binding or (
        ExplicitCaptureBackendBinding.from_profile(perception)
        if legacy_call
        else ExplicitCaptureBackendBinding.from_transport(
            transport,
            coordinate_space=coordinate_space or perception.coordinate_space,
        )
    )
    desktop_provider_ids = {MSS_VIRTUAL_DESKTOP_PROVIDER_ID, NATIVE_DXGI_GPU_PROVIDER_ID}
    source_kind = str(source_kind or ("virtual_desktop" if transport.provider_id in desktop_provider_ids else "window_client"))
    coordinate_space = str(
        coordinate_space
        or ("screen" if transport.provider_id in desktop_provider_ids else ("window_client" if legacy_call else perception.coordinate_space))
    )
    registry = provider_registry or CaptureProviderRegistry.default(
        wgc_provider_factory=create_explicit_wgc_provider,
        mss_window_provider_factory=create_explicit_mss_provider,
        mss_virtual_desktop_provider_factory=create_explicit_mss_virtual_desktop_provider,
        native_wgc_gpu_provider_factory=create_native_wgc_gpu_surface_provider,
        native_dxgi_gpu_provider_factory=create_native_dxgi_gpu_surface_provider,
    )
    provider_profile = perception
    if transport.provider_id in {MSS_PROVIDER_ID, WGC_PROVIDER_ID, NATIVE_WGC_GPU_PROVIDER_ID, NATIVE_DXGI_GPU_PROVIDER_ID}:
        if transport.provider_id == MSS_PROVIDER_ID:
            schema_version = "explicit_mss_window_client_capture_profile_v0_1"
        elif transport.provider_id == WGC_PROVIDER_ID:
            schema_version = "explicit_wgc_window_capture_profile_v0_1"
        elif transport.provider_id == NATIVE_WGC_GPU_PROVIDER_ID:
            schema_version = NATIVE_WGC_GPU_PROFILE_SCHEMA
        else:
            schema_version = NATIVE_DXGI_GPU_PROFILE_SCHEMA
        provider_backend = {
            "schema_version": schema_version,
            "provider_id": transport.provider_id,
            "enabled": transport.enabled,
            "allow_real_capture": transport.allow_real_capture,
            "allow_fallback": False,
            **dict(transport.settings or {}),
        }
        provider_profile = replace(perception, capture_backend=provider_backend)
    return registry.create(
        transport,
        perception=provider_profile,
        binding=binding,
        source_kind=source_kind,
        coordinate_space=coordinate_space,
        window_service=window_service,
        windows_capture_module=windows_capture_module,
        mss_provider=mss_provider,
    )


def materialize_capture_backend_product(
    plan: Any,
    *,
    run_id: str,
    window_service: Any | None = None,
    windows_capture_module: Any | None = None,
    mss_provider: Any | None = None,
    telemetry_clock_ns: Any | None = None,
    product_clock: Callable[[], float] | None = None,
    observer_registry: Any | None = None,
    ocr_backend_registry: Any | None = None,
    capture_provider_registry: CaptureProviderRegistry | None = None,
    capture_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
    frame_data_plane_publisher: Callable[[Any], Mapping[str, Any]] | None = None,
    scene_state_projection_observer: Callable[[Mapping[str, Any]], Any] | None = None,
    perception_diagnostics_observer: Callable[[Mapping[str, Any]], Any] | None = None,
    observer_activation_context_provider: Callable[[], Any] | None = None,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
) -> CaptureBackendProductRuntime | None:
    scene_nodes = _capture_scene_nodes(plan)
    node = _single_capture_scene_node(plan, scene_nodes=scene_nodes)
    if node is None:
        return None
    params = dict(getattr(node, "params", {}) or {})
    perception = UnifiedPerceptionProfile.from_dict(dict(params.get("perception_profile", {}) or {}))
    compiled_transport = dict(params.get("compiled_capture_transport", {}) or {})
    if not compiled_transport and not params.get('compiled_capture_source') and not perception.capture_backend.get('enabled'):
        if not perception.observers or any(o.enabled and o.observer_type not in {'structured_state_memory','structured_state_file'} for o in perception.observers):
            raise ValueError('Visual observers require an explicit CaptureSource/transport')
        scene_source=UnifiedPerceptionSceneSource(profile=perception,capture_provider=None,run_id=run_id,
            observer_registry=observer_registry,
            evidence_resolution_profile=params.get('evidence_resolution_profile') or None,
            evidence_fusion_profile=params.get('evidence_fusion_profile') or None,
            temporal_scene_profile=params.get('temporal_scene_profile') or None,
            scene_context_classifier_profile=params.get('scene_context_classifier_profile') or None,
            telemetry_clock_ns=telemetry_clock_ns,
            product_clock=product_clock,
            scene_state_projection_observer=scene_state_projection_observer,
            perception_diagnostics_observer=perception_diagnostics_observer,
            observer_activation_context_provider=observer_activation_context_provider)
        return CaptureBackendProductRuntime(binding=None,transport=None,provider=None,scene_source=scene_source)
    legacy_transport_migration = not bool(compiled_transport)
    if compiled_transport:
        transport = CaptureTransportResource.from_compiled_dict(compiled_transport)
    else:
        # Legacy load-only migration. New compiler output always carries the
        # exact CaptureTransport authority.
        transport = CaptureTransportResource.from_legacy_capture_backend(perception.capture_backend)
    compiled_source = dict(params.get("compiled_capture_source", {}) or {})
    compiled_window_binding = dict(params.get("compiled_window_binding", {}) or {})
    resolved_window = None
    resolved_window_lease: ResolvedRuntimeWindowLease | None = None
    if compiled_source:
        source_kind = str(compiled_source.get("source_kind", "") or "")
        if source_kind == "window_client":
            target_role = str(compiled_source.get("target_role", "") or "").strip()
            if target_role:
                if compiled_window_binding:
                    raise CaptureSourceContractError(
                        "CAPTURE_SOURCE_SCHEMA_INVALID",
                        "product target_role CaptureSource must not compile a legacy WindowBinding",
                    )
                if window_target_lease_provider is None:
                    raise CaptureSourceContractError(
                        CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED,
                        f"window_client target_role {target_role!r} requires product-owned Window Target Authority",
                    )
                try:
                    resolved_window_lease = window_target_lease_provider(target_role)
                except ProductWindowTargetError as exc:
                    raise CaptureSourceContractError(exc.code, exc.detail) from exc
                if not isinstance(resolved_window_lease, ResolvedRuntimeWindowLease):
                    raise CaptureSourceContractError(
                        CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID,
                        "product window target provider returned an invalid runtime lease",
                    )
                if callable(window_target_lease_validator):
                    try:
                        resolved_window = window_target_lease_validator(resolved_window_lease)
                    except ProductWindowTargetError as exc:
                        raise CaptureSourceContractError(
                            CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID,
                            f"{exc.code}: {exc.detail}",
                        ) from exc
                if resolved_window is None:
                    resolved_window = resolved_window_lease.to_window_info()
            else:
                if window_service is None:
                    from automation_studio.services.window_service import WindowService
                    window_service = WindowService()
                resolved_window = resolve_window_target(window_service, compiled_window_binding)
            if window_service is None:
                from automation_studio.services.window_service import WindowService
                window_service = WindowService()
            binding = ExplicitCaptureBackendBinding.from_transport(
                transport,
                coordinate_space=str(compiled_source.get("coordinate_space", "") or perception.coordinate_space),
                resolved_window_title=str(getattr(resolved_window, "title", "") or ""),
                resolved_window_hwnd=int(getattr(resolved_window, "hwnd", 0) or 0),
            )
        elif source_kind in {"virtual_desktop", "display"}:
            if compiled_window_binding:
                raise CaptureSourceContractError(
                    "CAPTURE_SOURCE_SCHEMA_INVALID",
                    f"{source_kind} CaptureSource must not compile a WindowBinding",
                )
            binding = ExplicitCaptureBackendBinding.from_transport(
                transport,
                coordinate_space=str(compiled_source.get("coordinate_space", "") or perception.coordinate_space),
            )
            window_service = None
        else:
            raise CaptureSourceContractError(
                "CAPTURE_SOURCE_KIND_UNSUPPORTED",
                f"unsupported compiled CaptureSource kind: {source_kind!r}",
            )
        if str(compiled_source.get("coordinate_space", "") or "") != (perception.observation_coordinate_space or perception.coordinate_space):
            raise CaptureSourceContractError(
                "CAPTURE_SOURCE_SCHEMA_INVALID",
                "compiled CaptureSource coordinate_space must match perception profile",
            )
    else:
        binding = (
            ExplicitCaptureBackendBinding.from_profile(perception)
            if legacy_transport_migration
            else ExplicitCaptureBackendBinding.from_transport(
                transport,
                coordinate_space=perception.observation_coordinate_space or perception.coordinate_space,
            )
        )
    if binding.coordinate_space != (perception.observation_coordinate_space or perception.coordinate_space):
        raise ValueError("capture backend coordinate_space must match perception_profile.coordinate_space")
    resolution = EvidenceResolutionProfile.from_dict(
        dict(params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=perception.coordinate_space,
        default_max_evidence_age_ms=perception.event_ttl_ms,
        default_minimum_confidence=perception.minimum_confidence,
    )
    fusion = EvidenceFusionProfile.from_dict(dict(params.get("evidence_fusion_profile", {}) or {}))
    temporal_scene_profile_value = params.get("temporal_scene_profile")
    temporal_scene_profile = (
        dict(temporal_scene_profile_value)
        if isinstance(temporal_scene_profile_value, Mapping) and temporal_scene_profile_value
        else None
    )
    scene_context_classifier_profile_value = params.get("scene_context_classifier_profile")
    scene_context_classifier_profile = (
        SceneContextClassifierProfile.from_dict(dict(scene_context_classifier_profile_value))
        if isinstance(scene_context_classifier_profile_value, Mapping) and scene_context_classifier_profile_value
        else None
    )
    source_kind = str(compiled_source.get("source_kind", "") or ("virtual_desktop" if transport.provider_id == MSS_VIRTUAL_DESKTOP_PROVIDER_ID else "window_client"))
    coordinate_space = str(
        compiled_source.get("coordinate_space", "")
        or (
            "screen"
            if transport.provider_id == MSS_VIRTUAL_DESKTOP_PROVIDER_ID
            else ("window_client" if legacy_transport_migration else perception.coordinate_space)
        )
    )
    raw_provider = create_product_capture_provider(
        perception,
        transport=transport,
        binding=binding,
        source_kind=source_kind,
        coordinate_space=coordinate_space,
        provider_registry=capture_provider_registry,
        window_service=window_service,
        windows_capture_module=windows_capture_module,
        mss_provider=mss_provider,
    )
    diagnostics_toggle = getattr(raw_provider, "set_capture_diagnostics_enabled", None)
    if callable(diagnostics_toggle):
        diagnostics_toggle(capture_diagnostics_observer is not None)
    provider = raw_provider
    if compiled_source:
        provider = CaptureSourceProviderAdapter(
            raw_provider,
            compiled_source=compiled_source,
            compiled_window_binding=compiled_window_binding,
            resolved_window=resolved_window,
            resolved_window_lease=resolved_window_lease,
            window_target_lease_validator=window_target_lease_validator,
            window_service=window_service,
            materialization_id=f"{str(run_id or 'capture_backend_product')}:{str(compiled_source.get('source_id', '') or 'capture_source')}",
            capture_diagnostics_enabled=capture_diagnostics_observer is not None,
        )
    runtime_observer_registry = observer_registry
    if runtime_observer_registry is None:
        gpu_dispatcher = getattr(provider, "observe_gpu_color", None)
        gpu_batch_dispatcher = getattr(provider, "observe_gpu_color_batch", None)
        runtime_observer_registry = ObserverRuntimeRegistry(
            gpu_color_dispatcher=(gpu_dispatcher if callable(gpu_dispatcher) else None),
            gpu_color_batch_dispatcher=(gpu_batch_dispatcher if callable(gpu_batch_dispatcher) else None),
            ocr_backend_registry=ocr_backend_registry,
        )
    try:
        raw_frame_resource_releaser = getattr(raw_provider, "release_frame_resource", None)
        frame_resource_releaser = (
            provider.release_frame_resource
            if callable(raw_frame_resource_releaser)
            and callable(getattr(provider, "release_frame_resource", None))
            else None
        )
        scene_source = UnifiedPerceptionSceneSource(
            profile=perception,
            evidence_resolution_profile=resolution,
            evidence_fusion_profile=fusion,
            temporal_scene_profile=temporal_scene_profile,
            capture_provider=provider.capture_frame,
            fresh_capture_provider=(partial(provider.capture_frame, require_fresh_frame=True)
                if binding.provider_id == WGC_PROVIDER_ID else None),
            frame_resource_releaser=frame_resource_releaser,
            run_id=str(run_id or "capture_backend_product"),
            backend_id=binding.provider_id,
            telemetry_clock_ns=telemetry_clock_ns,
            product_clock=product_clock,
            observer_registry=runtime_observer_registry,
            own_observer_registry=observer_registry is None,
            capture_diagnostics_observer=capture_diagnostics_observer,
            frame_data_plane_publisher=frame_data_plane_publisher,
            scene_state_projection_observer=scene_state_projection_observer,
            observation_commit_validator=(provider._validate_live_target
                if isinstance(provider, CaptureSourceProviderAdapter) else None),
            perception_diagnostics_observer=perception_diagnostics_observer,
            observer_activation_context_provider=observer_activation_context_provider,
            scene_context_classifier_profile=scene_context_classifier_profile,
        )
        if any(item.params.get("perception_profile") != params.get("perception_profile") for item in scene_nodes):
            scene_source.node_profiles = {
                item.id: UnifiedPerceptionProfile.from_dict(item.params["perception_profile"]) for item in scene_nodes
            }
    except Exception:
        close = getattr(provider, "close", None)
        if callable(close):
            close("capture_backend_product_materialization_failed")
        raise
    return CaptureBackendProductRuntime(binding=binding, transport=transport, provider=provider, scene_source=scene_source)


__all__ = [
    "CAPTURE_BACKEND_PRODUCT_CONTRACT",
    "CAPTURE_SOURCE_GENERATION_CONTRACT",
    "CAPTURE_SOURCE_WINDOW_UNAVAILABLE",
    "CAPTURE_SOURCE_TARGET_DESTROYED",
    "CAPTURE_SOURCE_ROI_INVALID_AFTER_REPROJECT",
    "CAPTURE_SOURCE_PRODUCT_TARGET_REQUIRED",
    "CAPTURE_SOURCE_PRODUCT_TARGET_LEASE_INVALID",
    "SUPPORTED_CAPTURE_PROVIDER_IDS",
    "ExplicitCaptureBackendBinding",
    "CaptureSourceProviderAdapter",
    "CaptureBackendProductRuntime",
    "create_product_capture_provider",
    "materialize_capture_backend_product",
]
