from __future__ import annotations

"""Small, bounded timing collector for canonical live-control diagnostics.

This module is diagnostics-only.  It has no scheduling, freshness, admission,
input, capture, observer, or behavior authority.
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Mapping

from automation_studio.perception_telemetry import OnlineMetric

BOUNDED_STAGE_TELEMETRY_SCHEMA = "bounded_stage_telemetry_summary_v0_1"
BOUNDED_STAGE_TELEMETRY_CONTRACT = "bounded_canonical_live_control_stage_timing_v0_1"


def _finite_nonnegative(value: Any) -> float | None:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric < 0.0 or numeric != numeric or numeric in (float("inf"), float("-inf")):
        return None
    return numeric


@dataclass
class BoundedStageTelemetry:
    """Collect numeric stage/age samples without retaining an unbounded history."""

    raw_record_limit: int = 64
    rolling_window_size: int = 128
    minimum_samples_for_p95: int = 20
    minimum_samples_for_p99: int = 100
    metrics: dict[str, OnlineMetric] = field(default_factory=dict, init=False)
    raw_records: deque[dict[str, Any]] = field(init=False)
    record_count: int = field(default=0, init=False)
    dropped_raw_record_count: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.raw_record_limit = max(0, min(4096, int(self.raw_record_limit)))
        self.rolling_window_size = max(1, min(4096, int(self.rolling_window_size)))
        self.raw_records = deque(maxlen=max(1, self.raw_record_limit or 1))

    def _metric(self, name: str) -> OnlineMetric:
        metric = self.metrics.get(name)
        if metric is None:
            metric = OnlineMetric(self.rolling_window_size)
            self.metrics[name] = metric
        return metric

    def record(
        self,
        *,
        stages_ms: Mapping[str, Any] | None = None,
        ages_ms: Mapping[str, Any] | None = None,
        correlation: Mapping[str, Any] | None = None,
        counts: Mapping[str, Any] | None = None,
        status: str = "",
    ) -> dict[str, Any]:
        stages: dict[str, float] = {}
        ages: dict[str, float] = {}
        for source, target in ((stages_ms or {}, stages), (ages_ms or {}, ages)):
            for name, value in source.items():
                numeric = _finite_nonnegative(value)
                if numeric is None:
                    continue
                target[str(name)] = numeric
                self._metric(str(name)).add(numeric)
        self.record_count += 1
        record = {
            "schema_version": BOUNDED_STAGE_TELEMETRY_SCHEMA,
            "contract": BOUNDED_STAGE_TELEMETRY_CONTRACT,
            "record_index": self.record_count,
            "status": str(status or ""),
            "correlation": dict(correlation or {}),
            "stage_spans_ms": stages,
            "age_metrics_ms": ages,
            "counts": dict(counts or {}),
            "diagnostics_only": True,
            "product_semantics_unchanged": True,
        }
        if self.raw_record_limit:
            if len(self.raw_records) >= self.raw_record_limit:
                self.dropped_raw_record_count += 1
            self.raw_records.append(record)
        return record

    def summary(self) -> dict[str, Any]:
        return {
            "schema_version": BOUNDED_STAGE_TELEMETRY_SCHEMA,
            "contract": BOUNDED_STAGE_TELEMETRY_CONTRACT,
            "record_count": self.record_count,
            "raw_record_limit": self.raw_record_limit,
            "raw_record_count": len(self.raw_records) if self.raw_record_limit else 0,
            "dropped_raw_record_count": self.dropped_raw_record_count,
            "raw_records": list(self.raw_records) if self.raw_record_limit else [],
            "rolling_window_size": self.rolling_window_size,
            "metrics": {
                name: metric.summary(
                    minimum_samples_for_p95=self.minimum_samples_for_p95,
                    minimum_samples_for_p99=self.minimum_samples_for_p99,
                )
                for name, metric in sorted(self.metrics.items())
            },
            "bounded": True,
            "diagnostics_only": True,
            "behavior_authority": False,
        }
