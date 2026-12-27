from __future__ import annotations

import gc
import json
import math
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2 import make_yolo_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOImageFrame
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.yolo_real_model_validation import _load_image_as_png, _resolve_path

YOLO_WATCHER_PERFORMANCE_CONTRACT = "yolo_real_model_watcher_soak_performance_v0_1"
YOLO_WATCHER_PERFORMANCE_REPORT = "yolo_real_model_watcher_soak_performance_report_v0_1"
YOLO_WATCHER_PERFORMANCE_JSON = "yolo_watcher_performance.json"
YOLO_WATCHER_PERFORMANCE_TEXT = "yolo_watcher_performance.txt"


@dataclass(slots=True)
class YOLOWatcherPerformanceScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLOWatcherPerformanceResult:
    ok: bool
    mode: str
    cycles: int
    poll_interval_ms: int
    performance_budget_ms: int
    elapsed_ms: int
    backend_calls: int
    backend_failures: int
    backend_recoveries: int
    cache_hits: int
    cache_misses: int
    model_load_count: int
    average_inference_ms: float
    p95_inference_ms: float
    max_inference_ms: float
    budget_exceeded_count: int
    interval_overrun_count: int
    thread_delta: int
    scenarios: list[YOLOWatcherPerformanceScenario]
    call_records: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_WATCHER_PERFORMANCE_REPORT
    contract: str = YOLO_WATCHER_PERFORMANCE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "mode": self.mode,
            "cycles": self.cycles,
            "poll_interval_ms": self.poll_interval_ms,
            "performance_budget_ms": self.performance_budget_ms,
            "elapsed_ms": self.elapsed_ms,
            "backend_calls": self.backend_calls,
            "backend_failures": self.backend_failures,
            "backend_recoveries": self.backend_recoveries,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "model_load_count": self.model_load_count,
            "average_inference_ms": self.average_inference_ms,
            "p95_inference_ms": self.p95_inference_ms,
            "max_inference_ms": self.max_inference_ms,
            "budget_exceeded_count": self.budget_exceeded_count,
            "interval_overrun_count": self.interval_overrun_count,
            "thread_delta": self.thread_delta,
            "scenarios": [asdict(item) for item in self.scenarios],
            "call_records": [dict(item) for item in self.call_records],
            "errors": list(self.errors),
            "boundaries": {
                "explicit_bounded_soak": True,
                "default_on": False,
                "read_only": True,
                "real_input_enabled": False,
                "subblueprint_enabled": False,
                "persistent_task": False,
                "background_thread_created": False,
                "auto_download": False,
                "performance_budget_soft_only": True,
                "hard_timeout_enforced": False,
            },
        }


class _SyntheticSoakBackend:
    """Session-scoped deterministic backend for cache, budget and recovery checks."""

    def __init__(self, *, delay_ms: float = 1.0, outcomes: list[str] | None = None) -> None:
        self.delay_ms = max(0.0, float(delay_ms))
        self.outcomes = list(outcomes or [])
        self.calls = 0
        self.failures = 0
        self.model_load_count = 0

    def __call__(self, request, _node, _plan):
        started = time.perf_counter()
        self.calls += 1
        cache_hit = self.model_load_count > 0
        if not cache_hit:
            self.model_load_count = 1
        if self.delay_ms > 0:
            time.sleep(self.delay_ms / 1000.0)
        outcome = self.outcomes.pop(0) if self.outcomes else "miss"
        elapsed_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
        raw = {
            "error_code": "",
            "engine_state": "ready",
            "model_cache_hit": cache_hit,
            "model_cache_entries": 1,
            "model_load_count": self.model_load_count,
            "detect_count": self.calls,
            "elapsed_ms": round(elapsed_ms, 3),
            "hard_timeout_enforced": False,
            "persistent_task": False,
            "auto_download": False,
        }
        if outcome == "exception":
            self.failures += 1
            raise RuntimeError("deterministic YOLO soak exception")
        if outcome == "failure":
            self.failures += 1
            raw.update({"error_code": "deterministic_failure", "engine_state": "recoverable_failure"})
            return YOLOBackendResult(
                ok=False,
                detections=[],
                backend_id="soak_backend",
                model_id=str(request.model.get("path", "")),
                detail="deterministic recoverable failure",
                raw=raw,
            )
        detections: list[dict[str, Any]] = []
        if outcome == "hit":
            detections = [{
                "label": "target",
                "class_id": 0,
                "confidence": 0.96,
                "box": {"x": 8, "y": 12, "width": 48, "height": 32},
                "coordinate_space": "region",
            }]
        return YOLOBackendResult(
            ok=True,
            detections=detections,
            backend_id="soak_backend",
            model_id=str(request.model.get("path", "")),
            detail=f"outcome={outcome}",
            raw=raw,
        )


def _percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(max(0.0, float(item)) for item in values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1))
    return round(ordered[index], 3)


def _yolo_watcher_backend_timeout_for_budget(registry, budget_ms: int) -> int:
    spec = registry.get("watcher.yolo_detect")
    timeout_spec = next(item for item in spec.params if item.name == "backend_timeout_ms")
    timeout_floor = int(timeout_spec.min_value or 0)
    return max(timeout_floor, int(budget_ms))


def _inline_plan(*, budget_ms: int = 20):
    registry = default_registry()
    project = make_yolo_watcher_monitor_limited_demo_project(global_watcher=False)
    project.node_map()["yolo_model"].params.update({"path": "models/soak.pt", "backend_id": "host"})
    project.node_map()["yolo_watcher"].params.update({
        "backend_id": "host",
        "backend_timeout_ms": _yolo_watcher_backend_timeout_for_budget(registry, budget_ms),
        "performance_budget_ms": int(budget_ms),
    })
    return compile_blueprint_v2_to_runtime_plan(project, registry)


def _global_plan(*, wait_seconds: float, interval_ms: int, budget_ms: int = 20):
    registry = default_registry()
    project = make_yolo_watcher_monitor_limited_demo_project(global_watcher=True)
    project.node_map()["yolo_model"].params.update({"path": "models/soak.pt", "backend_id": "host"})
    project.node_map()["yolo_watcher"].params.update({
        "backend_id": "host",
        "backend_timeout_ms": _yolo_watcher_backend_timeout_for_budget(registry, budget_ms),
        "performance_budget_ms": int(budget_ms),
    })
    project.node_map()["wait"].params["seconds"] = float(wait_seconds)
    project.watchers[0].interval_ms = max(50, int(interval_ms))
    project.watchers[0].cooldown_ms = 0
    project.watchers[0].rearm_on_disappear = True
    return compile_blueprint_v2_to_runtime_plan(project, registry)


def _run(plan, executor, *, skip_wait: bool) -> RuntimeRunResult:
    return run_minimal_runtime_plan(
        plan,
        skip_wait=skip_wait,
        global_watcher_scheduler_enabled=bool(plan.meta.get("global_watcher_scheduler_enabled", False)),
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=executor,
    )


def _last_call(run: RuntimeRunResult) -> dict[str, Any]:
    records = run.yolo_runtime.get("backend_call_records", []) if isinstance(run.yolo_runtime, dict) else []
    return dict(records[-1]) if isinstance(records, list) and records else {}


def _aggregate_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    elapsed = [float(item.get("elapsed_ms", 0.0) or 0.0) for item in records]
    return {
        "backend_calls": len(records),
        "backend_failures": sum(1 for item in records if not bool(item.get("backend_ok", False))),
        "cache_hits": sum(1 for item in records if item.get("model_cache_hit") is True),
        "cache_misses": sum(1 for item in records if item.get("model_cache_hit") is False),
        "model_load_count": max([int(item.get("model_load_count", 0) or 0) for item in records] or [0]),
        "average_inference_ms": round(sum(elapsed) / max(1, len(elapsed)), 3) if elapsed else 0.0,
        "p95_inference_ms": _percentile95(elapsed),
        "max_inference_ms": round(max(elapsed), 3) if elapsed else 0.0,
        "budget_exceeded_count": sum(1 for item in records if bool(item.get("performance_budget_exceeded", False))),
    }


def run_yolo_watcher_performance_self_test(
    *,
    cycles: int = 24,
    poll_interval_ms: int = 50,
    performance_budget_ms: int = 20,
) -> YOLOWatcherPerformanceResult:
    started = time.perf_counter()
    initial_threads = threading.active_count()
    cycle_count = max(6, int(cycles))
    interval_ms = max(50, int(poll_interval_ms))
    budget_ms = max(1, int(performance_budget_ms))
    scenarios: list[YOLOWatcherPerformanceScenario] = []
    records: list[dict[str, Any]] = []

    cache_backend = _SyntheticSoakBackend(delay_ms=min(2.0, max(0.2, budget_ms / 10.0)))
    plan = _inline_plan(budget_ms=budget_ms)
    repeated_ok = True
    for _ in range(cycle_count):
        run = _run(plan, cache_backend, skip_wait=True)
        repeated_ok = repeated_ok and bool(run.ok and run.yolo_runtime.get("temporary_state_empty", True))
        record = _last_call(run)
        if record:
            records.append(record)
    aggregate = _aggregate_records(records)
    scenarios.append(YOLOWatcherPerformanceScenario(
        "bounded_repeated_watcher_soak",
        bool(repeated_ok and len(records) == cycle_count and cache_backend.calls == cycle_count),
        metrics={"requested_cycles": cycle_count, "records": len(records), "backend_calls": cache_backend.calls},
    ))
    scenarios.append(YOLOWatcherPerformanceScenario(
        "session_model_cache_reuse_visible",
        bool(
            aggregate["cache_misses"] == 1
            and aggregate["cache_hits"] == cycle_count - 1
            and aggregate["model_load_count"] == 1
        ),
        metrics={
            "cache_hits": aggregate["cache_hits"],
            "cache_misses": aggregate["cache_misses"],
            "model_load_count": aggregate["model_load_count"],
        },
    ))
    scenarios.append(YOLOWatcherPerformanceScenario(
        "soft_per_call_budget_within_limit",
        bool(
            aggregate["budget_exceeded_count"] == 0
            and aggregate["p95_inference_ms"] <= float(budget_ms)
            and all(item.get("hard_timeout_enforced") is False for item in records)
        ),
        metrics={
            "budget_ms": budget_ms,
            "average_ms": aggregate["average_inference_ms"],
            "p95_ms": aggregate["p95_inference_ms"],
            "max_ms": aggregate["max_inference_ms"],
        },
    ))

    throttle_backend = _SyntheticSoakBackend(delay_ms=0.5)
    wait_seconds = max(0.22, interval_ms * 4.2 / 1000.0)
    throttle_run = _run(
        _global_plan(wait_seconds=wait_seconds, interval_ms=interval_ms, budget_ms=budget_ms),
        throttle_backend,
        skip_wait=False,
    )
    scheduler = dict(throttle_run.global_watcher_scheduler or {})
    expected_upper = int(math.ceil(wait_seconds * 1000.0 / interval_ms)) + 2
    probe_count = int(scheduler.get("probe_count", 0) or 0)
    scenarios.append(YOLOWatcherPerformanceScenario(
        "global_watcher_poll_interval_throttled",
        bool(
            throttle_run.ok
            and 2 <= probe_count <= expected_upper
            and throttle_backend.calls == probe_count
            and scheduler.get("background_thread_created") is False
        ),
        metrics={
            "wait_seconds": wait_seconds,
            "interval_ms": interval_ms,
            "probe_count": probe_count,
            "expected_upper": expected_upper,
            "tick_count": scheduler.get("tick_count"),
        },
    ))

    exceeded_backend = _SyntheticSoakBackend(delay_ms=5.0)
    exceeded_run = _run(_inline_plan(budget_ms=1), exceeded_backend, skip_wait=True)
    exceeded_record = _last_call(exceeded_run)
    scenarios.append(YOLOWatcherPerformanceScenario(
        "soft_budget_exceeded_is_classified_not_hard_killed",
        bool(
            exceeded_run.ok
            and exceeded_record.get("performance_budget_ms") == 1
            and exceeded_record.get("performance_budget_exceeded") is True
            and exceeded_record.get("hard_timeout_enforced") is False
        ),
        metrics=exceeded_record,
    ))

    recovery_backend = _SyntheticSoakBackend(delay_ms=0.5, outcomes=["failure", "miss", "miss", "miss"])
    recovery_run = _run(
        _global_plan(wait_seconds=max(0.16, interval_ms * 3.2 / 1000.0), interval_ms=interval_ms, budget_ms=budget_ms),
        recovery_backend,
        skip_wait=False,
    )
    recovery_diag = dict(recovery_run.yolo_runtime or {})
    scenarios.append(YOLOWatcherPerformanceScenario(
        "failure_then_success_recovery_counted",
        bool(
            recovery_run.ok
            and int(recovery_diag.get("backend_failures", 0) or 0) >= 1
            and int(recovery_diag.get("backend_recoveries", 0) or 0) >= 1
        ),
        metrics={
            "backend_calls": recovery_diag.get("backend_calls"),
            "backend_failures": recovery_diag.get("backend_failures"),
            "backend_recoveries": recovery_diag.get("backend_recoveries"),
        },
    ))

    gc.collect()
    thread_delta = threading.active_count() - initial_threads
    scenarios.append(YOLOWatcherPerformanceScenario(
        "read_only_no_persistent_task_or_state_leak",
        bool(
            thread_delta <= 0
            and throttle_run.yolo_runtime.get("read_only_results") is True
            and throttle_run.yolo_runtime.get("real_input_enabled") is False
            and throttle_run.yolo_runtime.get("subblueprint_enabled") is False
            and throttle_run.yolo_runtime.get("persistent_backend_task") is False
            and throttle_run.yolo_runtime.get("temporary_state_empty") is True
            and scheduler.get("temporary_state_empty") is True
        ),
        metrics={"thread_delta": thread_delta, "scheduler": scheduler},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return YOLOWatcherPerformanceResult(
        ok=not errors,
        mode="self_test",
        cycles=cycle_count,
        poll_interval_ms=interval_ms,
        performance_budget_ms=budget_ms,
        elapsed_ms=int((time.perf_counter() - started) * 1000.0),
        backend_calls=int(aggregate["backend_calls"]),
        backend_failures=int(aggregate["backend_failures"]),
        backend_recoveries=0,
        cache_hits=int(aggregate["cache_hits"]),
        cache_misses=int(aggregate["cache_misses"]),
        model_load_count=int(aggregate["model_load_count"]),
        average_inference_ms=float(aggregate["average_inference_ms"]),
        p95_inference_ms=float(aggregate["p95_inference_ms"]),
        max_inference_ms=float(aggregate["max_inference_ms"]),
        budget_exceeded_count=int(aggregate["budget_exceeded_count"]),
        interval_overrun_count=0,
        thread_delta=thread_delta,
        scenarios=scenarios,
        call_records=records[-256:],
        errors=errors,
    )


def run_yolo_real_model_watcher_soak(
    *,
    model_path: str,
    image_path: str,
    backend_id: str = "auto",
    device: str = "auto",
    cycles: int = 20,
    poll_interval_ms: int = 100,
    performance_budget_ms: int = 15000,
    confidence: float = 0.25,
    iou: float = 0.45,
    max_detections: int = 100,
    class_filter: tuple[str, ...] = (),
) -> YOLOWatcherPerformanceResult:
    started = time.perf_counter()
    initial_threads = threading.active_count()
    cycle_count = max(1, int(cycles))
    interval_ms = max(0, int(poll_interval_ms))
    budget_ms = max(1, int(performance_budget_ms))
    model = _resolve_path(model_path)
    image = _resolve_path(image_path)
    scenarios: list[YOLOWatcherPerformanceScenario] = []
    records: list[dict[str, Any]] = []
    interval_overruns = 0

    if not model.is_file() or not image.is_file():
        errors = []
        if not model.is_file():
            errors.append(f"model_not_found:{model}")
        if not image.is_file():
            errors.append(f"image_not_found:{image}")
        scenarios.append(YOLOWatcherPerformanceScenario("explicit_local_inputs", False, detail="; ".join(errors)))
        return YOLOWatcherPerformanceResult(
            ok=False,
            mode="real_model",
            cycles=cycle_count,
            poll_interval_ms=interval_ms,
            performance_budget_ms=budget_ms,
            elapsed_ms=int((time.perf_counter() - started) * 1000.0),
            backend_calls=0,
            backend_failures=0,
            backend_recoveries=0,
            cache_hits=0,
            cache_misses=0,
            model_load_count=0,
            average_inference_ms=0.0,
            p95_inference_ms=0.0,
            max_inference_ms=0.0,
            budget_exceeded_count=0,
            interval_overrun_count=0,
            thread_delta=threading.active_count() - initial_threads,
            scenarios=scenarios,
            errors=errors,
        )

    png_bytes, width, height, conversion = _load_image_as_png(image)
    frame = YOLOImageFrame(
        png_bytes=png_bytes,
        width=width,
        height=height,
        frame_id="real_model_soak:shared",
        coordinate_space="screen",
        origin_x=0,
        origin_y=0,
        source_id=str(image),
        source_type="local_image",
        capture_backend="local_file",
        metadata={"conversion": conversion, "image_persisted": False},
    )
    backend_registry = YOLOBackendRegistry()
    node_registry = default_registry()
    project = make_yolo_watcher_monitor_limited_demo_project(global_watcher=False)
    project.node_map()["yolo_model"].params.update({
        "path": str(model),
        "backend_id": str(backend_id or "auto"),
        "device": str(device or "auto"),
    })
    project.node_map()["yolo_region"].params.update({"x": 0, "y": 0, "width": width, "height": height, "space": "screen"})
    backend_timeout_ms = _yolo_watcher_backend_timeout_for_budget(node_registry, budget_ms)
    project.node_map()["yolo_watcher"].params.update({
        "backend_id": str(backend_id or "auto"),
        "backend_timeout_ms": backend_timeout_ms,
        "performance_budget_ms": budget_ms,
        "confidence_threshold": max(0.0, min(1.0, float(confidence))),
        "iou_threshold": max(0.0, min(1.0, float(iou))),
        "max_detections": max(1, int(max_detections)),
        "class_filter": list(class_filter),
    })
    plan = compile_blueprint_v2_to_runtime_plan(project, node_registry)

    def executor(request, _node, _plan):
        request.model["path"] = str(model)
        request.model["backend_id"] = str(backend_id or "auto")
        request.model["device"] = str(device or "auto")
        request.params["backend_timeout_ms"] = backend_timeout_ms
        request.params["performance_budget_ms"] = budget_ms
        return backend_registry.execute(str(backend_id or "auto"), frame, request)

    all_runs_ok = True
    next_due = time.perf_counter()
    recoveries = 0
    for cycle in range(cycle_count):
        now = time.perf_counter()
        if interval_ms > 0 and now < next_due:
            time.sleep(next_due - now)
        cycle_started = time.perf_counter()
        run = _run(plan, executor, skip_wait=True)
        all_runs_ok = all_runs_ok and bool(run.ok)
        recoveries += int(run.yolo_runtime.get("backend_recoveries", 0) or 0)
        record = _last_call(run)
        if record:
            record["soak_cycle"] = cycle + 1
            records.append(record)
        cycle_elapsed_ms = (time.perf_counter() - cycle_started) * 1000.0
        if interval_ms > 0 and cycle_elapsed_ms > interval_ms:
            interval_overruns += 1
        next_due = cycle_started + interval_ms / 1000.0

    aggregate = _aggregate_records(records)
    thread_delta = threading.active_count() - initial_threads
    scenarios.extend([
        YOLOWatcherPerformanceScenario(
            "explicit_local_model_and_image",
            True,
            detail=f"model={model}; image={image}; frame={width}x{height}; conversion={conversion}",
        ),
        YOLOWatcherPerformanceScenario(
            "bounded_real_model_watcher_soak_completed",
            bool(all_runs_ok and len(records) == cycle_count),
            metrics={"cycles": cycle_count, "records": len(records)},
        ),
        YOLOWatcherPerformanceScenario(
            "real_model_session_cache_reused",
            bool(cycle_count < 2 or (aggregate["model_load_count"] == 1 and aggregate["cache_hits"] >= cycle_count - 1)),
            metrics={
                "cache_hits": aggregate["cache_hits"],
                "cache_misses": aggregate["cache_misses"],
                "model_load_count": aggregate["model_load_count"],
            },
        ),
        YOLOWatcherPerformanceScenario(
            "performance_budget_observed",
            bool(aggregate["budget_exceeded_count"] == 0),
            metrics={
                "budget_ms": budget_ms,
                "average_ms": aggregate["average_inference_ms"],
                "p95_ms": aggregate["p95_inference_ms"],
                "max_ms": aggregate["max_inference_ms"],
                "budget_exceeded_count": aggregate["budget_exceeded_count"],
            },
        ),
        YOLOWatcherPerformanceScenario(
            "bounded_interval_and_lifecycle",
            bool(thread_delta <= 0),
            metrics={
                "poll_interval_ms": interval_ms,
                "interval_overrun_count": interval_overruns,
                "thread_delta": thread_delta,
                "persistent_task": False,
                "background_thread_created": False,
            },
        ),
    ])
    errors = [item.name for item in scenarios if not item.ok]
    return YOLOWatcherPerformanceResult(
        ok=not errors,
        mode="real_model",
        cycles=cycle_count,
        poll_interval_ms=interval_ms,
        performance_budget_ms=budget_ms,
        elapsed_ms=int((time.perf_counter() - started) * 1000.0),
        backend_calls=int(aggregate["backend_calls"]),
        backend_failures=int(aggregate["backend_failures"]),
        backend_recoveries=int(recoveries),
        cache_hits=int(aggregate["cache_hits"]),
        cache_misses=int(aggregate["cache_misses"]),
        model_load_count=int(aggregate["model_load_count"]),
        average_inference_ms=float(aggregate["average_inference_ms"]),
        p95_inference_ms=float(aggregate["p95_inference_ms"]),
        max_inference_ms=float(aggregate["max_inference_ms"]),
        budget_exceeded_count=int(aggregate["budget_exceeded_count"]),
        interval_overrun_count=interval_overruns,
        thread_delta=thread_delta,
        scenarios=scenarios,
        call_records=records[-256:],
        errors=errors,
    )


def validate_yolo_watcher_performance(result: YOLOWatcherPerformanceResult) -> list[str]:
    errors = list(result.errors)
    if result.contract != YOLO_WATCHER_PERFORMANCE_CONTRACT:
        errors.append("contract_mismatch")
    if result.schema_version != YOLO_WATCHER_PERFORMANCE_REPORT:
        errors.append("schema_mismatch")
    if result.mode == "self_test" and len(result.scenarios) != 7:
        errors.append(f"expected_7_self_test_scenarios_got_{len(result.scenarios)}")
    if len(result.call_records) > 256:
        errors.append("call_records_unbounded")
    return list(dict.fromkeys(errors))


def render_yolo_watcher_performance(result: YOLOWatcherPerformanceResult) -> str:
    lines = [
        "Automation Studio V4.36.10 YOLO Watcher Soak & Performance Budgets",
        "=" * 78,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Mode: {result.mode}",
        f"OK: {result.ok}",
        f"Cycles: {result.cycles}",
        f"Poll interval: {result.poll_interval_ms}ms",
        f"Soft performance budget: {result.performance_budget_ms}ms",
        f"Elapsed: {result.elapsed_ms}ms",
        "",
        "Metrics:",
        f"  backend_calls={result.backend_calls}",
        f"  backend_failures={result.backend_failures}",
        f"  backend_recoveries={result.backend_recoveries}",
        f"  cache_hits={result.cache_hits}",
        f"  cache_misses={result.cache_misses}",
        f"  model_load_count={result.model_load_count}",
        f"  average_inference_ms={result.average_inference_ms:.3f}",
        f"  p95_inference_ms={result.p95_inference_ms:.3f}",
        f"  max_inference_ms={result.max_inference_ms:.3f}",
        f"  budget_exceeded_count={result.budget_exceeded_count}",
        f"  interval_overrun_count={result.interval_overrun_count}",
        f"  thread_delta={result.thread_delta}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  explicit_bounded_soak=True",
        "  default_on=False",
        "  read_only=True",
        "  real_input_enabled=False",
        "  subblueprint_enabled=False",
        "  persistent_task=False",
        "  background_thread_created=False",
        "  auto_download=False",
        "  performance_budget_soft_only=True",
        "  hard_timeout_enforced=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_watcher_performance(
    result: YOLOWatcherPerformanceResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / YOLO_WATCHER_PERFORMANCE_JSON
    text_path = dest / YOLO_WATCHER_PERFORMANCE_TEXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_watcher_performance(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_WATCHER_PERFORMANCE_CONTRACT",
    "YOLO_WATCHER_PERFORMANCE_REPORT",
    "YOLOWatcherPerformanceScenario",
    "YOLOWatcherPerformanceResult",
    "run_yolo_watcher_performance_self_test",
    "run_yolo_real_model_watcher_soak",
    "validate_yolo_watcher_performance",
    "render_yolo_watcher_performance",
    "write_yolo_watcher_performance",
]
