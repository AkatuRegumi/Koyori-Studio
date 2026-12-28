from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
import json
import time

from automation_studio.blueprint_v2 import make_ocr_runtime_foundation_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.compiler import RuntimePlanCompileError
from automation_studio.runtime_plan.ocr_runtime import (
    OCR_BACKEND_REQUEST_SCHEMA,
    OCR_BACKEND_RESULT_SCHEMA,
    OCR_RECOGNITION_RESULT_CONTRACT,
    OCR_RUNTIME_FOUNDATION_CONTRACT,
    OCR_RUNTIME_OP,
    OCR_RUNTIME_SPEC,
    OCRBackendResult,
    validate_ocr_recognition_result,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

OCR_RUNTIME_FOUNDATION_MATRIX = "ocr_runtime_foundation_matrix_v0_1"
OCR_RUNTIME_FOUNDATION_REPORT = "ocr_runtime_foundation_report_v0_1"


@dataclass(slots=True)
class OCRFoundationScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OCRFoundationResult:
    ok: bool
    scenarios: list[OCRFoundationScenario]
    elapsed_ms: int
    errors: list[str] = field(default_factory=list)
    schema_version: str = OCR_RUNTIME_FOUNDATION_REPORT
    contract: str = OCR_RUNTIME_FOUNDATION_MATRIX

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ocr_runtime_contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
            "backend_request_schema": OCR_BACKEND_REQUEST_SCHEMA,
            "backend_result_schema": OCR_BACKEND_RESULT_SCHEMA,
            "recognition_contract": OCR_RECOGNITION_RESULT_CONTRACT,
            "ok": self.ok,
            "elapsed_ms": self.elapsed_ms,
            "errors": list(self.errors),
            "scenarios": [asdict(item) for item in self.scenarios],
        }


def _project():
    return make_ocr_runtime_foundation_demo_project()


def _plan(project=None):
    return compile_blueprint_v2_to_runtime_plan(project or _project(), default_registry())


def _success_backend(request, _node, _plan):
    return OCRBackendResult(
        ok=True,
        text="Automation Studio OCR foundation",
        confidence=0.97,
        lines=["Automation Studio OCR foundation"],
        words=[
            {"text": "Automation", "confidence": 0.98, "box": {"x": 100, "y": 100, "width": 110, "height": 30}},
            {"text": "Studio", "confidence": 0.96, "box": {"x": 215, "y": 100, "width": 70, "height": 30}},
        ],
        boxes=[{"x": 100, "y": 100, "width": 185, "height": 30}],
        backend_id=request.backend_id or "matrix_backend",
        detail="deterministic injected backend",
    )


def run_ocr_runtime_foundation_matrix() -> OCRFoundationResult:
    started = time.monotonic()
    scenarios: list[OCRFoundationScenario] = []
    registry = default_registry()

    spec = registry.get(OCR_RUNTIME_SPEC)
    input_ports = {item.name: item for item in spec.inputs}
    output_ports = {item.name: item for item in spec.outputs}
    scenarios.append(OCRFoundationScenario(
        "node_spec_contract",
        bool(
            spec.runtime is not None
            and spec.runtime.op == OCR_RUNTIME_OP
            and input_ports.get("region") is not None
            and not input_ports["region"].required  # Conditional on active_target_client.
            and {"result", "text", "confidence", "lines", "words", "boxes"}.issubset(output_ports)
            and "ocr_runtime_foundation_v0_1" in spec.capabilities
        ),
        metrics={"op": spec.runtime.op if spec.runtime else "", "inputs": sorted(input_ports), "outputs": sorted(output_ports)},
    ))

    plan = _plan()
    ocr_node = plan.node_map().get("ocr_read")
    scenarios.append(OCRFoundationScenario(
        "runtime_plan_compile_contract",
        bool(
            ocr_node is not None
            and ocr_node.op == OCR_RUNTIME_OP
            and ocr_node.task_type == "probe"
            and "region" in ocr_node.input_bindings
            and plan.meta.get("ocr_runtime_contract") == OCR_RUNTIME_FOUNDATION_CONTRACT
            and plan.meta.get("ocr_runtime_default_on") is False
        ),
        metrics={"op": getattr(ocr_node, "op", ""), "meta": plan.meta.get("ocr_runtime_contract", "")},
    ))

    run = run_minimal_runtime_plan(plan)
    scenarios.append(OCRFoundationScenario(
        "runner_gate_default_off",
        bool(not run.ok and run.error == "OCR_RUNTIME_FOUNDATION_DISABLED" and run.ocr_runtime.get("runtime_enabled") is False),
        detail=run.error,
    ))

    run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True)
    scenarios.append(OCRFoundationScenario(
        "backend_injection_required",
        bool(not run.ok and run.error == "OCR_RUNTIME_BACKEND_REQUIRED" and run.ocr_runtime.get("backend_injected") is False),
        detail=run.error,
    ))

    missing_region = _project()
    missing_region.edges = [edge for edge in missing_region.edges if not (edge.dst_node == "ocr_read" and edge.dst_port == "region")]
    try:
        _plan(missing_region)
    except RuntimePlanCompileError as exc:
        missing_error = exc.diagnostics[0].code
    else:
        missing_error = ""
    invalid_region = _project()
    invalid_region.node_map()["ocr_region"].params["width"] = 0
    invalid_run = run_minimal_runtime_plan(_plan(invalid_region), ocr_runtime_enabled=True, ocr_executor=_success_backend)
    scenarios.append(OCRFoundationScenario(
        "explicit_region_required",
        bool(
            missing_error == "OCR_RUNTIME_REGION_REQUIRED"
            and not invalid_run.ok
            and invalid_run.error == "OCR_RUNTIME_REGION_INVALID: ocr_read"
        ),
        detail=f"missing={missing_error}; invalid={invalid_run.error}",
    ))

    run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_success_backend)
    recognition = run.recognition_results.get("ocr_read", {})
    result_errors = validate_ocr_recognition_result(recognition)
    scenarios.append(OCRFoundationScenario(
        "injected_backend_read_only_success",
        bool(
            run.ok
            and run.visited == ["start", "ocr_read", "log_match"]
            and recognition.get("matched") is True
            and recognition.get("text") == "Automation Studio OCR foundation"
            and not result_errors
            and not run.input_results
            and run.ocr_runtime.get("backend_calls") == 1
            and run.ocr_runtime.get("read_only_results") is True
        ),
        detail="; ".join(result_errors),
        metrics={"visited": list(run.visited), "text": recognition.get("text", ""), "confidence": recognition.get("confidence", 0.0)},
    ))

    low_confidence_project = _project()
    low_confidence_project.node_map()["ocr_read"].params["min_confidence"] = 0.99
    run = run_minimal_runtime_plan(_plan(low_confidence_project), ocr_runtime_enabled=True, ocr_executor=_success_backend)
    recognition = run.recognition_results.get("ocr_read", {})
    scenarios.append(OCRFoundationScenario(
        "confidence_gate_routes_failure",
        bool(run.ok and run.visited[-1] == "log_no_match" and recognition.get("matched") is False and recognition.get("predicate_reason") == "confidence_below_min"),
        metrics={"visited": list(run.visited), "reason": recognition.get("predicate_reason", "")},
    ))

    regex_project = _project()
    regex_node = regex_project.node_map()["ocr_read"]
    regex_node.params["match_mode"] = "regex"
    regex_node.params["expected_text"] = r"Studio\s+OCR"
    run = run_minimal_runtime_plan(_plan(regex_project), ocr_runtime_enabled=True, ocr_executor=_success_backend)
    recognition = run.recognition_results.get("ocr_read", {})
    scenarios.append(OCRFoundationScenario(
        "regex_text_predicate",
        bool(run.ok and recognition.get("matched") is True and recognition.get("predicate_reason") == "regex_match"),
        metrics={"reason": recognition.get("predicate_reason", "")},
    ))

    def failing_backend(_request, _node, _plan):
        raise RuntimeError("deterministic OCR backend failure")

    failed_run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=failing_backend)
    recovered_run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_success_backend)
    failed_recognition = failed_run.recognition_results.get("ocr_read", {})
    scenarios.append(OCRFoundationScenario(
        "backend_failure_isolated_and_recoverable",
        bool(
            failed_run.ok
            and failed_run.visited[-1] == "log_no_match"
            and failed_recognition.get("backend_ok") is False
            and failed_run.ocr_runtime.get("backend_failures") == 1
            and recovered_run.ok
            and recovered_run.visited[-1] == "log_match"
            and recovered_run.ocr_runtime.get("backend_failures") == 0
        ),
        metrics={"failed_visited": list(failed_run.visited), "recovered_visited": list(recovered_run.visited)},
    ))

    run = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_success_backend)
    ocr_events = [item for item in run.detection_bus_v2_events if item.get("source_type") == "ocr"]
    event = ocr_events[0] if ocr_events else {}
    scenarios.append(OCRFoundationScenario(
        "detection_bus_ocr_envelope",
        bool(
            len(ocr_events) == 1
            and event.get("source_op") == OCR_RUNTIME_OP
            and event.get("payload", {}).get("text") == "Automation Studio OCR foundation"
            and event.get("payload", {}).get("read_only_result") is True
            and run.ocr_runtime.get("detection_bus_runtime_owner") == "ocr"
            and run.global_watcher_scheduler.get("enabled") is False
        ),
        metrics={"event_count": len(ocr_events), "source_type": event.get("source_type", ""), "owner": run.ocr_runtime.get("detection_bus_runtime_owner", "")},
    ))

    self_check = run_minimal_runtime_plan(plan, self_check=True, skip_wait=True)
    scenarios.append(OCRFoundationScenario(
        "self_check_mock_is_structural_only",
        bool(
            self_check.ok
            and self_check.ocr_runtime.get("self_check") is True
            and self_check.ocr_runtime.get("backend_calls") == 0
            and self_check.recognition_results.get("ocr_read", {}).get("backend") == "self_check_mock"
            and self_check.recognition_results.get("ocr_read", {}).get("metadata", {}).get("real_input_enabled") is False
        ),
        metrics={"visited": list(self_check.visited), "backend": self_check.recognition_results.get("ocr_read", {}).get("backend", "")},
    ))

    errors = [item.name for item in scenarios if not item.ok]
    return OCRFoundationResult(
        ok=not errors,
        scenarios=scenarios,
        elapsed_ms=int((time.monotonic() - started) * 1000.0),
        errors=errors,
    )


def validate_ocr_runtime_foundation(result: OCRFoundationResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != OCR_RUNTIME_FOUNDATION_REPORT:
        errors.append("unexpected report schema")
    if result.contract != OCR_RUNTIME_FOUNDATION_MATRIX:
        errors.append("unexpected matrix contract")
    if len(result.scenarios) != 11:
        errors.append(f"expected 11 scenarios, got {len(result.scenarios)}")
    return list(dict.fromkeys(errors))


def render_ocr_runtime_foundation(result: OCRFoundationResult) -> str:
    lines = [
        "Automation Studio V4.36.1 OCR Runtime Foundation",
        "=" * 68,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"OCR runtime: {OCR_RUNTIME_FOUNDATION_CONTRACT}",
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
        "  node_spec=vision.ocr_read",
        "  runtime_op=ocr_read",
        "  explicit_region_required=True",
        "  host_injected_backend_required=True",
        "  default_on=False",
        "  recognition_result=read_only",
        "  detection_bus_source_type=ocr",
        "  real_input_enabled=False",
        "  global_watcher_scheduler_coupled=False",
        "  yolo_enabled=False",
        "  persistent_backend_task=False",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_ocr_runtime_foundation(result: OCRFoundationResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / "ocr_runtime_foundation.json"
    text_path = dest / "ocr_runtime_foundation.txt"
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_ocr_runtime_foundation(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "OCR_RUNTIME_FOUNDATION_MATRIX",
    "OCR_RUNTIME_FOUNDATION_REPORT",
    "OCRFoundationScenario",
    "OCRFoundationResult",
    "run_ocr_runtime_foundation_matrix",
    "validate_ocr_runtime_foundation",
    "render_ocr_runtime_foundation",
    "write_ocr_runtime_foundation",
]
