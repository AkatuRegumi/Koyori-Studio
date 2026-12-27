from __future__ import annotations

from automation_studio.blueprint_v2 import make_yolo_watcher_monitor_limited_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.runtime_plan.yolo_runtime import (
    YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
    YOLO_WATCHER_OP,
    YOLO_WATCHER_SPEC,
    YOLOBackendResult,
)
from automation_studio.yolo_watcher_monitor_limited import (
    run_yolo_watcher_monitor_limited_matrix,
    validate_yolo_watcher_monitor_limited,
)


def _backend(request, _node, _plan):
    return YOLOBackendResult(
        ok=True,
        detections=[{
            "label": "target",
            "class_id": 0,
            "confidence": 0.97,
            "box": {"x": 10, "y": 20, "width": 40, "height": 50},
            "coordinate_space": "region",
        }],
        backend_id="pytest_backend",
        model_id=str(request.model.get("resource_id", "model")),
    )


def test_yolo_watcher_nodespec_and_runtime_plan_contract() -> None:
    registry = default_registry()
    spec = registry.get(YOLO_WATCHER_SPEC)
    assert spec.runtime is not None
    assert spec.runtime.op == YOLO_WATCHER_OP
    assert spec.runtime.task_type == "watcher"
    assert YOLO_WATCHER_MONITOR_LIMITED_CONTRACT in spec.capabilities
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_watcher_monitor_limited_demo_project(), registry)
    assert plan.node_map()["yolo_watcher"].op == YOLO_WATCHER_OP


def test_yolo_watcher_requires_both_explicit_gates() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_watcher_monitor_limited_demo_project(), default_registry())
    closed = run_minimal_runtime_plan(plan, yolo_runtime_enabled=True, yolo_executor=_backend)
    assert closed.ok is False
    assert closed.error == "YOLO_WATCHER_MONITOR_LIMITED_DISABLED"
    runtime_closed = run_minimal_runtime_plan(
        plan,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend,
    )
    assert runtime_closed.ok is False
    assert runtime_closed.error == "YOLO_RUNTIME_FOUNDATION_DISABLED"


def test_yolo_watcher_monitor_success_is_read_only_and_publishes_watcher_event() -> None:
    plan = compile_blueprint_v2_to_runtime_plan(make_yolo_watcher_monitor_limited_demo_project(), default_registry())
    result = run_minimal_runtime_plan(
        plan,
        yolo_runtime_enabled=True,
        yolo_watcher_monitor_limited_enabled=True,
        yolo_executor=_backend,
    )
    assert result.ok is True
    assert result.visited == ["start", "yolo_watcher", "monitor", "log_event"]
    recognition = result.recognition_results["yolo_watcher"]
    assert recognition["result_type"] == "watcher_yolo_detect"
    assert recognition["source_type"] == "watcher"
    assert recognition["class_id"] == 0
    assert result.data_outputs["monitor"]["event_found"] is True
    assert result.input_results == {}
    events = [item for item in result.detection_bus_v2_events if item.get("source_op") == YOLO_WATCHER_OP]
    assert len(events) == 1
    assert events[0]["source"] == "watcher.yolo_detect"
    assert events[0]["source_type"] == "watcher"
    assert events[0]["payload"]["read_only_result"] is True
    assert result.yolo_runtime["watcher_monitor_limited_runtime_enabled"] is True
    assert result.yolo_runtime["persistent_backend_task"] is False


def test_yolo_watcher_monitor_contract_matrix() -> None:
    result = run_yolo_watcher_monitor_limited_matrix()
    assert result.ok is True
    assert validate_yolo_watcher_monitor_limited(result) == []
    assert len(result.scenarios) == 12
