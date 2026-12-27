from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json
import time

from automation_studio.blueprint_v2 import make_yolo_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
    YOLO_WATCHER_OP,
    YOLO_WATCHER_SPEC,
    YOLOBackendResult,
)

YOLO_WATCHER_MONITOR_LIMITED_MATRIX = "yolo_watcher_monitor_limited_matrix_v0_1"
YOLO_WATCHER_MONITOR_LIMITED_REPORT = "yolo_watcher_monitor_limited_report_v0_1"


@dataclass(slots=True)
class YOLOWatcherScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLOWatcherMonitorLimitedResult:
    ok: bool
    scenarios: list[YOLOWatcherScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_WATCHER_MONITOR_LIMITED_REPORT
    contract: str = YOLO_WATCHER_MONITOR_LIMITED_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "yolo_watcher_monitor_contract": YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


def _backend(*, detections: list[dict[str, Any]] | None = None, ok: bool = True):
    rows = detections if detections is not None else [{
        "label": "target",
        "class_id": 0,
        "confidence": 0.96,
        "box": {"x": 24, "y": 30, "width": 120, "height": 80},
        "coordinate_space": "region",
    }]

    def execute(request, _node, _plan):
        return YOLOBackendResult(
            ok=ok,
            detections=[dict(item) for item in rows],
            backend_id=request.backend_id or "matrix_backend",
            model_id=str(request.model.get("resource_id", request.model.get("path", "")) or "matrix_model"),
            detail="deterministic YOLO watcher backend",
        )

    return execute


def _plan(*, global_watcher: bool = False):
    return compile_blueprint_v2_to_runtime_plan(
        make_yolo_watcher_monitor_limited_demo_project(global_watcher=global_watcher),
        default_registry(),
    )


def run_yolo_watcher_monitor_limited_matrix() -> YOLOWatcherMonitorLimitedResult:
    started = time.monotonic()
    scenarios: list[YOLOWatcherScenario] = []
    registry = default_registry()

    spec = registry.get(YOLO_WATCHER_SPEC)
    outputs = {item.name for item in spec.outputs}
    scenarios.append(YOLOWatcherScenario(
        "node_spec_contract",
        bool(
            spec.runtime is not None
            and spec.runtime.op == YOLO_WATCHER_OP
            and spec.runtime.task_type == "watcher"
            and {"result", "matched", "confidence", "point", "box", "detections", "detection_count", "label", "class_id"}.issubset(outputs)
            and YOLO_WATCHER_MONITOR_LIMITED_CONTRACT in spec.capabilities
            and "watcher" in spec.role_tags
            and "yolo" in spec.role_tags
        ),
        metrics={"op": getattr(spec.runtime, "op", ""), "outputs": sorted(outputs)},
    ))

    plan = _plan()
    node = plan.node_map().get("yolo_watcher")
    req = analyze_runtime_service_requirements(plan)
    node_req = next((item for item in req.get("node_requirements", []) if item.get("node_id") == "yolo_watcher"), {})
    scenarios.append(YOLOWatcherScenario(
        "runtime_plan_and_service_requirements",
        bool(
            node is not None
            and node.op == YOLO_WATCHER_OP
            and node.task_type == "watcher"
            and node_req.get("requires_yolo_backend") is True
            and node_req.get("requires_watcher_vision_probe") is True
            and "yolo_backend" in req.get("required_services", [])
        ),
        metrics={"op": getattr(node, "op", ""), "blocking": node_req.get("blocking_reasons", [])},
    ))

    run = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_backend())
    scenarios.append(YOLOWatcherScenario(
        "limited_gate_default_off",
        bool(not run.ok and run.error == "YOLO_WATCHER_MONITOR_LIMITED_DISABLED"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(),
    )
    scenarios.append(YOLOWatcherScenario(
        "yolo_runtime_gate_still_required",
        bool(not run.ok and run.error == "YOLO_RUNTIME_FOUNDATION_DISABLED"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
    )
    scenarios.append(YOLOWatcherScenario(
        "backend_injection_required",
        bool(not run.ok and run.error == "YOLO_RUNTIME_BACKEND_REQUIRED"),
        detail=run.error,
    ))

    invalid = make_yolo_watcher_monitor_limited_demo_project()
    invalid.node_map()["yolo_region"].params["width"] = 0
    invalid_plan = compile_blueprint_v2_to_runtime_plan(invalid, registry)
    run = run_minimal_runtime_plan(
        invalid_plan,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(),
    )
    scenarios.append(YOLOWatcherScenario(
        "explicit_model_and_non_empty_region_required",
        bool(not run.ok and run.error == "YOLO_RUNTIME_REGION_INVALID: yolo_watcher"),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(
        plan,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(),
    )
    recognition = run.recognition_results.get("yolo_watcher", {})
    monitor_output = run.data_outputs.get("monitor", {})
    scenarios.append(YOLOWatcherScenario(
        "inline_yolo_watcher_monitor_success",
        bool(
            run.ok
            and run.visited == ["start", "yolo_watcher", "monitor", "log_event"]
            and recognition.get("result_type") == "watcher_yolo_detect"
            and recognition.get("source_type") == "watcher"
            and recognition.get("matched") is True
            and recognition.get("label") == "target"
            and recognition.get("class_id") == 0
            and monitor_output.get("event_found") is True
            and not run.input_results
            and run.yolo_runtime.get("watcher_monitor_limited_runtime_enabled") is True
        ),
        metrics={"visited": list(run.visited), "label": recognition.get("label", ""), "monitor": monitor_output.get("event_found")},
    ))

    miss = run_minimal_runtime_plan(
        plan,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(detections=[]),
    )
    miss_recognition = miss.recognition_results.get("yolo_watcher", {})
    scenarios.append(YOLOWatcherScenario(
        "no_detection_is_read_only_no_event",
        bool(
            miss.ok
            and miss.visited == ["start", "yolo_watcher", "log_no_event"]
            and miss_recognition.get("matched") is False
            and miss_recognition.get("predicate_reason") == "no_detection"
            and not miss.input_results
        ),
        metrics={"visited": list(miss.visited), "reason": miss_recognition.get("predicate_reason", "")},
    ))

    events = [item for item in run.detection_bus_v2_events if item.get("source_op") == YOLO_WATCHER_OP]
    event = events[0] if events else {}
    scenarios.append(YOLOWatcherScenario(
        "detection_bus_read_only_watcher_envelope",
        bool(
            len(events) == 1
            and event.get("source") == "watcher.yolo_detect"
            and event.get("source_type") == "watcher"
            and event.get("payload", {}).get("label") == "target"
            and event.get("payload", {}).get("class_id") == 0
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
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(),
    )
    scenarios.append(YOLOWatcherScenario(
        "global_watcher_limited_success",
        bool(
            global_run.ok
            and global_run.visited == ["log_event"]
            and global_run.global_watcher_scheduler.get("trigger_count") == 1
            and global_run.yolo_runtime.get("global_watcher_scheduler_coupled") is True
            and global_run.global_watcher_scheduler.get("temporary_state_empty") is True
            and not global_run.input_results
        ),
        metrics={"visited": list(global_run.visited), "triggers": global_run.global_watcher_scheduler.get("trigger_count")},
    ))

    global_closed = run_minimal_runtime_plan(
        global_plan,
        skip_wait=True,
        global_watcher_scheduler_enabled=True,
        yolo_runtime_enabled=True,
        yolo_executor=_backend(),
    )
    scenarios.append(YOLOWatcherScenario(
        "global_watcher_requires_limited_gate",
        bool(not global_closed.ok and global_closed.error == "YOLO_WATCHER_MONITOR_LIMITED_DISABLED"),
        detail=global_closed.error,
    ))

    control = create_run_control(run_timeout_ms=0)
    control.request_stop("yolo_watcher_matrix_stop")
    stopped = run_minimal_runtime_plan(
        global_plan,
        skip_wait=False,
        run_control=control,
        global_watcher_scheduler_enabled=True,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend(),
    )
    scenarios.append(YOLOWatcherScenario(
        "stop_cleanup_no_residual_state",
        bool(
            not stopped.ok
            and stopped.run_state == "stopped"
            and stopped.global_watcher_scheduler.get("temporary_state_empty") is True
            and stopped.yolo_runtime.get("persistent_backend_task") is False
            and not stopped.input_results
        ),
        metrics={"run_state": stopped.run_state, "backend_calls": stopped.yolo_runtime.get("backend_calls")},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return YOLOWatcherMonitorLimitedResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_yolo_watcher_monitor_limited(result: YOLOWatcherMonitorLimitedResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != YOLO_WATCHER_MONITOR_LIMITED_REPORT:
        errors.append("unexpected report schema")
    if result.contract != YOLO_WATCHER_MONITOR_LIMITED_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 12:
        errors.append(f"expected 12 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_yolo_watcher_monitor_limited(result: YOLOWatcherMonitorLimitedResult) -> str:
    lines = [
        "Automation Studio V4.36.7 YOLO Watcher / Monitor Limited Enablement",
        "=" * 78,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"Runtime contract: {YOLO_WATCHER_MONITOR_LIMITED_CONTRACT}",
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
        "  watcher_spec=watcher.yolo_detect",
        "  watcher_op=watcher_yolo_detect",
        "  monitor_consumer=monitor.poll_once",
        "  runtime_gate_default_on=False",
        "  yolo_runtime_gate_still_required=True",
        "  explicit_local_model_required=True",
        "  explicit_region_required=True",
        "  host_backend_required=True",
        "  read_only_result=True",
        "  real_input_enabled=False",
        "  subblueprint_yolo_enabled=False",
        "  persistent_backend_task=False",
        "  global_watcher_scheduler_default_on=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_watcher_monitor_limited(
    result: YOLOWatcherMonitorLimitedResult,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "yolo_watcher_monitor_limited.json"
    text_path = dest / "yolo_watcher_monitor_limited.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_watcher_monitor_limited(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_WATCHER_MONITOR_LIMITED_MATRIX",
    "YOLO_WATCHER_MONITOR_LIMITED_REPORT",
    "YOLOWatcherScenario",
    "YOLOWatcherMonitorLimitedResult",
    "run_yolo_watcher_monitor_limited_matrix",
    "validate_yolo_watcher_monitor_limited",
    "render_yolo_watcher_monitor_limited",
    "write_yolo_watcher_monitor_limited",
]
