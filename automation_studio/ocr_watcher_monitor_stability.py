from __future__ import annotations

import gc
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2 import make_ocr_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.ocr_runtime import (
    OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
    OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
    OCRBackendResult,
)
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import RuntimeRunResult, run_minimal_runtime_plan

OCR_WATCHER_MONITOR_STABILITY_MATRIX = "ocr_watcher_monitor_stability_matrix_v0_1"
OCR_WATCHER_MONITOR_STABILITY_REPORT = "ocr_watcher_monitor_stability_report_v0_1"
OCR_WATCHER_MONITOR_STABILITY_JSON = "ocr_watcher_monitor_stability.json"
OCR_WATCHER_MONITOR_STABILITY_TEXT = "ocr_watcher_monitor_stability.txt"


@dataclass(slots=True)
class OCRWatcherStabilityScenario:
    name: str
    ok: bool
    runs: int = 0
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OCRWatcherMonitorStabilityResult:
    ok: bool
    cycles: int
    elapsed_ms: int
    scenarios: list[OCRWatcherStabilityScenario]
    backend_calls: int
    backend_initializations: int
    backend_failures: int
    recoveries: int
    thread_delta: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = OCR_WATCHER_MONITOR_STABILITY_REPORT
    contract: str = OCR_WATCHER_MONITOR_STABILITY_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "runtime_contract": OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
            "diagnostics_schema": OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
            "ok": self.ok,
            "cycles": self.cycles,
            "elapsed_ms": self.elapsed_ms,
            "backend_calls": self.backend_calls,
            "backend_initializations": self.backend_initializations,
            "backend_failures": self.backend_failures,
            "recoveries": self.recoveries,
            "thread_delta": self.thread_delta,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


class _StatefulOCRBackend:
    """Deterministic host-owned backend used to verify reuse and recovery."""

    def __init__(self) -> None:
        self.initialization_count = 0
        self.calls = 0
        self.failures = 0
        self.recoveries = 0
        self._recovery_pending = False
        self._next_outcome = "hit"

    def set_next(self, outcome: str) -> None:
        self._next_outcome = str(outcome or "hit")

    def __call__(self, request, _node, _plan):
        if self.initialization_count == 0:
            self.initialization_count = 1
        self.calls += 1
        outcome = self._next_outcome
        self._next_outcome = "hit"
        if outcome == "exception":
            self.failures += 1
            self._recovery_pending = True
            raise RuntimeError("deterministic OCR stability exception")
        if outcome == "failure":
            self.failures += 1
            self._recovery_pending = True
            return OCRBackendResult(
                ok=False,
                backend_id="stability_backend",
                detail="deterministic backend failure",
                raw={
                    "error_code": "deterministic_failure",
                    "adapter_diagnostics": self._adapter_diagnostics(),
                },
            )
        text = "unrelated text" if outcome == "miss" else "Automation Studio OCR Watcher"
        if self._recovery_pending:
            self.recoveries += 1
            self._recovery_pending = False
        return OCRBackendResult(
            ok=True,
            text=text,
            confidence=0.97,
            lines=[text],
            words=[{
                "text": text,
                "confidence": 0.97,
                "box": {"x": 100, "y": 100, "width": 260, "height": 40},
            }],
            boxes=[{"x": 100, "y": 100, "width": 260, "height": 40}],
            backend_id="stability_backend",
            detail=f"outcome={outcome}",
            raw={
                "error_code": "",
                "adapter_diagnostics": self._adapter_diagnostics(),
            },
        )

    def _adapter_diagnostics(self) -> dict[str, Any]:
        return {
            "engine_ready": self.initialization_count == 1,
            "engine_initialization_count": self.initialization_count,
            "recognize_count": self.calls,
            "provider": "deterministic_stability_backend",
            "engine_reused": self.initialization_count == 1 and self.calls > 1,
        }


def _plan(*, global_watcher: bool = False):
    project = make_ocr_watcher_monitor_limited_demo_project(global_watcher=global_watcher)
    return compile_blueprint_v2_to_runtime_plan(project, default_registry())


def _run(plan, backend: _StatefulOCRBackend, *, control=None, skip_wait: bool = True) -> RuntimeRunResult:
    return run_minimal_runtime_plan(
        plan,
        skip_wait=skip_wait,
        run_control=control,
        global_watcher_scheduler_enabled=bool(plan.meta.get("global_watcher_scheduler_enabled", False)),
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=backend,
    )


def _diag(run: RuntimeRunResult) -> dict[str, Any]:
    return dict(run.ocr_runtime or {})


def _diagnostics_complete(run: RuntimeRunResult, *, expected_matched: bool | None = None) -> bool:
    diag = _diag(run)
    calls = diag.get("backend_call_records", []) if isinstance(diag.get("backend_call_records"), list) else []
    watchers = diag.get("watcher_diagnostics", []) if isinstance(diag.get("watcher_diagnostics"), list) else []
    if diag.get("diagnostics_contract") != OCR_WATCHER_MONITOR_STABILITY_CONTRACT:
        return False
    if diag.get("diagnostics_schema") != OCR_RUNTIME_DIAGNOSTICS_SCHEMA:
        return False
    if not calls or not watchers:
        return False
    call = calls[-1]
    watcher = watchers[-1]
    required_call = {
        "node_id", "backend", "backend_ok", "elapsed_ms", "matched",
        "predicate_reason", "confidence", "text_length", "text_preview",
        "line_count", "word_count", "box_count", "read_only",
    }
    required_watcher = {
        "node_id", "watcher_name", "backend", "backend_ok", "elapsed_ms",
        "matched", "predicate_reason", "confidence", "text_length",
        "text_preview", "event_id", "read_only",
    }
    if not required_call.issubset(call) or not required_watcher.issubset(watcher):
        return False
    if expected_matched is not None and bool(watcher.get("matched")) is not expected_matched:
        return False
    return bool(call.get("read_only") is True and watcher.get("read_only") is True)


def run_ocr_watcher_monitor_stability_matrix(*, cycles: int = 60) -> OCRWatcherMonitorStabilityResult:
    started = time.perf_counter()
    scenarios: list[OCRWatcherStabilityScenario] = []
    backend = _StatefulOCRBackend()
    inline_plan = _plan()
    global_plan = _plan(global_watcher=True)
    initial_threads = threading.active_count()
    cycle_count = max(12, int(cycles))

    hit = _run(inline_plan, backend)
    hit_diag = _diag(hit)
    scenarios.append(OCRWatcherStabilityScenario(
        "hit_diagnostics_contract",
        bool(
            hit.ok
            and hit.visited == ["start", "ocr_watcher", "monitor", "log_event"]
            and _diagnostics_complete(hit, expected_matched=True)
            and hit_diag.get("backend_failures") == 0
            and hit_diag.get("watcher_detection_bus_event_count") == 1
            and not hit.input_results
        ),
        runs=1,
        metrics={
            "visited": list(hit.visited),
            "backend_calls": hit_diag.get("backend_calls"),
            "diagnostics": hit_diag.get("watcher_diagnostics", []),
        },
    ))

    backend.set_next("miss")
    miss = _run(inline_plan, backend)
    miss_diag = _diag(miss)
    miss_rows = miss_diag.get("watcher_diagnostics", []) if isinstance(miss_diag.get("watcher_diagnostics"), list) else []
    miss_row = miss_rows[-1] if miss_rows else {}
    scenarios.append(OCRWatcherStabilityScenario(
        "miss_reason_and_text_preview",
        bool(
            miss.ok
            and miss.visited == ["start", "ocr_watcher", "log_no_event"]
            and _diagnostics_complete(miss, expected_matched=False)
            and miss_row.get("predicate_reason") == "not_contains"
            and miss_row.get("text_preview") == "unrelated text"
            and not miss.input_results
        ),
        runs=1,
        metrics={"visited": list(miss.visited), "diagnostic": miss_row},
    ))

    reuse_runs = max(8, min(32, cycle_count // 2))
    reuse_ok = True
    for _ in range(reuse_runs):
        run = _run(inline_plan, backend)
        reuse_ok = reuse_ok and run.ok and _diagnostics_complete(run, expected_matched=True) and not run.input_results
    scenarios.append(OCRWatcherStabilityScenario(
        "host_backend_reused_across_runs",
        bool(reuse_ok and backend.initialization_count == 1 and backend.calls >= reuse_runs + 2),
        runs=reuse_runs,
        metrics={
            "backend_calls": backend.calls,
            "backend_initializations": backend.initialization_count,
            "engine_reused": backend.initialization_count == 1 and backend.calls > 1,
        },
    ))

    alternating_runs = max(12, cycle_count)
    alternating_ok = True
    hit_count = 0
    miss_count = 0
    for index in range(alternating_runs):
        expected_hit = index % 2 == 0
        backend.set_next("hit" if expected_hit else "miss")
        run = _run(inline_plan, backend)
        expected_path = ["start", "ocr_watcher", "monitor", "log_event"] if expected_hit else ["start", "ocr_watcher", "log_no_event"]
        alternating_ok = alternating_ok and run.ok and run.visited == expected_path and _diagnostics_complete(run, expected_matched=expected_hit) and not run.input_results
        hit_count += int(expected_hit)
        miss_count += int(not expected_hit)
    scenarios.append(OCRWatcherStabilityScenario(
        "alternating_hit_miss_determinism",
        bool(alternating_ok and hit_count and miss_count),
        runs=alternating_runs,
        metrics={"hits": hit_count, "misses": miss_count},
    ))

    backend.set_next("failure")
    failed = _run(inline_plan, backend)
    recovered = _run(inline_plan, backend)
    failed_diag = _diag(failed)
    recovered_diag = _diag(recovered)
    scenarios.append(OCRWatcherStabilityScenario(
        "backend_failure_then_recovery",
        bool(
            failed.ok
            and failed.visited == ["start", "ocr_watcher", "log_no_event"]
            and failed_diag.get("backend_failures") == 1
            and recovered.ok
            and recovered.visited == ["start", "ocr_watcher", "monitor", "log_event"]
            and recovered_diag.get("backend_failures") == 0
            and backend.initialization_count == 1
        ),
        runs=2,
        metrics={"failed": failed_diag, "recovered": recovered_diag},
    ))

    backend.set_next("exception")
    raised = _run(inline_plan, backend)
    exception_recovery = _run(inline_plan, backend)
    raised_diag = _diag(raised)
    scenarios.append(OCRWatcherStabilityScenario(
        "backend_exception_isolated_and_recoverable",
        bool(
            raised.ok
            and raised.visited == ["start", "ocr_watcher", "log_no_event"]
            and raised_diag.get("backend_failures") == 1
            and exception_recovery.ok
            and exception_recovery.visited == ["start", "ocr_watcher", "monitor", "log_event"]
            and backend.initialization_count == 1
        ),
        runs=2,
        metrics={"exception_error": raised.error, "recovery_path": list(exception_recovery.visited)},
    ))

    global_hit = _run(global_plan, backend, skip_wait=True)
    global_diag = _diag(global_hit)
    scenarios.append(OCRWatcherStabilityScenario(
        "global_watcher_diagnostics_and_cleanup",
        bool(
            global_hit.ok
            and global_hit.visited == ["log_event"]
            and global_hit.global_watcher_scheduler.get("temporary_state_empty") is True
            and global_diag.get("temporary_state_empty") is True
            and _diagnostics_complete(global_hit, expected_matched=True)
            and not global_hit.input_results
        ),
        runs=1,
        metrics={
            "scheduler": dict(global_hit.global_watcher_scheduler or {}),
            "diagnostics": global_diag.get("watcher_diagnostics", []),
        },
    ))

    # A short real cooperative wait with OCR misses should poll repeatedly but
    # keep the in-run diagnostics buffer bounded and leave no scheduler state.
    global_miss_plan = _plan(global_watcher=True)
    global_miss_plan.node_map()["wait"].params["seconds"] = 0.12
    if global_miss_plan.watchers:
        global_miss_plan.watchers[0].interval_ms = 5
    backend.set_next("miss")
    original_call = backend.__call__
    # Keep returning misses for this one run.
    def miss_executor(request, node, plan):
        backend.set_next("miss")
        return original_call(request, node, plan)
    multi_poll = run_minimal_runtime_plan(
        global_miss_plan,
        skip_wait=False,
        global_watcher_scheduler_enabled=True,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=miss_executor,
    )
    multi_diag = _diag(multi_poll)
    record_count = int(multi_diag.get("backend_call_record_count", 0) or 0)
    scenarios.append(OCRWatcherStabilityScenario(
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
            control.request_stop("ocr_stability_stop")
        else:
            control.request_cancel("ocr_stability_cancel")
        interrupted = _run(global_plan, backend, control=control, skip_wait=False)
        interrupt_ok = interrupt_ok and (not interrupted.ok) and interrupted.run_state == expected_state and interrupted.global_watcher_scheduler.get("temporary_state_empty") is True and _diag(interrupted).get("temporary_state_empty") is True and not interrupted.input_results
        interrupt_metrics[kind] = {"state": interrupted.run_state, "error": interrupted.error}
    # Make timeout deterministic across fast and slow machines: keep the OCR
    # watcher missing so it cannot jump over the cooperative wait, then expire
    # the run while the wait node is yielding control back to RunControl.
    timeout_plan = _plan(global_watcher=True)
    timeout_plan.node_map()["wait"].params["seconds"] = 0.20
    if timeout_plan.watchers:
        timeout_plan.watchers[0].interval_ms = 5
    timeout_control = create_run_control(run_timeout_ms=20)

    def timeout_miss_executor(request, node, plan):
        backend.set_next("miss")
        return backend(request, node, plan)

    timed = run_minimal_runtime_plan(
        timeout_plan,
        skip_wait=False,
        run_control=timeout_control,
        global_watcher_scheduler_enabled=True,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=timeout_miss_executor,
    )
    interrupt_ok = interrupt_ok and (not timed.ok) and timed.run_state == "timeout" and timed.global_watcher_scheduler.get("temporary_state_empty") is True and _diag(timed).get("temporary_state_empty") is True and not timed.input_results
    interrupt_metrics["timeout"] = {"state": timed.run_state, "error": timed.error}
    scenarios.append(OCRWatcherStabilityScenario(
        "stop_cancel_timeout_cleanup",
        bool(interrupt_ok),
        runs=3,
        metrics=interrupt_metrics,
    ))

    gc.collect()
    thread_delta = threading.active_count() - initial_threads
    all_runs_no_input = all(not item.metrics.get("input_results") for item in scenarios)
    scenarios.append(OCRWatcherStabilityScenario(
        "read_only_no_thread_or_input_expansion",
        bool(thread_delta == 0 and all_runs_no_input),
        runs=cycle_count,
        metrics={
            "thread_delta": thread_delta,
            "real_input_enabled": False,
            "subblueprint_ocr_enabled": False,
            "persistent_backend_task": False,
            "yolo_runtime_enabled": False,
        },
    ))

    errors = [item.name for item in scenarios if not item.ok]
    elapsed_ms = int((time.perf_counter() - started) * 1000.0)
    return OCRWatcherMonitorStabilityResult(
        ok=not errors,
        cycles=cycle_count,
        elapsed_ms=elapsed_ms,
        scenarios=scenarios,
        backend_calls=backend.calls,
        backend_initializations=backend.initialization_count,
        backend_failures=backend.failures,
        recoveries=backend.recoveries,
        thread_delta=thread_delta,
        errors=errors,
    )


def validate_ocr_watcher_monitor_stability(result: OCRWatcherMonitorStabilityResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != OCR_WATCHER_MONITOR_STABILITY_REPORT:
        errors.append("unexpected report schema")
    if result.contract != OCR_WATCHER_MONITOR_STABILITY_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 10:
        errors.append(f"expected 10 scenarios, got {len(result.scenarios)}")
    if result.backend_initializations != 1:
        errors.append(f"expected one backend initialization, got {result.backend_initializations}")
    if result.thread_delta != 0:
        errors.append(f"thread delta must remain zero, got {result.thread_delta}")
    return list(dict.fromkeys(errors))


def render_ocr_watcher_monitor_stability(result: OCRWatcherMonitorStabilityResult) -> str:
    lines = [
        "Automation Studio V4.36.4 OCR Watcher / Monitor Stability & UI Diagnostics",
        "=" * 84,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Runtime contract: {OCR_WATCHER_MONITOR_STABILITY_CONTRACT}",
        f"Diagnostics schema: {OCR_RUNTIME_DIAGNOSTICS_SCHEMA}",
        f"OK: {result.ok}",
        f"Cycles: {result.cycles}",
        f"Elapsed: {result.elapsed_ms}ms",
        f"Backend calls/initializations/failures/recoveries: {result.backend_calls}/{result.backend_initializations}/{result.backend_failures}/{result.recoveries}",
        f"Thread delta: {result.thread_delta}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name}: runs={item.runs} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  OCR Watcher / Monitor remains default-off and read-only.",
        "  Host backend is reused by the owning UI session; no persistent Runner task is created.",
        "  Diagnostics expose backend latency, predicate reason, text preview, confidence and event ids.",
        "  Real input, SubBlueprint OCR and YOLO remain disabled.",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_ocr_watcher_monitor_stability(
    result: OCRWatcherMonitorStabilityResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / OCR_WATCHER_MONITOR_STABILITY_JSON
    text_path = dest / OCR_WATCHER_MONITOR_STABILITY_TEXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_ocr_watcher_monitor_stability(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OCR_WATCHER_MONITOR_STABILITY_MATRIX",
    "OCR_WATCHER_MONITOR_STABILITY_REPORT",
    "OCRWatcherStabilityScenario",
    "OCRWatcherMonitorStabilityResult",
    "run_ocr_watcher_monitor_stability_matrix",
    "validate_ocr_watcher_monitor_stability",
    "render_ocr_watcher_monitor_stability",
    "write_ocr_watcher_monitor_stability",
]
