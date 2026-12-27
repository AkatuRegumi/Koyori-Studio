from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json
import time

from automation_studio.blueprint_v2 import make_ocr_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.ocr_runtime import (
    OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
    OCR_WATCHER_OP,
    OCR_WATCHER_SPEC,
    OCRBackendResult,
)
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements

OCR_WATCHER_MONITOR_LIMITED_MATRIX = "ocr_watcher_monitor_limited_matrix_v0_1"
OCR_WATCHER_MONITOR_LIMITED_REPORT = "ocr_watcher_monitor_limited_report_v0_1"


@dataclass(slots=True)
class OCRWatcherScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OCRWatcherMonitorLimitedResult:
    ok: bool
    scenarios: list[OCRWatcherScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = OCR_WATCHER_MONITOR_LIMITED_REPORT
    contract: str = OCR_WATCHER_MONITOR_LIMITED_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ocr_watcher_monitor_contract": OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


def _backend(text: str = "Automation Studio OCR Watcher", confidence: float = 0.97):
    def execute(request, _node, _plan):
        return OCRBackendResult(
            ok=True,
            text=text,
            confidence=confidence,
            lines=[text] if text else [],
            words=[{"text": text, "confidence": confidence, "box": {"x": 100, "y": 100, "width": 260, "height": 40}}] if text else [],
            boxes=[{"x": 100, "y": 100, "width": 260, "height": 40}] if text else [],
            backend_id=request.backend_id or "matrix_backend",
            detail="deterministic OCR watcher backend",
        )
    return execute


def _plan(*, global_watcher: bool = False):
    return compile_blueprint_v2_to_runtime_plan(
        make_ocr_watcher_monitor_limited_demo_project(global_watcher=global_watcher),
        default_registry(),
    )


def run_ocr_watcher_monitor_limited_matrix() -> OCRWatcherMonitorLimitedResult:
    started = time.monotonic()
    scenarios: list[OCRWatcherScenario] = []
    registry = default_registry()

    spec = registry.get(OCR_WATCHER_SPEC)
    outputs = {item.name for item in spec.outputs}
    scenarios.append(OCRWatcherScenario(
        "node_spec_contract",
        bool(
            spec.runtime is not None
            and spec.runtime.op == OCR_WATCHER_OP
            and spec.runtime.task_type == "watcher"
            and {"result", "text", "confidence", "lines", "words", "boxes"}.issubset(outputs)
            and OCR_WATCHER_MONITOR_LIMITED_CONTRACT in spec.capabilities
            and "watcher" in spec.role_tags
            and "ocr" in spec.role_tags
        ),
        metrics={"op": getattr(spec.runtime, "op", ""), "outputs": sorted(outputs)},
    ))

    plan = _plan()
    node = plan.node_map().get("ocr_watcher")
    req = analyze_runtime_service_requirements(plan)
    node_req = next((item for item in req.get("node_requirements", []) if item.get("node_id") == "ocr_watcher"), {})
    scenarios.append(OCRWatcherScenario(
        "runtime_plan_and_service_requirements",
        bool(
            node is not None
            and node.op == OCR_WATCHER_OP
            and node.task_type == "watcher"
            and node_req.get("requires_ocr_backend") is True
            and node_req.get("requires_watcher_vision_probe") is True
            and "ocr_backend" in req.get("required_services", [])
        ),
        metrics={"op": getattr(node, "op", ""), "blocking": node_req.get("blocking_reasons", [])},
    ))

    run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_backend())
    scenarios.append(OCRWatcherScenario(
        "limited_gate_default_off",
        bool(not run.ok and run.error == "OCR_WATCHER_MONITOR_LIMITED_DISABLED"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    scenarios.append(OCRWatcherScenario(
        "ocr_runtime_gate_still_required",
        bool(not run.ok and run.error == "OCR_RUNTIME_FOUNDATION_DISABLED"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
    )
    scenarios.append(OCRWatcherScenario(
        "backend_injection_required",
        bool(not run.ok and run.error == "OCR_RUNTIME_BACKEND_REQUIRED"),
        detail=run.error,
    ))

    invalid = make_ocr_watcher_monitor_limited_demo_project()
    invalid.node_map()["ocr_region"].params["width"] = 0
    invalid_plan = compile_blueprint_v2_to_runtime_plan(invalid, registry)
    run = run_minimal_runtime_plan(
        invalid_plan,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    scenarios.append(OCRWatcherScenario(
        "explicit_non_empty_region_required",
        bool(not run.ok and run.error == "OCR_RUNTIME_REGION_INVALID: ocr_watcher"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    recognition = run.recognition_results.get("ocr_watcher", {})
    monitor_output = run.data_outputs.get("monitor", {})
    scenarios.append(OCRWatcherScenario(
        "inline_ocr_watcher_monitor_success",
        bool(
            run.ok
            and run.visited == ["start", "ocr_watcher", "monitor", "log_event"]
            and recognition.get("result_type") == "watcher_ocr_text"
            and recognition.get("source_type") == "watcher"
            and recognition.get("matched") is True
            and recognition.get("text") == "Automation Studio OCR Watcher"
            and monitor_output.get("event_found") is True
            and not run.input_results
            and run.ocr_runtime.get("watcher_monitor_limited_runtime_enabled") is True
        ),
        metrics={"visited": list(run.visited), "text": recognition.get("text", ""), "monitor": monitor_output.get("event_found")},
    ))

    miss = run_minimal_runtime_plan(
        plan,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend("unrelated text"),
    )
    miss_recognition = miss.recognition_results.get("ocr_watcher", {})
    scenarios.append(OCRWatcherScenario(
        "text_predicate_miss_is_read_only",
        bool(
            miss.ok
            and miss.visited == ["start", "ocr_watcher", "log_no_event"]
            and miss_recognition.get("matched") is False
            and miss_recognition.get("predicate_reason") == "not_contains"
            and not miss.input_results
        ),
        metrics={"visited": list(miss.visited), "reason": miss_recognition.get("predicate_reason", "")},
    ))

    events = [item for item in run.detection_bus_v2_events if item.get("source_op") == OCR_WATCHER_OP]
    event = events[0] if events else {}
    scenarios.append(OCRWatcherScenario(
        "detection_bus_read_only_watcher_envelope",
        bool(
            len(events) == 1
            and event.get("source") == "watcher.ocr_text"
            and event.get("source_type") == "watcher"
            and event.get("payload", {}).get("text") == "Automation Studio OCR Watcher"
            and event.get("payload", {}).get("read_only_result") is True
            and event.get("target_provenance", {}).get("read_only") is True
        ),
        metrics={"event_count": len(events), "source": event.get("source", "")},
    ))

    global_plan = _plan(global_watcher=True)
    global_run = run_minimal_runtime_plan(
        global_plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    scenarios.append(OCRWatcherScenario(
        "global_watcher_limited_success",
        bool(
            global_run.ok
            and global_run.visited == ["log_event"]
            and global_run.global_watcher_scheduler.get("trigger_count") == 1
            and global_run.ocr_runtime.get("global_watcher_scheduler_coupled") is True
            and global_run.global_watcher_scheduler.get("temporary_state_empty") is True
            and not global_run.input_results
        ),
        metrics={"visited": list(global_run.visited), "triggers": global_run.global_watcher_scheduler.get("trigger_count")},
    ))

    global_closed = run_minimal_runtime_plan(
        global_plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
        ocr_runtime_enabled=True,
        ocr_executor=_backend(),
    )
    scenarios.append(OCRWatcherScenario(
        "global_watcher_requires_limited_gate",
        bool(not global_closed.ok and global_closed.error == "OCR_WATCHER_MONITOR_LIMITED_DISABLED"),
        detail=global_closed.error,
    ))

    control = create_run_control(run_timeout_ms=0)
    control.request_stop("ocr_watcher_matrix_stop")
    stopped = run_minimal_runtime_plan(
        global_plan,
        skip_wait=False,
        run_control=control,
        global_watcher_scheduler_enabled=True,
        ocr_runtime_enabled=True,
        ocr_watcher_monitor_limited_enabled=True,
        ocr_executor=_backend(),
    )
    scenarios.append(OCRWatcherScenario(
        "stop_cleanup_no_residual_state",
        bool(
            not stopped.ok
            and stopped.run_state == "stopped"
            and stopped.global_watcher_scheduler.get("temporary_state_empty") is True
            and stopped.ocr_runtime.get("persistent_backend_task") is False
            and not stopped.input_results
        ),
        metrics={"run_state": stopped.run_state, "backend_calls": stopped.ocr_runtime.get("backend_calls")},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return OCRWatcherMonitorLimitedResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_ocr_watcher_monitor_limited(result: OCRWatcherMonitorLimitedResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != OCR_WATCHER_MONITOR_LIMITED_REPORT:
        errors.append("unexpected report schema")
    if result.contract != OCR_WATCHER_MONITOR_LIMITED_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 12:
        errors.append(f"expected 12 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_ocr_watcher_monitor_limited(result: OCRWatcherMonitorLimitedResult) -> str:
    lines = [
        "Automation Studio V4.36.3 OCR Watcher / Monitor Limited Enablement",
        "=" * 78,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Runtime contract: {OCR_WATCHER_MONITOR_LIMITED_CONTRACT}",
        f"OK: {result.ok}",
        f"Elapsed: {result.elapsed_ms}ms",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  watcher_spec=watcher.ocr_text",
        "  watcher_op=watcher_ocr_text",
        "  monitor_consumer=monitor.poll_once",
        "  runtime_gate_default_on=False",
        "  ocr_runtime_gate_still_required=True",
        "  host_backend_required=True",
        "  read_only_result=True",
        "  real_input_enabled=False",
        "  subblueprint_ocr_enabled=False",
        "  persistent_backend_task=False",
        "  yolo_runtime_enabled=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_ocr_watcher_monitor_limited(
    result: OCRWatcherMonitorLimitedResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "ocr_watcher_monitor_limited.json"
    text_path = dest / "ocr_watcher_monitor_limited.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_ocr_watcher_monitor_limited(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OCR_WATCHER_MONITOR_LIMITED_MATRIX",
    "OCR_WATCHER_MONITOR_LIMITED_REPORT",
    "OCRWatcherScenario",
    "OCRWatcherMonitorLimitedResult",
    "run_ocr_watcher_monitor_limited_matrix",
    "validate_ocr_watcher_monitor_limited",
    "render_ocr_watcher_monitor_limited",
    "write_ocr_watcher_monitor_limited",
]
