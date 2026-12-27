from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Any

GPU_SYNC_DESCRIPTOR_SCHEMA = "gpu_sync_descriptor_v0_1"
GPU_SURFACE_DESCRIPTOR_SCHEMA = "gpu_surface_descriptor_v0_1"
GPU_FRAME_REPRESENTATION_CONTRACT = "generation_bound_opaque_gpu_frame_representation_v0_1"

_ALLOWED_SYNC_KINDS = {
    "none",
    "keyed_mutex",
    "fence",
    "external_semaphore",
}


@dataclass(frozen=True)
class GpuSyncDescriptor:
    """Opaque synchronization metadata owned by the native capture host.

    Python receives stable tokens and budgets only. It never receives or owns a
    raw D3D object pointer, COM interface, native fence pointer, or shared-texture
    pointer through this contract.
    """

    sync_token: str
    sync_kind: str = "none"
    producer_value: int = 0
    consumer_value: int = 0
    max_wait_ms: float = 25.0
    schema_version: str = GPU_SYNC_DESCRIPTOR_SCHEMA

    def validate(self) -> None:
        if self.schema_version != GPU_SYNC_DESCRIPTOR_SCHEMA:
            raise ValueError(f"unsupported GPU sync descriptor schema: {self.schema_version}")
        if self.sync_kind not in _ALLOWED_SYNC_KINDS:
            raise ValueError(f"unsupported GPU sync kind: {self.sync_kind}")
        if not str(self.sync_token or "").strip():
            raise ValueError("GPU sync descriptor requires an opaque sync_token")
        if int(self.producer_value) < 0 or int(self.consumer_value) < 0:
            raise ValueError("GPU sync values must be non-negative")
        if float(self.max_wait_ms) <= 0:
            raise ValueError("GPU sync max_wait_ms must be positive")

    def to_manifest(self) -> dict[str, Any]:
        self.validate()
        return {
            "schema_version": self.schema_version,
            "sync_kind": self.sync_kind,
            "sync_token": self.sync_token,
            "producer_value": int(self.producer_value),
            "consumer_value": int(self.consumer_value),
            "max_wait_ms": float(self.max_wait_ms),
            "opaque_token_only": True,
            "native_pointer_exposed": False,
        }


@dataclass(frozen=True)
class GpuSurfaceDescriptor:
    """Generation-bound opaque reference to one native-host GPU surface.

    ``surface_token`` is an IPC identity understood by the native capture host,
    not a Python-owned ``ID3D11Texture2D*`` or other raw native pointer. The
    descriptor can therefore cross the Python product boundary while resource
    lifetime remains owned by the host and bounded by FrameLease.
    """

    surface_token: str
    native_host_session_id: str
    backend_id: str
    backend_generation: int
    source_generation: int
    device_generation: int
    window_generation: int
    materialization_id: str
    adapter_luid: str
    pixel_format: str
    width: int
    height: int
    coordinate_space: str
    capture_region: tuple[int, int, int, int]
    sync: GpuSyncDescriptor
    expires_at_monotonic: float
    schema_version: str = GPU_SURFACE_DESCRIPTOR_SCHEMA
    contract: str = GPU_FRAME_REPRESENTATION_CONTRACT

    def validate(self, *, now: float | None = None, require_fresh: bool = True) -> None:
        if self.schema_version != GPU_SURFACE_DESCRIPTOR_SCHEMA:
            raise ValueError(f"unsupported GPU surface descriptor schema: {self.schema_version}")
        if self.contract != GPU_FRAME_REPRESENTATION_CONTRACT:
            raise ValueError(f"unsupported GPU frame representation contract: {self.contract}")
        for label, value in (
            ("surface_token", self.surface_token),
            ("native_host_session_id", self.native_host_session_id),
            ("backend_id", self.backend_id),
            ("adapter_luid", self.adapter_luid),
            ("pixel_format", self.pixel_format),
            ("coordinate_space", self.coordinate_space),
        ):
            if not str(value or "").strip():
                raise ValueError(f"GPU surface descriptor requires {label}")
        for label, value in (
            ("backend_generation", self.backend_generation),
            ("source_generation", self.source_generation),
            ("device_generation", self.device_generation),
        ):
            if int(value) <= 0:
                raise ValueError(f"GPU surface {label} must be positive")
        if int(self.window_generation) < 0:
            raise ValueError("GPU surface window_generation must be non-negative")
        if int(self.width) <= 0 or int(self.height) <= 0:
            raise ValueError("GPU surface dimensions must be positive")
        if len(tuple(self.capture_region)) != 4:
            raise ValueError("GPU surface capture_region must be x,y,width,height")
        if int(self.capture_region[2]) <= 0 or int(self.capture_region[3]) <= 0:
            raise ValueError("GPU surface capture_region dimensions must be positive")
        self.sync.validate()
        current = monotonic() if now is None else float(now)
        if require_fresh and float(self.expires_at_monotonic) <= current:
            raise ValueError("GPU surface descriptor is expired")

    def age_budget_remaining_ms(self, *, now: float | None = None) -> float:
        current = monotonic() if now is None else float(now)
        return max(0.0, (float(self.expires_at_monotonic) - current) * 1000.0)

    def to_manifest(self, *, now: float | None = None) -> dict[str, Any]:
        self.validate(now=now, require_fresh=False)
        current = monotonic() if now is None else float(now)
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "surface_token": self.surface_token,
            "native_host_session_id": self.native_host_session_id,
            "backend_id": self.backend_id,
            "backend_generation": int(self.backend_generation),
            "source_generation": int(self.source_generation),
            "device_generation": int(self.device_generation),
            "window_generation": int(self.window_generation),
            "materialization_id": self.materialization_id,
            "adapter_luid": self.adapter_luid,
            "pixel_format": self.pixel_format,
            "content_size": [int(self.width), int(self.height)],
            "coordinate_space": self.coordinate_space,
            "capture_region": [int(value) for value in self.capture_region],
            "sync": self.sync.to_manifest(),
            "expires_at_monotonic": float(self.expires_at_monotonic),
            "remaining_ttl_ms": self.age_budget_remaining_ms(now=current),
            "expired": float(self.expires_at_monotonic) <= current,
            "opaque_token_only": True,
            "native_pointer_exposed": False,
            "python_owns_gpu_resource": False,
        }


def frame_representation_kind(*, cpu_payload: bytes, gpu_surface: GpuSurfaceDescriptor | None) -> str:
    has_cpu = bool(cpu_payload)
    has_gpu = gpu_surface is not None
    if has_cpu and has_gpu:
        return "dual"
    if has_gpu:
        return "gpu_surface"
    if has_cpu:
        return "cpu_bytes"
    return "none"


def validate_gpu_surface_for_frame(
    surface: GpuSurfaceDescriptor,
    *,
    backend_id: str,
    backend_generation: int,
    source_generation: int,
    device_generation: int,
    window_generation: int,
    materialization_id: str,
    pixel_format: str,
    content_size: tuple[int, int],
    coordinate_space: str,
    capture_region: tuple[int, int, int, int],
    now: float | None = None,
) -> str:
    """Return an empty string when the opaque surface matches frame identity."""

    try:
        surface.validate(now=now)
    except ValueError as exc:
        text = str(exc)
        if "expired" in text:
            return "gpu_surface_expired"
        return "gpu_surface_invalid"

    expected = (
        str(backend_id),
        int(backend_generation),
        int(source_generation),
        int(device_generation),
        int(window_generation),
        str(materialization_id or ""),
        str(pixel_format),
        tuple(int(value) for value in content_size),
        str(coordinate_space),
        tuple(int(value) for value in capture_region),
    )
    actual = (
        surface.backend_id,
        int(surface.backend_generation),
        int(surface.source_generation),
        int(surface.device_generation),
        int(surface.window_generation),
        str(surface.materialization_id or ""),
        surface.pixel_format,
        (int(surface.width), int(surface.height)),
        surface.coordinate_space,
        tuple(int(value) for value in surface.capture_region),
    )
    labels = (
        "backend_id",
        "backend_generation",
        "source_generation",
        "device_generation",
        "window_generation",
        "materialization_id",
        "pixel_format",
        "content_size",
        "coordinate_space",
        "capture_region",
    )
    for label, expected_value, actual_value in zip(labels, expected, actual):
        if expected_value != actual_value:
            return f"gpu_surface_{label}_mismatch"
    return ""
