from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_COLOR_OBSERVER_CONTRACT,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
    NativeGpuObserverDispatchContext,
    dispatch_provider_gpu_color,
    request_native_gpu_color_observation,
)
from automation_studio.native_wgc_gpu_surface import NativeHostTransport, SubprocessJsonLineTransport
from automation_studio.runtime_plan.capture_contract import FrameSnapshot

NATIVE_DXGI_GPU_PROVIDER_ID = "native_dxgi_gpu_surface"
NATIVE_DXGI_GPU_PROFILE_SCHEMA = "native_dxgi_gpu_surface_profile_v0_1"
NATIVE_DXGI_GPU_HOST_PROTOCOL = "automation_capture_host_dxgi_gpu_protocol_v0_1"
NATIVE_DXGI_GPU_CAPTURE_CONTRACT = "native_dxgi_output_duplication_gpu_surface_no_cpu_readback_v0_1"
NATIVE_DXGI_GPU_PIXEL_FORMAT = "B8G8R8A8_UNORM"
DEFAULT_NATIVE_DXGI_HOST_RELATIVE_PATH = Path(
    "native/capture_host_dxgi_gpu/bin/Release/automation_capture_host_dxgi_gpu.exe"
)
CAPTURE_TIMING_WINDOW_SIZE = 256


class NativeDxgiGpuSurfaceError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code or "NATIVE_DXGI_GPU_SURFACE_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}")


@dataclass(frozen=True)
class NativeDxgiGpuSurfaceProfile:
    host_executable: str = str(DEFAULT_NATIVE_DXGI_HOST_RELATIVE_PATH)
    host_working_directory: str = ""
    output_index: int = 0
    first_frame_timeout_ms: float = 5000.0
    max_frame_wait_ms: float = 750.0
    command_timeout_ms: float = 7000.0
    surface_ttl_ms: float = 1500.0
    max_host_surfaces: int = 4
    require_gpu_only: bool = True
    schema_version: str = NATIVE_DXGI_GPU_PROFILE_SCHEMA

    @classmethod
    def from_settings(cls, value: Mapping[str, Any] | None) -> "NativeDxgiGpuSurfaceProfile":
        data = dict(value or {})
        profile = cls(
            host_executable=str(
                data.get("host_executable", DEFAULT_NATIVE_DXGI_HOST_RELATIVE_PATH)
                or DEFAULT_NATIVE_DXGI_HOST_RELATIVE_PATH
            ),
            host_working_directory=str(data.get("host_working_directory", "") or ""),
            output_index=int(data.get("output_index", 0) or 0),
            first_frame_timeout_ms=float(data.get("first_frame_timeout_ms", 5000.0) or 5000.0),
            max_frame_wait_ms=float(data.get("max_frame_wait_ms", 750.0) or 750.0),
            command_timeout_ms=float(data.get("command_timeout_ms", 7000.0) or 7000.0),
            surface_ttl_ms=float(data.get("surface_ttl_ms", 1500.0) or 1500.0),
            max_host_surfaces=int(data.get("max_host_surfaces", 4) or 4),
            require_gpu_only=bool(data.get("require_gpu_only", True)),
            schema_version=str(
                data.get("schema_version", NATIVE_DXGI_GPU_PROFILE_SCHEMA)
                or NATIVE_DXGI_GPU_PROFILE_SCHEMA
            ),
        )
        profile.validate()
        return profile

    def validate(self) -> None:
        if self.schema_version != NATIVE_DXGI_GPU_PROFILE_SCHEMA:
            raise ValueError(f"unsupported native DXGI GPU profile schema: {self.schema_version}")
        if not str(self.host_executable or "").strip():
            raise ValueError("native DXGI GPU profile requires host_executable")
        if int(self.output_index) < 0:
            raise ValueError("native DXGI GPU output_index must be non-negative")
        for label, value in (
            ("first_frame_timeout_ms", self.first_frame_timeout_ms),
            ("max_frame_wait_ms", self.max_frame_wait_ms),
            ("command_timeout_ms", self.command_timeout_ms),
            ("surface_ttl_ms", self.surface_ttl_ms),
        ):
            if float(value) <= 0:
                raise ValueError(f"native DXGI GPU {label} must be positive")
        if int(self.max_host_surfaces) < 2 or int(self.max_host_surfaces) > 64:
            raise ValueError("native DXGI GPU max_host_surfaces must be within [2, 64]")
        if not self.require_gpu_only:
            raise ValueError("native DXGI GPU provider requires require_gpu_only=true")

    def resolve_host_executable(self, *, project_root: Path | None = None) -> Path:
        candidate = Path(os.path.expandvars(os.path.expanduser(self.host_executable)))
        if not candidate.is_absolute():
            candidate = Path(project_root or Path.cwd()) / candidate
        return candidate.resolve()


class NativeDxgiGpuSurfaceHostClient:
    error_type = NativeDxgiGpuSurfaceError
    def __init__(self, transport: NativeHostTransport) -> None:
        self.transport = transport
        self.protocol_ready = False
        self.host_session_id = ""
        self.backend_generation = 0
        self.source_generation = 0
        self.device_generation = 0
        self.window_generation = 1
        self.adapter_luid = ""
        self.output_index = 0
        self.desktop_rect = (0, 0, 0, 0)
        self.capabilities: dict[str, Any] = {}
        self._closed = False

    @classmethod
    def from_profile(
        cls,
        profile: NativeDxgiGpuSurfaceProfile,
        *,
        project_root: Path | None = None,
    ) -> "NativeDxgiGpuSurfaceHostClient":
        executable = profile.resolve_host_executable(project_root=project_root)
        if not executable.is_file():
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_EXECUTABLE_MISSING",
                f"build the native DXGI host first: {executable}",
            )
        cwd = profile.host_working_directory or str(executable.parent)
        return cls(SubprocessJsonLineTransport([str(executable), "--stdio-json"], cwd=cwd))

    @staticmethod
    def _require_ok(response: Mapping[str, Any], *, command: str) -> dict[str, Any]:
        result = dict(response)
        if result.get("ok") is not True:
            raise NativeDxgiGpuSurfaceError(
                str(result.get("error_code", "NATIVE_CAPTURE_HOST_COMMAND_FAILED") or "NATIVE_CAPTURE_HOST_COMMAND_FAILED"),
                f"command={command}; {result.get('error', result.get('detail', 'unknown host failure'))}",
            )
        return result

    def hello(self, *, timeout_ms: float = 3000.0) -> dict[str, Any]:
        response = self._require_ok(
            self.transport.request(
                {"command": "hello", "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL},
                timeout_ms=timeout_ms,
            ),
            command="hello",
        )
        if str(response.get("protocol", "") or "") != NATIVE_DXGI_GPU_HOST_PROTOCOL:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_PROTOCOL_MISMATCH",
                f"expected {NATIVE_DXGI_GPU_HOST_PROTOCOL}, got {response.get('protocol')!r}",
            )
        capabilities = dict(response.get("capabilities", {}) or {})
        required = {
            "dxgi_output_duplication": True,
            "gpu_surface": True,
            "whole_frame_cpu_readback": False,
            "opaque_surface_tokens": True,
            "gpu_to_gpu_copy_only": True,
            "dirty_rects": True,
            "move_rects": True,
            "access_lost_fail_closed": True,
        }
        for key, expected in required.items():
            if capabilities.get(key) is not expected:
                raise NativeDxgiGpuSurfaceError(
                    "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH",
                    f"capability {key!r} expected {expected!r}, got {capabilities.get(key)!r}",
                )
        self.capabilities = capabilities
        self.protocol_ready = True
        return response

    def list_outputs(self, *, timeout_ms: float = 3000.0) -> list[dict[str, Any]]:
        if not self.protocol_ready:
            self.hello(timeout_ms=timeout_ms)
        response = self._require_ok(
            self.transport.request(
                {"command": "list_outputs", "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL},
                timeout_ms=timeout_ms,
            ),
            command="list_outputs",
        )
        outputs = response.get("outputs", [])
        if not isinstance(outputs, list):
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_OUTPUT_LIST_INVALID", "host outputs response must be an array"
            )
        return [dict(item) for item in outputs if isinstance(item, Mapping)]

    def start_output(
        self,
        *,
        profile: NativeDxgiGpuSurfaceProfile,
        timeout_ms: float | None = None,
    ) -> dict[str, Any]:
        if not self.protocol_ready:
            self.hello(timeout_ms=min(profile.command_timeout_ms, 3000.0))
        response = self._require_ok(
            self.transport.request(
                {
                    "command": "start_output",
                    "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
                    "output_index": int(profile.output_index),
                    "surface_ttl_ms": float(profile.surface_ttl_ms),
                    "max_host_surfaces": int(profile.max_host_surfaces),
                    "require_gpu_only": True,
                },
                timeout_ms=float(timeout_ms or profile.command_timeout_ms),
            ),
            command="start_output",
        )
        self.host_session_id = str(response.get("host_session_id", "") or "")
        self.backend_generation = int(response.get("backend_generation", 0) or 0)
        self.source_generation = int(response.get("source_generation", 1) or 1)
        self.device_generation = int(response.get("device_generation", 0) or 0)
        self.window_generation = int(response.get("window_generation", 1) or 1)
        self.adapter_luid = str(response.get("adapter_luid", "") or "")
        self.output_index = int(response.get("output_index", profile.output_index) or 0)
        self.desktop_rect = (
            int(response.get("desktop_left", 0) or 0),
            int(response.get("desktop_top", 0) or 0),
            int(response.get("desktop_right", 0) or 0),
            int(response.get("desktop_bottom", 0) or 0),
        )
        if not self.host_session_id:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_SESSION_ID_MISSING",
                "start_output succeeded without host_session_id",
            )
        return response

    def next_frame(
        self,
        *,
        timeout_ms: float,
        command_timeout_ms: float,
    ) -> dict[str, Any]:
        if not self.host_session_id:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_SESSION_MISSING", "start_output has not completed"
            )
        return self._require_ok(
            self.transport.request(
                {
                    "command": "next_frame",
                    "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                    "wait_timeout_ms": float(timeout_ms),
                },
                timeout_ms=max(float(command_timeout_ms), float(timeout_ms) + 750.0),
            ),
            command="next_frame",
        )

    def observe_color_region(
        self,
        *,
        surface_token: str,
        observer_type: str,
        target_rgb: tuple[int, int, int],
        tolerance: int,
        region: tuple[int, int, int, int],
        min_pixels: int,
        timeout_ms: float = 1500.0,
        collect_timing: bool = False,
    ) -> dict[str, Any]:
        return request_native_gpu_color_observation(
            NativeGpuObserverDispatchContext(
                protocol=NATIVE_DXGI_GPU_HOST_PROTOCOL,
                host_session_id=self.host_session_id,
                capabilities=self.capabilities,
                transport=self.transport,
                error_factory=NativeDxgiGpuSurfaceError,
                require_ok=lambda response: self._require_ok(
                    response, command="observe_color_region"
                ),
            ),
            surface_token=surface_token,
            observer_type=observer_type,
            target_rgb=target_rgb,
            tolerance=tolerance,
            region=region,
            min_pixels=min_pixels,
            timeout_ms=timeout_ms,
            collect_timing=collect_timing,
        )

    def release_surface(self, surface_token: str, *, timeout_ms: float = 2000.0) -> dict[str, Any]:
        if not self.host_session_id:
            return {"ok": True, "released": False}
        return self._require_ok(
            self.transport.request(
                {
                    "command": "release_surface",
                    "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                    "surface_token": str(surface_token or ""),
                },
                timeout_ms=timeout_ms,
            ),
            command="release_surface",
        )

    def status(self, *, timeout_ms: float = 2000.0) -> dict[str, Any]:
        if not self.host_session_id:
            return {"ok": True, "session": {}}
        return self._require_ok(
            self.transport.request(
                {
                    "command": "status",
                    "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                },
                timeout_ms=timeout_ms,
            ),
            command="status",
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.host_session_id:
                self.transport.request(
                    {
                        "command": "stop",
                        "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
                        "host_session_id": self.host_session_id,
                    },
                    timeout_ms=2000.0,
                )
        except Exception:
            pass
        try:
            self.transport.request(
                {"command": "shutdown", "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL},
                timeout_ms=1000.0,
            )
        except Exception:
            pass
        self.transport.close()


@dataclass
class NativeDxgiGpuSurfaceProvider:
    profile: NativeDxgiGpuSurfaceProfile
    client: NativeDxgiGpuSurfaceHostClient | None = None
    project_root: Path | None = None
    provider_id: str = NATIVE_DXGI_GPU_PROVIDER_ID
    _started: bool = field(default=False, init=False)
    _closed: bool = field(default=False, init=False)
    _last_host_frame_id: int = field(default=0, init=False)
    _last_surface_token: str = field(default="", init=False)
    _returned_count: int = field(default=0, init=False)
    _released_surface_count: int = field(default=0, init=False)
    _capture_wait_ms_samples: deque[float] = field(default_factory=lambda: deque(maxlen=CAPTURE_TIMING_WINDOW_SIZE), init=False)
    _capture_wait_sample_total: int = field(default=0, init=False)
    _dirty_rect_count: int = field(default=0, init=False)
    _move_rect_count: int = field(default=0, init=False)
    _dirty_rect_bytes: int = field(default=0, init=False)
    _move_rect_bytes: int = field(default=0, init=False)
    _host_status: dict[str, Any] = field(default_factory=dict, init=False)
    _last_error: str = field(default="", init=False)
    _gpu_observer_dispatch_count: int = field(default=0, init=False)
    _gpu_observer_result_readback_bytes: int = field(default=0, init=False)
    _last_gpu_observation: dict[str, Any] = field(default_factory=dict, init=False)

    def _ensure_started(self, scope_display: Mapping[str, Any] | None) -> None:
        if self._started:
            return
        if self.client is None:
            self.client = NativeDxgiGpuSurfaceHostClient.from_profile(
                self.profile, project_root=self.project_root
            )
        self.client.hello(timeout_ms=min(self.profile.command_timeout_ms, 3000.0))
        if scope_display is not None:
            left, top, width, height = scope_display["region"]
            if not any(
                output.get("output_index") == self.profile.output_index
                and output.get("attached_to_desktop") is True
                and output.get("device_name") == scope_display["device"]
                and (output.get("left"), output.get("top"), output.get("right"), output.get("bottom"))
                    == (left, top, left + width, top + height)
                for output in self.client.list_outputs()
            ):
                raise NativeDxgiGpuSurfaceError(
                    "EXECUTION_SCOPE_DXGI_OUTPUT_MISMATCH",
                    f"output_index={self.profile.output_index} does not match the selected display",
                )
        self.client.start_output(profile=self.profile)
        self._started = True

    @observe_background_work('native_dxgi_gpu_surface.capture_frame', counter='capture_calls')
    def capture_frame(
        self, *, frame_id: int, region: Any = None, scope_display: Mapping[str, Any] | None = None,
    ) -> FrameSnapshot:
        if self._closed:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_PROVIDER_CLOSED", "native DXGI provider is closed"
            )
        if region not in (None, (), []):
            raise ValueError("native DXGI provider publishes the full selected output; CaptureSource owns ROI")
        self._ensure_started(scope_display)
        assert self.client is not None
        wait_budget = (
            self.profile.first_frame_timeout_ms
            if self._last_host_frame_id <= 0
            else self.profile.max_frame_wait_ms
        )
        started = time.perf_counter()
        try:
            result = self.client.next_frame(
                timeout_ms=wait_budget,
                command_timeout_ms=self.profile.command_timeout_ms,
            )
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise
        capture_wait_ms = (time.perf_counter() - started) * 1000.0
        self._capture_wait_ms_samples.append(capture_wait_ms)
        self._capture_wait_sample_total += 1

        host_frame_id = int(result.get("frame_id", 0) or 0)
        if host_frame_id <= self._last_host_frame_id:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_FRAME_NOT_FRESH",
                f"host frame_id={host_frame_id} is not newer than {self._last_host_frame_id}",
            )
        surface_token = str(result.get("surface_token", "") or "")
        sync_token = str(result.get("sync_token", "") or "")
        if not surface_token or not sync_token:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_TOKEN_MISSING", "host frame requires opaque surface and sync tokens"
            )
        if result.get("cpu_payload_present") is not False or result.get("whole_frame_cpu_readback") is not False:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_CPU_READBACK_FORBIDDEN",
                "DXGI GPU surface provider forbids whole-frame CPU payloads",
            )
        if result.get("gpu_to_gpu_copy_only") is not True:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_COPY_CONTRACT_MISMATCH",
                "host must advertise GPU-to-GPU copy only",
            )

        width = int(result.get("width", 0) or 0)
        height = int(result.get("height", 0) or 0)
        pixel_format = str(result.get("pixel_format", "") or "")
        coordinate_space = str(result.get("coordinate_space", "") or "")
        left = int(result.get("desktop_left", 0) or 0)
        top = int(result.get("desktop_top", 0) or 0)
        if scope_display is not None and [left, top, width, height] != scope_display["region"]:
            raise NativeDxgiGpuSurfaceError(
                "EXECUTION_SCOPE_DXGI_OUTPUT_MISMATCH",
                f"output_index={self.profile.output_index} does not match the selected display",
            )
        if width <= 0 or height <= 0 or pixel_format != NATIVE_DXGI_GPU_PIXEL_FORMAT:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_FRAME_DESCRIPTOR_INVALID",
                f"width={width}; height={height}; pixel_format={pixel_format!r}",
            )
        if coordinate_space != "screen":
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_COORDINATE_SPACE_INVALID", coordinate_space
            )

        now = time.monotonic()
        remaining_ttl_ms = float(result.get("remaining_ttl_ms", self.profile.surface_ttl_ms) or 0.0)
        if remaining_ttl_ms <= 0:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_DXGI_GPU_SURFACE_EXPIRED", "native DXGI surface expired before publication"
            )
        backend_generation = int(result.get("backend_generation", self.client.backend_generation) or 0)
        source_generation = int(result.get("source_generation", 1) or 1)
        device_generation = int(result.get("device_generation", self.client.device_generation) or 0)
        window_generation = int(result.get("window_generation", 1) or 1)
        adapter_luid = str(result.get("adapter_luid", self.client.adapter_luid) or "")
        capture_region = (left, top, width, height)
        surface = GpuSurfaceDescriptor(
            surface_token=surface_token,
            native_host_session_id=self.client.host_session_id,
            backend_id=self.provider_id,
            backend_generation=backend_generation,
            source_generation=source_generation,
            device_generation=device_generation,
            window_generation=window_generation,
            materialization_id="",
            adapter_luid=adapter_luid,
            pixel_format=pixel_format,
            width=width,
            height=height,
            coordinate_space=coordinate_space,
            capture_region=capture_region,
            sync=GpuSyncDescriptor(
                sync_token=sync_token,
                sync_kind=str(result.get("sync_kind", "keyed_mutex") or "keyed_mutex"),
                producer_value=int(result.get("producer_sync_value", 1) or 1),
                consumer_value=int(result.get("consumer_sync_value", 1) or 1),
                max_wait_ms=float(result.get("sync_max_wait_ms", 25.0) or 25.0),
            ),
            expires_at_monotonic=now + remaining_ttl_ms / 1000.0,
        )
        surface.validate(now=now)

        previous_token = self._last_surface_token
        self._last_host_frame_id = host_frame_id
        self._last_surface_token = surface_token
        self._returned_count += 1
        if previous_token and previous_token != surface_token:
            try:
                released = self.client.release_surface(previous_token)
                if released.get("released") is True:
                    self._released_surface_count += 1
            except Exception:
                pass

        self._dirty_rect_count = int(result.get("dirty_rect_count", 0) or 0)
        self._move_rect_count = int(result.get("move_rect_count", 0) or 0)
        self._dirty_rect_bytes = int(result.get("dirty_rect_bytes", 0) or 0)
        self._move_rect_bytes = int(result.get("move_rect_bytes", 0) or 0)
        metadata = {
            "contract": NATIVE_DXGI_GPU_CAPTURE_CONTRACT,
            "host_protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
            "host_frame_id": host_frame_id,
            "backend_generation": backend_generation,
            "source_generation": source_generation,
            "device_generation": device_generation,
            "window_generation": window_generation,
            "adapter_luid": adapter_luid,
            "output_index": int(self.profile.output_index),
            "native_gpu_surface": True,
            "native_dxgi_output_duplication": True,
            "gpu_only": True,
            "cpu_payload_present": False,
            "whole_frame_cpu_readback": False,
            "gpu_to_gpu_copy_only": True,
            "opaque_surface_token_only": True,
            "python_owns_gpu_resource": False,
            "native_pointer_exposed": False,
            "dirty_rect_count": self._dirty_rect_count,
            "move_rect_count": self._move_rect_count,
            "dirty_rect_bytes": self._dirty_rect_bytes,
            "move_rect_bytes": self._move_rect_bytes,
            "accumulated_frames": int(result.get("accumulated_frames", 0) or 0),
            "capture_stage_timing_ms": {
                "native_host_wait_ms": capture_wait_ms,
                "dxgi_acquire_wait_ms": float(result.get("acquire_wait_ms", 0.0) or 0.0),
                "gpu_copy_ms": float(result.get("gpu_copy_submit_ms", 0.0) or 0.0),
                "cpu_readback_ms": 0.0,
                "rgb_export_ms": 0.0,
            },
        }
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format=pixel_format,
            data=b"",
            bytes_per_line=0,
            frame_id=int(frame_id),
            timestamp="",
            source=NATIVE_DXGI_GPU_CAPTURE_CONTRACT,
            provider_id=self.provider_id,
            coordinate_space=coordinate_space,
            region=capture_region,
            metadata=metadata,
            gpu_surface=surface,
            captured_at_monotonic=now,
        )

    def observe_gpu_color(
        self,
        frame: Any,
        profile: Any,
        *,
        native_region: tuple[int, int, int, int] | None = None,
        collect_timing: bool = False,
    ) -> dict[str, Any]:
        if self._closed or self.client is None:
            raise NativeDxgiGpuSurfaceError(
                "NATIVE_GPU_OBSERVER_RUNTIME_UNAVAILABLE",
                "native capture provider is closed",
            )
        result = dispatch_provider_gpu_color(
            client=self.client,
            frame=frame,
            profile=profile,
            native_region=native_region,
            current_surface_token=self._last_surface_token,
            current_host_frame_id=self._last_host_frame_id,
            command_timeout_ms=self.profile.command_timeout_ms,
            collect_timing=collect_timing,
        )
        readback_bytes = max(0, int(result.get("result_readback_bytes", 0) or 0))
        self._gpu_observer_dispatch_count += 1
        self._gpu_observer_result_readback_bytes += readback_bytes
        self._last_gpu_observation = {
            "observer_type": str(getattr(profile, "observer_type", "") or ""),
            "frame_id": int(result.get("frame_id", 0) or 0),
            "matched": bool(result.get("matched", False)),
            "match_count": int(result.get("match_count", 0) or 0),
            "sample_count": int(result.get("sample_count", 0) or 0),
            "result_readback_bytes": readback_bytes,
            "whole_frame_cpu_readback": False,
            "native_region": list(native_region or result.get("native_region", []) or []),
            "observer_contract": NATIVE_GPU_COLOR_OBSERVER_CONTRACT,
        }
        return result

    def close(self, reason: str = "native_dxgi_gpu_surface_provider_complete") -> None:
        del reason
        if self._closed:
            return
        self._closed = True
        client = self.client
        if client is None:
            return
        if self._last_surface_token:
            try:
                released = client.release_surface(self._last_surface_token)
                if released.get("released") is True:
                    self._released_surface_count += 1
            except Exception:
                pass
        try:
            self._host_status = dict(client.status().get("session", {}) or {})
        except Exception:
            pass
        client.close()

    @staticmethod
    def _metric(values: list[float]) -> dict[str, Any]:
        ordered = sorted(float(value) for value in values)
        if not ordered:
            return {"count": 0, "min": None, "mean": None, "max": None}
        return {
            "count": len(ordered),
            "min": ordered[0],
            "mean": sum(ordered) / len(ordered),
            "max": ordered[-1],
        }

    def summary(self) -> dict[str, Any]:
        transport = getattr(self.client, "transport", None)
        stderr_tail = getattr(transport, "stderr_tail", []) if transport is not None else []
        return {
            "contract": NATIVE_DXGI_GPU_CAPTURE_CONTRACT,
            "provider_id": self.provider_id,
            "started": self._started,
            "closed": self._closed,
            "output_index": int(self.profile.output_index),
            "returned_count": self._returned_count,
            "last_host_frame_id": self._last_host_frame_id,
            "last_surface_token_present": bool(self._last_surface_token),
            "released_surface_count": self._released_surface_count,
            "capture_wait_ms": self._metric(self._capture_wait_ms_samples),
            "capture_wait_sample_total": int(self._capture_wait_sample_total),
            "capture_wait_retained_sample_count": len(self._capture_wait_ms_samples),
            "capture_wait_retention_limit": CAPTURE_TIMING_WINDOW_SIZE,
            "host_session_id": getattr(self.client, "host_session_id", "") if self.client is not None else "",
            "backend_generation": getattr(self.client, "backend_generation", 0) if self.client is not None else 0,
            "device_generation": getattr(self.client, "device_generation", 0) if self.client is not None else 0,
            "window_generation": getattr(self.client, "window_generation", 1) if self.client is not None else 1,
            "adapter_luid": getattr(self.client, "adapter_luid", "") if self.client is not None else "",
            "whole_frame_cpu_readback": False,
            "cpu_payload_exported": False,
            "gpu_to_gpu_copy_only": True,
            "gpu_color_observer_live": self._gpu_observer_dispatch_count > 0,
            "gpu_observer_dispatch_count": self._gpu_observer_dispatch_count,
            "gpu_observer_result_readback_bytes": self._gpu_observer_result_readback_bytes,
            "gpu_observer_reduction_bytes_per_dispatch": NATIVE_GPU_REDUCTION_READBACK_BYTES,
            "last_gpu_observation": dict(self._last_gpu_observation),
            "dirty_rect_count": self._dirty_rect_count,
            "move_rect_count": self._move_rect_count,
            "dirty_rect_bytes": self._dirty_rect_bytes,
            "move_rect_bytes": self._move_rect_bytes,
            "access_lost_fail_closed": True,
            "opaque_surface_token_only": True,
            "python_owns_gpu_resource": False,
            "native_pointer_exposed": False,
            "last_error": self._last_error,
            "host_stderr_tail": list(stderr_tail[-12:]),
            "host_status": dict(self._host_status),
        }


def create_native_dxgi_gpu_surface_provider(
    perception: Any,
    *,
    transport: Any,
    native_host_client: NativeDxgiGpuSurfaceHostClient | None = None,
    project_root: Path | None = None,
    **_kwargs: Any,
) -> NativeDxgiGpuSurfaceProvider:
    del perception
    settings = dict(getattr(transport, "settings", {}) or {})
    profile = NativeDxgiGpuSurfaceProfile.from_settings(settings)
    return NativeDxgiGpuSurfaceProvider(
        profile=profile,
        client=native_host_client,
        project_root=project_root,
    )


__all__ = [
    "NATIVE_DXGI_GPU_PROVIDER_ID",
    "NATIVE_DXGI_GPU_PROFILE_SCHEMA",
    "NATIVE_DXGI_GPU_HOST_PROTOCOL",
    "NATIVE_DXGI_GPU_CAPTURE_CONTRACT",
    "NATIVE_DXGI_GPU_PIXEL_FORMAT",
    "NATIVE_GPU_COLOR_OBSERVER_CONTRACT",
    "NativeDxgiGpuSurfaceError",
    "NativeDxgiGpuSurfaceProfile",
    "NativeDxgiGpuSurfaceHostClient",
    "NativeDxgiGpuSurfaceProvider",
    "create_native_dxgi_gpu_surface_provider",
]
