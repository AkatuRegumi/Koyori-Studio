from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import time
from typing import Any

from automation_studio.blueprint_v2 import make_yolo_runtime_foundation_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RUNTIME_FOUNDATION_CONTRACT,
    YOLO_RUNTIME_OP,
    YOLO_RUNTIME_SPEC,
    YOLOBackendResult,
    validate_yolo_recognition_result,
)

YOLO_RUNTIME_FOUNDATION_MATRIX = "yolo_runtime_foundation_matrix_v0_1"
YOLO_RUNTIME_FOUNDATION_REPORT = "yolo_runtime_foundation_report_v0_1"


@dataclass
class YOLOFoundationScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class YOLOFoundationResult:
    ok: bool
    scenarios: list[YOLOFoundationScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_RUNTIME_FOUNDATION_REPORT
    contract: str = YOLO_RUNTIME_FOUNDATION_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "runtime_contract": YOLO_RUNTIME_FOUNDATION_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "scenario_count": len(self.scenarios),
            "scenarios": [item.to_dict() for item in self.scenarios],
            "errors": list(self.errors),
            "boundary": {
                "node_spec": YOLO_RUNTIME_SPEC,
                "runtime_op": YOLO_RUNTIME_OP,
                "default_on": False,
                "host_injected_backend_required": True,
                "explicit_model_required": True,
                "explicit_region_required": True,
                "read_only_result": True,
                "real_input_enabled": False,
                "watcher_enabled": False,
                "subblueprint_enabled": False,
                "persistent_backend_task": False,
            },
        }


def _success_backend(request, _node, _plan):
    return YOLOBackendResult(
        ok=True,
        detections=[
            {"label": "other", "class_id": 1, "confidence": 0.91, "box": {"x": 5, "y": 8, "width": 30, "height": 20}, "coordinate_space": "region"},
            {"label": "target", "class_id": 0, "confidence": 0.96, "box": {"x": 20, "y": 30, "width": 120, "height": 80}, "coordinate_space": "region"},
            {"label": "target", "class_id": 0, "confidence": 0.60, "box": {"x": 200, "y": 100, "width": 60, "height": 40}, "coordinate_space": "region"},
        ],
        backend_id=request.backend_id or "test_host",
        model_id=str(request.model.get("resource_id", request.model.get("path", "")) or ""),
    )


def _miss_backend(request, _node, _plan):
    return YOLOBackendResult(ok=True, detections=[], backend_id=request.backend_id or "test_host")


def run_yolo_runtime_foundation_matrix() -> YOLOFoundationResult:
    started = time.monotonic()
    scenarios: list[YOLOFoundationScenario] = []
    registry = default_registry()
    project = make_yolo_runtime_foundation_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)

    spec = registry.get(YOLO_RUNTIME_SPEC)
    yolo_node = plan.node_map().get("yolo_detect")
    requirements = analyze_runtime_service_requirements(plan)
    node_requirement = next((item for item in requirements.get("node_requirements", []) if item.get("node_id") == "yolo_detect"), {})
    scenarios.append(YOLOFoundationScenario(
        "nodespec_runtimeplan_service_contract",
        bool(
            spec.runtime is not None
            and spec.runtime.op == YOLO_RUNTIME_OP
            and yolo_node is not None
            and yolo_node.op == YOLO_RUNTIME_OP
            and plan.meta.get("yolo_runtime_contract") == YOLO_RUNTIME_FOUNDATION_CONTRACT
            and plan.meta.get("yolo_runtime_default_on") is False
            and node_requirement.get("requires_yolo_backend") is True
            and "yolo_backend" in requirements.get("required_services", [])
        ),
        metrics={"required_services": requirements.get("required_services", [])},
    ))

    closed = run_minimal_runtime_plan(plan)
    scenarios.append(YOLOFoundationScenario(
        "default_gate_rejects",
        bool(not closed.ok and closed.error == "YOLO_RUNTIME_FOUNDATION_DISABLED" and closed.yolo_runtime.get("real_input_enabled") is False),
        metrics={"error": closed.error},
    ))

    no_backend = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True)
    scenarios.append(YOLOFoundationScenario(
        "host_backend_required",
        bool(not no_backend.ok and no_backend.error == "YOLO_RUNTIME_BACKEND_REQUIRED"),
        metrics={"error": no_backend.error},
    ))

    missing_model_project = make_yolo_runtime_foundation_demo_project()
    missing_model_project.edges = [edge for edge in missing_model_project.edges if edge.id != "e_model_yolo"]
    missing_model = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(missing_model_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "explicit_model_binding_required",
        bool(not missing_model.ok and missing_model.error == "YOLO_RUNTIME_MODEL_REQUIRED: yolo_detect"),
        metrics={"error": missing_model.error},
    ))

    missing_path_project = make_yolo_runtime_foundation_demo_project()
    missing_path_project.node_map()["yolo_model"].params["path"] = ""
    missing_path = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(missing_path_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "explicit_model_path_required",
        bool(not missing_path.ok and missing_path.error == "YOLO_RUNTIME_MODEL_PATH_REQUIRED: yolo_detect"),
        metrics={"error": missing_path.error},
    ))

    missing_region_project = make_yolo_runtime_foundation_demo_project()
    missing_region_project.edges = [edge for edge in missing_region_project.edges if edge.id != "e_region_yolo"]
    missing_region = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(missing_region_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "optional_region_binding",
        bool(missing_region.ok and missing_region.recognition_results["yolo_detect"]["matched"]),
        metrics={"error": missing_region.error},
    ))

    invalid_region_project = make_yolo_runtime_foundation_demo_project()
    invalid_region_project.node_map()["yolo_region"].params["height"] = 0
    invalid_region = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(invalid_region_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "positive_region_required",
        bool(not invalid_region.ok and invalid_region.error == "YOLO_RUNTIME_REGION_INVALID: yolo_detect"),
        metrics={"error": invalid_region.error},
    ))

    success = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_success_backend)
    recognition = success.recognition_results.get("yolo_detect", {})
    scenarios.append(YOLOFoundationScenario(
        "injected_backend_read_only_recognition",
        bool(
            success.ok
            and success.visited == ["start", "yolo_detect", "log_match"]
            and recognition.get("matched") is True
            and recognition.get("label") == "target"
            and abs(float(recognition.get("confidence", 0.0)) - 0.96) < 1e-9
            and recognition.get("box", {}).get("x") == 120
            and recognition.get("box", {}).get("y") == 130
            and recognition.get("metadata", {}).get("read_only_result") is True
            and not success.input_results
            and validate_yolo_recognition_result(recognition) == []
        ),
        metrics={"visited": list(success.visited), "recognition": recognition},
    ))

    miss = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_miss_backend)
    scenarios.append(YOLOFoundationScenario(
        "empty_detection_routes_failure",
        bool(miss.ok and miss.visited == ["start", "yolo_detect", "log_no_match"] and miss.recognition_results.get("yolo_detect", {}).get("matched") is False),
        metrics={"visited": list(miss.visited)},
    ))

    filter_project = make_yolo_runtime_foundation_demo_project()
    filter_project.node_map()["yolo_detect"].params["class_filter"] = ["missing"]
    filtered = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(filter_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "class_filter_fail_closed_to_no_match",
        bool(filtered.ok and filtered.visited[-1] == "log_no_match" and filtered.recognition_results.get("yolo_detect", {}).get("detection_count") == 0),
        metrics={"visited": list(filtered.visited)},
    ))

    threshold_project = make_yolo_runtime_foundation_demo_project()
    threshold_project.node_map()["yolo_detect"].params["confidence_threshold"] = 0.99
    threshold = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(threshold_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_success_backend,
    )
    scenarios.append(YOLOFoundationScenario(
        "confidence_threshold_applied",
        bool(threshold.ok and threshold.visited[-1] == "log_no_match"),
        metrics={"visited": list(threshold.visited)},
    ))

    def failing_backend(_request, _node, _plan):
        raise RuntimeError("deterministic YOLO backend failure")

    failed = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=failing_backend)
    recovered = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_success_backend)
    scenarios.append(YOLOFoundationScenario(
        "backend_failure_isolated_and_recoverable",
        bool(
            failed.ok
            and failed.visited[-1] == "log_no_match"
            and failed.yolo_runtime.get("backend_failures") == 1
            and recovered.ok
            and recovered.visited[-1] == "log_match"
            and recovered.yolo_runtime.get("backend_failures") == 0
        ),
        metrics={"failed": list(failed.visited), "recovered": list(recovered.visited)},
    ))

    events = [item for item in success.detection_bus_v2_events if item.get("source_type") == "yolo"]
    event = events[0] if events else {}
    scenarios.append(YOLOFoundationScenario(
        "detection_bus_yolo_envelope",
        bool(
            len(events) == 1
            and event.get("source_op") == YOLO_RUNTIME_OP
            and event.get("payload", {}).get("read_only_result") is True
            and success.yolo_runtime.get("detection_bus_runtime_owner") == "yolo"
            and success.global_watcher_scheduler.get("enabled") is False
        ),
        metrics={"event_count": len(events), "owner": success.yolo_runtime.get("detection_bus_runtime_owner", "")},
    ))

    self_check = run_minimal_runtime_plan(plan, self_check=True, skip_wait=True)
    scenarios.append(YOLOFoundationScenario(
        "self_check_mock_is_structural_only",
        bool(
            self_check.ok
            and self_check.yolo_runtime.get("self_check") is True
            and self_check.yolo_runtime.get("backend_calls") == 0
            and self_check.recognition_results.get("yolo_detect", {}).get("backend") == "self_check_mock"
            and self_check.recognition_results.get("yolo_detect", {}).get("metadata", {}).get("real_input_enabled") is False
        ),
        metrics={"visited": list(self_check.visited)},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return YOLOFoundationResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_yolo_runtime_foundation(result: YOLOFoundationResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != YOLO_RUNTIME_FOUNDATION_REPORT:
        errors.append("unexpected report schema")
    if result.contract != YOLO_RUNTIME_FOUNDATION_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 14:
        errors.append(f"expected 14 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_yolo_runtime_foundation(result: YOLOFoundationResult) -> str:
    lines = [
        "Automation Studio V4.36.5 YOLO Runtime Foundation",
        "=" * 68,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"YOLO runtime: {YOLO_RUNTIME_FOUNDATION_CONTRACT}",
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
        "  node_spec=vision.yolo_detect",
        "  runtime_op=yolo_detect",
        "  explicit_model_required=True",
        "  explicit_region_required=True",
        "  host_injected_backend_required=True",
        "  default_on=False",
        "  recognition_result=read_only",
        "  detection_bus_source_type=yolo",
        "  real_input_enabled=False",
        "  watcher_enabled=False",
        "  subblueprint_enabled=False",
        "  persistent_backend_task=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_runtime_foundation(result: YOLOFoundationResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "yolo_runtime_foundation.json"
    text_path = dest / "yolo_runtime_foundation.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_runtime_foundation(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_RUNTIME_FOUNDATION_MATRIX",
    "YOLO_RUNTIME_FOUNDATION_REPORT",
    "YOLOFoundationScenario",
    "YOLOFoundationResult",
    "run_yolo_runtime_foundation_matrix",
    "validate_yolo_runtime_foundation",
    "render_yolo_runtime_foundation",
    "write_yolo_runtime_foundation",
]
