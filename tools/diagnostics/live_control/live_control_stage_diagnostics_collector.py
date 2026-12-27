from __future__ import annotations

"""Opt-in external live-control stage timing collector.

The supervised input runtime emits no detailed timing by default. This tool
accepts explicitly requested records through a bounded non-blocking queue and
aggregates them away from the product action path.
"""

from queue import Empty, Full, Queue
import threading
import time
from typing import Any, Mapping

from automation_studio.bounded_stage_telemetry import BoundedStageTelemetry

EXTERNAL_LIVE_CONTROL_COLLECTOR_SCHEMA = (
    "external_live_control_stage_diagnostics_collector_v0_1"
)
EXTERNAL_LIVE_CONTROL_COLLECTOR_CONTRACT = (
    "tools_diagnostics_async_live_control_stage_aggregation_without_product_authority_v0_1"
)


class LiveControlStageDiagnosticsCollector:
    """Bounded asynchronous consumer for detailed input-stage records."""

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
        self._closed = False
        self._worker = threading.Thread(
            target=self._run,
            name="automation-studio-live-control-stage-diagnostics",
            daemon=True,
        )
        self._worker.start()

    def __call__(self, payload: Mapping[str, Any]) -> bool:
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
                self._telemetry.record(
                    stages_ms=dict(payload.get("stage_spans_ms", {}) or {}),
                    ages_ms=dict(payload.get("age_metrics_ms", {}) or {}),
                    correlation=dict(payload.get("correlation", {}) or {}),
                    counts=dict(payload.get("counts", {}) or {}),
                    status=str(payload.get("status", "") or ""),
                )
                with self._lock:
                    self._processed_count += 1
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
                "schema_version": EXTERNAL_LIVE_CONTROL_COLLECTOR_SCHEMA,
                "contract": EXTERNAL_LIVE_CONTROL_COLLECTOR_CONTRACT,
                "diagnostics_only": True,
                "behavior_authority": False,
                "product_semantics_unchanged": True,
                "submitted_count": int(self._submitted_count),
                "processed_count": int(self._processed_count),
                "dropped_count": int(self._dropped_count),
                "worker_failure_count": int(self._worker_failure_count),
                "queue_capacity": int(self._queue.maxsize),
                "queue_pending_count": int(self._queue.qsize()),
                "telemetry": self._telemetry.summary(),
            }


__all__ = [
    "EXTERNAL_LIVE_CONTROL_COLLECTOR_SCHEMA",
    "EXTERNAL_LIVE_CONTROL_COLLECTOR_CONTRACT",
    "LiveControlStageDiagnosticsCollector",
]
