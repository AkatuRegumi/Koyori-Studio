from __future__ import annotations

"""External detailed Runtime Event projection for focused diagnostics.

The canonical product path intentionally keeps only essential lifecycle facts.
This collector is an opt-in callback that runs behind the product service's
bounded asynchronous observer.  It may build detailed Trace/Topology snapshots,
raw records and percentiles without becoming execution authority or blocking the
Runner hot path.
"""

from pathlib import Path
import threading
import time
from typing import Any, Mapping

from automation_studio.bounded_stage_telemetry import BoundedStageTelemetry
from automation_studio.product_run_viewmodel import (
    PROJECTION_DETAIL_DIAGNOSTIC,
    ProductRunViewModel,
    ProductRunViewProjector,
)

EXTERNAL_EVENT_PROJECTION_COLLECTOR_SCHEMA = (
    "external_canonical_runtime_event_projection_collector_v0_1"
)
EXTERNAL_EVENT_PROJECTION_COLLECTOR_CONTRACT = (
    "tools_diagnostics_async_detailed_projection_without_product_authority_v0_1"
)


class CanonicalRuntimeEventProjectionCollector:
    """Callable diagnostic subscriber for ``CanonicalApplicationRunService``."""

    def __init__(
        self,
        *,
        run_id: str,
        source_blueprint_path: str | Path,
        raw_record_limit: int = 256,
        rolling_window_size: int = 512,
        event_capacity: int = 2048,
    ) -> None:
        self._lock = threading.RLock()
        self._projector = ProductRunViewProjector(
            run_id=str(run_id),
            source_blueprint_path=str(Path(source_blueprint_path).resolve()),
            event_capacity=max(1, int(event_capacity or 1)),
            projection_detail=PROJECTION_DETAIL_DIAGNOSTIC,
        )
        self._telemetry = BoundedStageTelemetry(
            raw_record_limit=max(1, int(raw_record_limit or 1)),
            rolling_window_size=max(16, int(rolling_window_size or 16)),
        )
        self._event_count = 0

    def __call__(self, payload: Mapping[str, Any]) -> None:
        started_ns = time.perf_counter_ns()
        owned = dict(payload or {})
        projection_started_ns = time.perf_counter_ns()
        with self._lock:
            self._projector.record_runtime_event(owned)
            projection_ms = max(
                0.0,
                (time.perf_counter_ns() - projection_started_ns) / 1_000_000.0,
            )
            self._event_count += 1
            self._telemetry.record(
                stages_ms={
                    "external_event_projection_ms": projection_ms,
                    "external_callback_total_ms": max(
                        0.0,
                        (time.perf_counter_ns() - started_ns) / 1_000_000.0,
                    ),
                },
                correlation={
                    "run_id": str(owned.get("run_id", "") or ""),
                    "event": str(owned.get("event", "") or ""),
                    "node_id": str(owned.get("node_id", "") or ""),
                },
                status="externally_projected",
            )

    def view_model(self) -> ProductRunViewModel:
        with self._lock:
            return self._projector.snapshot()

    def summary(self) -> dict[str, Any]:
        with self._lock:
            view = self._projector.snapshot()
            telemetry = self._telemetry.summary()
            return {
                "schema_version": EXTERNAL_EVENT_PROJECTION_COLLECTOR_SCHEMA,
                "contract": EXTERNAL_EVENT_PROJECTION_COLLECTOR_CONTRACT,
                "behavior_authority": False,
                "diagnostics_only": True,
                "product_semantics_unchanged": True,
                "event_count": int(self._event_count),
                "projection_detail": PROJECTION_DETAIL_DIAGNOSTIC,
                "view_revision": int(view.revision),
                "run_trace_revision": int(view.run_trace.revision),
                "run_trace_entry_count": len(view.run_trace.entries),
                "runtime_topology_revision": int(view.runtime_topology.revision),
                "runtime_topology_node_count": len(view.runtime_topology.nodes),
                "runtime_topology_edge_count": len(view.runtime_topology.edges),
                "telemetry": telemetry,
            }


__all__ = [
    "EXTERNAL_EVENT_PROJECTION_COLLECTOR_SCHEMA",
    "EXTERNAL_EVENT_PROJECTION_COLLECTOR_CONTRACT",
    "CanonicalRuntimeEventProjectionCollector",
]
