from __future__ import annotations

"""Opt-in external capture-stage telemetry collector.

The canonical product path retains only O(1) capture health and ownership facts.
This tool accepts detailed CaptureEvent payloads through a bounded non-blocking
queue and performs timing aggregation off the product hot path.
"""

from queue import Empty, Full, Queue
import threading
import time
from typing import Any, Mapping

from automation_studio.bounded_stage_telemetry import BoundedStageTelemetry

EXTERNAL_CAPTURE_STAGE_COLLECTOR_SCHEMA = (
    "external_capture_stage_diagnostics_collector_v0_1"
)
EXTERNAL_CAPTURE_STAGE_COLLECTOR_CONTRACT = (
    "tools_diagnostics_async_capture_stage_aggregation_without_product_authority_v0_1"
)


class CaptureStageDiagnosticsCollector:
    """Bounded asynchronous consumer for detailed capture event payloads."""

    def __init__(
        self,
        *,
        queue_capacity: int = 512,
        raw_record_limit: int = 256,
        rolling_window_size: int = 512,
    ) -> None:
        self._queue: Queue[dict[str, Any] | None] = Queue(
            maxsize=max(1, int(queue_capacity or 1))
        )
        self._telemetry = BoundedStageTelemetry(
            raw_record_limit=max(1, int(raw_record_limit or 1)),
            rolling_window_size=max(16, int(rolling_window_size or 16)),
        )
        self._lock = threading.RLock()
        self._submitted_count = 0
        self._processed_count = 0
        self._dropped_count = 0
        self._worker_failure_count = 0
        self._last_event: dict[str, Any] = {}
        self._closed = False
        self._worker = threading.Thread(
            target=self._run,
            name="automation-studio-capture-stage-diagnostics",
            daemon=True,
        )
        self._worker.start()

    def __call__(self, payload: Mapping[str, Any]) -> bool:
        """Submit without blocking the product caller."""

        if self._closed:
            with self._lock:
                self._dropped_count += 1
            return False
        try:
            self._queue.put_nowait(dict(payload or {}))
        except Full:
            with self._lock:
                self._dropped_count += 1
            return False
        with self._lock:
            self._submitted_count += 1
        return True

    def _run(self) -> None:
        while True:
            try:
                payload = self._queue.get(timeout=0.1)
            except Empty:
                if self._closed:
                    return
                continue
            try:
                if payload is None:
                    return
                started_ns = time.perf_counter_ns()
                stages = dict(payload.get("stage_timing_ms", {}) or {})
                self._telemetry.record(
                    stages_ms={
                        **stages,
                        "external_collector_process_ms": max(
                            0.0,
                            (time.perf_counter_ns() - started_ns) / 1_000_000.0,
                        ),
                    },
                    correlation={
                        "event": str(payload.get("event", "") or ""),
                        "frame_id": payload.get("frame_id"),
                        "backend_generation": int(
                            payload.get("backend_generation", 0) or 0
                        ),
                        "source_generation": int(
                            payload.get("source_generation", 0) or 0
                        ),
                        "device_generation": int(
                            payload.get("device_generation", 0) or 0
                        ),
                        "window_generation": int(
                            payload.get("window_generation", 0) or 0
                        ),
                        "materialization_id": str(
                            payload.get("materialization_id", "") or ""
                        ),
                    },
                    counts={
                        "ok": 1 if bool(payload.get("ok", False)) else 0,
                        "failed": 0 if bool(payload.get("ok", False)) else 1,
                    },
                    status=str(payload.get("event", "") or ""),
                )
                with self._lock:
                    self._processed_count += 1
                    self._last_event = {
                        "event": str(payload.get("event", "") or ""),
                        "frame_id": payload.get("frame_id"),
                        "ok": bool(payload.get("ok", False)),
                        "reason": str(payload.get("reason", "") or ""),
                    }
            except Exception:
                with self._lock:
                    self._worker_failure_count += 1
            finally:
                self._queue.task_done()

    def flush(self, timeout_s: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.005)
        return self._queue.unfinished_tasks == 0

    def close(self, timeout_s: float = 5.0) -> None:
        if self._closed:
            return
        self.flush(timeout_s=timeout_s)
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except Full:
            pass
        self._worker.join(timeout=max(0.0, float(timeout_s)))

    def summary(self) -> dict[str, Any]:
        self.flush()
        with self._lock:
            return {
                "schema_version": EXTERNAL_CAPTURE_STAGE_COLLECTOR_SCHEMA,
                "contract": EXTERNAL_CAPTURE_STAGE_COLLECTOR_CONTRACT,
                "diagnostics_only": True,
                "behavior_authority": False,
                "product_semantics_unchanged": True,
                "submitted_count": int(self._submitted_count),
                "processed_count": int(self._processed_count),
                "dropped_count": int(self._dropped_count),
                "worker_failure_count": int(self._worker_failure_count),
                "queue_capacity": int(self._queue.maxsize),
                "queue_pending_count": int(self._queue.qsize()),
                "last_event": dict(self._last_event),
                "telemetry": self._telemetry.summary(),
            }


__all__ = [
    "EXTERNAL_CAPTURE_STAGE_COLLECTOR_SCHEMA",
    "EXTERNAL_CAPTURE_STAGE_COLLECTOR_CONTRACT",
    "CaptureStageDiagnosticsCollector",
]
