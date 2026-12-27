from __future__ import annotations

"""Opt-in external perception-cycle diagnostics collector.

The canonical product source performs no internal timing aggregation. Detailed
cycle spans are accepted through a bounded non-blocking queue and aggregated on
this tool-owned worker thread.
"""

from queue import Empty, Full, Queue
import threading
import time
from typing import Any, Mapping

from automation_studio.perception_telemetry import (
    BoundedPerceptionTelemetry,
    PerceptionTelemetryProfile,
)

EXTERNAL_PERCEPTION_COLLECTOR_SCHEMA = (
    "external_perception_cycle_diagnostics_collector_v0_1"
)
EXTERNAL_PERCEPTION_COLLECTOR_CONTRACT = (
    "tools_diagnostics_async_perception_cycle_aggregation_without_product_authority_v0_1"
)


class PerceptionCycleDiagnosticsCollector:
    """Bounded asynchronous consumer for detailed perception cycle records."""

    def __init__(
        self,
        *,
        profile: PerceptionTelemetryProfile | Mapping[str, Any],
        queue_capacity: int = 512,
    ) -> None:
        resolved = (
            profile
            if isinstance(profile, PerceptionTelemetryProfile)
            else PerceptionTelemetryProfile.from_dict(profile)
        )
        if not resolved.enabled:
            resolved = PerceptionTelemetryProfile(
                **{**resolved.to_dict(), "enabled": True}
            )
        self._queue: Queue[dict[str, Any] | None] = Queue(
            maxsize=max(1, int(queue_capacity or 1))
        )
        self._telemetry = BoundedPerceptionTelemetry(resolved)
        self._lock = threading.RLock()
        self._submitted_count = 0
        self._processed_count = 0
        self._dropped_count = 0
        self._worker_failure_count = 0
        self._closed = False
        self._worker = threading.Thread(
            target=self._run,
            name="automation-studio-perception-cycle-diagnostics",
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
                self._telemetry.record_cycle(payload)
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
                "schema_version": EXTERNAL_PERCEPTION_COLLECTOR_SCHEMA,
                "contract": EXTERNAL_PERCEPTION_COLLECTOR_CONTRACT,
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
    "EXTERNAL_PERCEPTION_COLLECTOR_SCHEMA",
    "EXTERNAL_PERCEPTION_COLLECTOR_CONTRACT",
    "PerceptionCycleDiagnosticsCollector",
]
