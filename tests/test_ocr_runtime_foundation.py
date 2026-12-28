from __future__ import annotations

from automation_studio.blueprint_v2 import make_ocr_runtime_foundation_demo_project
from automation_studio.nodes import default_registry
from automation_studio.ocr_runtime_foundation import (
    run_ocr_runtime_foundation_matrix,
    validate_ocr_runtime_foundation,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.ocr_runtime import (
    OCR_RECOGNITION_RESULT_CONTRACT,
    OCR_RUNTIME_FOUNDATION_CONTRACT,
    OCR_RUNTIME_OP,
    OCR_RUNTIME_SPEC,
    OCRBackendRequest,
    OCRBackendResult,
    build_ocr_recognition_result,
    validate_ocr_recognition_result,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements


def _backend(request, _node, _plan):
    return OCRBackendResult(
        ok=True,
        text="Automation Studio OCR",
        confidence=0.95,
        lines=["Automation Studio OCR"],
        words=[{"text": "Automation", "confidence": 0.96, "box": {"x": 10, "y": 20, "width": 90, "height": 24}}],
        boxes=[{"x": 10, "y": 20, "width": 180, "height": 24}],
        backend_id=request.backend_id or "test_backend",
    )


def test_ocr_runtime_foundation_matrix_passes_all_scenarios() -> None:
    result = run_ocr_runtime_foundation_matrix()
    assert result.ok is True
    assert validate_ocr_runtime_foundation(result) == []
    assert len(result.scenarios) == 11


def test_ocr_node_spec_and_runtime_plan_contract() -> None:
    registry = default_registry()
    spec = registry.get(OCR_RUNTIME_SPEC)
    assert spec.runtime is not None
    assert spec.runtime.op == OCR_RUNTIME_OP
    import pytest
    from automation_studio.runtime_plan.compiler import RuntimePlanCompileError
    assert next(port for port in spec.inputs if port.name == "region").required is False
    project = make_ocr_runtime_foundation_demo_project()
    project.edges = [e for e in project.edges if e.dst_port != "region"]
    with pytest.raises(RuntimePlanCompileError) as exc:
        compile_blueprint_v2_to_runtime_plan(project, registry)
    assert exc.value.diagnostics[0].code == "OCR_RUNTIME_REGION_REQUIRED"
    project.node_map()["ocr_read"].params["active_target_client"] = True
    assert compile_blueprint_v2_to_runtime_plan(project, registry).node_map()["ocr_read"].params["active_target_client"]

    plan = compile_blueprint_v2_to_runtime_plan(make_ocr_runtime_foundation_demo_project(), registry)
    node = plan.node_map()["ocr_read"]
    assert node.op == OCR_RUNTIME_OP
    assert plan.meta["ocr_runtime_contract"] == OCR_RUNTIME_FOUNDATION_CONTRACT
    assert plan.meta["ocr_runtime_default_on"] is False
    requirements = analyze_runtime_service_requirements(plan)
    assert "ocr_backend" in requirements["required_services"]
    node_requirement = next(item for item in requirements["node_requirements"] if item["node_id"] == "ocr_read")
    assert node_requirement["requires_ocr_backend"] is True
    assert "requires_ocr_backend:ocr_read" in node_requirement["blocking_reasons"]


def test_injected_backend_produces_read_only_recognition_and_ocr_detection_event() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_ocr_runtime_foundation_demo_project(), default_registry())
    result = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True, ocr_executor=_backend)
    assert result.ok is True
    assert result.visited == ["start", "ocr_read", "log_match"]
    recognition = result.recognition_results["ocr_read"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["metadata"]["ocr_recognition_contract"] == OCR_RECOGNITION_RESULT_CONTRACT
    assert recognition["text"] == "Automation Studio OCR"
    assert recognition["matched"] is True
    assert validate_ocr_recognition_result(recognition) == []
    assert result.input_results == {}
    events = [event for event in result.detection_bus_v2_events if event.get("source_type") == "ocr"]
    assert len(events) == 1
    assert events[0]["source_op"] == OCR_RUNTIME_OP
    assert events[0]["payload"]["read_only_result"] is True
    assert result.ocr_runtime["real_input_enabled"] is False
    assert result.global_watcher_scheduler["enabled"] is False


def test_normal_runtime_fails_closed_without_gate_or_backend() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_ocr_runtime_foundation_demo_project(), default_registry())
    closed = run_minimal_runtime_plan(plan)
    assert closed.ok is False
    assert closed.error == "OCR_RUNTIME_FOUNDATION_DISABLED"

    no_backend = run_minimal_runtime_plan(plan, ocr_runtime_enabled=True)
    assert no_backend.ok is False
    assert no_backend.error == "OCR_RUNTIME_BACKEND_REQUIRED"

    invalid_project = make_ocr_runtime_foundation_demo_project()
    invalid_project.node_map()["ocr_region"].params["height"] = 0
    invalid_plan = compile_blueprint_v2_to_runtime_plan(invalid_project, default_registry())
    invalid = run_minimal_runtime_plan(invalid_plan, ocr_runtime_enabled=True, ocr_executor=_backend)
    assert invalid.ok is False
    assert invalid.error == "OCR_RUNTIME_REGION_INVALID: ocr_read"



def _lineage_request() -> OCRBackendRequest:
    return OCRBackendRequest(
        node_id="ocr_lineage",
        backend_id="rapidocr",
        languages=("eng",),
        region={
            "x": 10,
            "y": 20,
            "width": 100,
            "height": 40,
            "coordinate_space": "window_client",
        },
        capture_source={"source_kind": "window_client"},
        match_mode="non_empty",
        expected_text="",
        case_sensitive=False,
        min_confidence=0.0,
        max_chars=256,
    )


def test_ocr_recognition_promotes_only_canonical_product_frame_lineage() -> None:
    frame_manifest = {
        "schema_version": "headless_frame_snapshot_v0_1",
        "frame_id": 7,
        "captured_at_monotonic": 123.456,
        "coordinate_space": "window_client",
        "metadata": {"window_generation": 3},
    }
    canonical = build_ocr_recognition_result(
        _lineage_request(),
        OCRBackendResult(
            ok=True,
            text="role 188",
            confidence=0.99,
            lines=["role 188"],
            backend_id="rapidocr",
            raw={
                "canonical_ocr_product_schema": "canonical_ocr_product_v0_2",
                "canonical_ocr_product_contract": "canonical-test-contract",
                "frame_manifest": dict(frame_manifest),
            },
        ),
        created_monotonic=200.0,
    )
    assert canonical["frame_manifest"] == frame_manifest

    untrusted = build_ocr_recognition_result(
        _lineage_request(),
        OCRBackendResult(
            ok=True,
            text="role 188",
            confidence=0.99,
            lines=["role 188"],
            backend_id="injected-test",
            raw={"frame_manifest": dict(frame_manifest)},
        ),
        created_monotonic=200.0,
    )
    assert "frame_manifest" not in untrusted
