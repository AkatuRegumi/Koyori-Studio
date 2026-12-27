from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Persistent isolated Ultralytics host for approved runtime observers.

The subprocess lives in ``.venv-training`` and loads exactly one explicit,
hash-pinned local model once.  Python product code keeps ownership of
FrameBus/DetectionBus/SceneState; the worker only turns one bounded RGB frame
into detections and never receives Runner, RuntimePlan, input, capture-session,
Blueprint mutation, or model-approval authority.
"""

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from multiprocessing import shared_memory
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Any, Iterable

from .isolated_yolo_inference import _bounded_worker_env, default_training_python
from .process_containment import hidden_worker_creationflags
from .runtime_plan.yolo_runtime import YOLOBackendResult

PERSISTENT_YOLO_CONTRACT = (
    "approved_model_hash_pinned_persistent_isolated_ultralytics_model_load_once_"
    "bounded_rgb_request_reply_no_runner_no_runtimeplan_no_input_no_capture_no_approval_v0_1"
)
PERSISTENT_INIT_SCHEMA = "ultralytics_yolo_persistent_init_v0_1"
PERSISTENT_INFER_SCHEMA = "ultralytics_yolo_persistent_infer_v0_1"
PERSISTENT_SHUTDOWN_SCHEMA = "ultralytics_yolo_persistent_shutdown_v0_1"
PERSISTENT_READY_SCHEMA = "ultralytics_yolo_persistent_ready_v0_1"
PERSISTENT_RESULT_SCHEMA = "ultralytics_yolo_persistent_result_v0_1"
PERSISTENT_READY_MARKER = "AUTOMATION_STUDIO_PERSISTENT_YOLO_READY_JSON="
PERSISTENT_RESULT_MARKER = "AUTOMATION_STUDIO_PERSISTENT_YOLO_RESULT_JSON="
RGB_TEMPFILE_TRANSPORT = "rgb_tempfile_v0_1"
RGB_SHARED_MEMORY_TRANSPORT = "rgb_shared_memory_v0_1"
# V4.377.0 MP3: user-machine MP2 REAL A/B showed a 32.69% two-model
# cycle-p50 reduction with shared memory, 94.49% transport reduction and
# comparable model-predict timing.  Keep tempfile as an explicit legacy
# transport, but make shared memory the canonical host default.
RGB_CANONICAL_TRANSPORT = RGB_SHARED_MEMORY_TRANSPORT
_SUPPORTED_TRANSPORTS = {RGB_TEMPFILE_TRANSPORT, RGB_SHARED_MEMORY_TRANSPORT}
DEFAULT_CLEANUP_TIMEOUT_SECONDS = 6.0
DEFAULT_READER_JOIN_TIMEOUT_SECONDS = 1.0


class PersistentYOLOInferenceError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(slots=True)
class PersistentUltralyticsYOLOSession:
    model_path: Path | str
    model_sha256: str
    device: str = "auto"
    training_python: Path | str | None = None
    project_root: Path | str | None = None
    worker_path_override: Path | str | None = None
    startup_timeout_seconds: float = 90.0
    request_timeout_seconds: float = 30.0
    stderr_history_limit: int = 64
    transport_kind: str = RGB_CANONICAL_TRANSPORT
    cleanup_timeout_seconds: float = DEFAULT_CLEANUP_TIMEOUT_SECONDS
    reader_join_timeout_seconds: float = DEFAULT_READER_JOIN_TIMEOUT_SECONDS

    _process: subprocess.Popen[str] | None = field(default=None, init=False, repr=False)
    _stdout_queue: queue.Queue[str] = field(default_factory=queue.Queue, init=False, repr=False)
    _stderr_tail: deque[str] = field(default_factory=deque, init=False, repr=False)
    _threads: list[threading.Thread] = field(default_factory=list, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _close_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _ready_metadata: dict[str, Any] = field(default_factory=dict, init=False, repr=False)
    _request_count: int = field(default=0, init=False)
    _process_start_count: int = field(default=0, init=False)
    _timing_window_size: int = field(default=128, init=False, repr=False)
    _timing_samples: dict[str, deque[float]] = field(default_factory=dict, init=False, repr=False)
    _last_request_timing_ms: dict[str, float] = field(default_factory=dict, init=False, repr=False)
    _payload_bytes_total: int = field(default=0, init=False)
    _payload_bytes_last: int = field(default=0, init=False)
    _tempfile_write_count: int = field(default=0, init=False)
    _shared_memory_write_count: int = field(default=0, init=False)
    _shared_memory_reallocation_count: int = field(default=0, init=False)
    _shared_memory_capacity_bytes: int = field(default=0, init=False)
    _shared_memory: shared_memory.SharedMemory | None = field(default=None, init=False, repr=False)
    _session_id: str = field(default_factory=lambda: "persistent_yolo_session." + uuid.uuid4().hex, init=False)
    _closed: bool = field(default=False, init=False)
    _last_process_pid: int = field(default=0, init=False)
    _process_exit_confirmed: bool = field(default=False, init=False)
    _process_returncode: int | None = field(default=None, init=False)
    _pipes_closed: bool = field(default=False, init=False)
    _reader_threads_joined: bool = field(default=False, init=False)
    _cleanup_confirmed: bool = field(default=False, init=False)
    _cleanup_error: str = field(default="", init=False)
    _cleanup_notes: list[str] = field(default_factory=list, init=False, repr=False)
    _cleanup_attempt_count: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.project_root = Path(self.project_root or Path(__file__).resolve().parents[1]).resolve(strict=False)
        self.training_python = Path(self.training_python or default_training_python(self.project_root)).expanduser().resolve(strict=False)
        self.model_path = Path(self.model_path).expanduser().resolve(strict=False)
        expected = str(self.model_sha256 or "").strip().lower()
        if expected.startswith("sha256:"):
            expected = expected.split(":", 1)[1]
        if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
            raise PersistentYOLOInferenceError("PERSISTENT_YOLO_MODEL_SHA256_INVALID")
        self.model_sha256 = expected
        if not Path(self.model_path).is_file():
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_MODEL_NOT_FOUND:{self.model_path}")
        actual = _sha256_file(Path(self.model_path))
        if actual != expected:
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_MODEL_HASH_MISMATCH:{expected}:{actual}")
        self.startup_timeout_seconds = max(1.0, min(float(self.startup_timeout_seconds), 600.0))
        self.request_timeout_seconds = max(0.1, min(float(self.request_timeout_seconds), 600.0))
        self.stderr_history_limit = max(1, min(int(self.stderr_history_limit), 1024))
        self.cleanup_timeout_seconds = max(0.05, min(float(self.cleanup_timeout_seconds), 30.0))
        self.reader_join_timeout_seconds = max(0.05, min(float(self.reader_join_timeout_seconds), 5.0))
        self.transport_kind = str(self.transport_kind or RGB_CANONICAL_TRANSPORT).strip().lower()
        if self.transport_kind not in _SUPPORTED_TRANSPORTS:
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_TRANSPORT_UNSUPPORTED:{self.transport_kind}")
        self._stderr_tail = deque(maxlen=self.stderr_history_limit)
        self._timing_samples = {}
        self._start()

    @property
    def worker_path(self) -> Path:
        if self.worker_path_override is not None:
            return Path(self.worker_path_override).expanduser().resolve(strict=False)
        return Path(self.project_root) / "training_workers" / "ultralytics_yolo_persistent_worker.py"

    def _start(self) -> None:
        if not Path(self.training_python).is_file():
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_TRAINING_PYTHON_NOT_FOUND:{self.training_python}")
        if not self.worker_path.is_file():
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_WORKER_NOT_FOUND:{self.worker_path}")
        process = subprocess.Popen(
            [str(self.training_python), str(self.worker_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=str(self.project_root),
            env=_bounded_worker_env(),
            creationflags=hidden_worker_creationflags(),
        )
        self._process = process
        self._last_process_pid = int(process.pid)
        self._process_exit_confirmed = False
        self._process_returncode = None
        self._pipes_closed = False
        self._reader_threads_joined = False
        self._cleanup_confirmed = False
        self._cleanup_error = ""
        self._process_start_count += 1

        def stdout_reader() -> None:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    self._stdout_queue.put(line.rstrip("\r\n"))
            except (OSError, ValueError):
                return

        def stderr_reader() -> None:
            assert process.stderr is not None
            try:
                for line in process.stderr:
                    self._stderr_tail.append(line.rstrip("\r\n"))
            except (OSError, ValueError):
                return

        for target, name in ((stdout_reader, "persistent-yolo-stdout"), (stderr_reader, "persistent-yolo-stderr")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

        try:
            self._send(
                {
                    "schema": PERSISTENT_INIT_SCHEMA,
                    "model_path": str(self.model_path),
                    "model_sha256": str(self.model_sha256),
                    "device": str(self.device or "auto"),
                }
            )
            line = self._wait_line(PERSISTENT_READY_MARKER, self.startup_timeout_seconds)
            payload = self._parse_payload(line, PERSISTENT_READY_MARKER, PERSISTENT_READY_SCHEMA)
            if payload.get("ok") is not True:
                raise PersistentYOLOInferenceError("PERSISTENT_YOLO_WORKER_INIT_FAILED")
            metadata = payload.get("metadata", {})
            self._ready_metadata = dict(metadata) if isinstance(metadata, dict) else {}
            if str(self._ready_metadata.get("model_sha256", "") or "").lower() != str(self.model_sha256):
                raise PersistentYOLOInferenceError("PERSISTENT_YOLO_WORKER_HASH_REVERIFY_FAILED")
            if int(self._ready_metadata.get("model_load_count", 0) or 0) != 1:
                raise PersistentYOLOInferenceError("PERSISTENT_YOLO_MODEL_LOAD_COUNT_INVALID")
        except Exception as exc:
            self._closed = True
            cleanup_errors = self._cleanup_worker(
                process,
                deadline=time.monotonic() + self.cleanup_timeout_seconds,
                allow_graceful=False,
            )
            if cleanup_errors:
                raise PersistentYOLOInferenceError(
                    "PERSISTENT_YOLO_START_CLEANUP_UNCONFIRMED:"
                    f"pid={self._last_process_pid}:" + "|".join(cleanup_errors)
                ) from exc
            raise

    @staticmethod
    def _remaining(deadline: float) -> float:
        return max(0.0, float(deadline) - time.monotonic())

    @staticmethod
    def _wait_process(process: subprocess.Popen[str], timeout_seconds: float) -> bool:
        timeout = max(0.0, float(timeout_seconds))
        if process.poll() is not None:
            return True
        if timeout <= 0.0:
            return False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        except Exception:
            return process.poll() is not None
        return process.poll() is not None

    @staticmethod
    def _close_pipe(stream: Any) -> bool:
        if stream is None:
            return True
        try:
            stream.close()
            return True
        except Exception:
            return False

    def _close_process_pipes(self, process: subprocess.Popen[str]) -> bool:
        stdin_ok = self._close_pipe(process.stdin)
        stdout_ok = self._close_pipe(process.stdout)
        stderr_ok = self._close_pipe(process.stderr)
        self._pipes_closed = bool(stdin_ok and stdout_ok and stderr_ok)
        return self._pipes_closed

    def _join_reader_threads(self, deadline: float) -> bool:
        join_deadline = min(
            float(deadline),
            time.monotonic() + self.reader_join_timeout_seconds,
        )
        for thread in list(self._threads):
            remaining = self._remaining(join_deadline)
            if remaining <= 0.0:
                break
            thread.join(timeout=remaining)
        alive = [thread for thread in self._threads if thread.is_alive()]
        self._reader_threads_joined = not alive
        if not alive:
            self._threads.clear()
        return self._reader_threads_joined

    def _cleanup_worker(
        self,
        process: subprocess.Popen[str],
        *,
        deadline: float,
        allow_graceful: bool,
    ) -> list[str]:
        errors: list[str] = []
        notes: list[str] = []
        request_lock_acquired = False
        remaining = self._remaining(deadline)
        if remaining > 0.0:
            request_lock_acquired = self._lock.acquire(timeout=min(0.25, remaining))

        try:
            if allow_graceful and request_lock_acquired and process.poll() is None:
                request_id = "shutdown_" + uuid.uuid4().hex
                try:
                    self._send({"schema": PERSISTENT_SHUTDOWN_SCHEMA, "request_id": request_id})
                    graceful_budget = min(
                        self.request_timeout_seconds,
                        1.0,
                        max(0.05, self._remaining(deadline) / 3.0),
                    )
                    line = self._wait_line(PERSISTENT_RESULT_MARKER, graceful_budget)
                    response = self._parse_payload(line, PERSISTENT_RESULT_MARKER, PERSISTENT_RESULT_SCHEMA)
                    if str(response.get("request_id", "") or "") != request_id:
                        raise PersistentYOLOInferenceError("PERSISTENT_YOLO_SHUTDOWN_REQUEST_ID_MISMATCH")
                    self._wait_process(process, min(0.5, self._remaining(deadline)))
                except Exception as exc:
                    notes.append(f"GRACEFUL_SHUTDOWN:{type(exc).__name__}:{exc}")

            if process.poll() is None:
                try:
                    process.terminate()
                except Exception as exc:
                    notes.append(f"TERMINATE:{type(exc).__name__}:{exc}")
                terminate_budget = min(1.5, max(0.0, self._remaining(deadline) / 2.0))
                self._wait_process(process, terminate_budget)

            if process.poll() is None:
                try:
                    process.kill()
                except Exception as exc:
                    notes.append(f"KILL:{type(exc).__name__}:{exc}")
                # A kill request is not terminal truth. Always perform a bounded
                # post-kill wait and preserve the process reference if exit cannot
                # be confirmed.
                self._wait_process(process, self._remaining(deadline))

            exit_confirmed = process.poll() is not None
            self._process_exit_confirmed = bool(exit_confirmed)
            self._process_returncode = (
                int(process.returncode)
                if exit_confirmed and getattr(process, "returncode", None) is not None
                else None
            )
            if not exit_confirmed:
                errors.append(f"PROCESS_EXIT_UNCONFIRMED:pid={self._last_process_pid}")

            if not self._close_process_pipes(process):
                errors.append("PROCESS_PIPE_CLOSE_INCOMPLETE")
            if not self._join_reader_threads(deadline):
                alive = ",".join(thread.name for thread in self._threads if thread.is_alive())
                errors.append(f"READER_THREADS_ALIVE:{alive or 'unknown'}")

            if not request_lock_acquired and self._shared_memory is not None:
                remaining = self._remaining(deadline)
                if remaining > 0.0:
                    request_lock_acquired = self._lock.acquire(timeout=min(0.5, remaining))
            if request_lock_acquired:
                self._release_shared_memory()
            elif self._shared_memory is not None:
                errors.append("SHARED_MEMORY_RELEASE_UNCONFIRMED")

            if exit_confirmed:
                self._process = None
            else:
                self._process = process
        finally:
            if request_lock_acquired:
                self._lock.release()

        self._cleanup_confirmed = bool(
            self._process_exit_confirmed
            and self._pipes_closed
            and self._reader_threads_joined
            and self._shared_memory is None
        )
        if not self._cleanup_confirmed and not errors:
            errors.append("PERSISTENT_YOLO_CLEANUP_INCOMPLETE")
        self._cleanup_error = "|".join(dict.fromkeys(errors))
        self._cleanup_notes = list(dict.fromkeys(notes))
        return list(dict.fromkeys(errors))

    def _send(self, payload: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None or process.poll() is not None:
            raise PersistentYOLOInferenceError("PERSISTENT_YOLO_WORKER_NOT_RUNNING")
        process.stdin.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        process.stdin.flush()

    def _wait_line(self, marker: str, timeout_seconds: float) -> str:
        deadline = time.monotonic() + float(timeout_seconds)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_TIMEOUT:{marker}")
            try:
                line = self._stdout_queue.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                process = self._process
                if process is not None and process.poll() is not None:
                    tail = " | ".join(list(self._stderr_tail)[-8:])
                    raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_WORKER_EXITED:{process.returncode}:{tail}")
                continue
            if line.startswith(marker):
                return line

    @staticmethod
    def _parse_payload(line: str, marker: str, schema: str) -> dict[str, Any]:
        try:
            payload = json.loads(line[len(marker):])
        except Exception as exc:
            raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_RESULT_PARSE_FAILED:{type(exc).__name__}:{exc}") from exc
        if not isinstance(payload, dict) or payload.get("schema") != schema:
            raise PersistentYOLOInferenceError("PERSISTENT_YOLO_RESULT_SCHEMA_INVALID")
        return payload

    def _release_shared_memory(self) -> None:
        segment = self._shared_memory
        self._shared_memory = None
        self._shared_memory_capacity_bytes = 0
        if segment is None:
            return
        try:
            segment.close()
        except Exception:
            pass
        try:
            segment.unlink()
        except FileNotFoundError:
            pass
        except Exception:
            pass

    def _ensure_shared_memory(self, required_bytes: int) -> shared_memory.SharedMemory:
        required = max(1, int(required_bytes))
        segment = self._shared_memory
        if segment is not None and int(self._shared_memory_capacity_bytes) >= required:
            return segment
        self._release_shared_memory()
        segment = shared_memory.SharedMemory(create=True, size=required)
        self._shared_memory = segment
        self._shared_memory_capacity_bytes = required
        self._shared_memory_reallocation_count += 1
        return segment

    def _record_timing(self, name: str, value: Any) -> None:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return
        if not math.isfinite(numeric) or numeric < 0.0:
            return
        bucket = self._timing_samples.get(str(name))
        if bucket is None:
            bucket = deque(maxlen=self._timing_window_size)
            self._timing_samples[str(name)] = bucket
        bucket.append(numeric)

    @staticmethod
    def _timing_summary(values: Iterable[float]) -> dict[str, Any]:
        rows = sorted(float(item) for item in values if math.isfinite(float(item)) and float(item) >= 0.0)
        if not rows:
            return {"sample_count": 0, "min": None, "max": None, "mean": None, "p50": None, "p95": None}
        def nearest(percentile: float) -> float:
            rank = max(1, int(math.ceil((percentile / 100.0) * len(rows))))
            return rows[min(len(rows), rank) - 1]
        return {
            "sample_count": len(rows),
            "min": rows[0],
            "max": rows[-1],
            "mean": sum(rows) / len(rows),
            "p50": nearest(50.0),
            "p95": nearest(95.0),
        }

    def _performance_summary(self) -> dict[str, Any]:
        return {
            "schema": "persistent_yolo_runtime_performance_v0_1",
            "transport_kind": str(self.transport_kind),
            "bounded_window_size": int(self._timing_window_size),
            "request_count": int(self._request_count),
            "payload_bytes_total": int(self._payload_bytes_total),
            "payload_bytes_last": int(self._payload_bytes_last),
            "tempfile_write_count": int(self._tempfile_write_count),
            "shared_memory_write_count": int(self._shared_memory_write_count),
            "shared_memory_reallocation_count": int(self._shared_memory_reallocation_count),
            "shared_memory_capacity_bytes": int(self._shared_memory_capacity_bytes),
            "last_request_timing_ms": dict(self._last_request_timing_ms),
            "timing_ms": {
                name: self._timing_summary(values)
                for name, values in sorted(self._timing_samples.items())
            },
            "diagnostics_only": True,
            "scheduling_authority": False,
            "freshness_authority": False,
            "input_authority": False,
        }

    @observe_background_work('persistent_yolo_inference.PersistentUltralyticsYOLOSession.detect_rgb', counter='yolo_calls')
    def detect_rgb(
        self,
        payload: bytes,
        *,
        width: int,
        height: int,
        frame_id: str,
        pixel_format: str = "rgb24",
        confidence_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        max_detections: int = 100,
        class_filter: Iterable[int] = (),
    ) -> YOLOBackendResult:
        with self._lock:
            if self._closed:
                raise PersistentYOLOInferenceError("PERSISTENT_YOLO_SESSION_CLOSED")
            fmt = str(pixel_format or "rgb24").lower()
            if fmt not in {"rgb", "rgb8", "rgb24"}:
                raise PersistentYOLOInferenceError(f"PERSISTENT_YOLO_PIXEL_FORMAT_UNSUPPORTED:{fmt}")
            width_i = int(width)
            height_i = int(height)
            expected_size = width_i * height_i * 3
            if width_i <= 0 or height_i <= 0 or len(payload) < expected_size:
                raise PersistentYOLOInferenceError("PERSISTENT_YOLO_FRAME_INVALID")
            request_id = "infer_" + uuid.uuid4().hex
            temp_path = ""
            started = time.perf_counter()
            payload_copy_started = time.perf_counter()
            request_payload = bytes(payload[:expected_size])
            host_payload_copy_ms = (time.perf_counter() - payload_copy_started) * 1000.0
            host_tempfile_write_ms = 0.0
            host_shared_memory_write_ms = 0.0
            try:
                request: dict[str, Any] = {
                    "schema": PERSISTENT_INFER_SCHEMA,
                    "request_id": request_id,
                    "transport_kind": str(self.transport_kind),
                    "frame_id": str(frame_id or ""),
                    "width": width_i,
                    "height": height_i,
                    "pixel_format": fmt,
                    "confidence_threshold": max(0.0, min(1.0, float(confidence_threshold))),
                    "iou_threshold": max(0.0, min(1.0, float(iou_threshold))),
                    "max_detections": max(1, min(int(max_detections), 2000)),
                    "class_filter": sorted({int(item) for item in class_filter}),
                }
                if self.transport_kind == RGB_TEMPFILE_TRANSPORT:
                    tempfile_started = time.perf_counter()
                    with tempfile.NamedTemporaryFile(prefix="automation_studio_persistent_yolo_", suffix=".rgb", delete=False) as handle:
                        handle.write(request_payload)
                        temp_path = handle.name
                    host_tempfile_write_ms = (time.perf_counter() - tempfile_started) * 1000.0
                    self._tempfile_write_count += 1
                    request["image_path"] = temp_path
                else:
                    shared_started = time.perf_counter()
                    segment = self._ensure_shared_memory(expected_size)
                    segment.buf[:expected_size] = request_payload
                    host_shared_memory_write_ms = (time.perf_counter() - shared_started) * 1000.0
                    self._shared_memory_write_count += 1
                    request["shared_memory_name"] = str(segment.name)
                    request["shared_memory_size"] = int(expected_size)

                self._send(request)
                line = self._wait_line(PERSISTENT_RESULT_MARKER, self.request_timeout_seconds)
                response = self._parse_payload(line, PERSISTENT_RESULT_MARKER, PERSISTENT_RESULT_SCHEMA)
                if str(response.get("request_id", "") or "") != request_id:
                    raise PersistentYOLOInferenceError("PERSISTENT_YOLO_REQUEST_ID_MISMATCH")
                if response.get("ok") is not True:
                    raise PersistentYOLOInferenceError("PERSISTENT_YOLO_INFERENCE_FAILED")
                self._request_count += 1
                metadata = dict(response.get("metadata", {}) or {})
                if str(metadata.get("model_sha256", "") or "").lower() != str(self.model_sha256):
                    raise PersistentYOLOInferenceError("PERSISTENT_YOLO_INFERENCE_HASH_REVERIFY_FAILED")
                if int(metadata.get("model_load_count", 0) or 0) != 1:
                    raise PersistentYOLOInferenceError("PERSISTENT_YOLO_MODEL_RELOADED_UNEXPECTEDLY")
                response_transport = str(metadata.get("transport_kind", self.transport_kind) or self.transport_kind)
                if response_transport != self.transport_kind:
                    raise PersistentYOLOInferenceError(
                        f"PERSISTENT_YOLO_TRANSPORT_MISMATCH:{self.transport_kind}:{response_transport}"
                    )
                host_roundtrip_ms = (time.perf_counter() - started) * 1000.0
                worker_request_total_ms = float(metadata.get("worker_request_total_ms", 0.0) or 0.0)
                worker_file_read_ms = float(metadata.get("file_read_ms", 0.0) or 0.0)
                worker_shared_memory_access_ms = float(metadata.get("shared_memory_access_ms", 0.0) or 0.0)
                worker_rgb_prepare_ms = float(metadata.get("rgb_prepare_ms", 0.0) or 0.0)
                worker_model_predict_ms = float(metadata.get("model_predict_ms", metadata.get("inference_ms", 0.0)) or 0.0)
                worker_postprocess_ms = float(metadata.get("postprocess_ms", 0.0) or 0.0)
                worker_unattributed_ms = max(
                    0.0,
                    worker_request_total_ms
                    - worker_file_read_ms
                    - worker_shared_memory_access_ms
                    - worker_rgb_prepare_ms
                    - worker_model_predict_ms
                    - worker_postprocess_ms,
                )
                host_unattributed_ms = max(
                    0.0,
                    host_roundtrip_ms
                    - host_payload_copy_ms
                    - host_tempfile_write_ms
                    - host_shared_memory_write_ms
                    - worker_request_total_ms,
                )
                request_timing = {
                    "host_roundtrip_ms": host_roundtrip_ms,
                    "host_payload_copy_ms": host_payload_copy_ms,
                    "host_tempfile_write_ms": host_tempfile_write_ms,
                    "host_shared_memory_write_ms": host_shared_memory_write_ms,
                    "host_unattributed_ipc_wait_ms": host_unattributed_ms,
                    "worker_file_read_ms": worker_file_read_ms,
                    "worker_shared_memory_access_ms": worker_shared_memory_access_ms,
                    "worker_rgb_prepare_ms": worker_rgb_prepare_ms,
                    "worker_model_predict_ms": worker_model_predict_ms,
                    "worker_postprocess_ms": worker_postprocess_ms,
                    "worker_unattributed_ms": worker_unattributed_ms,
                    "worker_request_total_ms": worker_request_total_ms,
                }
                self._last_request_timing_ms = dict(request_timing)
                self._payload_bytes_last = int(expected_size)
                self._payload_bytes_total += int(expected_size)
                for timing_name, timing_value in request_timing.items():
                    self._record_timing(timing_name, timing_value)
                return YOLOBackendResult(
                    ok=True,
                    detections=[dict(item) for item in list(response.get("detections", []) or []) if isinstance(item, dict)],
                    backend_id="ultralytics",
                    model_id=str(self.model_path),
                    detail="persistent isolated .venv-training inference completed",
                    raw={
                        "contract": PERSISTENT_YOLO_CONTRACT,
                        "worker_metadata": metadata,
                        "host_roundtrip_ms": host_roundtrip_ms,
                        "request_timing_ms": dict(request_timing),
                        "transport_kind": str(self.transport_kind),
                        "frame_payload_bytes": int(expected_size),
                        "process_start_count": self._process_start_count,
                        "model_load_count": 1,
                        "request_count": self._request_count,
                        "model_hash_verified": True,
                        "auto_download": False,
                    },
                )
            finally:
                if temp_path:
                    try:
                        Path(temp_path).unlink(missing_ok=True)
                    except OSError:
                        pass

    @observe_background_work("execution_prepare.observation.yolo_close")
    def close(self, *, timeout_seconds: float | None = None) -> None:
        timeout = self.cleanup_timeout_seconds if timeout_seconds is None else max(
            0.05, min(float(timeout_seconds), 30.0)
        )
        with self._close_lock:
            if self._closed and self._cleanup_confirmed:
                return
            first_close = not self._closed
            self._closed = True
            self._cleanup_attempt_count += 1
            deadline = time.monotonic() + timeout
            process = self._process
            if process is None:
                errors: list[str] = []
                request_lock_acquired = False
                remaining = self._remaining(deadline)
                if remaining > 0.0:
                    request_lock_acquired = self._lock.acquire(timeout=min(0.5, remaining))
                try:
                    if request_lock_acquired:
                        self._release_shared_memory()
                    elif self._shared_memory is not None:
                        errors.append("SHARED_MEMORY_RELEASE_UNCONFIRMED")
                    if not self._join_reader_threads(deadline):
                        alive = ",".join(thread.name for thread in self._threads if thread.is_alive())
                        errors.append(f"READER_THREADS_ALIVE:{alive or 'unknown'}")
                finally:
                    if request_lock_acquired:
                        self._lock.release()
                self._cleanup_confirmed = bool(
                    self._process_exit_confirmed
                    and self._shared_memory is None
                    and self._reader_threads_joined
                )
                if not self._cleanup_confirmed and not errors:
                    errors.append("PERSISTENT_YOLO_CLEANUP_INCOMPLETE")
                self._cleanup_error = "|".join(dict.fromkeys(errors))
                self._cleanup_notes = []
            else:
                errors = self._cleanup_worker(
                    process,
                    deadline=deadline,
                    allow_graceful=first_close,
                )
            if not self._cleanup_confirmed:
                detail = self._cleanup_error or "PERSISTENT_YOLO_CLEANUP_INCOMPLETE"
                raise PersistentYOLOInferenceError(
                    f"PERSISTENT_YOLO_CLEANUP_INCOMPLETE:pid={self._last_process_pid}:{detail}"
                )

    def summary(self) -> dict[str, Any]:
        process = self._process
        worker_alive = bool(process is not None and process.poll() is None)
        process_exit_observed = bool(
            self._process_exit_confirmed
            or (process is not None and process.poll() is not None)
        )
        return {
            "contract": PERSISTENT_YOLO_CONTRACT,
            "session_id": str(self._session_id),
            "process_pid": int(process.pid) if process is not None else 0,
            "last_process_pid": int(self._last_process_pid),
            "process_start_count": int(self._process_start_count),
            "model_load_count": int(self._ready_metadata.get("model_load_count", 0) or 0),
            "request_count": int(self._request_count),
            "worker_alive": worker_alive,
            "closed": bool(self._closed),
            "process_reference_retained": process is not None,
            "process_exit_confirmed": bool(self._process_exit_confirmed),
            "process_exit_observed": process_exit_observed,
            "process_returncode": self._process_returncode,
            "pipes_closed": bool(self._pipes_closed),
            "reader_threads_joined": bool(self._reader_threads_joined),
            "reader_threads_alive": [thread.name for thread in self._threads if thread.is_alive()],
            "cleanup_attempt_count": int(self._cleanup_attempt_count),
            "cleanup_confirmed": (bool(self._cleanup_confirmed) if self._closed else None),
            "cleanup_error": str(self._cleanup_error or ""),
            "cleanup_notes": list(self._cleanup_notes),
            "model_hash_verified": True,
            "worker_reverified_model_hash": str(self._ready_metadata.get("model_sha256", "") or "").lower() == str(self.model_sha256),
            "cuda_available": bool(self._ready_metadata.get("cuda_available", False)),
            "device": str(self._ready_metadata.get("device", self.device) or self.device),
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "automatic_model_promotion": False,
            "auto_download": False,
            "performance": self._performance_summary(),
        }

    def __enter__(self) -> "PersistentUltralyticsYOLOSession":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


__all__ = [
    "PERSISTENT_YOLO_CONTRACT",
    "PERSISTENT_INIT_SCHEMA",
    "PERSISTENT_INFER_SCHEMA",
    "PERSISTENT_SHUTDOWN_SCHEMA",
    "PERSISTENT_READY_SCHEMA",
    "PERSISTENT_RESULT_SCHEMA",
    "PERSISTENT_READY_MARKER",
    "PERSISTENT_RESULT_MARKER",
    "RGB_TEMPFILE_TRANSPORT",
    "RGB_SHARED_MEMORY_TRANSPORT",
    "DEFAULT_CLEANUP_TIMEOUT_SECONDS",
    "DEFAULT_READER_JOIN_TIMEOUT_SECONDS",
    "PersistentYOLOInferenceError",
    "PersistentUltralyticsYOLOSession",
]
