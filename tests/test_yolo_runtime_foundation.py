from __future__ import annotations

from automation_studio.blueprint_v2 import make_yolo_runtime_foundation_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_RECOGNITION_RESULT_CONTRACT,
    YOLO_RUNTIME_FOUNDATION_CONTRACT,
    YOLO_RUNTIME_OP,
    YOLO_RUNTIME_SPEC,
    YOLOBackendResult,
    validate_yolo_recognition_result,
)
from automation_studio.yolo_runtime_foundation import (
    run_yolo_runtime_foundation_matrix,
    validate_yolo_runtime_foundation,
)


def _backend(request, _node, _plan):
    return YOLOBackendResult(
        ok=True,
        detections=[
            {"label": "target", "class_id": 0, "confidence": 0.97, "box": {"x": 10, "y": 20, "width": 80, "height": 60}, "coordinate_space": "region"},
        ],
        backend_id=request.backend_id or "test_host",
        model_id=str(request.model.get("path", "") or ""),
    )


def test_yolo_runtime_foundation_matrix_passes_all_scenarios() -> None:
    result = run_yolo_runtime_foundation_matrix()
    assert result.ok is True
    assert validate_yolo_runtime_foundation(result) == []
    assert len(result.scenarios) == 14


def test_yolo_nodespec_runtimeplan_and_service_contract() -> None:
    registry = default_registry()
    model_spec = registry.get("resource.yolo_model")
    spec = registry.get(YOLO_RUNTIME_SPEC)
    assert model_spec.runtime is None
    assert next(port for port in model_spec.outputs if port.name == "model").port_type == "yolo_model"
    assert spec.runtime is not None
    assert spec.runtime.op == YOLO_RUNTIME_OP
    assert next(port for port in spec.inputs if port.name == "model").required is True
    assert next(port for port in spec.inputs if port.name == "region").required is False

    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_runtime_foundation_demo_project(), registry)
    node = plan.node_map()["yolo_detect"]
    assert node.op == YOLO_RUNTIME_OP
    assert plan.meta["yolo_runtime_contract"] == YOLO_RUNTIME_FOUNDATION_CONTRACT
    assert plan.meta["yolo_runtime_default_on"] is False
    requirements = analyze_runtime_service_requirements(plan)
    assert "yolo_backend" in requirements["required_services"]
    assert "explicit_yolo_model_resource" in requirements["required_services"]
    node_requirement = next(item for item in requirements["node_requirements"] if item["node_id"] == "yolo_detect")
    assert node_requirement["requires_yolo_backend"] is True
    assert "requires_yolo_backend:yolo_detect" in node_requirement["blocking_reasons"]


def test_injected_backend_produces_read_only_yolo_recognition_and_detection_event() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_runtime_foundation_demo_project(), default_registry())
    result = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_backend)
    assert result.ok is True
    assert result.visited == ["start", "yolo_detect", "log_match"]
    recognition = result.recognition_results["yolo_detect"]
    assert recognition["schema_version"] == "recognition_result_v1"
    assert recognition["metadata"]["yolo_recognition_contract"] == YOLO_RECOGNITION_RESULT_CONTRACT
    assert recognition["matched"] is True
    assert recognition["label"] == "target"
    assert recognition["class_id"] == 0
    assert recognition["box"]["x"] == 110
    assert recognition["box"]["y"] == 120
    assert validate_yolo_recognition_result(recognition) == []
    assert result.input_results == {}
    events = [event for event in result.detection_bus_v2_events if event.get("source_type") == "yolo"]
    assert len(events) == 1
    assert events[0]["source_op"] == YOLO_RUNTIME_OP
    assert events[0]["payload"]["label"] == "target"
    assert events[0]["payload"]["read_only_result"] is True
    assert result.yolo_runtime["real_input_enabled"] is False
    assert result.yolo_runtime["watcher_enabled"] is False
    assert result.global_watcher_scheduler["enabled"] is False


def test_normal_runtime_fails_closed_without_gate_backend_model_or_region() -> None:
    registry = default_registry()
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_runtime_foundation_demo_project(), registry)
    closed = run_minimal_runtime_plan(plan)
    assert closed.ok is False
    assert closed.error == "YOLO_RUNTIME_FOUNDATION_DISABLED"

    no_backend = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True)
    assert no_backend.ok is False
    assert no_backend.error == "YOLO_RUNTIME_BACKEND_REQUIRED"

    no_model_project = make_yolo_runtime_foundation_demo_project()
    no_model_project.edges = [edge for edge in no_model_project.edges if edge.id != "e_model_yolo"]
    no_model = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(no_model_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_backend,
    )
    assert no_model.ok is False
    assert no_model.error == "YOLO_RUNTIME_MODEL_REQUIRED: yolo_detect"

    invalid_region_project = make_yolo_runtime_foundation_demo_project()
    invalid_region_project.node_map()["yolo_region"].params["width"] = 0
    invalid_region = run_minimal_runtime_plan(
        compile_blueprint_v2_to_runtime_plan(invalid_region_project, registry),
        yolo_runtime_enabled=True,
        yolo_executor=_backend,
    )
    assert invalid_region.ok is False
    assert invalid_region.error == "YOLO_RUNTIME_REGION_INVALID: yolo_detect"


def test_yolo_self_check_is_structural_only_and_no_backend_call() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_runtime_foundation_demo_project(), default_registry())
    calls = 0

    def forbidden_backend(*_args):
        nonlocal calls
        calls += 1
        raise AssertionError("self-check must not call host YOLO backend")

    result = run_minimal_runtime_plan(plan, self_check=True, skip_wait=True, yolo_executor=forbidden_backend)
    assert result.ok is True
    assert calls == 0
    assert result.yolo_runtime["backend_calls"] == 0
    assert result.recognition_results["yolo_detect"]["backend"] == "self_check_mock"
