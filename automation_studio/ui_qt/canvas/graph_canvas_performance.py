from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass
from math import ceil
from time import perf_counter_ns
from typing import Any, Deque, Mapping


@dataclass(frozen=True)
class DurationSummary:
    count: int
    total_ms: float
    average_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "total_ms": round(self.total_ms, 4),
            "average_ms": round(self.average_ms, 4),
            "p50_ms": round(self.p50_ms, 4),
            "p95_ms": round(self.p95_ms, 4),
            "max_ms": round(self.max_ms, 4),
        }


class _DurationSeries:
    def __init__(self, capacity: int) -> None:
        self.samples_ns: Deque[int] = deque(maxlen=max(8, int(capacity)))
        self.total_ns = 0
        self.count = 0
        self.max_ns = 0

    def add(self, duration_ns: int) -> None:
        value = max(0, int(duration_ns))
        self.samples_ns.append(value)
        self.total_ns += value
        self.count += 1
        self.max_ns = max(self.max_ns, value)

    def reset(self) -> None:
        self.samples_ns.clear()
        self.total_ns = 0
        self.count = 0
        self.max_ns = 0

    def summary(self) -> DurationSummary:
        if not self.count:
            return DurationSummary(0, 0.0, 0.0, 0.0, 0.0, 0.0)
        values = sorted(self.samples_ns)
        if values:
            p50 = values[min(len(values) - 1, max(0, ceil(len(values) * 0.50) - 1))]
            p95 = values[min(len(values) - 1, max(0, ceil(len(values) * 0.95) - 1))]
        else:
            p50 = p95 = 0
        return DurationSummary(
            count=self.count,
            total_ms=self.total_ns / 1_000_000.0,
            average_ms=(self.total_ns / self.count) / 1_000_000.0,
            p50_ms=p50 / 1_000_000.0,
            p95_ms=p95 / 1_000_000.0,
            max_ms=self.max_ns / 1_000_000.0,
        )


class GraphCanvasPerformanceRecorder:
    """Low-overhead, read-only metrics for the active GraphCanvas.

    The recorder never performs Scene traversal on its own. Callers supply counts
    they already own, and timing hooks only wrap work that the product was already
    going to perform.
    """

    def __init__(self, *, sample_capacity: int = 512) -> None:
        self.enabled = False
        self._sample_capacity = max(32, int(sample_capacity))
        self._durations: dict[str, _DurationSeries] = {}
        self._counters: Counter[str] = Counter()
        self._last_interaction_ns: dict[str, int] = {}
        self._started_ns = perf_counter_ns()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._last_interaction_ns.clear()

    def reset(self) -> None:
        self._durations.clear()
        self._counters.clear()
        self._last_interaction_ns.clear()
        self._started_ns = perf_counter_ns()

    def begin(self) -> int:
        return perf_counter_ns() if self.enabled else 0

    def end(self, metric: str, started_ns: int) -> None:
        if not self.enabled or not started_ns:
            return
        self.record_duration_ns(metric, perf_counter_ns() - started_ns)

    def record_duration_ns(self, metric: str, duration_ns: int) -> None:
        if not self.enabled:
            return
        series = self._durations.get(metric)
        if series is None:
            series = _DurationSeries(self._sample_capacity)
            self._durations[metric] = series
        series.add(duration_ns)

    def increment(self, counter: str, value: int = 1) -> None:
        if self.enabled:
            self._counters[counter] += int(value)

    def record_interaction_tick(self, interaction: str) -> None:
        if not self.enabled:
            return
        now = perf_counter_ns()
        previous = self._last_interaction_ns.get(interaction)
        self._last_interaction_ns[interaction] = now
        self.increment(f"{interaction}_events")
        if previous is not None and now >= previous:
            self.record_duration_ns(f"{interaction}_frame_interval", now - previous)

    def snapshot(self, *, state: Mapping[str, Any] | None = None) -> dict[str, Any]:
        duration_payload = {
            name: series.summary().to_dict()
            for name, series in sorted(self._durations.items())
        }
        elapsed_ms = max(0.0, (perf_counter_ns() - self._started_ns) / 1_000_000.0)
        return {
            "schema": "graph_canvas_performance_snapshot_v0_1",
            "enabled": self.enabled,
            "elapsed_ms": round(elapsed_ms, 3),
            "counters": dict(sorted(self._counters.items())),
            "durations": duration_payload,
            "state": dict(state or {}),
        }


__all__ = ["DurationSummary", "GraphCanvasPerformanceRecorder"]
