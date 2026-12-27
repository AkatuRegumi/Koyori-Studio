from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Mapping

PERCEPTION_TELEMETRY_PROFILE_SCHEMA = "perception_telemetry_profile_v0_1"
PERCEPTION_TELEMETRY_CONTRACT = "bounded_correlated_perception_telemetry_v0_1"
PERCEPTION_TELEMETRY_EVENT_SCHEMA = "perception_cycle_telemetry_event_v0_1"
PERCEPTION_TELEMETRY_SUMMARY_SCHEMA = "perception_telemetry_summary_v0_1"
PERCENTILE_METHOD = "nearest_rank"

TelemetryClock = Callable[[], int]


def default_telemetry_clock_ns() -> int:
    return time.perf_counter_ns()


def elapsed_ms(start_ns: int, end_ns: int) -> float:
    return max(0.0, (int(end_ns) - int(start_ns)) / 1_000_000.0)


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = int(default)
    return max(minimum, min(maximum, parsed))


@dataclass(frozen=True)
class PerceptionTelemetryProfile:
    enabled: bool = False
    sample_every_n_cycles: int = 1
    warmup_cycle_count: int = 0
    raw_cycle_record_limit: int = 32
    rolling_window_size: int = 128
    max_runtime_events: int = 32
    max_per_observer_records_per_cycle: int = 64
    include_per_observer_spans: bool = True
    include_bus_spans: bool = True
    include_evidence_counts: bool = True
    minimum_samples_for_p95: int = 20
    minimum_samples_for_p99: int = 100
    percentile_method: str = PERCENTILE_METHOD
    schema_version: str = PERCEPTION_TELEMETRY_PROFILE_SCHEMA

    @classmethod
    def disabled(cls) -> "PerceptionTelemetryProfile":
        return cls(enabled=False)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "PerceptionTelemetryProfile":
        if not value:
            return cls.disabled()
        if not isinstance(value, Mapping):
            raise TypeError("diagnostics.telemetry must be an object")
        schema = str(value.get("schema_version", PERCEPTION_TELEMETRY_PROFILE_SCHEMA) or PERCEPTION_TELEMETRY_PROFILE_SCHEMA)
        if schema != PERCEPTION_TELEMETRY_PROFILE_SCHEMA:
            raise ValueError(f"unsupported telemetry profile schema: {schema}")
        percentile_method = str(value.get("percentile_method", PERCENTILE_METHOD) or PERCENTILE_METHOD)
        if percentile_method != PERCENTILE_METHOD:
            raise ValueError("telemetry percentile_method must be nearest_rank")
        rolling = _bounded_int(value.get("rolling_window_size", 128), 128, 1, 4096)
        p95_min = _bounded_int(value.get("minimum_samples_for_p95", 20), 20, 1, 4096)
        p99_min = _bounded_int(value.get("minimum_samples_for_p99", 100), 100, 1, 100_000)
        return cls(
            enabled=bool(value.get("enabled", False)),
            sample_every_n_cycles=_bounded_int(value.get("sample_every_n_cycles", 1), 1, 1, 10_000),
            warmup_cycle_count=_bounded_int(value.get("warmup_cycle_count", 0), 0, 0, 100_000),
            raw_cycle_record_limit=_bounded_int(value.get("raw_cycle_record_limit", 32), 32, 0, 4096),
            rolling_window_size=rolling,
            max_runtime_events=_bounded_int(value.get("max_runtime_events", 32), 32, 0, 4096),
            max_per_observer_records_per_cycle=_bounded_int(value.get("max_per_observer_records_per_cycle", 64), 64, 0, 1024),
            include_per_observer_spans=bool(value.get("include_per_observer_spans", True)),
            include_bus_spans=bool(value.get("include_bus_spans", True)),
            include_evidence_counts=bool(value.get("include_evidence_counts", True)),
            minimum_samples_for_p95=p95_min,
            minimum_samples_for_p99=p99_min,
            percentile_method=percentile_method,
            schema_version=schema,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class OnlineMetric:
    rolling_window_size: int
    count: int = 0
    total: float = 0.0
    minimum: float | None = None
    maximum: float | None = None
    rolling: deque[float] = field(init=False)

    def __post_init__(self) -> None:
        self.rolling = deque(maxlen=max(1, int(self.rolling_window_size)))

    def add(self, value: float) -> None:
        numeric = float(value)
        if not math.isfinite(numeric):
            return
        self.count += 1
        self.total += numeric
        self.minimum = numeric if self.minimum is None else min(self.minimum, numeric)
        self.maximum = numeric if self.maximum is None else max(self.maximum, numeric)
        self.rolling.append(numeric)

    @staticmethod
    def _nearest_rank(values: Iterable[float], percentile: float) -> float | None:
        ordered = sorted(float(item) for item in values)
        if not ordered:
            return None
        rank = max(1, int(math.ceil((float(percentile) / 100.0) * len(ordered))))
        return ordered[min(len(ordered), rank) - 1]

    def summary(self, *, minimum_samples_for_p95: int, minimum_samples_for_p99: int) -> dict[str, Any]:
        rolling_count = len(self.rolling)
        p50 = self._nearest_rank(self.rolling, 50.0)
        p95 = self._nearest_rank(self.rolling, 95.0)
        p99 = self._nearest_rank(self.rolling, 99.0)
        if rolling_count < int(minimum_samples_for_p95):
            p95_status = "low_confidence"
        else:
            p95_status = "available"
        if rolling_count < int(minimum_samples_for_p99):
            p99 = None
            p99_status = "unavailable"
        else:
            p99_status = "available"
        return {
            "all_run_sample_count": int(self.count),
            "min": self.minimum,
            "max": self.maximum,
            "mean": (self.total / self.count) if self.count else None,
            "rolling_window_size": int(self.rolling.maxlen or 0),
            "rolling_sample_count": rolling_count,
            "percentile_method": PERCENTILE_METHOD,
            "p50": {"value": p50, "status": "available" if p50 is not None else "unavailable"},
            "p95": {"value": p95, "status": p95_status if p95 is not None else "unavailable", "minimum_samples": int(minimum_samples_for_p95)},
            "p99": {"value": p99, "status": p99_status, "minimum_samples": int(minimum_samples_for_p99)},
        }


class BoundedPerceptionTelemetry:
    """Bounded diagnostics only. It has no freshness, scheduling or behavior authority."""

    def __init__(self, profile: PerceptionTelemetryProfile) -> None:
        self.profile = profile
        self.metrics: dict[str, OnlineMetric] = {}
        self.raw_cycle_records: deque[dict[str, Any]] = deque(maxlen=max(1, profile.raw_cycle_record_limit or 1))
        self.cycle_count = 0
        self.warmup_cycle_count = 0
        self.measurement_cycle_count = 0
        self.sampled_cycle_count = 0
        self.dropped_raw_record_count = 0
        self.emitted_runtime_event_count = 0
        self.dropped_runtime_event_count = 0
        self.pending_cycle_event: dict[str, Any] | None = None
        self.last_correlation: dict[str, Any] = {}

    def _metric(self, name: str) -> OnlineMetric:
        metric = self.metrics.get(name)
        if metric is None:
            metric = OnlineMetric(self.profile.rolling_window_size)
            self.metrics[name] = metric
        return metric

    def _is_sampled_cycle(self, cycle_id: int) -> bool:
        if cycle_id <= self.profile.warmup_cycle_count:
            return False
        measured_index = cycle_id - self.profile.warmup_cycle_count
        return ((measured_index - 1) % self.profile.sample_every_n_cycles) == 0

    def record_cycle(self, record: Mapping[str, Any]) -> None:
        if not self.profile.enabled:
            return
        self.cycle_count += 1
        cycle_id = int(record.get("cycle_id", self.cycle_count) or self.cycle_count)
        correlation = dict(record.get("correlation", {}) or {})
        self.last_correlation = correlation
        if cycle_id <= self.profile.warmup_cycle_count:
            self.warmup_cycle_count += 1
            self.pending_cycle_event = None
            return
        self.measurement_cycle_count += 1
        spans = dict(record.get("stage_spans_ms", {}) or {})
        for name, value in spans.items():
            if isinstance(value, (int, float)):
                self._metric(str(name)).add(float(value))
        self._metric("telemetry_overhead_ms").add(float(record.get("telemetry_overhead_ms", 0.0) or 0.0))
        age_metrics = dict(record.get("age_metrics_ms", {}) or {})
        for name, value in age_metrics.items():
            if isinstance(value, (int, float)):
                self._metric(str(name)).add(float(value))
        sampled = self._is_sampled_cycle(cycle_id)
        self.pending_cycle_event = None
        if not sampled:
            return
        self.sampled_cycle_count += 1
        bounded_record = {
            "schema_version": PERCEPTION_TELEMETRY_EVENT_SCHEMA,
            "contract": PERCEPTION_TELEMETRY_CONTRACT,
            "event": "perception_cycle_telemetry",
            "cycle_id": cycle_id,
            "correlation": correlation,
            "stage_spans_ms": spans,
            "age_metrics_ms": age_metrics,
            "counts": dict(record.get("counts", {}) or {}),
            "telemetry_overhead_ms": float(record.get("telemetry_overhead_ms", 0.0) or 0.0),
            "sampled": True,
            "product_semantics_unchanged": True,
        }
        per_observer = list(record.get("per_observer_spans", []) or [])
        if self.profile.include_per_observer_spans and self.profile.max_per_observer_records_per_cycle:
            bounded_record["per_observer_spans"] = per_observer[: self.profile.max_per_observer_records_per_cycle]
        if self.profile.raw_cycle_record_limit:
            if len(self.raw_cycle_records) >= self.profile.raw_cycle_record_limit:
                self.dropped_raw_record_count += 1
            self.raw_cycle_records.append(bounded_record)
        if self.emitted_runtime_event_count < self.profile.max_runtime_events:
            self.pending_cycle_event = dict(bounded_record)
            self.emitted_runtime_event_count += 1
        else:
            self.dropped_runtime_event_count += 1

    def pop_pending_cycle_event(self) -> dict[str, Any] | None:
        event = self.pending_cycle_event
        self.pending_cycle_event = None
        return dict(event) if event else None

    def lightweight_summary(self) -> dict[str, Any]:
        """Return O(1) runtime state without percentile/history projection.

        This snapshot is safe to attach to per-cycle provider diagnostics.  A
        full summary remains available from ``summary()`` at explicit status or
        terminal diagnostic boundaries.
        """
        return {
            "schema_version": PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
            "contract": PERCEPTION_TELEMETRY_CONTRACT,
            "enabled": bool(self.profile.enabled),
            "cycle_count": int(self.cycle_count),
            "warmup_cycle_count": int(self.warmup_cycle_count),
            "measurement_cycle_count": int(self.measurement_cycle_count),
            "sampled_cycle_count": int(self.sampled_cycle_count),
            "dropped_raw_record_count": int(self.dropped_raw_record_count),
            "emitted_runtime_event_count": int(self.emitted_runtime_event_count),
            "dropped_runtime_event_count": int(self.dropped_runtime_event_count),
            "full_summary_deferred": True,
            "detail_level": "lightweight_runtime_state",
            "bounded": True,
            "telemetry_clock_only": True,
            "product_clock_unchanged": True,
            "behavior_authority": False,
        }

    def run_end_marker(self) -> dict[str, Any]:
        """Small pending marker; full telemetry is materialized at run end."""
        return {
            "schema_version": PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
            "contract": PERCEPTION_TELEMETRY_CONTRACT,
            "event": "perception_telemetry_summary",
            "summary": self.lightweight_summary(),
            "full_summary_location": "terminal_service_diagnostics",
            "product_semantics_unchanged": True,
        }

    def summary(self) -> dict[str, Any]:
        metric_summaries = {
            name: metric.summary(
                minimum_samples_for_p95=self.profile.minimum_samples_for_p95,
                minimum_samples_for_p99=self.profile.minimum_samples_for_p99,
            )
            for name, metric in sorted(self.metrics.items())
        }
        return {
            "schema_version": PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
            "contract": PERCEPTION_TELEMETRY_CONTRACT,
            "enabled": bool(self.profile.enabled),
            "profile": self.profile.to_dict(),
            "cycle_count": int(self.cycle_count),
            "warmup_cycle_count": int(self.warmup_cycle_count),
            "measurement_cycle_count": int(self.measurement_cycle_count),
            "sampled_cycle_count": int(self.sampled_cycle_count),
            "all_run_sample_count": int(self.measurement_cycle_count),
            "rolling_window_size": int(self.profile.rolling_window_size),
            "percentile_method": self.profile.percentile_method,
            "minimum_samples_for_p95": int(self.profile.minimum_samples_for_p95),
            "minimum_samples_for_p99": int(self.profile.minimum_samples_for_p99),
            "dropped_raw_record_count": int(self.dropped_raw_record_count),
            "emitted_runtime_event_count": int(self.emitted_runtime_event_count),
            "dropped_runtime_event_count": int(self.dropped_runtime_event_count),
            "raw_cycle_record_count": len(self.raw_cycle_records) if self.profile.raw_cycle_record_limit else 0,
            "raw_cycle_records": list(self.raw_cycle_records) if self.profile.raw_cycle_record_limit else [],
            "metrics": metric_summaries,
            "last_correlation": dict(self.last_correlation),
            "bounded": True,
            "telemetry_clock_only": True,
            "product_clock_unchanged": True,
            "behavior_authority": False,
        }

    def run_end_event(self) -> dict[str, Any]:
        return {
            "schema_version": PERCEPTION_TELEMETRY_SUMMARY_SCHEMA,
            "contract": PERCEPTION_TELEMETRY_CONTRACT,
            "event": "perception_telemetry_summary",
            "summary": self.summary(),
            "product_semantics_unchanged": True,
        }


__all__ = [
    "BoundedPerceptionTelemetry",
    "OnlineMetric",
    "PerceptionTelemetryProfile",
    "TelemetryClock",
    "default_telemetry_clock_ns",
    "elapsed_ms",
    "PERCEPTION_TELEMETRY_CONTRACT",
    "PERCEPTION_TELEMETRY_EVENT_SCHEMA",
    "PERCEPTION_TELEMETRY_PROFILE_SCHEMA",
    "PERCEPTION_TELEMETRY_SUMMARY_SCHEMA",
]
