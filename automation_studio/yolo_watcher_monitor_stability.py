from __future__ import annotations

import gc
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2 import (
    make_yolo_runtime_foundation_demo_project,
    make_yolo_watcher_monitor_limited_demo_project,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
    YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
    YOLOBackendResult,
)

YOLO_WATCHER_MONITOR_STABILITY_MATRIX = "yolo_watcher_monitor_stability_matrix_v0_1"
YOLO_WATCHER_MONITOR_STABILITY_REPORT = "yolo_watcher_monitor_stability_report_v0_1"
YOLO_WATCHER_MONITOR_STABILITY_JSON = "yolo_watcher_monitor_stability.json"
YOLO_WATCHER_MONITOR_STABILITY_TEXT = "yolo_watcher_monitor_stability.txt"


@dataclass(slots=True)
class YOLOWatcherStabilityScenario:
    name: str
    ok: bool
    runs: int = 0
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLOWatcherMonitorStabilityResult:
    ok: bool
    cycles: int
    elapsed_ms: int
    scenarios: list[YOLOWatcherStabilityScenario]
    backend_calls: int
    backend_initializations: int
    backend_failures: int
    thread_delta: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_WATCHER_MONITOR_STABILITY_REPORT
    contract: str = YOLO_WATCHER_MONITOR_STABILITY_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "runtime_contract": YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
            "diagnostics_schema": YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
            "ok": self.ok,
            "cycles": self.cycles,
            "elapsed_ms": self.elapsed_ms,
            "backend_calls": self.backend_calls,
            "backend_initializations": self.backend_initializations,
            "backend_failures": self.backend_failures,
            "thread_delta": self.thread_delta,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


class _StatefulYOLOBackend:
    """Deterministic host-owned backend used to verify reuse and recovery."""

    def __init__(self) -> None:
        self.initialization_count = 0
        self.calls = 0
        self.failures = 0
        self._outcomes: list[str] = []
        self.default_outcome = "hit"

    def set_sequence(self, outcomes: list[str], *, default: str = "hit") -> None:
        self._outcomes = [str(item or "hit") for item in outcomes]
        self.default_outcome = str(default or "hit")

    def __call__(self, request, _node, _plan):
        if self.initialization_count == 0:
            self.initialization_count = 1
        self.calls += 1
        outcome = self._outcomes.pop(0) if self._outcomes else self.default_outcome
        raw = {
            "error_code": "",
            "engine_state": "ready",
            "engine_initialization_count": self.initialization_count,
            "detect_count": self.calls,
            "engine_reused": self.initialization_count == 1 and self.calls > 1,
        }
        if outcome == "exception":
            self.failures += 1
            raise RuntimeError("deterministic YOLO stability exception")
        if outcome == "failure":
            self.failures += 1
            raw.update({"error_code": "deterministic_failure", "engine_state": "recoverable_failure"})
            return YOLOBackendResult(
                ok=False,
                detections=[],
                backend_id="stability_backend",
                model_id=str(request.model.get("path", "")),
                detail="deterministic backend failure",
                raw=raw,
            )
        detections: list[dict[str, Any]] = []
        if outcome == "hit":
            detections = [{
                "label": "target",
                "class_id": 0,
                "confidence": 0.97,
                "box": {"x": 24, "y": 30, "width": 120, "height": 80},
                "coordinate_space": "region",
            }]
        return YOLOBackendResult(
            ok=True,
            detections=detections,
            backend_id="stability_backend",
            model_id=str(request.model.get("path", "")),
            detail=f"outcome={outcome}",
            raw=raw,
        )


def _inline_plan():
    return compile_blueprint_v2_to_runtime_plan(
        make_yolo_watcher_monitor_limited_demo_project(), default_registry()
    )


def _global_plan(*, wait_seconds: float = 0.15, interval_ms: int = 5):
    plan = compile_blueprint_v2_to_runtime_plan(
        make_yolo_watcher_monitor_limited_demo_project(global_watcher=True), default_registry()
    )
    plan.node_map()["wait"].params["seconds"] = float(wait_seconds)
    if plan.watchers:
        plan.watchers[0].interval_ms = int(interval_ms)
        plan.watchers[0].cooldown_ms = 0
    return plan


def _normal_plan(*, empty_model_path: bool = False):
    project = make_yolo_runtime_foundation_demo_project()
    if empty_model_path:
        project.node_map()["yolo_model"].params["path"] = ""
    return compile_blueprint_v2_to_runtime_plan(project, default_registry())


def _run(plan, backend: _StatefulYOLOBackend, *, control=None, skip_wait: bool = True) -> RuntimeRunResult:
    return run_minimal_runtime_plan(
        plan,
        skip_wait=skip_wait,
        run_control=control,
        global_watcher_scheduler_enabled=bool(plan.meta.get("global_watcher_scheduler_enabled", False)),
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=backend,
    )


def _diag(run: RuntimeRunResult) -> dict[str, Any]:
    return dict(run.yolo_runtime or {})


def _diagnostics_complete(run: RuntimeRunResult, *, expected_matched: bool | None = None) -> bool:
    diag = _diag(run)
    calls = diag.get("backend_call_records", []) if isinstance(diag.get("backend_call_records"), list) else []
    watchers = diag.get("watcher_diagnostics", []) if isinstance(diag.get("watcher_diagnostics"), list) else []
    if diag.get("diagnostics_contract") != YOLO_WATCHER_MONITOR_STABILITY_CONTRACT:
        return False
    if diag.get("diagnostics_schema") != YOLO_RUNTIME_DIAGNOSTICS_SCHEMA:
        return False
    if not calls or not watchers:
        return False
    call = calls[-1]
    watcher = watchers[-1]
    required_call = {
        "node_id", "node_op", "backend", "backend_ok", "elapsed_ms", "matched",
        "detection_count", "label", "class_id", "confidence", "box", "model_path",
        "backend_detail", "backend_error_code", "backend_engine_state", "read_only",
    }
    required_watcher = {
        "node_id", "watcher_name", "backend", "backend_ok", "elapsed_ms", "matched",
        "detection_count", "label", "class_id", "confidence", "box", "model_path",
        "backend_detail", "backend_error_code", "backend_engine_state", "event_id", "read_only",
    }
    if not required_call.issubset(call) or not required_watcher.issubset(watcher):
        return False
    if expected_matched is not None and bool(watcher.get("matched")) is not expected_matched:
        return False
    return bool(call.get("read_only") is True and watcher.get("read_only") is True)


def run_yolo_watcher_monitor_stability_matrix(*, cycles: int = 48) -> YOLOWatcherMonitorStabilityResult:
    started = time.perf_counter()
    scenarios: list[YOLOWatcherStabilityScenario] = []
    backend = _StatefulYOLOBackend()
    inline_plan = _inline_plan()
    initial_threads = threading.active_count()
    cycle_count = max(12, int(cycles))

    runtime_closed = run_minimal_runtime_plan(_normal_plan(), yolo_executor=backend)
    runtime_diag = _diag(runtime_closed)
    scenarios.append(YOLOWatcherStabilityScenario(
        "runtime_gate_preflight_explained",
        bool(
            not runtime_closed.ok
            and runtime_closed.error == "YOLO_RUNTIME_FOUNDATION_DISABLED"
            and runtime_diag.get("preflight_stage") == "permission_gate"
            and runtime_diag.get("blocking_category") == "runtime_gate"
            and runtime_diag.get("runtime_node_count") == 1
            and runtime_diag.get("watcher_node_count") == 0
        ),
        runs=1,
        metrics=runtime_diag,
    ))

    watcher_closed = run_minimal_runtime_plan(
        inline_plan,
        yolo_runtime_enabled=True,
        yolo_executor=backend,
    )
    watcher_diag = _diag(watcher_closed)
    scenarios.append(YOLOWatcherStabilityScenario(
        "watcher_gate_preflight_explained",
        bool(
            not watcher_closed.ok
            and watcher_closed.error == "YOLO_WATCHER_MONITOR_LIMITED_DISABLED"
            and watcher_diag.get("preflight_stage") == "permission_gate"
            and watcher_diag.get("blocking_category") == "watcher_gate"
            and watcher_diag.get("watcher_gate_required") is True
        ),
        runs=1,
        metrics=watcher_diag,
    ))

    model_missing = run_minimal_runtime_plan(
        _normal_plan(empty_model_path=True),
        yolo_runtime_enabled=True,
        yolo_executor=backend,
    )
    model_diag = _diag(model_missing)
    scenarios.append(YOLOWatcherStabilityScenario(
        "model_path_preflight_explained",
        bool(
            not model_missing.ok
            and model_missing.error == "YOLO_RUNTIME_MODEL_PATH_REQUIRED: yolo_detect"
            and model_diag.get("preflight_stage") == "resource_preflight"
            and model_diag.get("blocking_category") == "model_path"
            and model_diag.get("backend_calls") == 0
        ),
        runs=1,
        metrics=model_diag,
    ))

    backend.set_sequence(["hit"])
    hit = _run(inline_plan, backend)
    hit_diag = _diag(hit)
    scenarios.append(YOLOWatcherStabilityScenario(
        "hit_diagnostics_contract",
        bool(
            hit.ok
            and hit.visited == ["start", "yolo_watcher", "monitor", "log_event"]
            and _diagnostics_complete(hit, expected_matched=True)
            and hit_diag.get("preflight_stage") == "backend_execution"
            and hit_diag.get("watcher_detection_bus_event_count") == 1
            and not hit.input_results
        ),
        runs=1,
        metrics={"visited": list(hit.visited), "diagnostics": hit_diag.get("watcher_diagnostics", [])},
    ))

    backend.set_sequence(["miss"])
    miss = _run(inline_plan, backend)
    miss_diag = _diag(miss)
    miss_rows = miss_diag.get("watcher_diagnostics", []) if isinstance(miss_diag.get("watcher_diagnostics"), list) else []
    miss_row = miss_rows[-1] if miss_rows else {}
    scenarios.append(YOLOWatcherStabilityScenario(
        "miss_diagnostics_are_explicit",
        bool(
            miss.ok
            and miss.visited == ["start", "yolo_watcher", "log_no_event"]
            and _diagnostics_complete(miss, expected_matched=False)
            and miss_row.get("predicate_reason") == "no_detection"
            and miss_row.get("detection_count") == 0
            and not miss.input_results
        ),
        runs=1,
        metrics={"visited": list(miss.visited), "diagnostic": miss_row},
    ))

    backend.set_sequence(["failure", "hit"], default="hit")
    recovered = _run(_global_plan(), backend, skip_wait=False)
    recovered_diag = _diag(recovered)
    scenarios.append(YOLOWatcherStabilityScenario(
        "backend_failure_recovers_within_run",
        bool(
            recovered.ok
            and recovered.visited == ["start", "wait", "log_event"]
            and recovered_diag.get("backend_calls", 0) >= 2
            and recovered_diag.get("backend_failures", 0) >= 1
            and recovered_diag.get("backend_recoveries", 0) >= 1
            and recovered_diag.get("temporary_state_empty") is True
            and not recovered.input_results
        ),
        runs=1,
        metrics={"visited": list(recovered.visited), "diagnostics": recovered_diag},
    ))

    backend.set_sequence(["exception", "hit"], default="hit")
    exception_recovered = _run(_global_plan(), backend, skip_wait=False)
    exception_diag = _diag(exception_recovered)
    calls = exception_diag.get("backend_call_records", []) if isinstance(exception_diag.get("backend_call_records"), list) else []
    scenarios.append(YOLOWatcherStabilityScenario(
        "backend_exception_isolated_and_recoverable",
        bool(
            exception_recovered.ok
            and exception_recovered.visited == ["start", "wait", "log_event"]
            and exception_diag.get("backend_failures", 0) >= 1
            and exception_diag.get("backend_recoveries", 0) >= 1
            and any(str(row.get("backend_detail", "")).startswith("RuntimeError:") for row in calls if isinstance(row, dict))
            and exception_diag.get("temporary_state_empty") is True
        ),
        runs=1,
        metrics={"visited": list(exception_recovered.visited), "records": calls},
    ))

    backend.set_sequence([], default="miss")
    multi_poll = _run(_global_plan(wait_seconds=0.12, interval_ms=5), backend, skip_wait=False)
    multi_diag = _diag(multi_poll)
    record_count = len(multi_diag.get("backend_call_records", []) or [])
    scenarios.append(YOLOWatcherStabilityScenario(
        "cooperative_multi_poll_diagnostics_bounded",
        bool(
            multi_poll.ok
            and multi_poll.visited == ["start", "wait", "log_normal"]
            and 2 <= record_count <= 256
            and multi_poll.global_watcher_scheduler.get("temporary_state_empty") is True
            and multi_diag.get("temporary_state_empty") is True
            and not multi_poll.input_results
        ),
        runs=1,
        metrics={"record_count": record_count, "scheduler": dict(multi_poll.global_watcher_scheduler or {})},
    ))

    interrupt_ok = True
    interrupt_metrics: dict[str, Any] = {}
    for kind, expected_state in (("stop", "stopped"), ("cancel", "cancelled")):
        control = create_run_control(run_timeout_ms=0)
        if kind == "stop":
            control.request_stop("yolo_stability_stop")
        else:
            control.request_cancel("yolo_stability_cancel")
        interrupted = _run(_global_plan(), backend, control=control, skip_wait=False)
        interrupt_ok = bool(
            interrupt_ok
            and not interrupted.ok
            and interrupted.run_state == expected_state
            and interrupted.global_watcher_scheduler.get("temporary_state_empty") is True
            and _diag(interrupted).get("temporary_state_empty") is True
            and not interrupted.input_results
        )
        interrupt_metrics[kind] = {"state": interrupted.run_state, "error": interrupted.error}

    timeout_backend = _StatefulYOLOBackend()
    timeout_backend.set_sequence([], default="miss")
    timed = _run(
        _global_plan(wait_seconds=0.20, interval_ms=5),
        timeout_backend,
        control=create_run_control(run_timeout_ms=20),
        skip_wait=False,
    )
    interrupt_ok = bool(
        interrupt_ok
        and not timed.ok
        and timed.run_state == "timeout"
        and timed.global_watcher_scheduler.get("temporary_state_empty") is True
        and _diag(timed).get("temporary_state_empty") is True
        and not timed.input_results
    )
    interrupt_metrics["timeout"] = {"state": timed.run_state, "error": timed.error}
    scenarios.append(YOLOWatcherStabilityScenario(
        "stop_cancel_timeout_cleanup",
        interrupt_ok,
        runs=3,
        metrics=interrupt_metrics,
    ))

    repeated_ok = True
    for index in range(cycle_count):
        backend.set_sequence(["hit" if index % 2 == 0 else "miss"])
        run = _run(inline_plan, backend)
        expected_path = ["start", "yolo_watcher", "monitor", "log_event"] if index % 2 == 0 else ["start", "yolo_watcher", "log_no_event"]
        repeated_ok = bool(repeated_ok and run.ok and run.visited == expected_path and not run.input_results)
    gc.collect()
    thread_delta = threading.active_count() - initial_threads
    scenarios.append(YOLOWatcherStabilityScenario(
        "read_only_no_thread_or_input_expansion",
        bool(repeated_ok and thread_delta == 0 and backend.initialization_count == 1),
        runs=cycle_count,
        metrics={
            "thread_delta": thread_delta,
            "backend_initializations": backend.initialization_count,
            "real_input_enabled": False,
            "subblueprint_yolo_enabled": False,
            "persistent_backend_task": False,
        },
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return YOLOWatcherMonitorStabilityResult(
        ok=not errors,
        cycles=cycle_count,
        elapsed_ms=int((time.perf_counter() - started) * 1000.0),
        scenarios=scenarios,
        backend_calls=backend.calls + timeout_backend.calls,
        backend_initializations=backend.initialization_count,
        backend_failures=backend.failures + timeout_backend.failures,
        thread_delta=thread_delta,
        errors=errors,
    )


def validate_yolo_watcher_monitor_stability(result: YOLOWatcherMonitorStabilityResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != YOLO_WATCHER_MONITOR_STABILITY_REPORT:
        errors.append("unexpected report schema")
    if result.contract != YOLO_WATCHER_MONITOR_STABILITY_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 10:
        errors.append(f"expected 10 scenarios, got {len(result.scenarios)}")
    if result.backend_initializations != 1:
        errors.append(f"expected one backend initialization, got {result.backend_initializations}")
    if result.thread_delta != 0:
        errors.append(f"thread delta must remain zero, got {result.thread_delta}")
    return list(dict.fromkeys(errors))


def render_yolo_watcher_monitor_stability(result: YOLOWatcherMonitorStabilityResult) -> str:
    lines = [
        "Automation Studio V4.36.8 YOLO Watcher / Monitor Stability & UI Diagnostics",
        "=" * 86,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Runtime contract: {YOLO_WATCHER_MONITOR_STABILITY_CONTRACT}",
        f"Diagnostics schema: {YOLO_RUNTIME_DIAGNOSTICS_SCHEMA}",
        f"OK: {result.ok}",
        f"Cycles: {result.cycles}",
        f"Elapsed: {result.elapsed_ms}ms",
        f"Backend calls/initializations/failures: {result.backend_calls}/{result.backend_initializations}/{result.backend_failures}",
        f"Thread delta: {result.thread_delta}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: runs={item.runs} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  YOLO Runtime and YOLO Watcher / Monitor remain explicit, default-off and read-only.",
        "  UI diagnostics distinguish permission gates, model/region preflight and backend execution.",
        "  Host backend is reused by the owning UI session; no persistent Runner task is created.",
        "  Real input, SubBlueprint YOLO, model auto-download and hard in-process interruption remain disabled.",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_watcher_monitor_stability(
    result: YOLOWatcherMonitorStabilityResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / YOLO_WATCHER_MONITOR_STABILITY_JSON
    text_path = dest / YOLO_WATCHER_MONITOR_STABILITY_TEXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_watcher_monitor_stability(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_WATCHER_MONITOR_STABILITY_MATRIX",
    "YOLO_WATCHER_MONITOR_STABILITY_REPORT",
    "YOLOWatcherStabilityScenario",
    "YOLOWatcherMonitorStabilityResult",
    "run_yolo_watcher_monitor_stability_matrix",
    "validate_yolo_watcher_monitor_stability",
    "render_yolo_watcher_monitor_stability",
    "write_yolo_watcher_monitor_stability",
]
