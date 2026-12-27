from __future__ import annotations

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics

from automation_studio.background_work_diagnostics import observe_background_work

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_COLOR_OBSERVER_CONTRACT,
    NATIVE_GPU_COLOR_OBSERVER_TYPES,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
    NativeGpuObserverDispatchContext,
    dispatch_provider_gpu_color,
    dispatch_provider_gpu_color_batch,
    request_native_gpu_color_observation,
    request_native_gpu_color_observations_batch,
)
from automation_studio.runtime_plan.capture_contract import (
    CaptureProviderTransientIdle,
    FrameSnapshot,
)
from automation_studio.process_containment import (
    ProcessContainmentError,
    ProcessContainmentLease,
    attach_process_to_parent_lifetime,
)

NATIVE_WGC_GPU_PROVIDER_ID = "native_wgc_gpu_surface"
NATIVE_WGC_GPU_PROFILE_SCHEMA = "native_wgc_gpu_surface_profile_v0_1"
NATIVE_WGC_GPU_HOST_PROTOCOL = "automation_capture_host_wgc_gpu_protocol_v0_1"
NATIVE_WGC_GPU_CAPTURE_CONTRACT = "native_wgc_gpu_surface_no_cpu_readback_v0_1"
NATIVE_WGC_ACCOUNTING_DETACHMENT_CONTRACT = (
    "native_wgc_accounting_status_only_and_python_ownership_history_detachment_v0_1"
)
CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE = 256
NATIVE_WGC_GPU_COLOR_OBSERVER_CONTRACT = NATIVE_GPU_COLOR_OBSERVER_CONTRACT
NATIVE_WGC_GPU_COLOR_OBSERVER_TYPES = NATIVE_GPU_COLOR_OBSERVER_TYPES
NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES = NATIVE_GPU_REDUCTION_READBACK_BYTES
NATIVE_WGC_GPU_PIXEL_FORMAT = "B8G8R8A8_UNORM"

NATIVE_WGC_SESSION_RECOVERABLE_ERROR_CODES = frozenset({
    "NATIVE_WGC_GPU_SESSION_CLOSED",
    "NATIVE_WGC_GPU_SESSION_MISSING",
    "NATIVE_WGC_GPU_SESSION_ID_MISMATCH",
})
NATIVE_WGC_HOST_RECOVERABLE_ERROR_CODES = frozenset({
    "NATIVE_WGC_GPU_DEVICE_LOST",
    "NATIVE_CAPTURE_HOST_PROCESS_EXITED",
    "NATIVE_CAPTURE_HOST_TRANSPORT_CLOSED",
    "NATIVE_CAPTURE_HOST_IPC_BROKEN",
})

DEFAULT_NATIVE_HOST_RELATIVE_PATH = Path(
    "native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe"
)


class NativeWgcGpuSurfaceError(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        self.code = str(code or "NATIVE_WGC_GPU_SURFACE_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}")


class NativeHostTransport(Protocol):
    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]: ...

    def close(self) -> None: ...


class SubprocessJsonLineTransport:
    """Bounded newline-delimited JSON transport for the native capture host.

    The child owns all WinRT/D3D objects. Python receives protocol records and
    opaque surface tokens only. stdout is protocol-only; stderr is drained into
    a bounded diagnostic tail so a noisy host cannot deadlock on a full pipe.
    """

    def __init__(
        self,
        command: Sequence[str | os.PathLike[str]],
        *,
        cwd: str | os.PathLike[str] | None = None,
        environment: Mapping[str, str] | None = None,
        stderr_tail_lines: int = 128,
    ) -> None:
        command_list = [str(item) for item in command]
        if not command_list:
            raise ValueError("native capture host command is required")
        self.command = tuple(command_list)
        self.cwd = str(cwd) if cwd is not None else None
        self._stderr_tail: deque[str] = deque(maxlen=max(8, int(stderr_tail_lines)))
        self._stdout_queue: queue.Queue[str | BaseException | None] = queue.Queue()
        self._lock = threading.RLock()
        self._closed = False
        self._containment: ProcessContainmentLease | None = None
        merged_environment = dict(os.environ)
        if environment:
            merged_environment.update({str(key): str(value) for key, value in environment.items()})
        try:
            self._process = subprocess.Popen(
                command_list,
                cwd=self.cwd,
                env=merged_environment,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=(subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0),
            )
            self._containment = attach_process_to_parent_lifetime(
                self._process,
                required_on_windows=True,
            )
        except ProcessContainmentError as exc:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_CONTAINMENT_FAILED",
                str(exc),
            ) from exc
        except OSError as exc:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_START_FAILED",
                f"{type(exc).__name__}: {exc}; command={command_list!r}",
            ) from exc
        self._stdout_thread = threading.Thread(
            target=self._drain_stdout,
            name="automation-studio-native-wgc-gpu-stdout",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            name="automation-studio-native-wgc-gpu-stderr",
            daemon=True,
        )
        try:
            self._stdout_thread.start()
            self._stderr_thread.start()
        except Exception:
            try:
                if self._process.poll() is None:
                    self._process.terminate()
                    self._process.wait(timeout=1.0)
            except Exception:
                try:
                    self._process.kill()
                except Exception:
                    pass
            containment = self._containment
            self._containment = None
            if containment is not None:
                containment.close()
            raise

    @property
    def stderr_tail(self) -> list[str]:
        return list(self._stderr_tail)

    @property
    def returncode(self) -> int | None:
        return self._process.poll()

    @property
    def process_id(self) -> int:
        return int(getattr(self._process, "pid", 0) or 0)

    def _drain_stdout(self) -> None:
        try:
            stream = self._process.stdout
            if stream is None:
                self._stdout_queue.put(
                    NativeWgcGpuSurfaceError("NATIVE_CAPTURE_HOST_STDOUT_MISSING", "stdout pipe unavailable")
                )
                return
            for line in stream:
                self._stdout_queue.put(line.rstrip("\r\n"))
        except BaseException as exc:  # pragma: no cover - OS pipe failure
            self._stdout_queue.put(exc)
        finally:
            self._stdout_queue.put(None)

    def _drain_stderr(self) -> None:
        try:
            stream = self._process.stderr
            if stream is None:
                return
            for line in stream:
                self._stderr_tail.append(line.rstrip("\r\n"))
        except Exception:
            return

    def _host_failure_detail(self) -> str:
        tail = " | ".join(self.stderr_tail[-12:])
        return f"returncode={self.returncode}; stderr_tail={tail or '<empty>'}"

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        timeout_s = max(0.001, float(timeout_ms) / 1000.0)
        with self._lock:
            if self._closed:
                raise NativeWgcGpuSurfaceError("NATIVE_CAPTURE_HOST_CLOSED", "transport is closed")
            if self._process.poll() is not None:
                raise NativeWgcGpuSurfaceError(
                    "NATIVE_CAPTURE_HOST_EXITED",
                    self._host_failure_detail(),
                )
            request_id = str(payload.get("request_id", "") or uuid.uuid4().hex)
            message = {str(key): value for key, value in dict(payload).items()}
            message["request_id"] = request_id
            stdin = self._process.stdin
            if stdin is None:
                raise NativeWgcGpuSurfaceError("NATIVE_CAPTURE_HOST_STDIN_MISSING", "stdin pipe unavailable")
            try:
                stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
                stdin.flush()
            except OSError as exc:
                raise NativeWgcGpuSurfaceError(
                    "NATIVE_CAPTURE_HOST_WRITE_FAILED",
                    f"{type(exc).__name__}: {exc}; {self._host_failure_detail()}",
                ) from exc

            deadline = time.monotonic() + timeout_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_TIMEOUT",
                        f"request_id={request_id}; timeout_ms={timeout_ms}; {self._host_failure_detail()}",
                    )
                try:
                    item = self._stdout_queue.get(timeout=remaining)
                except queue.Empty as exc:
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_TIMEOUT",
                        f"request_id={request_id}; timeout_ms={timeout_ms}; {self._host_failure_detail()}",
                    ) from exc
                if item is None:
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_PROTOCOL_EOF",
                        self._host_failure_detail(),
                    )
                if isinstance(item, BaseException):
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_READ_FAILED",
                        f"{type(item).__name__}: {item}; {self._host_failure_detail()}",
                    )
                if not item.strip():
                    continue
                try:
                    response = json.loads(item)
                except json.JSONDecodeError as exc:
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_PROTOCOL_INVALID_JSON",
                        f"{exc}; line={item[:500]!r}",
                    ) from exc
                if not isinstance(response, dict):
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_PROTOCOL_INVALID_RESPONSE",
                        f"expected object, got {type(response).__name__}",
                    )
                if str(response.get("request_id", "") or "") != request_id:
                    raise NativeWgcGpuSurfaceError(
                        "NATIVE_CAPTURE_HOST_PROTOCOL_CORRELATION_MISMATCH",
                        f"expected request_id={request_id}, got {response.get('request_id')!r}",
                    )
                return {str(key): value for key, value in response.items()}

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            process = self._process
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except Exception:
                pass
            if process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=2.0)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            for stream in (process.stdout, process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except Exception:
                    pass
            for thread in (self._stdout_thread, self._stderr_thread):
                if thread is threading.current_thread():
                    continue
                try:
                    thread.join(timeout=0.5)
                except Exception:
                    pass
            containment = self._containment
            self._containment = None
            if containment is not None:
                containment.close()


@dataclass(frozen=True)
class NativeWgcGpuSurfaceProfile:
    host_executable: str = str(DEFAULT_NATIVE_HOST_RELATIVE_PATH)
    host_working_directory: str = ""
    first_frame_timeout_ms: float = 5000.0
    max_frame_wait_ms: float = 500.0
    command_timeout_ms: float = 6000.0
    surface_ttl_ms: float = 1500.0
    cursor_capture: bool = False
    draw_border: bool = False
    max_host_surfaces: int = 4
    require_gpu_only: bool = True
    liveness_recovery_enabled: bool = False
    liveness_recovery_min_consecutive_idle_count: int = 3
    liveness_recovery_min_stall_ms: float = 1800.0
    liveness_recovery_max_session_restarts: int = 1
    liveness_recovery_cooldown_ms: float = 5000.0
    liveness_host_recovery_enabled: bool = False
    liveness_post_restart_probation_max_success_frames: int = 12
    liveness_post_restart_probation_ms: float = 30000.0
    liveness_host_recovery_max_rebuilds: int = 1
    liveness_host_recovery_cooldown_ms: float = 5000.0
    schema_version: str = NATIVE_WGC_GPU_PROFILE_SCHEMA

    @classmethod
    def from_settings(cls, value: Mapping[str, Any] | None) -> "NativeWgcGpuSurfaceProfile":
        data = dict(value or {})
        profile = cls(
            host_executable=str(data.get("host_executable", DEFAULT_NATIVE_HOST_RELATIVE_PATH) or DEFAULT_NATIVE_HOST_RELATIVE_PATH),
            host_working_directory=str(data.get("host_working_directory", "") or ""),
            first_frame_timeout_ms=float(data.get("first_frame_timeout_ms", 5000.0) or 5000.0),
            max_frame_wait_ms=float(data.get("max_frame_wait_ms", 500.0) or 500.0),
            command_timeout_ms=float(data.get("command_timeout_ms", 6000.0) or 6000.0),
            surface_ttl_ms=float(data.get("surface_ttl_ms", 1500.0) or 1500.0),
            cursor_capture=bool(data.get("cursor_capture", False)),
            draw_border=bool(data.get("draw_border", False)),
            max_host_surfaces=int(data.get("max_host_surfaces", 4) or 4),
            require_gpu_only=bool(data.get("require_gpu_only", True)),
            liveness_recovery_enabled=bool(data.get("liveness_recovery_enabled", False)),
            liveness_recovery_min_consecutive_idle_count=int(
                data["liveness_recovery_min_consecutive_idle_count"]
                if "liveness_recovery_min_consecutive_idle_count" in data
                else 3
            ),
            liveness_recovery_min_stall_ms=float(
                data["liveness_recovery_min_stall_ms"]
                if "liveness_recovery_min_stall_ms" in data
                else 1800.0
            ),
            liveness_recovery_max_session_restarts=int(
                data["liveness_recovery_max_session_restarts"]
                if "liveness_recovery_max_session_restarts" in data
                else 1
            ),
            liveness_recovery_cooldown_ms=float(
                data["liveness_recovery_cooldown_ms"]
                if "liveness_recovery_cooldown_ms" in data
                else 5000.0
            ),
            liveness_host_recovery_enabled=bool(
                data.get("liveness_host_recovery_enabled", False)
            ),
            liveness_post_restart_probation_max_success_frames=int(
                data["liveness_post_restart_probation_max_success_frames"]
                if "liveness_post_restart_probation_max_success_frames" in data
                else 12
            ),
            liveness_post_restart_probation_ms=float(
                data["liveness_post_restart_probation_ms"]
                if "liveness_post_restart_probation_ms" in data
                else 30000.0
            ),
            liveness_host_recovery_max_rebuilds=int(
                data["liveness_host_recovery_max_rebuilds"]
                if "liveness_host_recovery_max_rebuilds" in data
                else 1
            ),
            liveness_host_recovery_cooldown_ms=float(
                data["liveness_host_recovery_cooldown_ms"]
                if "liveness_host_recovery_cooldown_ms" in data
                else 5000.0
            ),
            schema_version=str(data.get("schema_version", NATIVE_WGC_GPU_PROFILE_SCHEMA) or NATIVE_WGC_GPU_PROFILE_SCHEMA),
        )
        profile.validate()
        return profile

    def validate(self) -> None:
        if self.schema_version != NATIVE_WGC_GPU_PROFILE_SCHEMA:
            raise ValueError(f"unsupported native WGC GPU profile schema: {self.schema_version}")
        if not str(self.host_executable or "").strip():
            raise ValueError("native WGC GPU profile requires host_executable")
        for label, value in (
            ("first_frame_timeout_ms", self.first_frame_timeout_ms),
            ("max_frame_wait_ms", self.max_frame_wait_ms),
            ("command_timeout_ms", self.command_timeout_ms),
            ("surface_ttl_ms", self.surface_ttl_ms),
        ):
            if float(value) <= 0:
                raise ValueError(f"native WGC GPU {label} must be positive")
        if int(self.max_host_surfaces) < 2 or int(self.max_host_surfaces) > 64:
            raise ValueError("native WGC GPU max_host_surfaces must be within [2, 64]")
        if int(self.liveness_recovery_min_consecutive_idle_count) < 1:
            raise ValueError("native WGC GPU liveness recovery idle count must be positive")
        if float(self.liveness_recovery_min_stall_ms) < 0:
            raise ValueError("native WGC GPU liveness recovery stall duration cannot be negative")
        if (
            int(self.liveness_recovery_max_session_restarts) < 0
            or int(self.liveness_recovery_max_session_restarts) > 32
        ):
            raise ValueError("native WGC GPU liveness recovery max restarts must be within [0, 32]")
        if float(self.liveness_recovery_cooldown_ms) < 0:
            raise ValueError("native WGC GPU liveness recovery cooldown cannot be negative")
        if int(self.liveness_post_restart_probation_max_success_frames) < 1:
            raise ValueError("native WGC GPU post-restart probation frame count must be positive")
        if float(self.liveness_post_restart_probation_ms) < 0:
            raise ValueError("native WGC GPU post-restart probation duration cannot be negative")
        if (
            int(self.liveness_host_recovery_max_rebuilds) < 0
            or int(self.liveness_host_recovery_max_rebuilds) > 8
        ):
            raise ValueError("native WGC GPU host recovery max rebuilds must be within [0, 8]")
        if float(self.liveness_host_recovery_cooldown_ms) < 0:
            raise ValueError("native WGC GPU host recovery cooldown cannot be negative")
        if self.liveness_host_recovery_enabled and not self.liveness_recovery_enabled:
            raise ValueError("native WGC GPU host recovery requires liveness_recovery_enabled=true")
        if not self.require_gpu_only:
            raise ValueError("G2 native WGC GPU provider requires require_gpu_only=true")

    def resolve_host_executable(self, *, project_root: Path | None = None) -> Path:
        candidate = Path(os.path.expandvars(os.path.expanduser(self.host_executable)))
        if not candidate.is_absolute():
            root = Path(project_root or Path.cwd())
            candidate = root / candidate
        return candidate.resolve()


class NativeWgcGpuSurfaceHostClient:
    error_type = NativeWgcGpuSurfaceError
    def __init__(self, transport: NativeHostTransport) -> None:
        self.transport = transport
        self.protocol_ready = False
        self.host_instance_id = ""
        self.host_session_id = ""
        self.backend_generation = 0
        self.device_generation = 0
        self.window_generation = 0
        self.adapter_luid = ""
        self.capabilities: dict[str, Any] = {}
        self.last_producer_accounting: dict[str, Any] = {}
        self.last_status_response: dict[str, Any] = {}
        self.last_stop_response: dict[str, Any] = {}
        self.last_shutdown_response: dict[str, Any] = {}
        self._closed = False

    @classmethod
    def from_profile(
        cls,
        profile: NativeWgcGpuSurfaceProfile,
        *,
        project_root: Path | None = None,
    ) -> "NativeWgcGpuSurfaceHostClient":
        executable = profile.resolve_host_executable(project_root=project_root)
        if not executable.is_file():
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_EXECUTABLE_MISSING",
                f"build the native host first: {executable}",
            )
        cwd = profile.host_working_directory or str(executable.parent)
        return cls(SubprocessJsonLineTransport([str(executable), "--stdio-json"], cwd=cwd))

    @staticmethod
    def _require_ok(response: Mapping[str, Any], *, command: str) -> dict[str, Any]:
        result = dict(response)
        if result.get("ok") is not True:
            raise NativeWgcGpuSurfaceError(
                str(result.get("error_code", "NATIVE_CAPTURE_HOST_COMMAND_FAILED") or "NATIVE_CAPTURE_HOST_COMMAND_FAILED"),
                f"command={command}; {result.get('error', result.get('detail', 'unknown host failure'))}",
            )
        return result

    def _observe_response(
        self,
        response: Mapping[str, Any],
        *,
        allow_accounting_snapshot: bool = False,
    ) -> dict[str, Any]:
        result = dict(response)
        host_instance_id = str(result.get("host_instance_id", "") or "")
        if host_instance_id:
            self.host_instance_id = host_instance_id
        # Detailed producer accounting is an explicit status/terminal snapshot,
        # never a next_frame or release_surface hot-response dependency.
        if allow_accounting_snapshot:
            accounting = dict(result.get("producer_accounting", {}) or {})
            session = dict(result.get("session", {}) or {})
            final_session = dict(result.get("final_session", {}) or {})
            if not accounting:
                accounting = dict(session.get("producer_accounting", {}) or {})
            if not accounting:
                accounting = dict(final_session.get("producer_accounting", {}) or {})
            if accounting:
                self.last_producer_accounting = accounting
        return result

    def hello(self, *, timeout_ms: float = 3000.0) -> dict[str, Any]:
        response = self._require_ok(
            self.transport.request(
                {"command": "hello", "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL},
                timeout_ms=timeout_ms,
            ),
            command="hello",
        )
        response = self._observe_response(response)
        if str(response.get("protocol", "") or "") != NATIVE_WGC_GPU_HOST_PROTOCOL:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_PROTOCOL_MISMATCH",
                f"expected {NATIVE_WGC_GPU_HOST_PROTOCOL}, got {response.get('protocol')!r}",
            )
        required = {
            "wgc_window": True,
            "gpu_surface": True,
            "whole_frame_cpu_readback": False,
            "opaque_surface_tokens": True,
            "producer_accounting_status_only": True,
        }
        capabilities = dict(response.get("capabilities", {}) or {})
        self.capabilities = dict(capabilities)
        for key, expected in required.items():
            if capabilities.get(key) is not expected:
                raise NativeWgcGpuSurfaceError(
                    "NATIVE_CAPTURE_HOST_CAPABILITY_MISMATCH",
                    f"capability {key!r} expected {expected!r}, got {capabilities.get(key)!r}",
                )
        self.protocol_ready = True
        return response

    def start_window(
        self,
        *,
        hwnd: int,
        profile: NativeWgcGpuSurfaceProfile,
        timeout_ms: float | None = None,
    ) -> dict[str, Any]:
        if not self.protocol_ready:
            self.hello(timeout_ms=min(profile.command_timeout_ms, 3000.0))
        response = self._require_ok(
            self.transport.request(
                {
                    "command": "start_window",
                    "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                    "hwnd": int(hwnd),
                    "cursor_capture": bool(profile.cursor_capture),
                    "draw_border": bool(profile.draw_border),
                    "surface_ttl_ms": float(profile.surface_ttl_ms),
                    "max_host_surfaces": int(profile.max_host_surfaces),
                    "require_gpu_only": True,
                },
                timeout_ms=float(timeout_ms or profile.command_timeout_ms),
            ),
            command="start_window",
        )
        response = self._observe_response(response)
        self.host_session_id = str(response.get("host_session_id", "") or "")
        self.backend_generation = int(response.get("backend_generation", 0) or 0)
        self.device_generation = int(response.get("device_generation", 0) or 0)
        self.window_generation = int(response.get("window_generation", 0) or 0)
        self.adapter_luid = str(response.get("adapter_luid", "") or "")
        if not self.host_session_id:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_SESSION_ID_MISSING",
                "start_window succeeded without host_session_id",
            )
        return response

    def next_frame(
        self,
        *,
        after_frame_id: int,
        timeout_ms: float,
        command_timeout_ms: float,
    ) -> dict[str, Any]:
        if not self.host_session_id:
            raise NativeWgcGpuSurfaceError("NATIVE_CAPTURE_HOST_SESSION_MISSING", "start_window has not completed")
        response = self._require_ok(
            self.transport.request(
                {
                    "command": "next_frame",
                    "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                    "after_frame_id": int(after_frame_id),
                    "wait_timeout_ms": float(timeout_ms),
                },
                timeout_ms=max(float(command_timeout_ms), float(timeout_ms) + 500.0),
            ),
            command="next_frame",
        )
        return self._observe_response(response)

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
                protocol=NATIVE_WGC_GPU_HOST_PROTOCOL,
                host_session_id=self.host_session_id,
                capabilities=self.capabilities,
                transport=self.transport,
                error_factory=NativeWgcGpuSurfaceError,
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

    def observe_color_regions_batch(
        self,
        *,
        surface_token: str,
        requests: Sequence[Mapping[str, Any]],
        timeout_ms: float = 3000.0,
        collect_timing: bool = False,
    ) -> list[dict[str, Any]]:
        return request_native_gpu_color_observations_batch(
            NativeGpuObserverDispatchContext(
                protocol=NATIVE_WGC_GPU_HOST_PROTOCOL,
                host_session_id=self.host_session_id,
                capabilities=self.capabilities,
                transport=self.transport,
                error_factory=NativeWgcGpuSurfaceError,
                require_ok=lambda response: self._require_ok(
                    response, command="observe_color_regions_batch"
                ),
            ),
            surface_token=surface_token,
            requests=[dict(item) for item in requests],
            timeout_ms=timeout_ms,
            collect_timing=collect_timing,
        )

    def release_surface(self, surface_token: str, *, timeout_ms: float = 1000.0) -> dict[str, Any]:
        token = str(surface_token or "")
        if not token or not self.host_session_id or self._closed:
            return {"ok": True, "released": False, "reason": "no_active_surface"}
        response = self._require_ok(
            self.transport.request(
                {
                    "command": "release_surface",
                    "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                    "surface_token": token,
                },
                timeout_ms=timeout_ms,
            ),
            command="release_surface",
        )
        return self._observe_response(response)

    def status(self, *, timeout_ms: float = 1000.0) -> dict[str, Any]:
        response = self._require_ok(
            self.transport.request(
                {
                    "command": "status",
                    "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                    "host_session_id": self.host_session_id,
                },
                timeout_ms=timeout_ms,
            ),
            command="status",
        )
        self.last_status_response = self._observe_response(
            response, allow_accounting_snapshot=True
        )
        return dict(self.last_status_response)

    def close(self, *, timeout_ms: float = 1500.0) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.host_session_id:
                try:
                    response = self.transport.request(
                        {
                            "command": "stop_session",
                            "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                            "host_session_id": self.host_session_id,
                        },
                        timeout_ms=timeout_ms,
                    )
                    self.last_stop_response = self._observe_response(
                        self._require_ok(response, command="stop_session"),
                        allow_accounting_snapshot=True,
                    )
                except Exception as exc:
                    self.last_stop_response = {
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            try:
                response = self.transport.request(
                    {"command": "shutdown", "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL},
                    timeout_ms=timeout_ms,
                )
                self.last_shutdown_response = self._observe_response(
                    self._require_ok(response, command="shutdown")
                )
            except Exception as exc:
                self.last_shutdown_response = {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
        finally:
            self.transport.close()


@dataclass
class NativeWgcGpuSurfaceProvider:
    profile: NativeWgcGpuSurfaceProfile
    window_hwnd: int
    window_title: str = ""
    client: NativeWgcGpuSurfaceHostClient | None = None
    client_factory: Callable[[], NativeWgcGpuSurfaceHostClient] | None = None
    project_root: Path | None = None
    provider_id: str = NATIVE_WGC_GPU_PROVIDER_ID
    worker_safe: bool = True
    _capture_stage_diagnostics_enabled: bool = False
    _started: bool = False
    _closed: bool = False
    _returned_count: int = 0
    _last_host_frame_id: int = 0
    _last_surface_token: str = ""
    _released_surface_count: int = 0
    _host_status: dict[str, Any] = field(default_factory=dict)
    _last_error: str = ""
    _transient_idle_count: int = 0
    _healthy_static_idle_preserved_count: int = 0
    _last_transient_idle_reason: str = ""
    _capture_wait_ms_samples: deque[float] = field(default_factory=lambda: deque(maxlen=CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE))
    _capture_idle_wait_ms_samples: deque[float] = field(default_factory=lambda: deque(maxlen=CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE))
    _capture_wait_sample_total: int = 0
    _capture_idle_wait_sample_total: int = 0
    _consecutive_transient_idle_count: int = 0
    _max_consecutive_transient_idle_count: int = 0
    _current_idle_streak_started_monotonic: float = 0.0
    _longest_idle_streak_ms: float = 0.0
    _last_success_monotonic: float = 0.0
    _last_idle_monotonic: float = 0.0
    _session_restart_attempt_count: int = 0
    _session_restart_count: int = 0
    _session_restart_failure_count: int = 0
    _post_restart_first_frame_failure_count: int = 0
    _last_session_restart_monotonic: float = 0.0
    _last_session_restart_reason: str = ""
    _last_session_restart_error: str = ""
    _provider_generation_epoch: int = 0
    _session_restart_history: list[dict[str, Any]] = field(default_factory=list)
    _session_restart_completed_monotonic: float = 0.0
    _session_restart_probation_generation_epoch: int = 0
    _post_restart_success_frame_count: int = 0
    _post_restart_first_frame_latency_ms: float | None = None
    _post_restart_restall_count: int = 0
    _last_post_restart_restall_elapsed_ms: float | None = None
    _last_post_restart_restall_after_success_frames: int = 0
    _last_post_restart_restall_host_frame_id: int = 0
    _host_rebuild_attempt_count: int = 0
    _host_rebuild_count: int = 0
    _host_rebuild_failure_count: int = 0
    _post_host_rebuild_first_frame_failure_count: int = 0
    _last_host_rebuild_monotonic: float = 0.0
    _last_host_rebuild_reason: str = ""
    _last_host_rebuild_error: str = ""
    _host_rebuild_history: list[dict[str, Any]] = field(default_factory=list)
    _gpu_observer_dispatch_count: int = 0
    _gpu_observer_result_readback_bytes: int = 0
    _last_gpu_observation: dict[str, Any] = field(default_factory=dict)

    _host_frame_history: list[int] = field(default_factory=list)
    _known_token_owners: dict[str, dict[str, Any]] = field(default_factory=dict)
    _known_token_clients: dict[str, NativeWgcGpuSurfaceHostClient] = field(
        default_factory=dict,
        repr=False,
    )
    _last_surface_release: dict[str, Any] = field(default_factory=dict)
    _release_failure_count: int = 0
    _release_unknown_owner_count: int = 0
    _release_wrong_owner_count: int = 0
    _late_release_count: int = 0
    _terminal_surface_release_count: int = 0
    _idempotent_surface_release_count: int = 0
    _final_status_response: dict[str, Any] = field(default_factory=dict)
    _final_stop_response: dict[str, Any] = field(default_factory=dict)
    _final_shutdown_response: dict[str, Any] = field(default_factory=dict)

    def set_capture_diagnostics_enabled(self, enabled: bool) -> None:
        """Enable opt-in detailed capture timing for external diagnostics.

        The canonical product path leaves this disabled. Liveness still uses
        the current wait duration, but no rolling timing histories or per-frame
        timing payloads are retained unless an external diagnostic consumer is
        explicitly attached.
        """

        self._capture_stage_diagnostics_enabled = bool(enabled)
        if not self._capture_stage_diagnostics_enabled:
            self._capture_wait_ms_samples.clear()
            self._capture_idle_wait_ms_samples.clear()

    def __post_init__(self) -> None:
        self.profile.validate()
        if int(self.window_hwnd) <= 0:
            raise ValueError("native WGC GPU provider requires a positive HWND")

    def _new_host_client(self) -> NativeWgcGpuSurfaceHostClient:
        if self.client_factory is not None:
            client = self.client_factory()
            if not isinstance(client, NativeWgcGpuSurfaceHostClient):
                raise TypeError("native WGC GPU client_factory must return NativeWgcGpuSurfaceHostClient")
            return client
        if not sys.platform.startswith("win"):
            raise NativeWgcGpuSurfaceError(
                "NATIVE_WGC_GPU_REQUIRES_WINDOWS",
                "real native WGC GPU capture is Windows-only",
            )
        return NativeWgcGpuSurfaceHostClient.from_profile(
            self.profile,
            project_root=self.project_root,
        )

    @staticmethod
    def _client_process_id(client: NativeWgcGpuSurfaceHostClient | None) -> int:
        transport = getattr(client, "transport", None)
        return int(getattr(transport, "process_id", 0) or 0)

    @staticmethod
    def _client_identity(client: NativeWgcGpuSurfaceHostClient | None) -> dict[str, Any]:
        if client is None:
            return {
                "client_object_id": 0,
                "host_instance_id": "",
                "host_session_id": "",
                "host_process_id": 0,
            }
        return {
            "client_object_id": id(client),
            "host_instance_id": str(getattr(client, "host_instance_id", "") or ""),
            "host_session_id": str(getattr(client, "host_session_id", "") or ""),
            "host_process_id": NativeWgcGpuSurfaceProvider._client_process_id(client),
        }

    def _register_surface_owner(
        self,
        token: str,
        client: NativeWgcGpuSurfaceHostClient,
        *,
        host_session_id: str,
    ) -> None:
        self._known_token_owners[str(token)] = {
            **self._client_identity(client),
            "host_session_id": str(host_session_id or client.host_session_id or ""),
            "provider_generation_epoch": int(self._provider_generation_epoch),
            "registered_host_frame_id": int(self._last_host_frame_id),
        }
        self._known_token_clients[str(token)] = client

    def _release_surface_with_observability(
        self,
        token: str,
        client: NativeWgcGpuSurfaceHostClient,
        *,
        reason: str,
    ) -> dict[str, Any]:
        token = str(token or "")
        owner = dict(self._known_token_owners.get(token, {}) or {})
        actual = self._client_identity(client)
        unknown_owner = not bool(owner)
        wrong_owner = bool(owner) and (
            str(owner.get("host_instance_id", "")) != str(actual.get("host_instance_id", ""))
            or str(owner.get("host_session_id", "")) != str(actual.get("host_session_id", ""))
            or int(owner.get("client_object_id", 0) or 0) != int(actual.get("client_object_id", 0) or 0)
        )
        late_release = bool(owner) and int(owner.get("provider_generation_epoch", 0) or 0) < int(
            self._provider_generation_epoch
        )
        if unknown_owner:
            self._release_unknown_owner_count += 1
        if wrong_owner:
            self._release_wrong_owner_count += 1
        if late_release:
            self._late_release_count += 1
        record = {
            "reason": str(reason),
            "surface_token": token,
            "owner": owner,
            "actual_client": actual,
            "unknown_owner": unknown_owner,
            "wrong_owner": wrong_owner,
            "late_release": late_release,
            "provider_generation_epoch": int(self._provider_generation_epoch),
        }
        if wrong_owner:
            record.update(
                {
                    "released": False,
                    "terminal": False,
                    "response_reason": "surface_owner_mismatch",
                }
            )
            self._last_surface_release = dict(record)
            raise NativeWgcGpuSurfaceError(
                "NATIVE_WGC_GPU_SURFACE_OWNER_MISMATCH",
                "release must be routed to the exact owner client/session",
            )
        try:
            response = dict(client.release_surface(token) or {})
            released = response.get("released") is True
            terminal = bool(response.get("terminal", released))
            response.setdefault("terminal", terminal)
            response.setdefault("ok", terminal)
            record["released"] = released
            record["terminal"] = terminal
            record["response_reason"] = str(response.get("reason", "") or "")
            if terminal:
                self._terminal_surface_release_count += 1
                if not released:
                    self._idempotent_surface_release_count += 1
                self._known_token_owners.pop(token, None)
                self._known_token_clients.pop(token, None)
                if token == self._last_surface_token:
                    self._last_surface_token = ""
            if released:
                self._released_surface_count += 1
            return response
        except Exception as exc:
            self._release_failure_count += 1
            record["released"] = False
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._last_surface_release = dict(record)

    def release_frame_resource(self, frame: Any, reason: str) -> dict[str, Any]:
        surface = getattr(frame, "gpu_surface", None)
        if surface is None:
            return {
                "ok": True,
                "terminal": True,
                "released": False,
                "reason": "frame_has_no_native_gpu_surface",
            }
        token = str(getattr(surface, "surface_token", "") or "")
        descriptor_session_id = str(
            getattr(surface, "native_host_session_id", "") or ""
        )
        owner = dict(self._known_token_owners.get(token, {}) or {})
        owner_client = self._known_token_clients.get(token)
        if not token:
            return {
                "ok": False,
                "terminal": False,
                "released": False,
                "reason": "native_surface_token_missing",
            }
        if not owner or owner_client is None:
            self._release_unknown_owner_count += 1
            return {
                "ok": False,
                "terminal": False,
                "released": False,
                "reason": "native_surface_owner_unknown",
                "surface_token": token,
            }
        owner_session_id = str(owner.get("host_session_id", "") or "")
        if descriptor_session_id != owner_session_id:
            self._release_wrong_owner_count += 1
            return {
                "ok": False,
                "terminal": False,
                "released": False,
                "reason": "native_surface_descriptor_session_mismatch",
                "surface_token": token,
                "descriptor_session_id": descriptor_session_id,
                "owner_session_id": owner_session_id,
            }
        response = self._release_surface_with_observability(
            token,
            owner_client,
            reason=f"framelease:{str(reason or 'consumer_released')}",
        )
        return {
            **dict(response),
            "surface_token": token,
            "release_contract": "framelease_bound_idempotent_native_surface_release_v0_1",
        }

    def _ownership_swap_snapshot(self) -> dict[str, Any]:
        last_owner = dict(self._known_token_owners.get(self._last_surface_token, {}) or {})
        return {
            "known_outstanding_token_count": len(self._known_token_owners),
            "last_surface_token_present": bool(self._last_surface_token),
            "last_surface_owner": last_owner,
        }

    def _ensure_started(self) -> None:
        if self._closed:
            raise RuntimeError("native WGC GPU provider is closed")
        if self._started:
            return
        if self.client is None:
            self.client = self._new_host_client()
        self._host_status = self.client.start_window(
            hwnd=int(self.window_hwnd),
            profile=self.profile,
        )
        self._started = True

    @staticmethod
    def _positive_int(value: Any, *, label: str) -> int:
        result = int(value or 0)
        if result <= 0:
            raise NativeWgcGpuSurfaceError("NATIVE_CAPTURE_HOST_FRAME_INVALID", f"{label} must be positive")
        return result

    def _idle_streak_ms(self, *, now: float | None = None) -> float:
        if self._current_idle_streak_started_monotonic <= 0.0:
            return 0.0
        return max(
            0.0,
            (float(now if now is not None else time.monotonic()) - self._current_idle_streak_started_monotonic)
            * 1000.0,
        )

    def _liveness_restart_due(
        self,
        *,
        idle_streak_ms: float,
        now: float,
        hard_fault_code: str = "",
    ) -> bool:
        profile = self.profile
        if not profile.liveness_recovery_enabled:
            return False
        hard_fault = bool(str(hard_fault_code or ""))
        if not hard_fault:
            if self._consecutive_transient_idle_count < int(
                profile.liveness_recovery_min_consecutive_idle_count
            ):
                return False
            if float(idle_streak_ms) < float(profile.liveness_recovery_min_stall_ms):
                return False
        if self._session_restart_attempt_count >= int(
            profile.liveness_recovery_max_session_restarts
        ):
            return False
        if (
            self._last_session_restart_monotonic > 0.0
            and (float(now) - self._last_session_restart_monotonic) * 1000.0
            < float(profile.liveness_recovery_cooldown_ms)
        ):
            return False
        return True

    def _restart_stalled_session_without_status_poll(
        self,
        *,
        idle_streak_ms: float,
        now: float,
        hard_fault_code: str = "",
    ) -> bool:
        """Restart only the bound WGC session from already-observed idle facts.

        This method deliberately performs no ``status`` IPC, no background
        sampling and no extra frame request before the bounded restart.  The
        only authority is the authored profile plus the consecutive timeout
        history produced by normal ``next_frame`` calls.
        """

        assert self.client is not None
        if not self._liveness_restart_due(
            idle_streak_ms=idle_streak_ms,
            now=now,
            hard_fault_code=hard_fault_code,
        ):
            return False

        before_session_id = str(self.client.host_session_id or "")
        before_host_frame_id = int(self._last_host_frame_id)
        before_surface_token_present = bool(self._last_surface_token)
        before_ownership = self._ownership_swap_snapshot()
        self._session_restart_attempt_count += 1
        # Cooldown governs attempts, not only successful restarts.  Otherwise
        # a failed start_window could be retried on every subsequent timeout.
        self._last_session_restart_monotonic = float(now)
        self._last_session_restart_reason = (
            f"bounded_hard_fault_session_restart:{hard_fault_code}"
            if hard_fault_code
            else "bounded_consecutive_frame_timeout_session_restart"
        )
        try:
            if self._last_surface_token:
                try:
                    self._release_surface_with_observability(
                        self._last_surface_token,
                        self.client,
                        reason="before_session_restart",
                    )
                except Exception:
                    # Surface TTL remains the bounded cleanup backstop.  A
                    # failed best-effort release must not block liveness repair.
                    pass

            response = self.client.start_window(
                hwnd=int(self.window_hwnd),
                profile=self.profile,
                timeout_ms=self.profile.command_timeout_ms,
            )
            self._session_restart_count += 1
            self._provider_generation_epoch += 1
            self._last_session_restart_error = ""
            self._session_restart_completed_monotonic = time.monotonic()
            self._session_restart_probation_generation_epoch = int(
                self._provider_generation_epoch
            )
            self._post_restart_success_frame_count = 0
            self._post_restart_first_frame_latency_ms = None
            self._last_host_frame_id = 0
            self._last_surface_token = ""
            self._host_status = dict(response)
            self._session_restart_history.append(
                {
                    "restart_index": int(self._session_restart_count),
                    "reason": self._last_session_restart_reason,
                    "idle_count": int(self._consecutive_transient_idle_count),
                    "idle_streak_ms": float(idle_streak_ms),
                    "before_host_session_id": before_session_id,
                    "after_host_session_id": str(self.client.host_session_id or ""),
                    "before_host_frame_id": before_host_frame_id,
                    "before_surface_token_present": before_surface_token_present,
                    **before_ownership,
                    "provider_generation_epoch": int(self._provider_generation_epoch),
                    "backend_generation": int(response.get("backend_generation", 0) or 0),
                    "device_generation": int(response.get("device_generation", 0) or 0),
                    "window_generation": int(response.get("window_generation", 0) or 0),
                }
            )
            del self._session_restart_history[:-8]
            return True
        except Exception as restart_exc:
            self._session_restart_failure_count += 1
            self._last_session_restart_error = (
                f"{type(restart_exc).__name__}: {restart_exc}"
            )
            self._last_error = f"liveness_recovery:{self._last_session_restart_error}"
            return False

    def _post_restart_probation_state(self, *, now: float) -> dict[str, Any]:
        if (
            self._session_restart_probation_generation_epoch <= 0
            or self._session_restart_completed_monotonic <= 0.0
            or self._provider_generation_epoch != self._session_restart_probation_generation_epoch
        ):
            return {
                "active": False,
                "elapsed_ms": None,
                "success_frame_count": int(self._post_restart_success_frame_count),
                "within_frame_budget": False,
                "within_time_budget": False,
            }
        elapsed_ms = max(
            0.0,
            (float(now) - self._session_restart_completed_monotonic) * 1000.0,
        )
        within_frame_budget = self._post_restart_success_frame_count <= int(
            self.profile.liveness_post_restart_probation_max_success_frames
        )
        probation_ms = float(self.profile.liveness_post_restart_probation_ms)
        # A zero-duration probation disables the time branch.  This must not
        # depend on whether the platform's monotonic clock advances between
        # two adjacent capture calls (Windows can expose a coarse tick here).
        within_time_budget = bool(
            probation_ms > 0.0 and elapsed_ms < probation_ms
        )
        return {
            "active": bool(within_frame_budget or within_time_budget),
            "elapsed_ms": elapsed_ms,
            "success_frame_count": int(self._post_restart_success_frame_count),
            "within_frame_budget": bool(within_frame_budget),
            "within_time_budget": bool(within_time_budget),
        }

    def _host_rebuild_due(
        self,
        *,
        idle_streak_ms: float,
        now: float,
        hard_fault_code: str = "",
    ) -> bool:
        profile = self.profile
        if not profile.liveness_host_recovery_enabled:
            return False
        hard_fault = bool(str(hard_fault_code or ""))
        if not hard_fault:
            if self._session_restart_count <= 0:
                return False
            if self._session_restart_attempt_count < int(
                profile.liveness_recovery_max_session_restarts
            ):
                return False
            if self._consecutive_transient_idle_count < int(
                profile.liveness_recovery_min_consecutive_idle_count
            ):
                return False
            if float(idle_streak_ms) < float(profile.liveness_recovery_min_stall_ms):
                return False
        if self._host_rebuild_attempt_count >= int(
            profile.liveness_host_recovery_max_rebuilds
        ):
            return False
        if (
            self._last_host_rebuild_monotonic > 0.0
            and (float(now) - self._last_host_rebuild_monotonic) * 1000.0
            < float(profile.liveness_host_recovery_cooldown_ms)
        ):
            return False
        if hard_fault:
            return True
        probation = self._post_restart_probation_state(now=now)
        return bool(probation["active"] and probation["success_frame_count"] > 0)

    def _rebuild_stalled_host_without_status_poll(
        self,
        *,
        idle_streak_ms: float,
        now: float,
        hard_fault_code: str = "",
    ) -> bool:
        """Replace the capture-host process after a probationary session re-stall.

        The decision uses only authored bounds plus timeout/success facts already
        observed by normal capture calls.  It performs no status IPC and remains
        single-shot/bounded by the Saved Blueprint profile.
        """

        if not self._host_rebuild_due(
            idle_streak_ms=idle_streak_ms,
            now=now,
            hard_fault_code=hard_fault_code,
        ):
            return False
        old_client = self.client
        if old_client is None:
            return False
        probation = self._post_restart_probation_state(now=now)
        before_session_id = str(old_client.host_session_id or "")
        before_process_id = self._client_process_id(old_client)
        before_host_frame_id = int(self._last_host_frame_id)
        before_surface_token_present = bool(self._last_surface_token)
        before_ownership = self._ownership_swap_snapshot()
        self._host_rebuild_attempt_count += 1
        self._last_host_rebuild_monotonic = float(now)
        self._last_host_rebuild_reason = (
            f"bounded_hard_fault_capture_host_rebuild:{hard_fault_code}"
            if hard_fault_code
            else "bounded_post_restart_probation_capture_host_rebuild"
        )
        self._post_restart_restall_count += 1
        self._last_post_restart_restall_elapsed_ms = probation["elapsed_ms"]
        self._last_post_restart_restall_after_success_frames = int(
            probation["success_frame_count"]
        )
        self._last_post_restart_restall_host_frame_id = before_host_frame_id
        close_error = ""
        new_client: NativeWgcGpuSurfaceHostClient | None = None
        try:
            if self._last_surface_token:
                try:
                    self._release_surface_with_observability(
                        self._last_surface_token,
                        old_client,
                        reason="before_host_rebuild",
                    )
                except Exception:
                    pass
            try:
                old_client.close(timeout_ms=min(1500.0, self.profile.command_timeout_ms))
            except Exception as close_exc:
                close_error = f"{type(close_exc).__name__}: {close_exc}"
            self.client = None
            new_client = self._new_host_client()
            response = new_client.start_window(
                hwnd=int(self.window_hwnd),
                profile=self.profile,
                timeout_ms=self.profile.command_timeout_ms,
            )
            self.client = new_client
            self._host_rebuild_count += 1
            self._provider_generation_epoch += 1
            self._last_host_rebuild_error = ""
            self._last_host_frame_id = 0
            self._last_surface_token = ""
            self._host_status = dict(response)
            self._session_restart_probation_generation_epoch = 0
            self._host_rebuild_history.append(
                {
                    "rebuild_index": int(self._host_rebuild_count),
                    "reason": self._last_host_rebuild_reason,
                    "idle_count": int(self._consecutive_transient_idle_count),
                    "idle_streak_ms": float(idle_streak_ms),
                    "post_restart_elapsed_ms": probation["elapsed_ms"],
                    "post_restart_success_frame_count": int(
                        probation["success_frame_count"]
                    ),
                    "before_host_process_id": before_process_id,
                    "after_host_process_id": self._client_process_id(new_client),
                    "before_host_session_id": before_session_id,
                    "after_host_session_id": str(new_client.host_session_id or ""),
                    "before_host_frame_id": before_host_frame_id,
                    "before_surface_token_present": before_surface_token_present,
                    **before_ownership,
                    "old_host_close_error": close_error,
                    "provider_generation_epoch": int(self._provider_generation_epoch),
                    "backend_generation": int(response.get("backend_generation", 0) or 0),
                    "device_generation": int(response.get("device_generation", 0) or 0),
                    "window_generation": int(response.get("window_generation", 0) or 0),
                }
            )
            del self._host_rebuild_history[:-8]
            return True
        except Exception as rebuild_exc:
            if new_client is not None:
                try:
                    new_client.close(timeout_ms=min(1500.0, self.profile.command_timeout_ms))
                except Exception:
                    pass
            if self.client is None:
                self.client = old_client
            self._host_rebuild_failure_count += 1
            self._last_host_rebuild_error = (
                f"{type(rebuild_exc).__name__}: {rebuild_exc}"
            )
            self._last_error = f"host_liveness_recovery:{self._last_host_rebuild_error}"
            return False

    @observe_background_work('native_wgc_gpu_surface.NativeWgcGpuSurfaceProvider.capture_frame', counter='capture_calls')
    @interaction_diagnostics.observe_capture
    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        if region not in (None, (), []):
            raise ValueError("native WGC GPU provider owns full-window capture; runtime ROI override is forbidden")
        self._ensure_started()
        assert self.client is not None
        wait_timeout_ms = (
            self.profile.first_frame_timeout_ms
            if self._returned_count <= 0
            else self.profile.max_frame_wait_ms
        )
        started = time.perf_counter()
        try:
            result = self.client.next_frame(
                after_frame_id=self._last_host_frame_id,
                timeout_ms=wait_timeout_ms,
                command_timeout_ms=self.profile.command_timeout_ms,
            )
        except NativeWgcGpuSurfaceError as exc:
            capture_wait_ms = (time.perf_counter() - started) * 1000.0
            if exc.code == "NATIVE_WGC_GPU_FRAME_TIMEOUT" and self._returned_count > 0:
                idle_now = time.monotonic()
                self._transient_idle_count += 1
                self._consecutive_transient_idle_count += 1
                self._max_consecutive_transient_idle_count = max(
                    self._max_consecutive_transient_idle_count,
                    self._consecutive_transient_idle_count,
                )
                if self._current_idle_streak_started_monotonic <= 0.0:
                    self._current_idle_streak_started_monotonic = (
                        idle_now - capture_wait_ms / 1000.0
                    )
                self._last_idle_monotonic = idle_now
                self._last_transient_idle_reason = exc.code
                if self._capture_stage_diagnostics_enabled:
                    self._capture_idle_wait_ms_samples.append(capture_wait_ms)
                    self._capture_idle_wait_sample_total += 1
                idle_streak_ms = self._idle_streak_ms(now=idle_now)
                self._longest_idle_streak_ms = max(
                    self._longest_idle_streak_ms,
                    idle_streak_ms,
                )
                # WGC is content-driven: a healthy, unchanged window may emit
                # no new frame for an arbitrary duration. NO_NEW_FRAME is idle
                # evidence, never session/host failure authority.
                self._healthy_static_idle_preserved_count += 1
                raise CaptureProviderTransientIdle(
                    "capture_provider_no_new_frame",
                    exc.detail,
                    provider_id=self.provider_id,
                    wait_timeout_ms=wait_timeout_ms,
                ) from exc

            recovery_kind = ""
            recovery_now = time.monotonic()
            if exc.code in NATIVE_WGC_SESSION_RECOVERABLE_ERROR_CODES:
                if self._restart_stalled_session_without_status_poll(
                    idle_streak_ms=0.0,
                    now=recovery_now,
                    hard_fault_code=exc.code,
                ):
                    recovery_kind = "session_restart"
            elif exc.code in NATIVE_WGC_HOST_RECOVERABLE_ERROR_CODES:
                if self._rebuild_stalled_host_without_status_poll(
                    idle_streak_ms=0.0,
                    now=recovery_now,
                    hard_fault_code=exc.code,
                ):
                    recovery_kind = "host_rebuild"

            if not recovery_kind:
                self._last_error = f"{type(exc).__name__}: {exc}"
                raise

            try:
                assert self.client is not None
                first_frame_started = time.monotonic()
                result = self.client.next_frame(
                    after_frame_id=0,
                    timeout_ms=self.profile.first_frame_timeout_ms,
                    command_timeout_ms=self.profile.command_timeout_ms,
                )
                first_frame_latency_ms = max(
                    0.0,
                    (time.monotonic() - first_frame_started) * 1000.0,
                )
                if recovery_kind == "session_restart":
                    self._post_restart_first_frame_latency_ms = max(
                        first_frame_latency_ms,
                        (time.monotonic() - self._session_restart_completed_monotonic)
                        * 1000.0,
                    )
                capture_wait_ms = (time.perf_counter() - started) * 1000.0
                self._last_error = ""
            except Exception as recovery_frame_exc:
                if recovery_kind == "session_restart":
                    self._post_restart_first_frame_failure_count += 1
                    self._last_session_restart_error = (
                        "post_restart_first_frame:"
                        f"{type(recovery_frame_exc).__name__}: {recovery_frame_exc}"
                    )
                    self._last_error = self._last_session_restart_error
                    reason = "capture_provider_restarted_waiting_for_first_frame"
                else:
                    self._post_host_rebuild_first_frame_failure_count += 1
                    self._last_host_rebuild_error = (
                        "post_host_rebuild_first_frame:"
                        f"{type(recovery_frame_exc).__name__}: {recovery_frame_exc}"
                    )
                    self._last_error = self._last_host_rebuild_error
                    reason = "capture_provider_host_rebuilt_waiting_for_first_frame"
                raise CaptureProviderTransientIdle(
                    reason,
                    str(recovery_frame_exc),
                    provider_id=self.provider_id,
                    wait_timeout_ms=self.profile.first_frame_timeout_ms,
                ) from recovery_frame_exc
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            raise
        capture_wait_ms = (time.perf_counter() - started) * 1000.0
        if self._capture_stage_diagnostics_enabled:
            self._capture_wait_ms_samples.append(capture_wait_ms)
            self._capture_wait_sample_total += 1
        success_now = time.monotonic()
        if self._current_idle_streak_started_monotonic > 0.0:
            self._longest_idle_streak_ms = max(
                self._longest_idle_streak_ms,
                self._idle_streak_ms(now=success_now),
            )
        self._consecutive_transient_idle_count = 0
        self._current_idle_streak_started_monotonic = 0.0
        self._last_success_monotonic = success_now

        host_frame_id = self._positive_int(result.get("frame_id"), label="frame_id")
        if (
            self._session_restart_probation_generation_epoch > 0
            and self._provider_generation_epoch
            == self._session_restart_probation_generation_epoch
        ):
            self._post_restart_success_frame_count += 1
        width = self._positive_int(result.get("width"), label="width")
        height = self._positive_int(result.get("height"), label="height")
        surface_token = str(result.get("surface_token", "") or "")
        sync_token = str(result.get("sync_token", "") or "")
        host_session_id = str(result.get("host_session_id", self.client.host_session_id) or self.client.host_session_id)
        adapter_luid = str(result.get("adapter_luid", self.client.adapter_luid) or self.client.adapter_luid)
        pixel_format = str(result.get("pixel_format", NATIVE_WGC_GPU_PIXEL_FORMAT) or NATIVE_WGC_GPU_PIXEL_FORMAT)
        coordinate_space = str(result.get("coordinate_space", "window_client") or "window_client")
        if not surface_token or not sync_token or not host_session_id or not adapter_luid:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_FRAME_INVALID",
                "frame requires surface_token, sync_token, host_session_id and adapter_luid",
            )
        if pixel_format != NATIVE_WGC_GPU_PIXEL_FORMAT:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_PIXEL_FORMAT_UNSUPPORTED",
                f"expected {NATIVE_WGC_GPU_PIXEL_FORMAT}, got {pixel_format}",
            )
        if bool(result.get("cpu_payload_present", False)):
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_CPU_READBACK_FORBIDDEN",
                "G2 provider requires GPU-only frames",
            )
        if result.get("whole_frame_cpu_readback") is not False:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_CAPTURE_HOST_CPU_READBACK_UNPROVEN",
                "host must explicitly report whole_frame_cpu_readback=false",
            )

        now = time.monotonic()
        remaining_ttl_ms = max(1.0, float(result.get("remaining_ttl_ms", self.profile.surface_ttl_ms) or self.profile.surface_ttl_ms))
        captured_at = float(result["captured_at_monotonic"])
        host_backend_generation = int(
            result.get("backend_generation", self.client.backend_generation)
            or self.client.backend_generation
        )
        host_source_generation = int(result.get("source_generation", 1) or 1)
        host_device_generation = int(
            result.get("device_generation", self.client.device_generation)
            or self.client.device_generation
        )
        host_window_generation = int(
            result.get("window_generation", self.client.window_generation)
            or self.client.window_generation
        )
        backend_generation = host_backend_generation + self._provider_generation_epoch
        source_generation = host_source_generation + self._provider_generation_epoch
        device_generation = host_device_generation
        window_generation = host_window_generation + self._provider_generation_epoch
        surface = GpuSurfaceDescriptor(
            surface_token=surface_token,
            native_host_session_id=host_session_id,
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
            capture_region=(0, 0, width, height),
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
        self._host_frame_history.append(host_frame_id)
        del self._host_frame_history[:-512]
        self._register_surface_owner(
            surface_token,
            self.client,
            host_session_id=host_session_id,
        )
        if previous_token and previous_token != surface_token:
            try:
                self._release_surface_with_observability(
                    previous_token,
                    self.client,
                    reason="next_frame_replaces_previous",
                )
            except Exception:
                # Host TTL and bounded latest-only storage remain the terminal
                # cleanup backstop. A release diagnostic failure must not make
                # the current fresh surface disappear.
                pass

        metadata = {
            "contract": NATIVE_WGC_GPU_CAPTURE_CONTRACT,
            "host_protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
            "host_frame_id": host_frame_id,
            "captured_at_monotonic": captured_at,
            "backend_generation": backend_generation,
            "source_generation": source_generation,
            "device_generation": device_generation,
            "window_generation": window_generation,
            "host_backend_generation": host_backend_generation,
            "host_source_generation": host_source_generation,
            "host_device_generation": host_device_generation,
            "host_window_generation": host_window_generation,
            "provider_generation_epoch": self._provider_generation_epoch,
            "adapter_luid": adapter_luid,
            "native_gpu_surface": True,
            "gpu_only": True,
            "cpu_payload_present": False,
            "whole_frame_cpu_readback": False,
            "gpu_to_gpu_copy_only": bool(result.get("gpu_to_gpu_copy_only", True)),
            "opaque_surface_token_only": True,
            "python_owns_gpu_resource": False,
            "native_pointer_exposed": False,
            "capture_stage_diagnostics_enabled": self._capture_stage_diagnostics_enabled,
        }
        if self._capture_stage_diagnostics_enabled:
            metadata["capture_stage_timing_ms"] = {
                "native_host_wait_ms": capture_wait_ms,
                "native_frame_arrived_to_publish_ms": float(
                    result.get("frame_arrived_to_publish_ms", 0.0) or 0.0
                ),
                "gpu_copy_ms": float(result.get("gpu_copy_submit_ms", 0.0) or 0.0),
                "cpu_readback_ms": 0.0,
                "rgb_export_ms": 0.0,
            }

        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format=pixel_format,
            data=b"",
            bytes_per_line=0,
            frame_id=int(frame_id),
            timestamp=str(result.get("captured_at_utc", "") or ""),
            source=NATIVE_WGC_GPU_CAPTURE_CONTRACT,
            provider_id=self.provider_id,
            coordinate_space=coordinate_space,
            region=(0, 0, width, height),
            metadata=metadata,
            gpu_surface=surface,
            captured_at_monotonic=captured_at,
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
            raise NativeWgcGpuSurfaceError(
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

    def observe_gpu_color_batch(
        self,
        frame: Any,
        profile_regions: Sequence[tuple[Any, tuple[int, int, int, int] | None]],
        *,
        collect_timing: bool = False,
    ) -> list[dict[str, Any]]:
        if self._closed or self.client is None:
            raise NativeWgcGpuSurfaceError(
                "NATIVE_GPU_OBSERVER_RUNTIME_UNAVAILABLE",
                "native capture provider is closed",
            )
        results = dispatch_provider_gpu_color_batch(
            client=self.client,
            frame=frame,
            profile_regions=list(profile_regions),
            current_surface_token=self._last_surface_token,
            current_host_frame_id=self._last_host_frame_id,
            command_timeout_ms=self.profile.command_timeout_ms,
            collect_timing=collect_timing,
        )
        for (profile, native_region), result in zip(profile_regions, results):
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
                "observer_contract": str(result.get("contract", NATIVE_GPU_COLOR_OBSERVER_CONTRACT) or NATIVE_GPU_COLOR_OBSERVER_CONTRACT),
                "batch_observer_count": int(result.get("batch_observer_count", len(results)) or len(results)),
                "batch_round_count": int(result.get("batch_round_count", 0) or 0),
            }
        return results

    def close(self, reason: str = "native_wgc_gpu_surface_provider_complete") -> None:
        if self._closed:
            return
        self._closed = True
        client = self.client
        if client is None:
            return
        if self._last_surface_token:
            try:
                self._release_surface_with_observability(
                    self._last_surface_token,
                    client,
                    reason="provider_close",
                )
            except Exception:
                pass
        # Final accounting is returned by the existing bounded stop_session
        # command. Do not add a new status request to the ordinary close path;
        # this observability slice must not change the established command flow.
        client.close()
        self._final_stop_response = dict(client.last_stop_response)
        self._final_shutdown_response = dict(client.last_shutdown_response)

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

    @staticmethod
    def _producer_accounting_from_response(response: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(response or {})
        accounting = dict(payload.get("producer_accounting", {}) or {})
        if accounting:
            return accounting
        session = dict(payload.get("session", {}) or {})
        accounting = dict(session.get("producer_accounting", {}) or {})
        if accounting:
            return accounting
        final_session = dict(payload.get("final_session", {}) or {})
        return dict(final_session.get("producer_accounting", {}) or {})

    def summary(self) -> dict[str, Any]:
        transport = getattr(self.client, "transport", None)
        stderr_tail = getattr(transport, "stderr_tail", []) if transport is not None else []
        final_accounting = self._producer_accounting_from_response(self._final_stop_response)
        if not final_accounting:
            final_accounting = self._producer_accounting_from_response(self._final_status_response)
        if not final_accounting and self.client is not None:
            final_accounting = dict(self.client.last_producer_accounting)
        return {
            "contract": NATIVE_WGC_GPU_CAPTURE_CONTRACT,
            "native_accounting_detachment_contract": NATIVE_WGC_ACCOUNTING_DETACHMENT_CONTRACT,
            "provider_id": self.provider_id,
            "started": self._started,
            "closed": self._closed,
            "window_hwnd": int(self.window_hwnd),
            "window_title": self.window_title,
            "returned_count": self._returned_count,
            "last_host_frame_id": self._last_host_frame_id,
            "host_frame_history": list(self._host_frame_history),
            "last_surface_token_present": bool(self._last_surface_token),
            "released_surface_count": self._released_surface_count,
            "capture_stage_diagnostics": {
                "contract": "capture_stage_external_diagnostics_product_essential_state_v0_1",
                "detail_level": (
                    "external_detailed" if self._capture_stage_diagnostics_enabled else "essential"
                ),
                "enabled": self._capture_stage_diagnostics_enabled,
                "capture_wait_sample_count": len(self._capture_wait_ms_samples),
                "capture_idle_wait_sample_count": len(self._capture_idle_wait_ms_samples),
                "capture_wait_sample_total": int(self._capture_wait_sample_total),
                "capture_idle_wait_sample_total": int(self._capture_idle_wait_sample_total),
                "retained_sample_limit_per_series": CAPTURE_DIAGNOSTIC_TIMING_WINDOW_SIZE,
                "internal_percentile_updates": (
                    int(self._capture_wait_sample_total) + int(self._capture_idle_wait_sample_total)
                ),
                "product_semantics_unchanged": True,
                "behavior_authority": False,
            },
            "capture_wait_ms": (
                self._metric(self._capture_wait_ms_samples)
                if self._capture_stage_diagnostics_enabled
                else {"count": 0, "detail_level": "essential"}
            ),
            "transient_idle_count": self._transient_idle_count,
            "healthy_static_idle_preserved_count": self._healthy_static_idle_preserved_count,
            "last_transient_idle_reason": self._last_transient_idle_reason,
            "capture_idle_wait_ms": (
                self._metric(self._capture_idle_wait_ms_samples)
                if self._capture_stage_diagnostics_enabled
                else {"count": 0, "detail_level": "essential"}
            ),
            "capture_liveness": {
                "consecutive_idle_count": self._consecutive_transient_idle_count,
                "max_consecutive_idle_count": self._max_consecutive_transient_idle_count,
                "current_idle_streak_ms": self._idle_streak_ms(),
                "longest_idle_streak_ms": self._longest_idle_streak_ms,
                "last_success_age_ms": (
                    max(0.0, (time.monotonic() - self._last_success_monotonic) * 1000.0)
                    if self._last_success_monotonic > 0.0
                    else None
                ),
                "last_idle_age_ms": (
                    max(0.0, (time.monotonic() - self._last_idle_monotonic) * 1000.0)
                    if self._last_idle_monotonic > 0.0
                    else None
                ),
                "recovery_policy": {
                    "enabled": self.profile.liveness_recovery_enabled,
                    "min_consecutive_idle_count": self.profile.liveness_recovery_min_consecutive_idle_count,
                    "min_stall_ms": self.profile.liveness_recovery_min_stall_ms,
                    "max_session_restarts": self.profile.liveness_recovery_max_session_restarts,
                    "cooldown_ms": self.profile.liveness_recovery_cooldown_ms,
                    "uses_status_polling": False,
                    "background_sampler": False,
                    "no_new_frame_is_hard_fault": False,
                    "healthy_static_idle_preserves_session": True,
                    "trigger_class": "explicit_hard_fault_only",
                    "session_recoverable_error_codes": sorted(
                        NATIVE_WGC_SESSION_RECOVERABLE_ERROR_CODES
                    ),
                    "host_recoverable_error_codes": sorted(
                        NATIVE_WGC_HOST_RECOVERABLE_ERROR_CODES
                    ),
                },
                "post_restart_probation_policy": {
                    "max_success_frames": self.profile.liveness_post_restart_probation_max_success_frames,
                    "max_elapsed_ms": self.profile.liveness_post_restart_probation_ms,
                },
                "host_recovery_policy": {
                    "enabled": self.profile.liveness_host_recovery_enabled,
                    "max_rebuilds": self.profile.liveness_host_recovery_max_rebuilds,
                    "cooldown_ms": self.profile.liveness_host_recovery_cooldown_ms,
                    "uses_status_polling": False,
                    "background_sampler": False,
                    "requires_post_restart_probation": True,
                },
                "session_restart_attempt_count": self._session_restart_attempt_count,
                "session_restart_count": self._session_restart_count,
                "session_restart_failure_count": self._session_restart_failure_count,
                "post_restart_first_frame_failure_count": self._post_restart_first_frame_failure_count,
                "last_session_restart_reason": self._last_session_restart_reason,
                "last_session_restart_error": self._last_session_restart_error,
                "provider_generation_epoch": self._provider_generation_epoch,
                "session_restart_history": [dict(item) for item in self._session_restart_history],
                "post_restart_probation": {
                    **self._post_restart_probation_state(now=time.monotonic()),
                    "generation_epoch": self._session_restart_probation_generation_epoch,
                    "first_frame_latency_ms": self._post_restart_first_frame_latency_ms,
                    "restall_count": self._post_restart_restall_count,
                    "last_restall_elapsed_ms": self._last_post_restart_restall_elapsed_ms,
                    "last_restall_after_success_frames": self._last_post_restart_restall_after_success_frames,
                    "last_restall_host_frame_id": self._last_post_restart_restall_host_frame_id,
                },
                "host_rebuild_attempt_count": self._host_rebuild_attempt_count,
                "host_rebuild_count": self._host_rebuild_count,
                "host_rebuild_failure_count": self._host_rebuild_failure_count,
                "post_host_rebuild_first_frame_failure_count": self._post_host_rebuild_first_frame_failure_count,
                "last_host_rebuild_reason": self._last_host_rebuild_reason,
                "last_host_rebuild_error": self._last_host_rebuild_error,
                "host_rebuild_history": [dict(item) for item in self._host_rebuild_history],
                "recovery_authority": self.profile.liveness_recovery_enabled,
                "host_recovery_authority": self.profile.liveness_host_recovery_enabled,
                "timeout_recovery_authority": False,
                "healthy_static_idle_preserves_session": True,
                "bounded": True,
            },
            "host_instance_id": getattr(self.client, "host_instance_id", "") if self.client is not None else "",
            "host_session_id": getattr(self.client, "host_session_id", "") if self.client is not None else "",
            "backend_generation": getattr(self.client, "backend_generation", 0) if self.client is not None else 0,
            "device_generation": getattr(self.client, "device_generation", 0) if self.client is not None else 0,
            "window_generation": getattr(self.client, "window_generation", 0) if self.client is not None else 0,
            "adapter_luid": getattr(self.client, "adapter_luid", "") if self.client is not None else "",
            "surface_ownership_observability": {
                "known_outstanding_token_count": len(self._known_token_owners),
                "known_token_owners": {key: dict(value) for key, value in self._known_token_owners.items()},
                "release_history": [],
                "release_history_detached": True,
                "last_release": dict(self._last_surface_release),
                "release_failure_count": self._release_failure_count,
                "unknown_owner_count": self._release_unknown_owner_count,
                "wrong_owner_count": self._release_wrong_owner_count,
                "late_release_count": self._late_release_count,
                "terminal_surface_release_count": self._terminal_surface_release_count,
                "idempotent_surface_release_count": self._idempotent_surface_release_count,
                "provider_generation_epoch": self._provider_generation_epoch,
                "release_routing_contract": "framelease_bound_exact_owner_native_surface_release_v0_1",
                "release_routing_semantics_changed": True,
            },
            "native_producer_accounting": final_accounting,
            "native_accounting_snapshot_source": "explicit_status_or_terminal_only",
            "native_accounting_checkpoints": [],
            "native_accounting_checkpoints_detached": True,
            "final_status_response": dict(self._final_status_response),
            "final_stop_response": dict(self._final_stop_response),
            "final_shutdown_response": dict(self._final_shutdown_response),
            "whole_frame_cpu_readback": False,
            "cpu_payload_exported": False,
            "gpu_to_gpu_copy_only": True,
            "gpu_color_observer_live": self._gpu_observer_dispatch_count > 0,
            "gpu_observer_dispatch_count": self._gpu_observer_dispatch_count,
            "gpu_observer_result_readback_bytes": self._gpu_observer_result_readback_bytes,
            "last_gpu_observation": dict(self._last_gpu_observation),
            "opaque_surface_token_only": True,
            "python_owns_gpu_resource": False,
            "native_pointer_exposed": False,
            "last_error": self._last_error,
            "host_stderr_tail": list(stderr_tail[-12:]),
            "host_status": dict(self._host_status),
        }


def create_native_wgc_gpu_surface_provider(
    perception: Any,
    *,
    transport: Any,
    window_title: str,
    window_hwnd: int | None,
    window_service: Any | None = None,
    native_host_client: NativeWgcGpuSurfaceHostClient | None = None,
    native_host_client_factory: Callable[[], NativeWgcGpuSurfaceHostClient] | None = None,
    project_root: Path | None = None,
    **_kwargs: Any,
) -> NativeWgcGpuSurfaceProvider:
    del perception, window_service
    if window_hwnd in (None, 0):
        raise ValueError("native WGC GPU surface provider requires a resolved HWND")
    settings = dict(getattr(transport, "settings", {}) or {})
    profile = NativeWgcGpuSurfaceProfile.from_settings(settings)
    return NativeWgcGpuSurfaceProvider(
        profile=profile,
        window_hwnd=int(window_hwnd),
        window_title=str(window_title or ""),
        client=native_host_client,
        client_factory=native_host_client_factory,
        project_root=project_root,
    )


__all__ = [
    "NATIVE_WGC_GPU_PROVIDER_ID",
    "NATIVE_WGC_GPU_PROFILE_SCHEMA",
    "NATIVE_WGC_GPU_HOST_PROTOCOL",
    "NATIVE_WGC_SESSION_RECOVERABLE_ERROR_CODES",
    "NATIVE_WGC_HOST_RECOVERABLE_ERROR_CODES",
    "NATIVE_WGC_GPU_CAPTURE_CONTRACT",
    "NATIVE_WGC_GPU_COLOR_OBSERVER_CONTRACT",
    "NATIVE_WGC_GPU_COLOR_OBSERVER_TYPES",
    "NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES",
    "NATIVE_WGC_GPU_PIXEL_FORMAT",
    "NativeWgcGpuSurfaceError",
    "NativeHostTransport",
    "SubprocessJsonLineTransport",
    "NativeWgcGpuSurfaceProfile",
    "NativeWgcGpuSurfaceHostClient",
    "NativeWgcGpuSurfaceProvider",
    "create_native_wgc_gpu_surface_provider",
]
